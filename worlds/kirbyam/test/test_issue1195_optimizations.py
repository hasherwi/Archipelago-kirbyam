"""Regression tests for Issue #1195 frame-budget optimizations and validation guards."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from worlds.kirbyam import rom_profile
from worlds.kirbyam.kirby_ap_payload import generate_rom_profile, patch_rom
from worlds.kirbyam.tools import create_dummy_rom


def _decode_thumb_bl_target(pc: int, code: bytes) -> int:
    hi = int.from_bytes(code[0:2], "little")
    lo = int.from_bytes(code[2:4], "little")
    imm11_hi = hi & 0x7FF
    if imm11_hi & 0x400:
        imm11_hi -= 0x800
    imm11_lo = lo & 0x7FF
    offset = (imm11_hi << 12) + (imm11_lo << 1)
    return (pc + 4 + offset) & 0xFFFFFFFF


class TestIssue1195Optimizations(unittest.TestCase):
    def setUp(self) -> None:
        self.usa = rom_profile.load_rom_profile("us")
        self.eu = rom_profile.load_rom_profile("eu")
        self.jp = rom_profile.load_rom_profile("jp-rev1")
        self.targets_by_region = {
            region: {
                "ap_fast_cpuset_entry": profile.linker.payload_rom_addr + 0x100,
                "ap_fast_obj_pal_transform": (profile.linker.payload_rom_addr + 0x140) & ~3,
                "ap_fast_bg_pal_transform": (profile.linker.payload_rom_addr + 0x180) & ~3,
            }
            for region, profile in (("us", self.usa), ("eu", self.eu), ("jp-rev1", self.jp))
        }
        self.usa_targets = self.targets_by_region["us"]

    def test_regional_engine_optimization_writes_from_dummy_roms(self) -> None:
        expected_counts = {"us": 616, "eu": 618, "jp-rev1": 615}
        for region, profile in (("us", self.usa), ("eu", self.eu), ("jp-rev1", self.jp)):
            with self.subTest(region=region):
                rom = create_dummy_rom.build_dummy_rom(profile)
                targets = self.targets_by_region[region]
                writes = patch_rom.build_engine_optimization_writes(rom, targets, profile)

                opt_cfg = profile.rom_hooks["engine_optimizations"]
                expected_calls = int(opt_cfg["cpuset_expected_callsites"])
                self.assertEqual(expected_calls, expected_counts[region])
                obj_off = rom_profile.parse_hex_int(opt_cfg["obj_pal_transform_offset"], field="obj_off")
                bg_off = rom_profile.parse_hex_int(opt_cfg["bg_pal_transform_offset"], field="bg_off")

                self.assertEqual(len(writes), expected_calls + 2)
                self.assertIn(obj_off, writes)
                self.assertIn(bg_off, writes)

                veneer_prefix = bytes.fromhex("00 4b 18 47")
                self.assertEqual(
                    writes[obj_off],
                    veneer_prefix + targets["ap_fast_obj_pal_transform"].to_bytes(4, "little"),
                )
                self.assertEqual(
                    writes[bg_off],
                    veneer_prefix + targets["ap_fast_bg_pal_transform"].to_bytes(4, "little"),
                )

                cpuset_target = targets["ap_fast_cpuset_entry"]
                for offset, patch_bytes in writes.items():
                    if offset in (obj_off, bg_off):
                        continue
                    self.assertEqual(len(patch_bytes), 4)
                    decoded = _decode_thumb_bl_target(profile.linker.rom_base + offset, patch_bytes)
                    self.assertEqual(decoded, cpuset_target)

    def test_profile_without_engine_optimizations_returns_empty(self) -> None:
        raw = json.loads((Path(rom_profile.ROM_PROFILES_DIR) / "eu.json").read_text(encoding="utf-8"))
        raw["rom_hooks"].pop("engine_optimizations", None)
        stripped = rom_profile.parse_rom_profile(raw)
        self.assertNotIn("engine_optimizations", stripped.rom_hooks)
        rom = create_dummy_rom.build_dummy_rom(stripped)
        writes = patch_rom.build_engine_optimization_writes(rom, self.targets_by_region["eu"], stripped)
        self.assertEqual(writes, {})

    def test_engine_optimization_fail_closed_guards(self) -> None:
        base_rom = create_dummy_rom.build_dummy_rom(self.usa)
        opt_cfg = self.usa.rom_hooks["engine_optimizations"]
        cpuset_off = (
            rom_profile.parse_hex_int(opt_cfg["cpuset_fn_addr"], field="cpuset_fn_addr")
            - self.usa.linker.rom_base
        )
        obj_off = rom_profile.parse_hex_int(opt_cfg["obj_pal_transform_offset"], field="obj_off")
        bg_off = rom_profile.parse_hex_int(opt_cfg["bg_pal_transform_offset"], field="bg_off")

        corrupt_cpuset = bytearray(base_rom)
        corrupt_cpuset[cpuset_off] ^= 0xFF
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(corrupt_cpuset, self.usa_targets, self.usa)

        wrong_count = bytearray(base_rom)
        wrong_count[0x22100:0x22104] = b"\x00\x00\x00\x00"
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(wrong_count, self.usa_targets, self.usa)

        corrupt_obj = bytearray(base_rom)
        corrupt_obj[obj_off] ^= 0xFF
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(corrupt_obj, self.usa_targets, self.usa)

        corrupt_bg = bytearray(base_rom)
        corrupt_bg[bg_off] ^= 0xFF
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(corrupt_bg, self.usa_targets, self.usa)

        unaligned_pal_targets = dict(self.usa_targets)
        unaligned_pal_targets["ap_fast_obj_pal_transform"] += 2
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(base_rom, unaligned_pal_targets, self.usa)

        out_of_window_cpuset = dict(self.usa_targets)
        out_of_window_cpuset["ap_fast_cpuset_entry"] = self.usa.linker.ap_config_addr
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(base_rom, out_of_window_cpuset, self.usa)

        out_of_window_pal = dict(self.usa_targets)
        out_of_window_pal["ap_fast_bg_pal_transform"] = self.usa.linker.ap_config_addr
        with self.assertRaises(SystemExit):
            patch_rom.build_engine_optimization_writes(base_rom, out_of_window_pal, self.usa)

    def test_rom_profile_validates_engine_optimizations(self) -> None:
        usa_path = Path(rom_profile.ROM_PROFILES_DIR) / "us.json"
        raw = json.loads(usa_path.read_text(encoding="utf-8"))

        bad_cpuset_len = copy.deepcopy(raw)
        bad_cpuset_len["rom_hooks"]["engine_optimizations"]["cpuset_expected_hex"] = "0B DF"
        with self.assertRaises(ValueError):
            rom_profile.parse_rom_profile(bad_cpuset_len)

        bad_callsite_count = copy.deepcopy(raw)
        bad_callsite_count["rom_hooks"]["engine_optimizations"]["cpuset_expected_callsites"] = 0
        with self.assertRaises(ValueError):
            rom_profile.parse_rom_profile(bad_callsite_count)

        bad_pal_align = copy.deepcopy(raw)
        bad_pal_align["rom_hooks"]["engine_optimizations"]["obj_pal_transform_offset"] = "0x0015828E"
        with self.assertRaises(ValueError):
            rom_profile.parse_rom_profile(bad_pal_align)

        bad_pal_len = copy.deepcopy(raw)
        bad_pal_len["rom_hooks"]["engine_optimizations"]["bg_pal_transform_expected_hex"] = "F0 B5 57 46"
        with self.assertRaises(ValueError):
            rom_profile.parse_rom_profile(bad_pal_len)

    def test_perf_cache_transport_symbol_and_header_emission(self) -> None:
        for profile in (self.usa, self.eu, self.jp):
            self.assertEqual(profile.ram_transport["perf_cache"], 0x0203B280)
            self.assertEqual(profile.ram_transport["perf_cache"] % 4, 0)
            header = generate_rom_profile.render_c_header(profile)
            self.assertIn("#define KIRBY_TRANSPORT_PERF_CACHE 0x0203B280u", header)
            asm_inc = generate_rom_profile.render_asm_inc(profile)
            self.assertIn(".equ KIRBY_HAS_ENGINE_OPT, 1", asm_inc)
