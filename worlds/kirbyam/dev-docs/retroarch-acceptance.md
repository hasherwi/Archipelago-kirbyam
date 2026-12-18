# RetroArch (mGBA core) acceptance — issue #1056

Status: **headless Linux E2E verified; interactive gameplay / non-Linux UNRUN**. Do not extrapolate
this record to Windows/macOS builds, other libretro GBA cores (such as gpSP or VBA-M), or
full physical playthrough completion without recording fresh evidence.

## Verified environment and versions

- **Emulator:** RetroArch `1.18.0` (`retroarch 1.18.0+dfsg-1`, Apr 2 2024, GCC 13.2.0 64-bit)
- **Core:** libretro mGBA `0.10.2` (`libretro-mgba 0.10.2+dfsg-1.1build3`, `/usr/lib/x86_64-linux-gnu/libretro/mgba_libretro.so`)
- **Host platform:** Ubuntu 24.04 (`x86_64`, Linux 6.18.65)
- **Transport:** `worlds/kirbyam/retroarch_transport.py` (`KirbyRetroArchTransport`) via `127.0.0.1` UDP only (default port `55355`, configurable with `--retroarch-port`)
- **Untested alternatives:** Windows, macOS, RetroArch versions other than `1.18.0`, and non-mGBA cores (rejected by `GET_STATUS` core allowlist).

## Empirical protocol measurements

Measured directly against RetroArch `1.18.0` + `libretro-mgba 0.10.2` running headless (`video_driver = "null"`, `audio_driver = "null"`, `input_driver = "null"`, `network_cmd_enable = "true"`):

1. **Socket binding:** RetroArch binds UDP `0.0.0.0:55355` when `network_cmd_enable = "true"`. The KirbyAM client connects exclusively to loopback `127.0.0.1`, and setup docs warn users to keep UDP `55355` firewalled and never exposed on untrusted networks or routers.
2. **Status & identity:**
   - `VERSION` returns `'1.18.0\n'`.
   - Contentless `GET_STATUS` returns `'GET_STATUS CONTENTLESS'`.
   - Playing/paused `GET_STATUS` returns `'GET_STATUS PLAYING mGBA,<rom_name>,crc32=<hex>\n'` (or `PAUSED`).
3. **GBA memory map (`READ_CORE_MEMORY` / `WRITE_CORE_MEMORY`):**
   - `READ_CORE_RAM` returns `-1` and is unusable; `READ_CORE_MEMORY` exposes the full 32-bit GBA System Bus (`0x00000000` BIOS, `0x02000000` EWRAM, `0x03000000` IWRAM, `0x04000000` I/O, `0x08000000+` ROM, `0x0A000000+` ROM mirror, `0x0E000000+` SRAM).
   - **Extended >16 MB ROM (`0x0901F500..0x0901F544`) is directly readable** on patched KirbyAM ROMs (`READ_CORE_MEMORY 0901F500 68` returned `APAD01...APA1...APM1...\x00EMD...\x001BM`), while unpatched 16 MB US ROM returns `READ_CORE_MEMORY 901f540 -1 no descriptor for address\n`.
   - Writes to ROM (`0x080000A0`) fail cleanly with `WRITE_CORE_MEMORY 80000a0 -1 descriptor data is readonly\n`.
   - Live ROM execution confirmed: `AP_FRAME_COUNTER` (`0x0203B01C`) advanced `0x096A -> 0x0B50` in 0.5 s and `1880 -> 2132 -> 2374` across live client polling.
4. **Chunk truncation limit & transport safety:**
   - `READ_CORE_MEMORY` succeeded cleanly up through 8192 bytes; `KirbyRetroArchTransport` chunks reads at `1024` bytes.
   - `WRITE_CORE_MEMORY` silently truncated a 1024-byte write to **674 bytes** (`WRITE_CORE_MEMORY 203f800 674\n`) due to RetroArch's ~2 KB UDP command buffer. `KirbyRetroArchTransport` chunks all writes to **`<= 256` bytes** and raises `ConnectorError` unless the returned written byte count equals the requested chunk size.
5. **Atomicity & fire-and-forget commands:**
   - `PAUSE_TOGGLE`, `FRAMEADVANCE`, and `SHOW_MSG` send no UDP reply; `KirbyRetroArchTransport` sanitizes control characters / newlines out of `SHOW_MSG` and limits length to 200 chars to prevent UDP command injection.
   - RetroArch lacks single-roundtrip `GUARD`+`WRITE` primitives. `KirbyRetroArchTransport` pause-fences guarded writes (`PAUSE_TOGGLE` -> confirm `GET_STATUS PAUSED` -> verify all `GUARD`s -> re-confirm `PAUSED` + active ROM -> chunked `WRITE_CORE_MEMORY` -> resume `PLAYING`) and double-fences `guarded_read` (pre-guard + read + post-guard).

## Isolation

Follow the same per-seed/team/slot isolation rules as standalone mGBA (`mgba-acceptance.md`): use a dedicated directory for the patched `.gba`, RetroArch `savefile_directory` (`.srm`), and `savestate_directory`. Native SRAM carries no AP seed identity.

## Verification matrix

| Case | Scope & evidence | Status |
| --- | --- | --- |
| Unit & loopback protocol tests | `test_retroarch_transport.py`, `test_retroarch_launch.py` (status/memory parsers, chunking, truncation rejection, wrong-core/contentless, pause-fenced `guarded_write`, mid-batch unpause race, double-fenced `guarded_read`, `SHOW_MSG` sanitization, privacy/component/watcher tests) | PASS |
| Live connect + AP auth + watcher ticks | Headless RetroArch `1.18.0` + `libretro-mgba 0.10.2` + real patched US ROM + real local `MultiServer` (`AuthStatus.AUTHENTICATED`, `slot_data` received, `AP_FRAME_COUNTER` advancing `1880 -> 2132 -> 2374`, gameplay deferral `ai_state=0`) | PASS |
| Live pause-fenced guarded R/W & OSD | Live matching/mismatching `guarded_write`, resume to `PLAYING`, matching/mismatching `guarded_read`, live `SHOW_MSG` | PASS |
| Live unpatched & contentless rejection | Unpatched US ROM (`crc32=9f2a3048`) rejected by `KirbyAmClient.validate_rom` without AP auth; `CONTENTLESS` raises `RequestFailedError("RetroArch has no ROM loaded")` | PASS |
| Live disconnect & reconnect | Terminate RetroArch cleanly triggers `NOT_CONNECTED`; restart with patched ROM reconnects with fresh session handle | PASS |
| Physical checks, item delivery, save/reload, goals | Full interactive gameplay run inside visible RetroArch GUI | UNRUN |
| Non-Linux platforms (Windows / macOS) | Native GUI RetroArch installs on Windows / macOS | UNRUN |
