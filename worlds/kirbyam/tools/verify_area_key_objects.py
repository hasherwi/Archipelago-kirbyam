"""Execute compiled Area Key object hooks in Unicorn with intercepted native calls.

Requires unicorn, ARM nm, a built payload and the lawful USA base ROM. This
checks ABI and RAM changes, not emulator gameplay or visible sprite acceptance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
from pathlib import Path
from typing import Any

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc  # type: ignore[import-not-found]
from unicorn.arm_const import (  # type: ignore[import-not-found]
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

TASK = 0x03001000
OBJ = 0x03001100
EFFECT = 0x03001500
TEMPLATE = 0x02002000
TILE = 0x02003000
LEVEL = 0x02023530
STOP = 0x01000000


class _ArmHarness:
    def __init__(self, base: bytes, payload: bytes, extension: bytes, symbols: dict[str, int]) -> None:
        self.emu: Any = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.emu.mem_map(0x08000000, 0x02000000)
        self.emu.mem_write(0x08000000, base)
        self.emu.mem_write(0x0815DB00, payload)
        self.emu.mem_write(0x09000000, extension)
        self.emu.mem_map(0x02000000, 0x40000)
        self.emu.mem_map(0x03000000, 0x8000)
        self.emu.mem_map(0x01000000, 0x1000)
        self.symbols = symbols
        self.calls: list[int] = []
        self.native_slot = [0]
        self.emu.hook_add(UC_HOOK_CODE, self._hook)

    def _hook(self, emu: Any, addr: int, _size: int, _data: Any) -> None:
        if addr == STOP:
            emu.emu_stop()
            return
        value: int | None = None
        if addr in (0x08099B80, 0x08152C3C, 0x0800A6E8, 0x0800A868, 0x0802B2F4):
            self.calls.append(addr)
            value = 0
            if addr == 0x0800A868:
                self.native_slot[0] = 1
        elif addr == 0x080027E8:
            value = self.native_slot[0]
        elif addr == 0x080023E4:
            value = 0xFE
        elif addr == 0x080025AC:
            value = TILE
        elif addr == 0x0808B62C:
            self.calls.append(addr)
            value = EFFECT
        if value is not None:
            assert emu.reg_read(UC_ARM_REG_SP) % 8 == 0
            emu.reg_write(UC_ARM_REG_R0, value)
            emu.reg_write(UC_ARM_REG_PC, emu.reg_read(UC_ARM_REG_LR))

    def w(self, addr: int, fmt: str, value: int) -> None:
        self.emu.mem_write(addr, struct.pack(fmt, value))

    def r(self, addr: int, fmt: str) -> int:
        return int(struct.unpack(fmt, self.emu.mem_read(addr, struct.calcsize(fmt)))[0])

    def run(self, name: str, *values: int) -> int:
        self.calls.clear()
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), values):
            self.emu.reg_write(reg, value)
        self.emu.reg_write(UC_ARM_REG_SP, 0x03007C00)
        self.emu.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.emu.emu_start(self.symbols[name] | 1, 0, count=100000)
        assert self.emu.reg_read(UC_ARM_REG_PC) == STOP
        assert self.emu.reg_read(UC_ARM_REG_SP) == 0x03007C00
        return int(self.emu.reg_read(UC_ARM_REG_R0))


def _verify_mirror_and_area_door(h: _ArmHarness, disabled: bool, rows: list[dict[str, Any]]) -> None:
    for keys in (0, 4, 0, 4):
        h.w(0x0203B0C0, '<I', keys)
        allowed = disabled or keys == 4
        assert h.run('ap_area_key_spawn_blocked', TEMPLATE, LEVEL) == int(not allowed)
        h.w(OBJ + 8, '<I', 0)
        h.w(OBJ + 0xB5, '<B', 0)
        h.run('ap_area_warp_star_main')
        assert h.calls == ([0x08099B80] if allowed else [0x08152C3C])
        h.w(OBJ + 0xB4, '<I', EFFECT)
        # Loaded, previously visited mirror can relock and reopen.
        h.w(OBJ + 0xBC, '<H', 5)
        h.w(OBJ + 0xBE, '<H', 3)
        h.w(TEMPLATE + 0x22, '<H', 0x100)
        h.w(OBJ + 8, '<I', 0)
        h.w(EFFECT + 0x18, '<H', 0x294)
        h.w(EFFECT + 0x26, '<B', 9)
        h.run('ap_area_mirror_main')
        assert h.r(EFFECT + 0x26, '<B') == (9 if allowed else 11)
        assert h.calls == [0x08099B80]
        h.run('ap_area_door_decoration', OBJ)
        assert h.calls == ([0x0802B2F4] if allowed else [])
        if not allowed:
            assert h.r(EFFECT + 0x26, '<B') == 11
        h.w(OBJ + 0xBE, '<H', 195)
        rows.append({'disabled': disabled, 'keys': keys, 'allowed': allowed})

    if disabled:
        return

    # Boards-only overlay leaves both decorated and basic native frames intact.
    h.w(OBJ + 0xBC, '<H', 5)
    h.w(OBJ + 0xBE, '<H', 3)
    h.w(TEMPLATE + 0x22, '<H', 0)
    h.w(OBJ + 0xB4, '<I', EFFECT)
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_mirror_main')
    assert h.r(EFFECT + 0x18, '<H') == 0x294
    assert h.r(EFFECT + 0x26, '<B') == 11
    h.w(0x0203B0C0, '<I', 4)
    h.run('ap_area_mirror_main')
    assert h.r(EFFECT + 0x18, '<H') == 0x294
    assert h.r(EFFECT + 0x26, '<B') == 2
    h.w(OBJ + 0xBE, '<H', 195)

    # Freshly locked AreaDoor allocates variant 11 (boards only) at the foot.
    h.w(OBJ + 0x44, '<I', 560 << 8)
    h.w(OBJ + 0xB4, '<I', 0)
    h.w(EFFECT + 0x18, '<H', 0)
    h.w(EFFECT + 0x26, '<B', 0)
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_door_decoration', OBJ)
    assert h.calls == [0x0808B62C]
    assert h.r(OBJ + 0xB4, '<I') == EFFECT
    assert h.r(EFFECT + 0x18, '<H') == 0x294
    assert h.r(EFFECT + 0x26, '<B') == 11
    assert h.r(EFFECT + 0x38, '<I') == 560 << 8

    # A board is anchored at the foot; native interior and unvisited
    # indicators have distinct anchors when a key is received.
    for decorated in (False, True):
        h.w(TEMPLATE + 0x22, '<H', 0x100 if decorated else 0)
        h.w(OBJ + 0x44, '<I', 560 << 8)
        h.w(OBJ + 0xB4, '<I', EFFECT)
        h.w(0x0203B0C0, '<I', 0)
        h.run('ap_area_door_decoration', OBJ)
        assert h.r(EFFECT + 0x26, '<B') == 11
        assert h.r(EFFECT + 0x38, '<I') == 560 << 8
        h.w(0x0203B0C0, '<I', 4)
        h.run('ap_area_door_decoration', OBJ)
        assert h.calls == [0x0802B2F4]
        assert h.r(EFFECT + 0x18, '<H') == (0x294 if decorated else 0x2CF)
        assert h.r(EFFECT + 0x26, '<B') == (10 if decorated else 0)
        assert h.r(EFFECT + 0x38, '<I') == (550 if decorated else 520) << 8


def _verify_hub_mirrors(h: _ArmHarness, disabled: bool, rows: list[dict[str, Any]]) -> None:
    # Special Hub mirrors stay absent before the native Hub initializer,
    # then receive a board even after the native callback has gone idle.
    h.w(OBJ + 0x82, '<B', 0x8C)
    h.w(OBJ + 0xB8, '<H', 0xFFFF)
    h.w(OBJ + 0xB4, '<I', 0)
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_hub_mirror_main')
    assert h.calls == [0x08099B80]
    assert h.r(OBJ + 0xB4, '<I') == 0
    h.w(OBJ + 0xB8, '<H', 195)
    h.run('ap_area_hub_mirror_main')
    assert h.calls == ([0x08099B80] if disabled else [0x0808B62C, 0x08099B80])
    if not disabled:
        assert h.r(EFFECT + 0x26, '<B') == 11
    h.w(0x0203B0C0, '<I', 4)
    h.run('ap_area_hub_mirror_main')
    assert h.r(OBJ + 0xB4, '<I') == 0

    # DoorToHub owns its themed base separately from the lock overlay.
    # Repeat loaded updates: never replace/free the base or duplicate boards.
    h.w(OBJ + 0x82, '<B', 0x97)
    h.w(OBJ + 0xB4, '<I', 0)
    h.w(OBJ + 0xB8, '<I', 0)
    h.w(OBJ + 0x40, '<I', 136 << 8)
    h.w(OBJ + 0x44, '<I', 144 << 8)
    h.w(OBJ + 0x56, '<B', 0)
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_hub_mirror_main')
    assert h.r(OBJ + 0xB8, '<I') == 0  # native gate still closed
    h.w(OBJ + 0xB4, '<I', EFFECT + 0x100)
    for keys in (0, 0, 4, 4, 0, 4):
        h.w(0x0203B0C0, '<I', keys)
        prior = h.r(OBJ + 0xB8, '<I')
        h.run('ap_area_hub_mirror_main')
        assert h.r(OBJ + 0xB4, '<I') == EFFECT + 0x100
        locked = not disabled and keys == 0
        assert h.r(OBJ + 0xB8, '<I') == (EFFECT if locked else 0)
        assert h.calls.count(0x0808B62C) == int(locked and not prior)
        if locked:
            assert h.r(EFFECT + 0x26, '<B') == 11
            assert h.r(EFFECT + 0x34, '<I') == 136 << 8
            assert h.r(EFFECT + 0x38, '<I') == 144 << 8
        rows.append({'family': 'DoorToHub', 'disabled': disabled, 'keys': keys, 'locked': locked})


def _verify_warp_stars_and_spawners(h: _ArmHarness, disabled: bool) -> None:
    # Reconciliation during an already authorized flight must not free the
    # native passenger-owning object. The separate boarding guard remains.
    h.w(OBJ + 0xB5, '<B', 1)
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_warp_star_main')
    assert h.calls == [0x08099B80]
    h.w(OBJ + 0xB5, '<B', 0)

    # The actual register adapters preserve the caller's callee-saved regs.
    for name, reg in (('level', UC_ARM_REG_R6), ('strip', UC_ARM_REG_R5)):
        h.emu.reg_write(reg, TEMPLATE)
        h.emu.reg_write(UC_ARM_REG_R7, LEVEL)
        for keys in (0, 4):
            for occupied in (0, 1):
                h.native_slot[0] = occupied
                h.w(0x0203B0C0, '<I', keys)
                h.emu.reg_write(UC_ARM_REG_R4, 0x44444444)
                expected = occupied or int(not disabled and keys == 0)
                assert h.run('ap_area_spawn_' + name + '_entry', 0, 0, 0) == expected
                assert h.emu.reg_read(UC_ARM_REG_R4) == 0x44444444
                assert h.emu.reg_read(reg) == TEMPLATE
                assert h.emu.reg_read(UC_ARM_REG_R7) == LEVEL

    # Repeated frame scans create one star; occupied/consumed native slots
    # and missing keys never create another. Native scheduler still runs.
    h.w(0x0203AD30, '<B', 1)
    h.w(LEVEL + 0x1E4, '<I', 0x02004000)
    h.w(0x02004000, '<I', TEMPLATE)
    h.native_slot[0] = 0
    h.w(0x0203B0C0, '<I', 0)
    h.run('ap_area_spawn_main')
    assert h.calls == [0x0800A6E8]
    h.w(0x0203B0C0, '<I', 4)
    h.run('ap_area_spawn_main')
    assert h.calls == ([0x0800A6E8] if disabled else [0x0800A6E8, 0x0800A868])
    h.run('ap_area_spawn_main')
    assert h.calls == [0x0800A6E8]


def _seed_harness(h: _ArmHarness, disabled: bool) -> None:
    h.w(0x0815F688, '<I', 0x414B0100 if disabled else 0x414B0101)
    h.w(0x030035D0, '<I', TASK)
    h.w(TASK + 6, '<H', OBJ - 0x03000000)
    h.w(OBJ + 0x60, '<H', 142)
    h.w(OBJ + 0xBE, '<H', 195)
    h.w(TEMPLATE, '<B', 1)
    h.w(TEMPLATE + 1, '<B', 0x24)
    h.w(TEMPLATE + 0xC, '<B', 0x84)
    h.w(TEMPLATE + 0x1E, '<H', 195)
    h.w(LEVEL + 0x5F8, '<H', 142)
    h.w(OBJ + 0xB0, '<I', TEMPLATE)
    h.w(OBJ + 0xB4, '<I', EFFECT)
    h.w(TILE + 8, '<H', 195)


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--rom', type=Path, required=True)
    parser.add_argument('--nm', default='arm-none-eabi-nm')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    payload_dir = Path(__file__).parents[1] / 'kirby_ap_payload'
    base = args.rom.read_bytes()
    assert hashlib.sha1(base).hexdigest() == '274b102b6d940f46861a92b4e65f89a51815c12c'
    payload = (payload_dir / 'payload.bin').read_bytes()
    extension = (payload_dir / 'color_payload.bin').read_bytes()
    nm_lines = subprocess.check_output([args.nm, str(payload_dir / 'payload.elf')], text=True).splitlines()
    symbols = {parts[2]: int(parts[0], 16) for line in nm_lines if len(parts := line.split()) == 3}
    rows: list[dict[str, Any]] = []
    for disabled in (False, True):
        h = _ArmHarness(base, payload, extension, symbols)
        _seed_harness(h, disabled)
        _verify_mirror_and_area_door(h, disabled, rows)
        _verify_hub_mirrors(h, disabled, rows)
        _verify_warp_stars_and_spawners(h, disabled)
    report = {
        'scope': 'Compiled ARM with intercepted native callees; not gameplay acceptance',
        'payload_sha256': hashlib.sha256(payload).hexdigest(),
        'extension_sha256': hashlib.sha256(extension).hexdigest(),
        'cases': rows,
        'adapters_and_no_duplicate_spawn': 'passed',
    }
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print('PASS: compiled ARM lifecycle, sprite state, spawn adapters and duplicate prevention')


if __name__ == '__main__':
    main()
