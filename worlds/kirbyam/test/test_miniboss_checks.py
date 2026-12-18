"""Tests for Optional Mini-Boss Defeat Checks (#1149)."""
from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from test.general import setup_multiworld

from .. import KirbyAmWorld, runtime_session
from ..copy_room_protocol import COPY_ROOM_PROTOCOL_VERSION
from ..data import LocationCategory, data
from ..miniboss_checks import (
    MINIBOSS_CONFIG_OFF,
    MINIBOSS_CONFIG_ON,
    MINIBOSS_CONFIG_ROM_OFFSET,
    MINIBOSS_COUNT,
    MINIBOSS_FLAGS_HI_SLOT_SHIFT,
    MINIBOSS_FLAGS_HI_TAG,
    MINIBOSS_LOCATION_ID_BASE,
    decode_miniboss_flags,
    load_miniboss_manifest,
    miniboss_checks_enabled,
    miniboss_config_bytes,
    poll_miniboss_checks,
)
from ..options import MinibossChecks, OPTION_GROUPS
from ..reward_art_config import reward_art_location_key
from ..rom import KirbyAmPatchExtension, KirbyAmProcedurePatch, write_tokens
from ..rom_profile import DEFAULT_ROM_PROFILE
from ..tracker import export_tracker_data, restore_tracker_data, validate_tracker_data

WORLD_DIR = Path(__file__).resolve().parents[1]
RUNTIME_LOGIC_HEADER = WORLD_DIR / "kirby_ap_payload" / "miniboss_runtime_logic.h"


def _parse_c_entries() -> list[tuple[int, int, int]]:
    text = RUNTIME_LOGIC_HEADER.read_text(encoding="utf-8")
    matches = re.findall(r"\{(\d+)u,\s*(\d+)u,\s*(\d+)u\}", text)
    return [(int(room), int(state_bit), int(check_bit)) for room, state_bit, check_bit in matches]


def test_miniboss_manifest_integrity_and_c_parity() -> None:
    entries = load_miniboss_manifest()
    assert len(entries) == MINIBOSS_COUNT == 34
    assert [e.bit_index for e in entries] == list(range(MINIBOSS_COUNT))
    assert [e.location_id for e in entries] == [MINIBOSS_LOCATION_ID_BASE + i for i in range(MINIBOSS_COUNT)]
    assert len({(e.native_room, e.state_bit) for e in entries}) == MINIBOSS_COUNT
    assert len({e.location_key for e in entries}) == MINIBOSS_COUNT
    assert len({e.label for e in entries}) == MINIBOSS_COUNT
    assert sum(1 for e in entries if e.is_goal_room) == 12
    assert {e.species_id for e in entries} == set(range(0x38, 0x40))
    for entry in entries:
        assert entry.parent_region in data.regions
        assert entry.state_bank == 0
        assert entry.state_bit != 31
        loc = data.locations[entry.location_key]
        assert loc.category == LocationCategory.MINIBOSS_DEFEAT
        assert loc.location_id == entry.location_id
        assert loc.bit_index == entry.bit_index
        assert loc.parent_region == entry.parent_region
        assert loc.name in data.regions[entry.parent_region].locations

    room210 = [e for e in entries if e.native_room == 210]
    assert [(e.species_name, e.state_bit, e.bit_index) for e in room210] == [
        ("Bonkers", 10, 22),
        ("Box Boxer", 13, 23),
    ]

    assert _parse_c_entries() == [(e.native_room, e.state_bit, e.bit_index) for e in entries]


def test_miniboss_option_group_location_group_and_reward_art() -> None:
    assert MinibossChecks.default == 0
    longer_group = next(group for group in OPTION_GROUPS if group.name == "Make the game longer")
    assert MinibossChecks in longer_group.options

    miniboss_locs = [loc for loc in data.locations.values() if loc.category == LocationCategory.MINIBOSS_DEFEAT]
    assert len(miniboss_locs) == MINIBOSS_COUNT
    keys = [reward_art_location_key(loc) for loc in miniboss_locs]
    assert all(key is not None and (key >> 24) == 5 for key in keys)
    assert len(set(keys)) == MINIBOSS_COUNT

    mw_off = setup_multiworld(KirbyAmWorld, seed=1149, options={"miniboss_checks": 0})
    mw_on = setup_multiworld(KirbyAmWorld, seed=1149, options={"miniboss_checks": 1})
    off_world = cast(KirbyAmWorld, mw_off.worlds[1])
    on_world = cast(KirbyAmWorld, mw_on.worlds[1])
    assert miniboss_checks_enabled(off_world) is False
    assert miniboss_checks_enabled(on_world) is True
    assert "Mini-Bosses" not in on_world.location_name_groups or (
        len(on_world.location_name_groups["Mini-Bosses"]) == MINIBOSS_COUNT
    )
    assert len(on_world.location_name_groups["Mini-Bosses"]) == MINIBOSS_COUNT

    off_addrs = {loc.address for loc in mw_off.get_locations(1) if loc.address is not None}
    on_addrs = {loc.address for loc in mw_on.get_locations(1) if loc.address is not None}
    added = on_addrs - off_addrs
    assert added == {MINIBOSS_LOCATION_ID_BASE + i for i in range(MINIBOSS_COUNT)}
    assert len(mw_on.itempool) - len(mw_off.itempool) == MINIBOSS_COUNT

    mw_all = setup_multiworld(
        KirbyAmWorld,
        seed=1149,
        options={"miniboss_checks": 1, "room_sanity": 1, "item_sanity": 1},
    )
    all_addrs = {loc.address for loc in mw_all.get_locations(1) if loc.address is not None}
    assert added.issubset(all_addrs)


def test_miniboss_c_runtime_logic(tmp_path: Path) -> None:
    compiler = shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("requires host C compiler")

    harness = tmp_path / "test_miniboss_runtime.c"
    binary = tmp_path / "test_miniboss_runtime"
    harness.write_text(
        f"""
#include <assert.h>
#include <stdint.h>
#include "{RUNTIME_LOGIC_HEADER}"

int main(void) {{
    assert(ap_miniboss_checks_is_enabled(AP_MINIBOSS_CONFIG_OFF) == 0u);
    assert(ap_miniboss_checks_is_enabled(AP_MINIBOSS_CONFIG_ON) == 1u);
    assert(ap_miniboss_checks_is_enabled(0xDEADBEEFu) == 0u);

    uint8_t check_bit = 0xFFu;
    for (uint32_t i = 0u; i < AP_MINIBOSS_COUNT; ++i) {{
        assert(ap_miniboss_match_encounter(
            AP_MINIBOSS_ENTRIES[i].native_room,
            AP_MINIBOSS_ENTRIES[i].native_room,
            0x38u + (uint8_t)(i % 8u),
            0u,
            AP_MINIBOSS_ENTRIES[i].state_bit,
            &check_bit) == 1u);
        assert(check_bit == AP_MINIBOSS_ENTRIES[i].check_bit);
    }}

    /* nr=210 dual encounter split */
    assert(ap_miniboss_match_encounter(210u, 210u, 0x39u, 0u, 10u, &check_bit) == 1u && check_bit == 22u);
    assert(ap_miniboss_match_encounter(210u, 210u, 0x3Cu, 0u, 13u, &check_bit) == 1u && check_bit == 23u);

    /* Reject off-screen CPU kills, wrong species, Boss Endurance, bank != 0, bit == 31 */
    assert(ap_miniboss_match_encounter(557u, 101u, 0x3Eu, 0u, 6u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(557u, 557u, 0x36u, 0u, 6u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(557u, 557u, 0x43u, 0u, 6u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(557u, 557u, 0x3Eu, 1u, 6u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(557u, 557u, 0x3Eu, 0u, 31u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(955u, 955u, 0x38u, 0u, 0u, &check_bit) == 0u);
    assert(ap_miniboss_match_encounter(956u, 956u, 0x3Bu, 0u, 0u, &check_bit) == 0u);

    uint32_t lo = 0u, hi = 0u;
    assert(ap_miniboss_record_bit(&lo, &hi, 3u, 0u) == 0u);
    assert(ap_miniboss_record_bit(&lo, &hi, 1u, 34u) == 0u);

    /* First defeat initializes tag+slot in hi and sets bit 0 in lo. */
    assert(ap_miniboss_record_bit(&lo, &hi, 1u, 0u) == 1u);
    assert(lo == 1u);
    assert(hi == (AP_MINIBOSS_FLAGS_HI_TAG | (1u << AP_MINIBOSS_FLAGS_HI_SLOT_SHIFT)));
    /* Idempotent replay rejects duplicate. */
    assert(ap_miniboss_record_bit(&lo, &hi, 1u, 0u) == 0u);

    /* Bit 33 sets bit 1 of hi without touching lo. */
    assert(ap_miniboss_record_bit(&lo, &hi, 1u, 33u) == 1u);
    assert(lo == 1u);
    assert((hi & AP_MINIBOSS_FLAGS_HI_BITS) == 2u);
    assert(ap_miniboss_record_bit(&lo, &hi, 1u, 33u) == 0u);

    /* Slot change / foreign tag resets stale bits cleanly. */
    assert(ap_miniboss_record_bit(&lo, &hi, 2u, 32u) == 1u);
    assert(lo == 0u);
    assert(hi == (AP_MINIBOSS_FLAGS_HI_TAG | (2u << AP_MINIBOSS_FLAGS_HI_SLOT_SHIFT) | 1u));
    return 0;
}}
""",
        encoding="utf-8",
    )
    subprocess.run([compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", str(harness), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


def test_decode_miniboss_flags_and_async_polling() -> None:
    assert decode_miniboss_flags(bytes(8), 0) == set()
    tag_slot1 = MINIBOSS_FLAGS_HI_TAG | (1 << MINIBOSS_FLAGS_HI_SLOT_SHIFT)
    raw = (0x80000001).to_bytes(4, "little") + (tag_slot1 | 0x2).to_bytes(4, "little")
    assert decode_miniboss_flags(raw, 1) == {
        MINIBOSS_LOCATION_ID_BASE + 0,
        MINIBOSS_LOCATION_ID_BASE + 31,
        MINIBOSS_LOCATION_ID_BASE + 33,
    }
    assert decode_miniboss_flags(raw, 0) is None
    assert decode_miniboss_flags(b"\x01\x00\x00\x00" + bytes(4), 0) is None
    assert decode_miniboss_flags(bytes(7), 0) is None

    auth = b"0123456789ABCDEF"
    record = auth + (0x43540000 | 2).to_bytes(4, "little")
    ctx_snapshot = b"".join(
        word.to_bytes(4, "little")
        for word in (
            1,           # epoch
            1,           # serial
            1,           # slot
            0,           # dirty
            1,           # loaded_slot
            0x03001000,  # task
            0,           # owned
            0x43504332,  # cookie ("CPC2")
            0,           # retry
        )
    )

    def _make_ctx(*, enabled: bool = True, checked: set[int] | None = None) -> SimpleNamespace:
        return SimpleNamespace(
            auth=base64.b64encode(auth).decode("ascii"),
            slot_data={
                "miniboss_checks": enabled,
                "copy_ability_room_protocol_version": COPY_ROOM_PROTOCOL_VERSION,
            },
            server=SimpleNamespace(socket=SimpleNamespace(closed=False)),
            bizhawk_ctx=object(),
            missing_locations=set(range(MINIBOSS_LOCATION_ID_BASE, MINIBOSS_LOCATION_ID_BASE + MINIBOSS_COUNT)),
            checked_locations=checked or set(),
            _kirbyam_rom_auth_token_offset=DEFAULT_ROM_PROFILE.linker.auth_token_offset,
        )

    async def _run() -> None:
        # Disabled / legacy slots do not perform WRAM reads.
        disabled_ctx = _make_ctx(enabled=False)
        assert await poll_miniboss_checks(disabled_ctx) is None
        legacy_ctx = _make_ctx(enabled=True)
        legacy_ctx.slot_data.pop("miniboss_checks")
        assert await poll_miniboss_checks(legacy_ctx) is None

        # Active slot with bits 0 and 33 submits both unchecked locations.
        sent: list[list[dict[str, Any]]] = []
        active_ctx = _make_ctx(checked={MINIBOSS_LOCATION_ID_BASE + 31})

        async def fake_read(_bh: Any, reqs: list[tuple[int, int, str]]) -> list[bytes]:
            if len(reqs[0]) >= 2 and reqs[0][1] == 36:
                return [bytes(ctx_snapshot), record, raw, auth]
            return [bytes(ctx_snapshot[:12]), record, raw, auth]

        async def fake_send(_ctx: Any, msgs: list[dict[str, Any]]) -> None:
            sent.append(msgs)

        with patch.object(runtime_session, "read", AsyncMock(side_effect=fake_read)), patch.object(
            runtime_session, "send_msgs", AsyncMock(side_effect=fake_send)
        ):
            checks = await poll_miniboss_checks(active_ctx)
        assert checks == {
            MINIBOSS_LOCATION_ID_BASE + 0,
            MINIBOSS_LOCATION_ID_BASE + 31,
            MINIBOSS_LOCATION_ID_BASE + 33,
        }
        assert sent == [[{
            "cmd": "LocationChecks",
            "locations": [MINIBOSS_LOCATION_ID_BASE, MINIBOSS_LOCATION_ID_BASE + 33],
        }]]

        # Fence mismatch on flags cancels submission.
        sent.clear()
        flipped = bytearray(raw)
        flipped[0] ^= 0x02

        async def mismatched_read(_bh: Any, reqs: list[tuple[int, int, str]]) -> list[bytes]:
            if reqs[0][1] == 36:
                return [bytes(ctx_snapshot), record, raw, auth]
            return [bytes(ctx_snapshot[:12]), record, bytes(flipped), auth]

        with patch.object(runtime_session, "read", AsyncMock(side_effect=mismatched_read)), patch.object(
            runtime_session, "send_msgs", AsyncMock(side_effect=fake_send)
        ):
            assert await poll_miniboss_checks(active_ctx) is None
        assert sent == []

    asyncio.run(_run())


@pytest.mark.parametrize("enabled", [False, True])
def test_miniboss_checks_tracker_roundtrip_and_legacy_fallback(enabled: bool) -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=1149, options={"miniboss_checks": int(enabled)})
    world = cast(KirbyAmWorld, mw.worlds[1])
    slot = world.fill_slot_data()
    assert slot["miniboss_checks"] is enabled
    assert slot["tracker"]["options"]["miniboss_checks"] == (1 if enabled else 0)

    rebuilt = setup_multiworld(KirbyAmWorld, steps=(), seed=1149)
    rebuilt_world = cast(KirbyAmWorld, rebuilt.worlds[1])
    restore_tracker_data(rebuilt_world, deepcopy(slot))
    assert bool(rebuilt_world.options.miniboss_checks.value) is enabled

    bad_slot = deepcopy(slot)
    bad_slot["tracker"]["options"]["miniboss_checks"] = 0 if enabled else 1
    with pytest.raises(ValueError, match="miniboss_checks"):
        validate_tracker_data(bad_slot)

    legacy_slot = deepcopy(slot)
    legacy_slot.pop("miniboss_checks", None)
    legacy_slot["tracker"]["options"].pop("miniboss_checks", None)
    legacy_world = cast(KirbyAmWorld, setup_multiworld(KirbyAmWorld, steps=(), seed=1149).worlds[1])
    restore_tracker_data(legacy_world, legacy_slot)
    assert bool(legacy_world.options.miniboss_checks.value) is False
    assert isinstance(export_tracker_data(world, world.multiworld.itempool)["options"]["miniboss_checks"], int)


def test_miniboss_rom_token_and_base_guard() -> None:
    mw_off = setup_multiworld(KirbyAmWorld, seed=1149, options={"miniboss_checks": 0})
    mw_on = setup_multiworld(KirbyAmWorld, seed=1149, options={"miniboss_checks": 1})
    patch_off = KirbyAmProcedurePatch()
    patch_on = KirbyAmProcedurePatch()
    write_tokens(cast(KirbyAmWorld, mw_off.worlds[1]), patch_off)
    write_tokens(cast(KirbyAmWorld, mw_on.worlds[1]), patch_on)

    expected_off = MINIBOSS_CONFIG_ROM_OFFSET.to_bytes(4, "little") + (4).to_bytes(4, "little") + MINIBOSS_CONFIG_OFF
    expected_on = MINIBOSS_CONFIG_ROM_OFFSET.to_bytes(4, "little") + (4).to_bytes(4, "little") + MINIBOSS_CONFIG_ON
    assert expected_off in patch_off.get_token_binary()
    assert expected_on in patch_on.get_token_binary()

    buf = bytearray(MINIBOSS_CONFIG_ROM_OFFSET + 4)
    buf[MINIBOSS_CONFIG_ROM_OFFSET:MINIBOSS_CONFIG_ROM_OFFSET + 4] = miniboss_config_bytes(False)
    assert KirbyAmPatchExtension.validate_miniboss_checks_base(patch_off, bytes(buf)) == bytes(buf)

    buf[MINIBOSS_CONFIG_ROM_OFFSET:MINIBOSS_CONFIG_ROM_OFFSET + 4] = b"BAD!"
    with pytest.raises(ValueError, match="Mini-Boss Checks config marker missing"):
        KirbyAmPatchExtension.validate_miniboss_checks_base(patch_off, bytes(buf))
