import json
from pathlib import Path

from ..generated_hub_switch_contract import (
    HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY,
)


def test_generated_hub_switch_contract_matches_canonical_json() -> None:
    world_dir = Path(__file__).resolve().parents[1]
    contract_path = world_dir / "data" / "hub_switch_contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))

    entries = contract["entries"]
    expected_runtime_bits = {
        str(entry["location_key"]): int(entry.get("runtime_ap_bit_index", entry["ap_bit_index"]))
        for entry in entries
    }

    assert HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY == expected_runtime_bits
    assert HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY["HUB_SWITCH_RAINBOW_ROUTE_NORTH"] == 6
    assert set(HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY.values()) == set(range(15))


def test_generated_hub_switch_payload_include_exists_and_contains_core_cases() -> None:
    world_dir = Path(__file__).resolve().parents[1]
    include_path = world_dir / "kirby_ap_payload" / "generated_hub_switch_worldmap_cases.inc"
    include_content = include_path.read_text(encoding="utf-8")

    assert "case 1u: /* WORLDMAP_MOONLIGHT_MANSION */" in include_content
    assert "case 15u: /* WORLDMAP_CANDY_CONSTELLATION */" in include_content
    assert "default:" in include_content
