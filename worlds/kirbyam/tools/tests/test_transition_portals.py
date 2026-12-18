"""Validation tests for the extracted room transition portal catalog."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORTALS_JSON = ROOT / "data" / "transition_portals.json"
ROOMS_JSON = ROOT / "data" / "regions" / "rooms.json"


def _all_declared_regions(rooms_raw: dict) -> set[str]:
    regions: set[str] = set()
    for rname, rdef in rooms_raw.items():
        regions.add(rname)
        for sub_name in rdef.get("logical_subregions", {}):
            regions.add(f"{rname}__LOGIC__{sub_name}")
    return regions


def test_transition_portals_schema_and_safety() -> None:
    payload = json.loads(PORTALS_JSON.read_text(encoding="utf-8"))
    rooms_raw = json.loads(ROOMS_JSON.read_text(encoding="utf-8"))
    declared_regions = _all_declared_regions(rooms_raw) | {
        "SPECIAL_GOAL_MINIGAME_980",
        "SPECIAL_GOAL_MINIGAME_981",
        "SPECIAL_GOAL_MINIGAME_982",
        "REGION_DIMENSION_MIRROR/MAIN",
    }

    assert payload["schema"] == 1
    assert payload["rom_sha1"] == "274b102b6d940f46861a92b4e65f89a51815c12c"
    assert payload["eu_sha1"] == "6f478a455383a2a12378f292581dfd7300300700"
    from worlds.kirbyam.rom_profile import available_rom_profiles, load_rom_profile
    assert payload.get("verified_rom_sha1s") == {
        region: load_rom_profile(region).provenance.sha1
        for region in available_rom_profiles()
    }

    portals = payload["portals"]
    assert len(portals) == 539

    by_id = {p["portal_id"]: p for p in portals}
    assert len(by_id) == len(portals), "Duplicate portal_id found"
    assert by_id["P_174_173"]["vanilla_dest_region"] == "REGION_RAINBOW_ROUTE/ROOM_1_18_UPPER"
    assert by_id["P_174_173_2"]["vanilla_dest_region"] == "REGION_RAINBOW_ROUTE/ROOM_1_18"

    counts: dict[str, int] = {}
    for p in portals:
        mech = p["mechanism"]
        counts[mech] = counts.get(mech, 0) + 1

        assert p["source_regions"], f"{p['portal_id']} has no source_regions"
        for src in p["source_regions"]:
            assert src in declared_regions, f"{p['portal_id']} unknown source region {src}"
        assert p["vanilla_dest_region"] in declared_regions, (
            f"{p['portal_id']} unknown dest region {p['vanilla_dest_region']}"
        )

        # Every shuffleable portal must have a validated safe landing coordinate
        if mech in ("two_way_mirror", "one_way_mirror", "hub_mirror", "boss_door", "warp_star", "fuse_cannon"):
            assert p["safe_landing_tiles"] is not None, f"{p['portal_id']} missing safe_landing_tiles"
            assert len(p["safe_landing_tiles"]) == 2

        # Check two-way reciprocity symmetry
        if mech in ("two_way_mirror", "hub_mirror"):
            assert p["is_two_way"] is True
            rec_id = p["reciprocal_portal_id"]
            assert rec_id is not None and rec_id in by_id, f"{p['portal_id']} missing reciprocal"
            rec = by_id[rec_id]
            assert rec["reciprocal_portal_id"] == p["portal_id"]
            assert rec["mechanism"] == mech
            assert rec["source_native_room"] == p["vanilla_dest_native_room"]
            assert rec["vanilla_dest_native_room"] == p["source_native_room"]
            if mech == "two_way_mirror":
                assert p["vanilla_dest_region"] in rec["source_regions"]
                assert rec["vanilla_dest_region"] in p["source_regions"]
        else:
            assert p["is_two_way"] is False
            assert p["reciprocal_portal_id"] is None

    assert counts == {
        "auto_current": 34,
        "boss_door": 9,
        "central_exit": 1,
        "fixed_special": 5,
        "fuse_cannon": 4,
        "goal_game_door": 16,
        "hub_mirror": 30,
        "one_way_mirror": 192,
        "two_way_mirror": 230,
        "unmodeled_fixed": 4,
        "warp_star": 6,
        "wind_chute_entry": 4,
        "wind_chute_exit": 4,
    }
