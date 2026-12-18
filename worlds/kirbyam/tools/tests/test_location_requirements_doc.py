"""Freshness, formatting, and logical equivalence checks for docs/location-requirements.md."""
from __future__ import annotations

from collections.abc import Iterable
import re
import unittest
from typing import ClassVar

from worlds.kirbyam.tools import build_location_requirements_doc as tool

DOC_PATH = tool.DEFAULT_OUTPUT
_TOKEN_RE = re.compile(r"\*\*([^*]+)\*\*|`([^`]+)`|(\()|(\))|(\+)|(\bor\b)|\s+")


def _tokenize_expression(expr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(expr):
        match = _TOKEN_RE.match(expr, pos)
        if match is None:
            raise AssertionError(f"Unexpected token in expression {expr!r} at {pos}")
        pos = match.end()
        if match.group(1) is not None:
            tokens.append(("SHORT", match.group(1)))
        elif match.group(2) is not None:
            tokens.append(("ITEM", match.group(2)))
        elif match.group(3) is not None:
            tokens.append(("(", "("))
        elif match.group(4) is not None:
            tokens.append((")", ")"))
        elif match.group(5) is not None:
            tokens.append(("+", "+"))
        elif match.group(6) is not None:
            tokens.append(("OR", "or"))
    return tokens


def _minimal_sets(sets: Iterable[frozenset[str]]) -> set[frozenset[str]]:
    unique = set(sets)
    return {s for s in unique if not any(other < s for other in unique)}


def _expand_shorthand(name: str) -> set[frozenset[str]]:
    group = tool.SHORTHAND_BY_NAME.get(name)
    assert group is not None, f"Unknown shorthand {name!r}"
    if group.kind == "or":
        return {frozenset({item}) for item in group.items}
    return {group.items}


def _expand_expression(expr: str) -> set[frozenset[str]]:
    if expr == "None":
        return {frozenset()}
    if expr == "Unreachable":
        return set()
    tokens = _tokenize_expression(expr)
    cursor = 0

    def parse_or() -> set[frozenset[str]]:
        result = parse_and()
        while cursor < len(tokens) and tokens[cursor][0] == "OR":
            nonlocal_step()
            result |= parse_and()
        return result

    def nonlocal_step() -> None:
        nonlocal cursor
        cursor += 1

    def parse_and() -> set[frozenset[str]]:
        left = parse_atom()
        while cursor < len(tokens) and tokens[cursor][0] == "+":
            nonlocal_step()
            right = parse_atom()
            left = {a | b for a in left for b in right}
        return left

    def parse_atom() -> set[frozenset[str]]:
        kind, val = tokens[cursor]
        if kind == "ITEM":
            nonlocal_step()
            return {frozenset({val})}
        if kind == "SHORT":
            nonlocal_step()
            return _expand_shorthand(val)
        if kind == "(":
            nonlocal_step()
            inner = parse_or()
            assert cursor < len(tokens) and tokens[cursor][0] == ")", expr
            nonlocal_step()
            return inner
        raise AssertionError(f"Unexpected token {(kind, val)} in {expr!r}")

    parsed = parse_or()
    assert cursor == len(tokens), f"Unconsumed tokens in {expr!r}"
    return _minimal_sets(parsed)


def _expand_line(line: str) -> set[frozenset[str]]:
    if line.startswith("One of: "):
        items = re.findall(r"`([^`]+)`", line[len("One of: "):])
        expected = "One of: " + ", ".join(f"`{item}`" for item in items)
        assert line == expected, f"Malformed 'One of:' line: {line!r}"
        return {frozenset({item}) for item in items}
    return _expand_expression(line)


def _conjunct_all(groups: Iterable[set[frozenset[str]]]) -> set[frozenset[str]]:
    acc: set[frozenset[str]] = {frozenset()}
    for group in groups:
        acc = {a | b for a in acc for b in group}
    return _minimal_sets(acc)


def _expand_cell(cell: str, *, same_as: set[frozenset[str]] | None = None) -> set[frozenset[str]]:
    if cell == "*Same as Standard*":
        assert same_as is not None
        return same_as
    if "<br>**— plus either —**<br>" in cell:
        prefix, suffix = cell.split("<br>**— plus either —**<br>", 1)
        common = _conjunct_all(_expand_line(line) for line in prefix.split("<br>"))
        branches: set[frozenset[str]] = set()
        for branch in suffix.split("<br>**— or —**<br>"):
            branches |= _expand_line(branch)
        return _minimal_sets(a | b for a in common for b in branches)
    if "<br>**— or —**<br>" in cell:
        branches = set()
        for branch in cell.split("<br>**— or —**<br>"):
            branches |= _expand_line(branch)
        return _minimal_sets(branches)
    return _conjunct_all(_expand_line(line) for line in cell.split("<br>"))


def _expand_area_keys(cell: str) -> frozenset[str]:
    if cell == "None":
        return frozenset()
    keys: list[str] = []
    for part in cell.split("<br>"):
        match = re.fullmatch(r"`([^`]+)`", part)
        assert match is not None, f"Malformed Area Key cell entry: {part!r}"
        keys.append(f"{match.group(1)} - Area Key")
    return frozenset(keys)


def _parse_markdown_tables(
    text: str,
) -> tuple[list[tuple[str, str, str, str, str]], list[tuple[str, str, str, str, str]]]:
    assert "## Shorthand Legend" in text
    sections = text.split("## Non-Room Sanity Checks", 1)
    assert len(sections) == 2
    non_room_raw, room_raw = sections[1].split("## Room Sanity Checks", 1)

    def _rows(block: str) -> list[tuple[str, str, str, str, str]]:
        out: list[tuple[str, str, str, str, str]] = []
        for line in block.splitlines():
            if not line.startswith("| ["):
                continue
            parts = [part.strip() for part in line.strip("|").split("|")]
            assert len(parts) == 4, line
            link_match = re.fullmatch(r"\[(.+)\]\((https://wikirby\.com/wiki/[^)]+)\)", parts[0])
            assert link_match is not None, line
            out.append((link_match.group(1), link_match.group(2), parts[1], parts[2], parts[3]))
        return out

    return _rows(non_room_raw), _rows(room_raw)


class TestLocationRequirementsDoc(unittest.TestCase):
    """Validate docs/location-requirements.md matches the live solver and schema."""

    precollected: ClassVar[tuple[str, ...]]
    rows: ClassVar[tuple[tool.LocationRow, ...]]
    by_name: ClassVar[dict[str, tool.LocationRow]]
    rendered: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.precollected, cls.rows = tool.compute_location_rows()
        cls.by_name = {row.name: row for row in cls.rows}
        cls.rendered = tool.render_doc(cls.precollected, cls.rows)

    def test_checked_in_doc_matches_rendered_output(self) -> None:
        self.assertTrue(DOC_PATH.is_file(), f"Missing generated doc at {DOC_PATH}")
        actual = DOC_PATH.read_text(encoding="utf-8")
        self.assertEqual(actual, self.rendered)

    def test_table_structure_counts_and_wikirby_links(self) -> None:
        non_room, room = _parse_markdown_tables(self.rendered)
        self.assertEqual(len(non_room), 132)
        self.assertEqual(len(room), 263)
        self.assertEqual(len(non_room) + len(room), 395)
        all_names = [name for name, _, _, _, _ in (*non_room, *room)]
        self.assertEqual(len(set(all_names)), 395)
        for name, url, area_cell, std_cell, adv_cell in (*non_room, *room):
            self.assertTrue(url.startswith("https://wikirby.com/wiki/"), (name, url))
            row = self.by_name[name]
            area_keys = _expand_area_keys(area_cell)
            std_full = {area_keys | s for s in _expand_cell(std_cell)}
            self.assertEqual(std_full, set(row.standard_sets), name)
            if adv_cell == "*Same as Standard*":
                self.assertEqual(set(row.advanced_sets), std_full, name)
            else:
                adv_only = {area_keys | s for s in _expand_cell(adv_cell)}
                self.assertTrue(adv_only.isdisjoint(std_full), name)
                self.assertEqual(_minimal_sets(std_full | adv_only), set(row.advanced_sets), name)

    def test_representative_standard_and_advanced_routes(self) -> None:
        yellow = self.by_name["Carrot Castle Room 16 - Small Chest"]
        self.assertTrue(all("Cupid Ability" in s for s in yellow.standard_sets))
        self.assertEqual(yellow.standard_sets, yellow.advanced_sets)

        goal2 = self.by_name["Moonlight Mansion Goal Room 2 - Small Chest #2"]
        self.assertTrue(all("Progressive Cell Battery" in s for s in goal2.standard_sets))
        self.assertTrue(any(
            {"Copy Ability Room", "Hammer Ability", "Rainbow Route East - Hub Connection"} <= s
            and "Progressive Cell Battery" not in s
            for s in goal2.advanced_sets
        ))

        lower_106 = self.by_name["Rainbow Route Room 06 (Lower) - Small Chest"]
        self.assertTrue(all("Wheel Ability" in s for s in lower_106.standard_sets))
        self.assertTrue(any("Missile Ability" in s and "Wheel Ability" not in s for s in lower_106.advanced_sets))

        expected_hubs = tuple(sorted(
            (frozenset({hub}) for hub in tool.SHORTHAND_BY_NAME["Any Rainbow Route Hub"].items),
            key=lambda s: (len(s), tuple(sorted(s))),
        ))
        for room_name in ("Rainbow Route - Room 20", "Rainbow Route - Room 21"):
            room_row = self.by_name[room_name]
            self.assertEqual(room_row.standard_sets, expected_hubs, room_name)
            self.assertEqual(room_row.advanced_sets, expected_hubs, room_name)
            self.assertFalse(any("Carrot Castle - Area Key" in s for s in room_row.standard_sets), room_name)

        radish_boss = self.by_name["Radish Ruins - Boss Room"]
        self.assertTrue(any(
            "Carrot Castle - Area Key" in s and "Cabbage Cavern - Area Key" not in s
            for s in radish_boss.standard_sets
        ))
        radish_room_1 = self.by_name["Radish Ruins - Room 01"]
        self.assertTrue(all(
            {"Cabbage Cavern - Area Key", "Radish Ruins - Area Key"} <= s
            for s in radish_room_1.standard_sets
        ))

        moonlight_5 = self.by_name["Moonlight Mansion - Room 05"]
        self.assertTrue(any(
            "Peppermint Palace - Area Key" in s and "Cabbage Cavern - Area Key" not in s
            for s in moonlight_5.standard_sets
        ))
        olive_13 = self.by_name["Olive Ocean - Room 13"]
        self.assertTrue(any(
            "Peppermint Palace - Area Key" in s and "Cabbage Cavern - Area Key" not in s
            for s in olive_13.standard_sets
        ))
        carrot_6 = self.by_name["Carrot Castle - Room 06"]
        self.assertTrue(all(
            {"Carrot Castle - Area Key", "Radish Ruins - Area Key"} <= s
            for s in carrot_6.standard_sets
        ))

    def test_area_key_column_matches_truly_mandatory_area_keys(self) -> None:
        std_solver = tool.LogicReachability(advanced_logic=False)
        adv_solver = tool.LogicReachability(advanced_logic=True)
        std_nec = std_solver.necessary_items()
        adv_nec = adv_solver.necessary_items()
        for row in self.rows:
            shown_keys, _, _ = tool.split_common_area_keys(row)
            mandatory_keys = frozenset(
                item for item in (std_nec[row.name] & adv_nec[row.name])
                if item.endswith(" - Area Key")
            )
            self.assertEqual(shown_keys, mandatory_keys, row.name)


if __name__ == "__main__":
    unittest.main()
