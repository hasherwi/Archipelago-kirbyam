"""Tests for player-provided custom Kirby color palettes via StartingKirbyColor (#600)."""

from __future__ import annotations

import json
import logging
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from random import Random
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest

from Fill import distribute_items_restrictive
from Options import OptionError, TextChoice
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all
from worlds.Files import APTokenTypes

from .. import KirbyAmWorld
from ..colors import choose_different_kirby_color, encode_color_config, reserved_kirby_color_keys
from ..data import data
from ..options import KirbyAmOptions, StartingKirbyColor
from ..player_palettes import (
    PLAYER_COLOR_ID_BASE,
    PLAYER_PALETTE_EMPTY_TABLE,
    PLAYER_PALETTE_MAGIC0,
    PLAYER_PALETTE_MAGIC1,
    PLAYER_PALETTE_MARKER,
    PLAYER_PALETTE_MAX_BYTES,
    PLAYER_PALETTE_MAX_COUNT,
    PLAYER_PALETTE_TABLE_ROM_OFFSET,
    PLAYER_PALETTE_TABLE_SIZE,
    PlayerPalette,
    classify_kirby_color_source,
    derive_default_hud_palette,
    derive_default_ufo_palette,
    encode_player_palette_table,
    load_player_palette_file,
    parse_player_palette_json,
    parse_rgb555_color,
    resolve_custom_kirby_palette_input,
)
from ..rom import STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET, write_tokens
from ..tracker import validate_tracker_data
from .test_rom_tokens import _DummyPatch, _make_world

WORLD = Path(__file__).resolve().parents[1]

_SAMPLE_NORMAL: list[int | str] = [
    0,
    0,
    31710,
    30477,
    29414,
    25122,
    19625,
    12486,
    7200,
    32585,
    28739,
    19529,
    12915,
    20215,
    27581,
    32767,
]

_SAMPLE_SINGLE: dict[str, Any] = {
    "schema_version": 1,
    "key": "aqua_star",
    "name": "Aqua Star",
    "palettes": {
        "normal": _SAMPLE_NORMAL,
    },
}


def _hex_row() -> list[str]:
    return [
        "#000000", "#000000", "#F8C8FF", "#D888F0",
        "#A848D0", "#7820A0", "#481070", "#280848",
        "#180028", "#E090FF", "#A840D8", "#681898",
        "#949438", "#C8C858", "#ECEC78", "#FFFFFF",
    ]


def test_parse_single_player_palette_derives_ufo_and_hud_and_encodes_rom_table() -> None:
    """Valid single palette parses RGB555 words, auto-derives ufo/hud, and encodes cleanly."""
    reserved = reserved_kirby_color_keys()
    sel = parse_player_palette_json(json.dumps(_SAMPLE_SINGLE), reserved_keys=reserved)

    assert len(sel.palettes) == 1
    pal = sel.selected
    assert pal.key == "aqua_star"
    assert pal.display_name == "Aqua Star"
    assert pal.color_id == PLAYER_COLOR_ID_BASE
    assert pal.palettes[0] == tuple(int(v) for v in _SAMPLE_NORMAL)
    assert pal.palettes[1] == derive_default_ufo_palette(pal.palettes[0])
    assert pal.palettes[2] == derive_default_hud_palette(pal.palettes[0])

    table = encode_player_palette_table(sel.palettes)
    assert len(table) == PLAYER_PALETTE_TABLE_SIZE
    assert table[:8] == PLAYER_PALETTE_MARKER
    magic0, magic1, count, res = struct.unpack_from("<4I", table, 0)
    assert (magic0, magic1, count, res) == (PLAYER_PALETTE_MAGIC0, PLAYER_PALETTE_MAGIC1, 1, 0)
    decoded_normal = struct.unpack_from("<16H", table, 16)
    assert decoded_normal == pal.palettes[0]
    assert encode_color_config(240, False, player_palette_count=1) == (0xC0100000 | 240)
    assert classify_kirby_color_source(240, 1) == "player"
    assert classify_kirby_color_source(0, 1) == "native"
    assert classify_kirby_color_source(14, 1) == "curated"


def test_parse_hex_palette_pack_with_selected_and_explicit_contexts() -> None:
    """Palette pack parses #RRGGBB hex rows, respects `selected`, and assigns IDs 240..247."""
    hex_normal = _hex_row()
    pack = {
        "schema_version": 1,
        "selected": "second_star",
        "colors": [
            {"key": "first_star", "name": "First Star", "palettes": {"normal": _SAMPLE_NORMAL}},
            {
                "key": "second_star",
                "name": "Second Star",
                "palettes": {
                    "normal": hex_normal,
                    "ufo": hex_normal,
                    "hud": hex_normal,
                },
            },
        ],
    }
    sel = parse_player_palette_json(json.dumps(pack), reserved_keys=reserved_kirby_color_keys())
    assert [p.color_id for p in sel.palettes] == [240, 241]
    assert sel.selected.color_id == 241
    assert sel.selected.key == "second_star"
    expected_first = parse_rgb555_color("#F8C8FF", context="normal", index=2)
    assert sel.selected.palettes[0][2] == expected_first
    assert sel.selected.palettes[0][0] == 0


@pytest.mark.parametrize("mutator", [
    lambda d: d.pop("schema_version"),
    lambda d: d.update({"schema_version": True}),
    lambda d: d.update({"schema_version": 2}),
    lambda d: d.update({"unknown": 1}),
    lambda d: d.update({"key": "pink"}),
    lambda d: d.update({"key": "random_color_per_room"}),
    lambda d: d.update({"key": "random_color_per_hit"}),
    lambda d: d.update({"key": "random_color_per_death"}),
    lambda d: d.update({"key": "custom"}),
    lambda d: d.update({"key": "custom_color"}),
    lambda d: d.update({"key": "bad-key!"}),
    lambda d: d.update({"name": "bad\x00name"}),
    lambda d: d.update({"name": "   "}),
    lambda d: d["palettes"].pop("normal"),
    lambda d: d["palettes"].update({"extra": _SAMPLE_NORMAL}),
    lambda d: d["palettes"]["normal"].pop(),
    lambda d: d["palettes"]["normal"].__setitem__(0, 1),
    lambda d: d["palettes"]["normal"].__setitem__(0, "#080000"),
    lambda d: d["palettes"]["normal"].__setitem__(3, 0x8000),
    lambda d: d["palettes"]["normal"].__setitem__(3, True),
    lambda d: d["palettes"]["normal"].__setitem__(3, "#12345"),
    lambda d: d["palettes"].update({"ufo": [0] * 15}),
])
def test_parse_player_palette_rejects_malformed_or_unsafe_definitions(mutator: Any) -> None:
    """Malformed, out-of-range, reserved, or extra-key JSON payloads fail with ValueError."""
    payload = json.loads(json.dumps(_SAMPLE_SINGLE))
    mutator(payload)
    with pytest.raises(ValueError):
        parse_player_palette_json(json.dumps(payload), reserved_keys=reserved_kirby_color_keys())


def test_parse_player_palette_rejects_nan_oversized_and_pack_errors() -> None:
    """Reject NaN constants, oversized JSON payloads, duplicate keys, missing selection, and >8 items."""
    reserved = reserved_kirby_color_keys()
    with pytest.raises(ValueError):
        parse_player_palette_json("not json", reserved_keys=reserved)
    with pytest.raises(ValueError, match="numeric constant"):
        parse_player_palette_json(
            '{"schema_version":1,"key":"k","name":"N","palettes":{"normal":['
            'NaN,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]}}',
            reserved_keys=reserved,
        )
    oversized = json.dumps({
        "schema_version": 1,
        "key": "big",
        "name": "Big",
        "palettes": {"normal": [0] * 16},
    }) + (" " * PLAYER_PALETTE_MAX_BYTES)
    with pytest.raises(ValueError, match="maximum allowed size"):
        parse_player_palette_json(oversized, reserved_keys=reserved)

    too_many = {
        "schema_version": 1,
        "colors": [
            {"key": f"p_{i}", "name": f"P {i}", "palettes": {"normal": _SAMPLE_NORMAL}}
            for i in range(PLAYER_PALETTE_MAX_COUNT + 1)
        ],
    }
    with pytest.raises(ValueError, match="1..8 entries"):
        parse_player_palette_json(json.dumps(too_many), reserved_keys=reserved)

    dup = {
        "schema_version": 1,
        "colors": [
            {"key": "same", "name": "A", "palettes": {"normal": _SAMPLE_NORMAL}},
            {"key": "same", "name": "B", "palettes": {"normal": _SAMPLE_NORMAL}},
        ],
    }
    with pytest.raises(ValueError, match="Duplicate key"):
        parse_player_palette_json(json.dumps(dup), reserved_keys=reserved)

    missing_sel = {
        "schema_version": 1,
        "selected": "absent",
        "colors": [{"key": "same", "name": "A", "palettes": {"normal": _SAMPLE_NORMAL}}],
    }
    with pytest.raises(ValueError, match="not found"):
        parse_player_palette_json(json.dumps(missing_sel), reserved_keys=reserved)


def test_player_palette_file_loading_and_path_confinement(tmp_path: Path) -> None:
    """Safe directory-confined .json filenames load cleanly; traversal, symlinks, and oversized files fail."""
    reserved = reserved_kirby_color_keys()
    pal_dir = tmp_path / "palettes"
    pal_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(_SAMPLE_SINGLE), encoding="utf-8")

    good = pal_dir / "aqua_star.json"
    good.write_text(json.dumps(_SAMPLE_SINGLE), encoding="utf-8")

    loaded = resolve_custom_kirby_palette_input("aqua_star.json", reserved_keys=reserved, palettes_dir=pal_dir)
    assert loaded is not None and loaded.selected.key == "aqua_star"

    for bad_ref in ("aqua_star", "../outside.json", "/etc/passwd", "sub/aqua.json", "[1,2]", "missing.json"):
        with pytest.raises(ValueError):
            resolve_custom_kirby_palette_input(bad_ref, reserved_keys=reserved, palettes_dir=pal_dir)

    escape_candidate = pal_dir / "escape.json"
    escape_link: Path | None = None
    try:
        escape_candidate.symlink_to(outside)
        escape_link = escape_candidate
    except OSError:
        pass
    if escape_link is not None:
        with pytest.raises(ValueError, match="escapes configured palette directory"):
            load_player_palette_file(escape_link, reserved_keys=reserved, base_dir=pal_dir)

    big_file = pal_dir / "big.json"
    big_file.write_bytes(b"{}" + b" " * PLAYER_PALETTE_MAX_BYTES)
    with pytest.raises(ValueError, match="exceeds"):
        resolve_custom_kirby_palette_input("big.json", reserved_keys=reserved, palettes_dir=pal_dir)


def test_starting_kirby_color_text_choice_validation_and_file_resolution(tmp_path: Path) -> None:
    """StartingKirbyColor is a TextChoice (no separate CustomKirbyPalette option) validating custom inputs."""
    assert issubclass(StartingKirbyColor, TextChoice)
    assert "custom_kirby_palette" not in KirbyAmOptions.__annotations__
    assert "custom_kirby_palette" not in KirbyAmOptions.type_hints

    raw_json = json.dumps(_SAMPLE_SINGLE)
    opt_inline = StartingKirbyColor.from_text(raw_json)
    assert opt_inline.value == raw_json
    assert opt_inline.current_key == raw_json

    opt_file = StartingKirbyColor.from_text("aqua_star.json")
    assert opt_file.value == "aqua_star.json"

    for _ in range(30):
        rolled = StartingKirbyColor.from_text("random")
        assert isinstance(rolled.value, int)

    for bad_text in ("", "not_a_color", '{"schema_version":99}', "../evil.json", "dir/pal.json"):
        with pytest.raises(OptionError):
            StartingKirbyColor.from_text(bad_text)

    pal_dir = tmp_path / "palettes"
    pal_dir.mkdir()
    (pal_dir / "aqua_star.json").write_text(raw_json, encoding="utf-8")

    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = cast(Any, SimpleNamespace(starting_kirby_color=opt_file))
    with patch.object(world, "_custom_palettes_dir", return_value=pal_dir):
        palettes = world._resolve_player_palettes()
        assert len(palettes) == 1
        assert world._get_resolved_starting_kirby_color_metadata() == (240, "Aqua Star", "aqua_star", "player")
        assert world._dynamic_kirby_color_enabled() is False

    # Missing file on disk still fails cleanly with OptionError during generate_early / resolution.
    world_missing = KirbyAmWorld.__new__(KirbyAmWorld)
    world_missing.multiworld = cast(Any, SimpleNamespace(player_name={1: "Test"}))
    world_missing.player = 1
    world_missing.options = cast(Any, SimpleNamespace(starting_kirby_color=StartingKirbyColor.from_text("absent.json")))
    with patch.object(world_missing, "_custom_palettes_dir", return_value=pal_dir):
        with pytest.raises(OptionError, match="not found"):
            world_missing._resolve_player_palettes()


def test_custom_palette_generation_determinism_logging_and_ut_roundtrip(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Generation resolves StartingKirbyColor JSON deterministically, embeds ROM tokens, logs source, and UT roundtrips."""
    raw_json = json.dumps(_SAMPLE_SINGLE)
    slots: list[dict[str, Any]] = []
    tokens_list: list[list[tuple[int, int, bytes]]] = []

    with caplog.at_level(logging.INFO, logger="Kirby & The Amazing Mirror"):
        for _ in range(2):
            mw = setup_multiworld(
                KirbyAmWorld,
                seed=6001,
                options={"starting_kirby_color": raw_json},
            )
            distribute_items_restrictive(mw)
            call_all(mw, "post_fill")
            world = cast(KirbyAmWorld, mw.worlds[1])
            slot = json.loads(json.dumps(world.fill_slot_data()))
            slots.append(slot)
            patch_obj = _DummyPatch()
            write_tokens(world, cast(Any, patch_obj))
            tokens_list.append(patch_obj.token_writes)

    assert slots[0] == slots[1]
    assert tokens_list[0] == tokens_list[1]
    assert slots[0]["starting_kirby_color"] == 240
    assert slots[0]["starting_kirby_color_name"] == "Aqua Star"
    assert slots[0]["starting_kirby_color_key"] == "aqua_star"
    assert slots[0]["starting_kirby_color_source"] == "player"
    assert slots[0]["player_kirby_palette_count"] == 1
    assert slots[0]["player_kirby_palettes"] == [{"id": 240, "key": "aqua_star", "name": "Aqua Star"}]
    assert slots[0]["starting_kirby_color_randomize_on_room_transition"] is False
    assert slots[0]["starting_kirby_color_randomize_on_hit"] is False
    assert slots[0]["starting_kirby_color_randomize_on_death"] is False
    assert any("key=aqua_star, id=240, source=player" in rec.getMessage() for rec in caplog.records)

    table_writes = [
        payload for _, off, payload in tokens_list[0]
        if off == PLAYER_PALETTE_TABLE_ROM_OFFSET
    ]
    assert len(table_writes) == 1 and table_writes[0][:8] == PLAYER_PALETTE_MARKER
    cfg_writes = [
        payload for _, off, payload in tokens_list[0]
        if off == STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET
    ]
    assert cfg_writes == [(0xC0100000 | 240).to_bytes(4, "little")]

    validated = validate_tracker_data(slots[0])
    # Tracker options store the sanitized built-in default int, never leaking raw JSON/filenames.
    assert validated["options"]["starting_kirby_color"] == StartingKirbyColor.default
    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slots[0])}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)
    restored = cast(KirbyAmWorld, rebuilt.worlds[1])
    assert restored._resolved_starting_kirby_color_id == 240
    assert restored._resolved_starting_kirby_color_source == "player"
    assert restored._resolved_player_palettes == ()


def test_default_world_writes_empty_player_palette_table_marker() -> None:
    """Default world without custom palette emits empty APPLP01 marker at 0x0101F100."""
    world = _make_world(0)
    patch_obj = _DummyPatch()
    write_tokens(cast(Any, world), cast(Any, patch_obj))
    writes = [
        (tt, payload) for tt, off, payload in patch_obj.token_writes
        if off == PLAYER_PALETTE_TABLE_ROM_OFFSET
    ]
    assert writes == [(APTokenTypes.WRITE, PLAYER_PALETTE_EMPTY_TABLE)]


@pytest.mark.asyncio
async def test_client_validates_player_palette_rom_logs_source_and_rerolls_pool(
    mock_bizhawk_context: Any,
) -> None:
    """Client verifies APPLP01 marker, logs key/source, accepts ID 240+, and includes pack in rerolls."""
    from ..client import KirbyAmClient

    client = KirbyAmClient()
    client.initialize_client()
    client._curated_color_rom_confirmed = True
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {
        "kirby_color_catalog_version": 4,
        "starting_kirby_color": 240,
        "starting_kirby_color_key": "aqua_star",
        "starting_kirby_color_name": "Aqua Star",
        "starting_kirby_color_source": "player",
        "player_kirby_palette_count": 2,
        "player_kirby_palettes": [
            {"id": 240, "key": "aqua_star", "name": "Aqua Star"},
            {"id": 241, "key": "second_star", "name": "Second Star"},
        ],
        "starting_kirby_color_randomize_on_room_transition": True,
    }

    with patch("worlds.kirbyam.client._DIAGNOSTIC_LOGGER.info") as mock_info:
        client._log_starting_kirby_color_config_once(mock_bizhawk_context)
    assert mock_info.call_count == 1
    assert mock_info.call_args.args[1:] == ("Aqua Star", 240, "aqua_star", "player")

    # Missing APPLP01 marker in ROM fails closed with a warning.
    with (
        patch.dict(data.transport_ram_addresses, {"starting_kirby_color_id": 0x0203B050}, clear=False),
        patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock, return_value=[bytes(8)]),
        patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
    ):
        await client._sync_starting_kirby_color_runtime_config(mock_bizhawk_context)
    assert mock_write.await_count == 0
    assert client._player_palette_rom_confirmed is False

    # Valid APPLP01 marker syncs player color ID 240 and includes 240/241 in dynamic rerolls.
    client._player_palette_rom_confirmed = None
    with (
        patch.dict(
            data.transport_ram_addresses,
            {
                "starting_kirby_color_id": 0x0203B050,
                "starting_kirby_color_applied": 0x0203B0B8,
            },
            clear=False,
        ),
        patch(
            "worlds.kirbyam.client.bizhawk.read",
            new_callable=AsyncMock,
            side_effect=[[PLAYER_PALETTE_MARKER], [(0xFFFFFFFF).to_bytes(4, "little")]],
        ),
        patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
    ):
        await client._sync_starting_kirby_color_runtime_config(mock_bizhawk_context)
    assert client._player_palette_rom_confirmed is True
    assert mock_write.await_args_list[0].args[1] == [(0x0203B050, (240).to_bytes(4, "little"), "System Bus")]

    # Reroll pool includes custom palette IDs alongside built-ins.
    rng = Random(600)
    extra = client._slot_player_palettes(mock_bizhawk_context)
    seen = {choose_different_kirby_color(240, rng, extra_colors=extra).color_id for _ in range(1200)}
    assert 241 in seen and 0 in seen and 64 in seen and 240 not in seen


def test_color_payload_host_renders_player_palette_table(tmp_path: Path) -> None:
    """Host C test compiles color_payload.c and verifies normal/ufo/hud lookup for IDs 240..247."""
    cc = shutil.which("cc")
    if not cc or not sys.platform.startswith("linux"):
        pytest.skip("requires Linux mapped-memory C harness")
    assert cc is not None

    normal = tuple(int(v) for v in _SAMPLE_NORMAL)
    palettes = tuple(
        PlayerPalette(
            key=f"custom_{i}",
            color_id=PLAYER_COLOR_ID_BASE + i,
            display_name=f"Custom {i}",
            palettes=(
                (0, *(tuple((w + i * 33) & 0x7FFF for w in normal[1:]))),
                derive_default_ufo_palette((0, *(tuple((w + i * 33) & 0x7FFF for w in normal[1:])))),
                derive_default_hud_palette((0, *(tuple((w + i * 33) & 0x7FFF for w in normal[1:])))),
            ),
        )
        for i in range(PLAYER_PALETTE_MAX_COUNT)
    )
    table_bytes = encode_player_palette_table(palettes)

    raw_src = (WORLD / "kirby_ap_payload/color_payload.c").read_text(encoding="utf-8")
    raw_src = re.sub(r'__attribute__\(\(used,\s*section\("\.applayerpalettes"\)\)\)\s*\n?', "", raw_src)
    raw_src = raw_src.replace(
        "const volatile ApPlayerPaletteTable gApPlayerPaletteTable",
        "ApPlayerPaletteTable gApPlayerPaletteTable",
    )

    host = r"""
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
""" + raw_src + r"""
#define CHECK(c) do { if (!(c)) { printf("failed line %d\n", __LINE__); return 1; } } while (0)
int main(void) {
    CHECK(
        mmap((void*)0x02000000u, 0x40000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE, -1, 0)
        == (void*)0x02000000u
    );
    CHECK(
        mmap((void*)0x03000000u, 0x8000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE, -1, 0)
        == (void*)0x03000000u
    );
    CHECK(
        mmap((void*)0x08000000u, 0x1000000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE, -1, 0)
        == (void*)0x08000000u
    );
    FILE *fp = fopen("__TABLE_PATH__", "rb");
    CHECK(fp != NULL);
    CHECK(fread(&gApPlayerPaletteTable, 1, sizeof(gApPlayerPaletteTable), fp) == sizeof(gApPlayerPaletteTable));
    fclose(fp);

    U8(KIRBY_EWRAM_CURRENT_PLAYER) = 0u;
    U32(KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS) = 0u;
    U32(KIRBY_IWRAM_HUD_TASK) = 0x03001000u;
    U32(0x03001008u) = KIRBY_FN_HUD_TASK_MAIN_THUMB;
    U32(KIRBY_IWRAM_MAIN_FLAGS) = 0u;
    U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x40u) = 0x4B41504Du;
    U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0xB8u) = 0u;
    *(uint32_t *)KIRBY_STARTING_COLOR_CONFIG_ADDR = 0xC0100000u | 240u;

    static uint16_t fallback[16];
    for (unsigned i = 0; i < 16; i++) fallback[i] = (uint16_t)(1000 + i);
    *(uint32_t *)KIRBY_IWRAM_SPRITE_ANIM_CTX = 0x02010000u;
    *(const uint16_t **)0x0201000Cu = fallback;

    uint8_t command[12] = {0};
    *(uint16_t *)(command + 8) = 16u;
    *(uint16_t *)(command + 10) = 0u;
    uint8_t sprite[32] = {0};

    for (unsigned cid = 240u; cid < 248u; cid++) {
        U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x50u) = cid;
        *(uint16_t *)(sprite + 0xCu) = 0x15u;
        ap_color_sprite_palette(command, sprite);
        CHECK(memcmp((const void *)KIRBY_IWRAM_OBJ_PALETTE_BUFFER,
                     (const void *)gApPlayerPaletteTable.palettes[cid - 240u][0], 32) == 0);
        *(uint16_t *)(sprite + 0xCu) = 0x1A0u;
        ap_color_sprite_palette(command, sprite);
        CHECK(memcmp((const void *)KIRBY_IWRAM_OBJ_PALETTE_BUFFER,
                     (const void *)gApPlayerPaletteTable.palettes[cid - 240u][1], 32) == 0);
        ap_color_load_bg((const uint16_t *)KIRBY_TBL_HUD_PALETTES, 0xF0u, 16u);
        CHECK(memcmp((const void *)((uint16_t *)KIRBY_IWRAM_BG_PALETTE_WORK + 0xF0u),
                     (const void *)gApPlayerPaletteTable.palettes[cid - 240u][2], 32) == 0);
        CHECK(memcmp((const void *)((uint16_t *)KIRBY_EWRAM_BG_PALETTE_BACKUP + 0xF0u),
                     (const void *)gApPlayerPaletteTable.palettes[cid - 240u][2], 32) == 0);
    }

    /* Curated color 14 still resolves cleanly and invalid player magic falls back. */
    U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x50u) = 14u;
    *(uint16_t *)(sprite + 0xCu) = 0x15u;
    ap_color_sprite_palette(command, sprite);
    CHECK(memcmp((const void *)KIRBY_IWRAM_OBJ_PALETTE_BUFFER, ap_color_palettes[0][0], 32) == 0);

    gApPlayerPaletteTable.magic0 = 0u;
    U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x50u) = 240u;
    ap_color_sprite_palette(command, sprite);
    CHECK(memcmp((const void *)KIRBY_IWRAM_OBJ_PALETTE_BUFFER, fallback, 32) == 0);

    printf("player palette C runtime verified\n");
    return 0;
}
"""
    table_file = tmp_path / "player_table.bin"
    table_file.write_bytes(table_bytes)
    host = host.replace("__TABLE_PATH__", str(table_file))
    cfile = tmp_path / "player_palette_host.c"
    cfile.write_text(host, encoding="utf-8")
    exe = tmp_path / "player_palette_host"

    comp = subprocess.run(
        [
            cc,
            "-std=gnu99",
            "-Werror=return-type",
            "-Werror=implicit-function-declaration",
            "-Werror=implicit-int",
            "-Werror=int-conversion",
            "-Werror=incompatible-pointer-types",
            "-I",
            str(WORLD / "kirby_ap_payload"),
            str(cfile),
            "-o",
            str(exe),
        ],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "player palette C runtime verified" in run.stdout
