"""Freshness, formatting, and logical equivalence checks for docs/location-requirements.md."""
from __future__ import annotations

import re
import unittest
from typing import ClassVar

from worlds.kirbyam.tools import build_location_requirements_doc as tool

DOC_PATH = tool.DEFAULT_OUTPUT
_TOKEN_RE = re.compile(r"`([^`]+)`|(\()|(\))|(\+)|(\bor\b)|\s+")


def _tokenize_expression(expr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(expr):
        match = _TOKEN_RE.match(expr, pos)
        if match is None:
            raise AssertionError(f"Unexpected token in expression {expr!r} at {pos}")
        pos = match.end()
        if match.group(1) is not None:
            tokens.append(("ITEM", match.group(1)))
        elif match.group(2) is not None:
            tokens.append(("(", "("))
        elif match.group(3) is not None:
            tokens.append((")", ")"))
        elif match.group(4) is not None:
            tokens.append(("+", "+"))
        elif match.group(5) is not None:
            tokens.append(("OR", "or"))
    return tokens


def _expand_expression(expr: str) -> set[frozenset[str]]:
    if expr == "None":
        return {frozenset()}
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
        if kind == "(":
            nonlocal_step()
            inner = parse_or()
            assert cursor < len(tokens) and tokens[cursor][0] == ")", expr
            nonlocal_step()
            return inner
        raise AssertionError(f"Unexpected token {(kind, val)} in {expr!r}")

    parsed = parse_or()
    assert cursor == len(tokens), f"Unconsumed tokens in {expr!r}"
    return {s for s in parsed if not any(other < s for other in parsed)}


def _parse_markdown_tables(text: str) -> tuple[list[tuple[str, str, str, str]], list[tuple[str, str, str, str]]]:
    sections = text.split("## Non-Room Sanity Checks", 1)
    assert len(sections) == 2
    non_room_raw, room_raw = sections[1].split("## Room Sanity Checks", 1)

    def _rows(block: str) -> list[tuple[str, str, str, str]]:
        out: list[tuple[str, str, str, str]] = []
        for line in block.splitlines():
            if not line.startswith("| ["):
                continue
            parts = [part.strip() for part in line.strip("|").split("|")]
            assert len(parts) == 3, line
            link_match = re.fullmatch(r"\[(.+)\]\((https://wikirby\.com/wiki/[^)]+)\)", parts[0])
            assert link_match is not None, line
            out.append((link_match.group(1), link_match.group(2), parts[1], parts[2]))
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
        all_names = [name for name, _, _, _ in (*non_room, *room)]
        self.assertEqual(len(set(all_names)), 395)
        for name, url, std_cell, adv_cell in (*non_room, *room):
            self.assertTrue(url.startswith("https://wikirby.com/wiki/"), (name, url))
            row = self.by_name[name]
            self.assertEqual(_expand_expression(std_cell), set(row.standard_sets), name)
            self.assertEqual(_expand_expression(adv_cell), set(row.advanced_sets), name)

    def test_representative_standard_and_advanced_routes(self) -> None:
        yellow = self.by_name["Carrot Castle 5-16 - Spray Paint #2 Chest"]
        self.assertTrue(all("Cupid Ability" in s for s in yellow.standard_sets))
        self.assertEqual(yellow.standard_sets, yellow.advanced_sets)

        goal2 = self.by_name["Moonlight Mansion 2-GOAL-2 - Spray Paint #14 Chest"]
        self.assertTrue(all("Phone a Friend" in s for s in goal2.standard_sets))
        self.assertTrue(any(
            {"Copy Ability Room Access", "Hammer Ability", "Rainbow Route East - Hub Connection"} <= s
            and "Phone a Friend" not in s
            for s in goal2.advanced_sets
        ))

        lower_106 = self.by_name["Rainbow Route 1-06 (Lower) - Small Chest"]
        self.assertTrue(all("Wheel Ability" in s for s in lower_106.standard_sets))
        self.assertTrue(any("Missile Ability" in s and "Wheel Ability" not in s for s in lower_106.advanced_sets))


if __name__ == "__main__":
    unittest.main()
