"""Validate addresses.json against client and protocol usage and check range overlaps.

This script:
1. Loads addresses from worlds/kirbyam/data/addresses.json
2. Checks that each address is used in client.py or companion *_protocol.py modules
3. Validates address ranges don't overlap unexpectedly
4. Generates a usage report

Usage:
    python validate_addresses.py
    python validate_addresses.py --strict-native-usage
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

_BYTE_SIZES: dict[str, int] = {
    "kirby_hp_native": 1,
    "kirby_max_hp_native": 1,
    "kirby_lives_native": 1,
    "kirby_player_1_color_native": 1,
    "kirby_selected_color_native": 1,
    "kirby_transition_color_native": 1,
    "lever_moonlight_flag_native": 1,
    "lever_olive_flag_native": 1,
    "lever_carrot_flag_native": 1,
    "lever_radish_flag_native": 1,
}

_INTENTIONAL_NATIVE_OVERLAPS: frozenset[frozenset[str]] = frozenset({
    frozenset({"other_chest_flags_native", "lever_moonlight_flag_native"}),
    frozenset({"lever_carrot_flag_native", "lever_radish_flag_native"}),
    frozenset({"kirby_player_1_color_native", "kirby_transition_color_native"}),
})

_ADDRESS_USAGE_ALIASES: dict[str, tuple[str, ...]] = {
    "copy_room_ownership_request": ("copy_room_ownership_request", "copy_room_request"),
}

_INFORMATIONAL_UNUSED: frozenset[str] = frozenset({
    "shard_bitfield",
    "debug_item_counter",
    "debug_last_item_id",
    "debug_last_from",
    "frame_counter",
    "delivered_shard_bitfield",
    "delivered_vitality_item_bits",
    "shard_scrub_delay_frames",
    "mailbox_init_cookie",
    "copy_room_ownership_ack",
})


def _extract_str_map(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, str)
    }


class AddressValidator:
    """Validates address definitions and usage."""

    def __init__(self, repo_root: Path | None = None, strict_native_usage: bool = False) -> None:
        """Initialize validator with paths."""
        if repo_root is None:
            # worlds/kirbyam/tools/validate_addresses.py -> go up 2 levels to kirbyam
            repo_root = Path(__file__).parent.parent

        self.repo_root = repo_root
        self.addresses_file = repo_root / "data" / "addresses.json"
        self.client_file = repo_root / "client.py"
        self.addresses: dict[str, object] = {}
        self.grouped_ram_sections: dict[str, dict[str, str]] = {}
        self.rom_section: dict[str, str] = {}
        self.client_code: str = ""
        self.strict_native_usage = strict_native_usage

    def load_addresses(self) -> bool:
        """Load addresses.json."""
        try:
            with self.addresses_file.open(encoding="utf-8") as f:
                raw_data = json.load(f)
            if not isinstance(raw_data, dict):
                raise ValueError("addresses.json root must be a JSON object")
            self.addresses = cast(dict[str, object], raw_data)
            ram = self.addresses.get("ram")
            if isinstance(ram, dict):
                if "transport" in ram or "native" in ram:
                    self.grouped_ram_sections = {
                        "ram.transport": _extract_str_map(ram.get("transport")),
                        "ram.native": _extract_str_map(ram.get("native")),
                    }
                else:
                    self.grouped_ram_sections = {"ram": _extract_str_map(ram)}
            self.rom_section = _extract_str_map(self.addresses.get("rom"))

            total = sum(len(section) for section in self.grouped_ram_sections.values()) + len(self.rom_section)
            print(f"✓ Loaded {total} addresses")
            return True
        except Exception as exc:
            print(f"✗ Failed to load addresses: {exc}")
            return False

    def load_client_code(self) -> bool:
        """Load client.py, client_*.py, and companion *_protocol.py module sources."""
        try:
            companion_client = sorted(self.repo_root.glob("client_*.py"))
            protocol_modules = sorted(self.repo_root.glob("*_protocol.py"))
            sources = [self.client_file, *companion_client, *protocol_modules]
            parts: list[str] = []
            for src_path in sources:
                parts.append(src_path.read_text(encoding="utf-8"))
            self.client_code = "\n".join(parts)
            client_bytes = self.client_file.stat().st_size
            print(
                f"✓ Loaded client.py ({client_bytes} bytes) + "
                f"{len(companion_client)} client helper(s) + {len(protocol_modules)} protocol module(s)"
            )
            return True
        except Exception as exc:
            print(f"✗ Failed to load client/protocol sources: {exc}")
            return False

    def _all_sections(self) -> dict[str, dict[str, str]]:
        sections: dict[str, dict[str, str]] = dict(self.grouped_ram_sections)
        if self.rom_section:
            sections["rom"] = self.rom_section
        return sections

    def _is_address_used(self, name: str) -> bool:
        keys = _ADDRESS_USAGE_ALIASES.get(name, (name,))
        return any(f'"{key}"' in self.client_code or f"'{key}'" in self.client_code for key in keys)

    def validate_usage(self) -> list[str]:
        """Check that addresses are used in client or protocol code."""
        issues: list[str] = []
        print("\n--- Address Usage Validation ---")

        for section, addrs in self._all_sections().items():
            print(f"\n{section}:")
            for name, addr in addrs.items():
                if self._is_address_used(name):
                    print(f"  ✓ {name:30s} = {addr}")
                elif (section == "ram.native" and not self.strict_native_usage) or name in _INFORMATIONAL_UNUSED:
                    print(f"  • {name:30s} = {addr} (unused by current client path)")
                else:
                    issue = f"Address '{name}' ({section}) not used in client or protocol modules"
                    issues.append(issue)
                    print(f"  ⚠ {name:30s} = {addr} (NOT USED)")

        return issues

    def validate_ranges(self) -> list[str]:
        """Check that address ranges don't overlap unexpectedly."""
        issues: list[str] = []
        print("\n--- Address Range Validation ---")

        ranges: list[tuple[str, str, int, int]] = []
        for section, addrs in self._all_sections().items():
            for name, addr_str in addrs.items():
                try:
                    addr = int(addr_str, 16)
                except ValueError:
                    issues.append(f"Invalid address format: {name} = {addr_str}")
                    continue
                size = _BYTE_SIZES.get(name, 4)
                ranges.append((section, name, addr, addr + size))

        ranges.sort(key=lambda item: (item[2], item[3], item[1]))
        for i, (section1, name1, start1, end1) in enumerate(ranges):
            for section2, name2, start2, end2 in ranges[i + 1:]:
                if start2 >= end1:
                    break
                if (
                    section1 == "ram.native"
                    and section2 == "ram.native"
                    and frozenset({name1, name2}) in _INTENTIONAL_NATIVE_OVERLAPS
                ):
                    continue
                overlap_addr = max(start1, start2)
                issue = (
                    f"Overlap: {name1} (${start1:08X}-${end1:08X}) overlaps "
                    f"{name2} (${start2:08X}-${end2:08X}) at ${overlap_addr:08X}"
                )
                issues.append(issue)
                print(f"  ⚠ {issue}")

        if not issues:
            print("  ✓ No unexpected overlapping ranges detected")

        return issues

    def print_summary(self, all_issues: list[str]) -> int:
        """Print validation summary."""
        print("\n" + "=" * 70)
        print("VALIDATION SUMMARY")
        print("=" * 70)

        if not all_issues:
            print("✓ All validations passed!")
            return 0
        print(f"✗ Found {len(all_issues)} issues:\n")
        for idx, issue in enumerate(all_issues, 1):
            print(f"  {idx}. {issue}")
        return 1

    def run(self) -> int:
        """Execute all validations."""
        print("Kirby AM Address Validator")
        print("=" * 70)

        if not self.load_addresses():
            return 1
        if not self.load_client_code():
            return 1

        all_issues = self.validate_usage()
        all_issues.extend(self.validate_ranges())
        return self.print_summary(all_issues)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate Kirby AM address definitions and usage")
    parser.add_argument(
        "--strict-native-usage",
        action="store_true",
        help="Fail validation when ram.native addresses are defined but unused",
    )
    args = parser.parse_args()

    validator = AddressValidator(strict_native_usage=args.strict_native_usage)
    sys.exit(validator.run())
