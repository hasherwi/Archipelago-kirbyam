# Kirby & The Amazing Mirror Native AP Payload

This directory contains the GBA Thumb/ARM native payload, linker layout, art
extension builders, and ROM patcher (`patch_rom.py`) that produce
`worlds/kirbyam/data/base_patch_<region>.bsdiff4` from a clean retail ROM (`base_patch_us.bsdiff4` / `base_patch_eu.bsdiff4` / `base_patch_jp-rev1.bsdiff4`).

## Regional Profile Architecture

Every region-specific ROM/RAM address, native function symbol, hook callsite,
retail byte/SHA-256 precondition, sprite/palette/script contract, and pointer
table lives in a single JSON profile under `worlds/kirbyam/rom_profiles/<region>.json`.

```text
rom_profiles/<region>.json          (single source of truth, packaged in .apworld)
        │
        ▼
  worlds/kirbyam/rom_profile.py     (typed loader + alignment/bus/LR/overlap validator)
        │
        ├──► kirby_ap_payload/generate_rom_profile.py
        │        ──► generated_rom_symbols.h      (C headers & sources)
        │        ──► generated_rom_symbols.inc    (GAS .s hooks)
        │        ──► generated_rom_layout.ld      (linker.ld memory map)
        │        ──► generated_minor_chests.inc   (minor chest table)
        │        ──► generated_goal_game_doors.inc (Goal Game door table)
        │
        ├──► Python patchers & art builders (profile: RomProfile = DEFAULT_PROFILE)
        │        • patch_rom.py, color_patch.py, collectible_art.py,
        │          world_statue_assets.py, vitality_patch.py, tools/create_dummy_rom.py
        │
        └──► Runtime world / protocol / patcher modules (DEFAULT_ROM_PROFILE)
                 • client.py, rom.py, vitality.py, capture_the_flag.py,
                   completion.py, conditional_routes.py, copy_room_protocol.py,
                   goal_game_protocol.py, hub_protocol.py, phone_protocol.py,
                   random_teleport.py, receipt_sounds.py, receipt_visuals.py,
                   receipts.py, retain_ability.py, reward_art_config.py,
                   reward_art_types.py, enemy_ability_data.py,
                   enemy_ability_runtime_patch.py, traversal.py
```

Note: `worlds/kirbyam/enemy_health_scaling.py` keeps its USA defaults inline
because 14 immutable evidence tests pin its exact Git blob SHA-1; its six ROM
table offsets are mirrored in `rom_profiles/us.json` and cross-checked in
`test/test_rom_profile.py`.

### Why Single-Source Profiles?

- **Zero hardcoded regional addresses in C/ASM/LD/Python patchers and runtime modules:** All native
  symbols flow from `rom_profiles/<region>.json` so porting to another release
  (e.g., EU `AGB-B8KP`, JP `AGB-B8KJ`) requires adding a validated profile JSON
  rather than scattering `#ifdef` blocks across the payload.
- **Deterministic codegen with CI drift checks:** `generate_rom_profile.py --check`
  verifies that the checked-in `generated_*` files exactly match
  `worlds/kirbyam/rom_profiles/us.json`.
- **Fail-closed retail patching:** `patch_rom.py` validates every native BL
  target, instruction prologue, table layout, and SHA-256 range from the active
  profile before modifying a single byte of the input ROM.

## Memory & ROM Layout (USA Baseline)

All addresses below come from `worlds/kirbyam/rom_profiles/us.json` (`linker`, `ram_transport`,
`ram_native`) and are injected into `linker.ld` via `generated_rom_layout.ld`:

| Region | USA Address / Offset | Purpose |
| :--- | :--- | :--- |
| Main payload (`.text`) | `0x0815DB00` (offset `0x15DB00`, max `0x1BA0`) | Native Thumb hooks, frame loop (`ap_main`), chest/boss/switch/area-key/ability guards, battery trampolines |
| Seed config (`.apconfig`) | `0x0815F688` (24 bytes, fixed order) | Area Keys marker, health config, starting color, ability gate mask, statue allowed mask |
| Auth token slot | `0x08F00000` (offset `0xF00000`) | Per-seed ROM auth token compared against save-slot auth record |
| ROM extension (`.apcolors`) | `0x09000000` (offset `0x1000000`, 64 KiB) | Extended C routines (`color_payload.c`, `phone.c`, `battery.c`, `copy_room.c`, `goal_game.c`, `fileselect.c`), custom sprite/art tables, versioned seed config blocks |
| EWRAM AP mailbox (`AP_BASE`) | `0x0203B000`..`0x0203B2xx` | Host/emulator ↔ GBA runtime communication (incoming item queue, traps, Area Key bitfield, phone/battery/copy-room/goal/cue/visual/receipt mailboxes) |

### Key Invariants Enforced by `rom_profile.py`

1. **Bus & Alignment Checks:** Every EWRAM, IWRAM, ROM function, linker slot,
   chest pointer, lever pointer, and Goal Game door pointer must fall within its
   valid GBA bus range and alignment boundary.
2. **Transport vs. Native EWRAM Isolation:** `ram_transport` addresses must never
   collide with any `ram_native.ewram` symbol.
3. **Config Window Coupling:** `linker.ap_config_addr + 24` must equal the end
   of the main payload window (`payload_rom_addr + payload_max_size`).
4. **Battery Return-LR Coupling:** Every entry in `rom_hooks.battery_sites` must
   satisfy `return_lr == (rom_base + offset + 4) | 1`, matching the Thumb `BL`
   return address compared in `battery_hook.s`.
5. **Phone Gate Resume Coupling:** `rom_hooks.phone_gate.resume_thumb_addr` must
   equal `(rom_base + entry_offset + 8) | 1`, matching the 8-byte overwritten
   prologue resumed by `ap_hook.s`.

## Common Commands

### Build Payload Binaries Only

```bash
# Default region (us)
make -C worlds/kirbyam/kirby_ap_payload clean all

# Explicit regional profile / full APWorld build for all supported ROM regions
make -C worlds/kirbyam/kirby_ap_payload REGION=us clean all
```

`Makefile` automatically runs `generate_rom_profile.py --region $(REGION)` via
the `profile-headers` target before compiling any `.c` or `.s` translation unit.

### Build All Regional Patches and `kirbyam.apworld` via `build.py`

`worlds/kirbyam/build.py` automatically discovers every profile in
`worlds/kirbyam/rom_profiles/*.json` (`eu`, `eu-vc`, `jp-rev1`, `us-vc`, then
`us` last so checked-in USA generated headers stay up to date) and generates
`data/base_patch_<region>.bsdiff4`:

```bash
# Multi-region --source-type arg (explicit <region>=<path>, or bare paths auto-detected by header game code)
python worlds/kirbyam/build.py --source-type arg --rom us=/path/to/us.gba --rom eu=/path/to/eu.gba

# Multi-region --source-type file: place us=<path> and eu=<path> in rom_path.tmp
# (or create rom_path_us.tmp and rom_path_eu.tmp)
python worlds/kirbyam/build.py --source-type file

# Build a single region only
python worlds/kirbyam/build.py --region eu --source-type arg --rom /path/to/eu.gba
```

### Build Single `base_patch_<region>.bsdiff4`

```bash
cd worlds/kirbyam/kirby_ap_payload

# Using rom_path.tmp / rom_path_<region>.tmp
python patch_rom.py --region us --source-type file
python patch_rom.py --region eu --source-type file

# Explicit ROM path and region (writes worlds/kirbyam/data/base_patch_<region>.bsdiff4)
python patch_rom.py --source-type arg --region us "/path/to/Kirby & The Amazing Mirror (USA).gba"
python patch_rom.py --source-type arg --region eu "/path/to/Kirby & The Amazing Mirror (Europe) (En,Fr,De,Es,It).gba"
```

### Verify Generated Files & Addresses

```bash
# Confirm generated_* files match worlds/kirbyam/rom_profiles/us.json
python worlds/kirbyam/kirby_ap_payload/generate_rom_profile.py --region us --check

# Confirm Goal Game door table matches tools/generate_goal_game_doors.py
python worlds/kirbyam/tools/generate_goal_game_doors.py --check

# Run payload & profile unit tests
pytest worlds/kirbyam/test/test_rom_profile.py worlds/kirbyam/test/test_patch_rom.py
```

## Adding a New Regional Profile (e.g., EU / JP)

1. Copy `worlds/kirbyam/rom_profiles/us.json` to `worlds/kirbyam/rom_profiles/<region>.json` and update
   `region`, `description`, and `provenance` (header game code, CRC32, MD5,
   SHA-1, SHA-256).
2. Map all shifted symbols for the target release:
   - `ram_native.ewram` and `ram_native.iwram` (verify `ram_transport` still
     sits in unused EWRAM and does not overlap native globals).
   - `rom_functions` and `rom_tables`.
   - `rom_hooks` (callsite offsets, expected instruction bytes, battery sites
     with updated `return_lr`, phone gate `entry_offset` + `resume_thumb_addr`,
     file-selector edits, and hub-teleport SHA-256 ranges).
   - `rom_assets` (tile/palette/script/OAM offsets and retail SHA-256 digests).
   - `minor_chest_source_ptrs`, `levers`, and `goal_game_doors` (`ObjectTemplate*`
     and `Door*` pointers from the target ROM's room data).
   - `linker.payload_offset` / `ap_config_addr` (verify retail zero-padding
     window exists in the target ROM before committing an offset).
3. Validate the profile and compile:
   ```bash
   python -c "from worlds.kirbyam.rom_profile import load_rom_profile; print(load_rom_profile('<region>').provenance)"
   make -C worlds/kirbyam/kirby_ap_payload REGION=<region> clean all
   ```
4. Test patching against a clean retail ROM for that region:
   ```bash
   cd worlds/kirbyam/kirby_ap_payload
   python patch_rom.py --source-type arg --region <region> "/path/to/clean_<region>.gba"
   ```
5. Restore checked-in US generated headers before committing if you built a
   non-US profile locally:
   ```bash
   python worlds/kirbyam/kirby_ap_payload/generate_rom_profile.py --region us
   ```

## Packaging Boundary

`worlds/kirbyam/rom_profile.py`, `worlds/kirbyam/rom_profiles/us.json`,
`worlds/kirbyam/rom_profiles/eu.json`, `worlds/kirbyam/rom_profiles/us-vc.json`,
`worlds/kirbyam/rom_profiles/eu-vc.json`, `worlds/kirbyam/rom_profiles/jp-rev1.json`,
`worlds/kirbyam/kirby_ap_payload/__init__.py`, and `worlds/kirbyam/kirby_ap_payload/thumb_branch.py` are
packaged into the distributed `.apworld` (see `_REQUIRED_PACKAGE_PATHS` in
`worlds/kirbyam/build.py`). All C/ASM sources and patch generators remain
build-time tooling in git.
