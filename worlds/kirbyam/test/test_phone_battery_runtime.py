"""Actual live-counter C with synthetic mapped context; no game execution."""
from pathlib import Path
import shutil
import subprocess
import sys
import pytest
from ..kirby_ap_payload.patch_rom import BATTERY_SITES, build_battery_writes


def test_all_native_battery_sites_have_closed_byte_guards():
    rom = bytearray(0x123200)
    targets = {name: 0x0815F600 for name in BATTERY_SITES}
    for _, (offset, data) in BATTERY_SITES.items():
        rom[offset:offset+4] = bytes.fromhex(data)
    original = bytes(rom)
    writes = build_battery_writes(rom, targets)
    assert len(writes) == 13 and bytes(rom) == original
    for name, (offset, _) in BATTERY_SITES.items():
        for byte in range(4):
            broken = bytearray(rom); broken[offset+byte] ^= 1
            with pytest.raises(SystemExit): build_battery_writes(broken, targets)
        for bad in (True, 0, 0x0815F689, 0x09000000):
            with pytest.raises(SystemExit): build_battery_writes(rom, dict(targets, **{name: bad}))


def test_actual_live_counter_boundaries_and_context(tmp_path):
    if not shutil.which("cc") or not sys.platform.startswith("linux"):
        pytest.skip("Linux mapped-memory C harness required")
    payload = Path(__file__).resolve().parents[1] / "kirby_ap_payload"
    source = r'''
#define _GNU_SOURCE
#include <sys/mman.h>
#include <assert.h>
#include <stdint.h>
#include "battery.h"
static uint32_t epoch=1, cap=0, fail_set=0;
uint32_t ap_copy_room_epoch(void) { return epoch; }
uint32_t ap_phone_owned(void) { return cap >= 1u ? 1u : 0u; }
uint32_t ap_battery_upgrades_owned(void) { return cap; }
uint8_t ap_battery_set_upgrades(uint32_t u) {
    if (fail_set) return 0u;
    if (u > 3u) u = 3u;
    if (u > cap) cap = u;
    return 1u;
}
''' + (payload / "battery.c").read_text() + r'''
int main(void) {
 assert(mmap((void*)0x02000000,0x40000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
 assert(mmap((void*)0x09000000,0x20000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
 *(uint8_t*)0x0203AD30=1; *(uint32_t*)0x0900FFD0=1; AP_COPY_CONTEXT->task=0x03001000; AP_COPY_CONTEXT->epoch=epoch;
 /* Tutorial room (803..805) preserves vanilla 3 bars even with cap=0. */
 *(uint16_t*)(LOCAL_KIRBY + 0x60u) = 803u;
 ap_battery_start(); assert(BATCTX->count==3 && *(uint8_t*)LOCAL_BYTE==3);
 assert(ap_battery_visible(LOCAL_BYTE)==3);
 ap_battery_native(LOCAL_BYTE, AP_BATTERY_SPEND); assert(BATCTX->count==2);
 ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET3); assert(BATCTX->count==3);

 /* Outside tutorial, cap=0 starts at 0 and keeps PICKUP/SET3/GRANT/SET1/visible at 0. */
 *(uint16_t*)(LOCAL_KIRBY + 0x60u) = 801u;
 ap_battery_start(); assert(BATCTX->count==0 && *(uint8_t*)LOCAL_BYTE==0 && ap_battery_visible(LOCAL_BYTE)==0);
 ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET3); assert(BATCTX->count==0);
 ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET1); assert(BATCTX->count==0);
 ap_battery_native(LOCAL_BYTE, AP_BATTERY_PICKUP); assert(BATCTX->count==0);
 assert(ap_battery_grant(LOCAL_KIRBY) && BATCTX->count==0);

 /* Failed save in ap_battery_sync_level leaves cap and live count untouched. */
 fail_set = 1u;
 assert(!ap_battery_sync_level(1u));
 assert(cap == 0u && BATCTX->count == 0u);
 fail_set = 0u;

 /* Test capacities 1, 2, 3 outside tutorial, sync_level progression, and downgrade/clamp. */
 for (uint32_t level = 1u; level <= 3u; level++) {
   assert(ap_battery_sync_level(level));
   assert(cap == level && BATCTX->count == level && ap_battery_visible(LOCAL_BYTE) == level);
   ap_battery_native(LOCAL_BYTE, AP_BATTERY_DRAIN); assert(BATCTX->count == 0);
   ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET1); assert(BATCTX->count == 1);
   ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET3); assert(BATCTX->count == level);
   ap_battery_native(LOCAL_BYTE, AP_BATTERY_PICKUP); assert(BATCTX->count == level);
   assert(ap_battery_grant(LOCAL_KIRBY) && BATCTX->count == level);
   ap_battery_native(LOCAL_BYTE, AP_BATTERY_SPEND); assert(BATCTX->count == level - 1u);
   assert(ap_battery_grant(LOCAL_KIRBY) && BATCTX->count == level);
 }
 /* Non-local Kirby stays vanilla 3 bars. */
 BATCTX->count=2u; *(uint8_t*)(LOCAL_BYTE+0x1A8)=2;
 ap_battery_native(LOCAL_BYTE+0x1A8,AP_BATTERY_PICKUP);
 assert(BATCTX->count==2u && *(uint8_t*)(LOCAL_BYTE+0x1A8)==3);
 /* Mismatched epoch/task or disabled phone falls back cleanly. */
 epoch=2; assert(!ap_battery_grant(LOCAL_KIRBY) && !BATCTX->active);
 AP_COPY_CONTEXT->epoch=epoch; ap_battery_start(); assert(BATCTX->count==3);
 AP_COPY_CONTEXT->task++; assert(!ap_battery_grant(LOCAL_KIRBY));
 ap_battery_start(); epoch=0; assert(!ap_battery_grant(LOCAL_KIRBY));
 *(uint32_t*)0x0900FFD0=0; *(uint8_t*)LOCAL_BYTE=3;
 assert(ap_battery_grant(LOCAL_KIRBY) && *(uint8_t*)LOCAL_BYTE==3);
 return 0;
}
'''
    c = tmp_path / "battery.c"; c.write_text(source)
    exe = tmp_path / "battery"
    subprocess.run([
        "cc", "-std=c11", "-Wno-attributes",
        "-Werror=return-type", "-Werror=implicit-function-declaration",
        "-Werror=implicit-int", "-Werror=int-conversion",
        "-Werror=incompatible-pointer-types",
        "-I", str(payload), str(c), "-o", str(exe),
    ], check=True)
    subprocess.run([str(exe)], check=True, timeout=5)
