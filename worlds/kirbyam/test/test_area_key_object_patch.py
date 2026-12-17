"""Fail-closed hook contracts for Area Key object reconciliation."""
import importlib.util
from pathlib import Path
from typing import Any

import pytest

_spec = importlib.util.spec_from_file_location(
    "area_object_patch", Path(__file__).parents[1] / "kirby_ap_payload/patch_rom.py"
)
assert _spec and _spec.loader
patch: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(patch)


def fixture() -> tuple[bytearray, dict[str, int]]:
    rom = bytearray(0x120000)
    targets = {}
    for offset, (adapter, expected) in patch.AREA_OBJECT_SPAWN_SITES.items():
        rom[offset - 6:offset + 8] = expected
        targets["ap_area_spawn_" + adapter + "_entry"] = 0x0815E000
    for offset, (native, name) in patch.AREA_OBJECT_TASK_POINTERS.items():
        rom[offset:offset + 4] = native.to_bytes(4, "little")
        targets[name] = 0x09001000
    for offset in patch.AREA_DOOR_DECORATION_SITES:
        rom[offset:offset + 4] = patch.thumb_bl_bytes(0x08000000 + offset, 0x0802B2F4)
    targets["ap_area_door_decoration_entry"] = 0x0815E020
    return rom, targets


def test_installs_all_scanners_tasks_and_decoration_calls() -> None:
    rom, targets = fixture()
    original = bytes(rom)
    writes = patch.build_area_object_writes(rom, targets)
    assert len(writes) == 11
    assert bytes(rom) == original
    for offset in patch.AREA_OBJECT_TASK_POINTERS:
        assert int.from_bytes(writes[offset], "little") == 0x09001001
    for offset in patch.AREA_OBJECT_SPAWN_SITES:
        assert patch.decode_thumb_bl_target(0x08000000 + offset, writes[offset]) == 0x0815E000


@pytest.mark.parametrize(
    "offset",
    [0xA196, 0xA300, 0xA4AC, 0xBE44, 0x1E300, 0x2AB38, 0x119D28, 0xA840, 0x2B2B8, 0x2B446, 0x2B48A],
)
def test_rejects_changed_native_hook_or_register_contract(offset: int) -> None:
    rom, targets = fixture()
    rom[offset] ^= 1
    with pytest.raises(SystemExit):
        patch.build_area_object_writes(rom, targets)


def test_ci_dummy_rom_contains_native_lifecycle_contracts() -> None:
    import runpy
    dummy = runpy.run_path(str(Path(__file__).parents[1] / "tools/create_dummy_rom.py"))
    rom = dummy["build_dummy_rom"]()
    _, targets = fixture()
    assert len(patch.build_area_object_writes(rom, targets)) == 11


def _extract_c_function(source: str, name: str) -> str:
    marker = f"void {name}("
    start = source.index(marker)
    brace = source.index("{", start)
    depth = 0
    for idx in range(brace, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:idx + 1]
    raise AssertionError(f"Unclosed C function {name}")


def test_all_locked_mirror_overlays_use_boards_only_variant() -> None:
    inc_path = Path(__file__).parents[1] / "kirby_ap_payload/area_key_objects.inc"
    source = inc_path.read_text(encoding="utf-8")

    assert "#define AP_HUB_BOARD_VARIANT 11u" in source

    mirror_fn = _extract_c_function(source, "ap_area_mirror_main")
    assert ": AP_HUB_BOARD_VARIANT;" in mirror_fn
    assert ": 6u;" not in mirror_fn

    door_fn = _extract_c_function(source, "ap_area_door_decoration")
    assert "board_variant" not in door_fn
    assert "OBJ_U8(effect, 0x26u) == AP_HUB_BOARD_VARIANT" in door_fn
    assert "0x294, AP_HUB_BOARD_VARIANT, 0" in door_fn
    assert "OBJ_U8(effect, 0x26u) = AP_HUB_BOARD_VARIANT;" in door_fn
    assert "0x294, 6" not in door_fn
    assert "0x26u) == 6" not in door_fn
    assert "0x26u) = 6" not in door_fn

    hub_fn = _extract_c_function(source, "ap_area_hub_mirror_main")
    assert "0x294, AP_HUB_BOARD_VARIANT, 0" in hub_fn
    assert "OBJ_U8(effect, 0x26u) == AP_HUB_BOARD_VARIANT" in hub_fn
    assert "OBJ_U8(effect, 0x26u) = AP_HUB_BOARD_VARIANT;" in hub_fn
    assert "0x294, 6" not in hub_fn
    assert "0x26u) == 6" not in hub_fn
    assert "0x26u) = 6" not in hub_fn
