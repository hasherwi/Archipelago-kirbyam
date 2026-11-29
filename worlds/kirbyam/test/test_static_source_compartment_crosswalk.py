"""The derived placement crosswalk must not guess which alias contains a source."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from ..tools import audit_source_compartments as tool


@pytest.fixture(scope="module")
def inputs():
    return tool._read(tool.INVENTORY), tool._read(tool.TOPOLOGY), tool._read(tool.ROOM_RULES)


@pytest.fixture(scope="module")
def report(inputs):
    return tool.build_crosswalk(*inputs)


def test_crosswalk_keeps_every_static_enemy_and_statue_once(inputs, report):
    inventory, _, _ = inputs
    allowed = {"enemy", "boss", "miniboss", "statue"}
    expected = {row["id"] for row in inventory["placements"] if row["source_type"] in allowed}
    rows = report["placements"]
    assert {row["placement_id"] for row in rows} == expected
    assert len(rows) == len(expected) == report["counts"]["placements"]
    assert report["counts"]["ap_ownership"]["outside_adventure"] > 0
    assert {row["source_type"] for row in rows} == allowed


def test_native_door_primary_alias_does_not_hide_other_compartments(report):
    rows = [row for row in report["placements"] if row["native_room"] == 108]
    assert rows
    expected = {
        f"REGION_RAINBOW_ROUTE/ROOM_1_06_{suffix}"
        for suffix in ("UPPER", "LOWER_RIGHT", "LOWER_MID", "LOWER_CHEST")
    }
    for row in rows:
        assert set(row["ap_room_aliases"]) == expected
        assert row["ap_ownership"] == "unknown_multiple_ap_compartments"
        assert row["ap_room_owner"] is None


def test_exact_coordinates_and_physical_side_do_not_claim_an_ap_alias(report):
    rows = {row["placement_id"]: row for row in report["placements"]}
    bonkers = rows["room:623/template:0x088D0330"]
    assert bonkers["position_pixels"] == [200, 120]
    assert bonkers["reviewed_physical_side"]["compartment"] == "Native 623, upper Bonkers encounter compartment"
    assert bonkers["physical_side_status"] == "reviewed"
    assert bonkers["ap_ownership"] == "unknown_multiple_ap_compartments"
    assert bonkers["ap_room_owner"] is None


def test_copy_room_fixed_statue_and_boss_endurance_are_distinct(report):
    rows = {row["placement_id"]: row for row in report["placements"]}
    wheel = rows["room:970/template:0x088D6078"]
    assert wheel["native_grant"] == "Wheel"
    assert wheel["ap_room_owner"] == "REGION_COPY_ABILITY_ROOM/MAIN"
    assert wheel["physical_side_status"] == "unknown"
    assert wheel["native_access_status"] == "unresolved"
    endurance = [row for row in rows.values() if row["native_room"] == 950 and row["source_type"] == "statue"]
    assert len(endurance) == 19
    assert all(row["ap_ownership"] == "outside_adventure"
               and row["adventure_access"]["mode"] == "boss_endurance"
               and row["ap_room_owner"] is None for row in endurance)


def test_alias_and_native_revision_mismatches_fail_closed(inputs):
    inventory, topology, rooms = inputs
    with pytest.raises(ValueError, match="different retail ROMs"):
        tool.build_crosswalk(inventory, {**topology, "rom_sha1": "wrong"}, rooms)
    altered = deepcopy(topology)
    row = next(row for row in altered["rooms"] if row["native_id"] == 108)
    row["ap_keys"].remove("REGION_RAINBOW_ROUTE/ROOM_1_06_UPPER")
    with pytest.raises(ValueError, match="Conflicting native alias"):
        tool.build_crosswalk(inventory, altered, rooms)
    with pytest.raises(ValueError, match="Unknown or unpopulated native rooms"):
        tool.build_crosswalk(inventory, topology, rooms, native_rooms=frozenset({0}))


def test_real_cli_can_resume_unknowns_by_native_room(tmp_path: Path, report):
    output = tmp_path / "report.json"
    script = Path(tool.__file__)
    subprocess.run([sys.executable, str(script), "--output", str(output),
                    "--native-room", "970", "--native-room", "623", "--unresolved-only"],
                   check=True, timeout=30)
    scoped = json.loads(output.read_text(encoding="utf-8"))
    assert scoped["filter"] == {"native_rooms": [623, 970], "unresolved_only": True}
    assert scoped["placements"] == [row for row in report["placements"] if row["native_room"] == 623]
    assert scoped["unresolved_ap_placements_by_native_room"] == [
        {"native_room": 623, "placements": len(scoped["placements"])},
    ]


def test_cli_refuses_to_replace_canonical_inventory():
    result = subprocess.run([sys.executable, str(Path(tool.__file__)), "--output", str(tool.INVENTORY)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 2
    assert "must not replace a canonical input" in result.stderr

@pytest.mark.parametrize(("identity", "node", "compartment"), [
    ("room:402/template:0x088C5BC8", "bomb_402_candy_chest:lower_doo", "Native 402, lower gallery"),
    ("room:825/template:0x088CD3A8", "frozen_825_sound_effects:fire_hot_head",
     "Native 825, lower approach before the Frosty arena"),
])
def test_reviewed_graphs_add_exact_physical_pockets(inputs, report, identity, node, compartment):
    inventory, _, _ = inputs
    placement = next(row for row in inventory["placements"] if row["id"] == identity)
    other_canonical_side = placement.get("reviewed_source_compartment")
    row = next(row for row in report["placements"] if row["placement_id"] == identity)
    assert row["physical_side_status"] == "reviewed"
    assert row["reviewed_physical_side"]["compartment"] == compartment
    if other_canonical_side is None:
        assert row["reviewed_physical_side"]["graph_node"] == node
        assert len(row["reviewed_physical_side"]["evidence"]) == 2
    assert row["native_access_status"] == placement["access"]["status"]


def test_reviewed_graph_cannot_lose_exact_source_identity(inputs):
    inventory, topology, rooms = inputs
    altered = deepcopy(rooms)
    for room in altered.values():
        for target in room.get("traversal", {}).get("targets", []):
            for graph in target.get("graphs", {}).values():
                for source in graph.get("sources", []):
                    if source["node"] == "bomb_402_candy_chest:lower_doo":
                        source.pop("inventory_id")
    with pytest.raises(ValueError, match="Unsupported reviewed physical pocket"):
        tool.build_crosswalk(inventory, topology, altered)

def test_authored_physical_side_requires_existing_evidence(inputs):
    inventory, topology, rooms = inputs
    altered = deepcopy(inventory)
    row = next(row for row in altered["placements"] if row.get("reviewed_source_compartment"))
    row["reviewed_source_compartment"]["evidence"] = "dev-docs/missing-source-side.md"
    with pytest.raises(ValueError, match="unsupported physical-side evidence"):
        tool.build_crosswalk(altered, topology, rooms)
