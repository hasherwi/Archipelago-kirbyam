# Kirby AM Protocol Contract

## Overview

This document defines the contract between the Archipelago server, the Python client, and the Kirby GBA ROM payload. All communication uses a shared EWRAM mailbox region for state synchronization.

## Purpose and Scope

The KirbyAM mGBA launcher uses the shared connector protocol with a world-local
handshake guard. A TCP socket whose local and peer endpoints are identical is
closed before sending `VERSION` (Linux can self-connect while scanning absent
listeners). A non-integer or invalid UTF-8 `VERSION` reply closes the stream and
returns to the existing connection retry loop. Numeric version mismatches retain
the shared watcher's compatibility check. Other worlds and the stock BizHawk
launcher retain their existing transport behavior.

Use this document as the protocol source-of-truth for runtime data exchange and delivery semantics.

- It defines mailbox memory layout, field ownership, and directionality.
- It defines item/location ID ranges and behavioral contracts for polling/delivery.
- It documents reconnect, ACK, and gameplay-gate behavior expected by server, client, and ROM payload.

Out of scope:

- World design rationale and balancing decisions.
- General implementation architecture outside protocol boundaries.
- Historical notes that do not affect current runtime contract.

Update policy:

- Any change to mailbox fields, ID contracts, or delivery/polling semantics must update this file in the same work cycle.
- If implementation and this document disagree, fix one immediately; do not leave contract drift unresolved.

## Memory Layout

### General Memory Map

```
EWRAM Layout (0x02000000 - 0x02040000):

    0x02000000 - 0x02040000   EWRAM Region (256 KB)
        ├─ 0x02000000 - 0x0202BFFF   Native game state
        ├─ 0x0203B000 - 0x0203B16F   AP Mailboxes and Copy Room context (368 bytes)
        ├─ 0x0203B280 - 0x0203B47F   AP EWRAM performance cache (`perf_cache`, max 512 bytes, ROM internal)
        ├─ 0x0203B480 - 0x0203B487   AP title-screen badge state (`title_badge_state`: `owner_task`, `vram`, ROM internal)
        ├─ 0x0203B490 - 0x0203B4FF   AP Item Sanity ground-item state (`ground_item_state`, 112 bytes, Client ↔ ROM)
        └─ Remaining EWRAM (excluding AP mailbox/internal blocks)
```

### Base AP Mailbox Block (0x0203B000 - 0x0203B13B)

**Transport Layer: Client ↔ ROM Communication**

| Offset | Addr     | Size | Name                  | Type | Direction   | Purpose |
|--------|----------|------|----------------------|------|-------------|---------|
| 0x00   | 0x0203B000 | 4B | shard_bitfield        | u32  | ROM → Client | Mirror of native shard flags (bits 0-7 currently used, bits 8-31 reserved) |
| 0x04   | 0x0203B004 | 4B | incoming_item_flag    | u32  | ROM ← Client | Write 1 to request delivery; ROM clears to 0 after recognized item apply (ACK) |
| 0x08   | 0x0203B008 | 4B | incoming_item_id      | u32  | ROM ← Client | Item ID to apply (BASE_OFFSET + item index) |
| 0x0C   | 0x0203B00C | 4B | incoming_item_player  | u32  | ROM ← Client | Player ID that sent this item |
| 0x10   | 0x0203B010 | 4B | debug_item_counter    | u32  | ROM → Client | Counter of items received (debug only) |
| 0x14   | 0x0203B014 | 4B | debug_last_item_id    | u32  | ROM → Client | Last item ID processed (debug only) |
| 0x18   | 0x0203B018 | 4B | debug_last_from       | u32  | ROM → Client | Last player ID (debug only) |
| 0x1C   | 0x0203B01C | 4B | frame_counter         | u32  | ROM → Client | Monotonic frame count (incremented every hook call) |
| 0x20   | 0x0203B020 | 4B | delivered_item_index  | u32  | Client ↔ ROM | Next item to deliver index (persisted in RAM) |
| 0x24   | 0x0203B024 | 4B | boss_defeat_flags     | u32  | ROM → Client | Bits 0–7 set when each area boss is defeated (same bit ordering as shard_bitfield). Bit 2 represents the Candy Constellation boss pair (Master Hand + Crazy Hand) as one pooled boss-defeat target. Transport is set by both native boss outcomes: (1) CollectShard call path and (2) HasShard==true already-owned reward path. |
| 0x28   | 0x0203B028 | 4B | major_chest_flags     | u32  | ROM → Client | Bits set when a native big chest is opened; bit N = area ID N. This drives AP major-chest checks independently of native map ownership for area maps (bits 1..9), while bit 0 (tutorial world map chest) also preserves native world-map unlock. |
| 0x2C   | 0x0203B02C | 4B | vitality_chest_flags  | u32  | ROM → Client | Bits set when a native vitality big chest is opened; bits 0..3 map to the four vitality chest room IDs (Carrot Castle Room 23, Olive Ocean Room 21, Radish Ruins Room 04, Candy Constellation Room 08). |
| 0x30   | 0x0203B030 | 4B | sound_player_chest_flags | u32 | ROM → Client | Bits set when the native Sound Player chest is opened; bit 0 maps to `SOUND_PLAYER_CHEST`. Native Sound Player unlock is intentionally deferred until AP item receipt. |
| 0x34   | 0x0203B034 | 4B | hook_heartbeat        | u32  | ROM → Client | Increments once on every AP main hook entry. Diagnostic signal for hook liveness. |
| 0x38   | 0x0203B038 | 4B | delivered_shard_bitfield | u32 | ROM → Client | Bits 0–7 represent shard ownership authority. On mailbox initialization (`mailbox_init_cookie` absent/mismatched), `ap_poll_mailbox_c()` seeds this from current native shard save state; after init, shard delivery in `ap_apply_item()` sets additional bits. Never set by boss-defeat hook. Used by scrub logic (Issue #478 / #505) to clamp `KIRBY_SHARD_FLAGS` to AP-owned bits. |
| 0x3C   | 0x0203B03C | 4B | shard_scrub_delay_frames | u32 | ROM internal | Countdown timer (frames). Set to 600 by boss-defeat hook while temporary native shard state is visible during post-boss cutscene. |
| 0x40   | 0x0203B040 | 4B | mailbox_init_cookie | u32 | ROM internal | Initialization cookie (`0x4B41504D`). If absent/mismatched, payload seeds `delivered_shard_bitfield` from native shard state, clears scrub delay + boss-defeat flags + boss temp shard mask, and stores the cookie to prevent stale EWRAM transport values from triggering scrub writes. |
| 0x44   | 0x0203B044 | 4B | boss_temp_shard_bitfield | u32 | ROM internal | Bits 0-7 track shard bits temporarily written by boss-defeat hook for cutscene safety. On gameplay resume, payload scrubs only `boss_temp_shard_bitfield & ~delivered_shard_bitfield`, then clears this mask. |
| 0x48   | 0x0203B048 | 4B | delivered_vitality_item_bits | u32 | Client ↔ ROM | Bits 0..3 identify unique Vitality items. Bit 31 is client-owned and marks a cursor using the starting-inventory-prefixed history. Other bits are reserved. Payload initialization clears the whole word; native Vitality counting uses only bits 0..3. |
| 0x4C   | 0x0203B04C | 4B | hub_switch_flags | u32 | ROM → Client | Bits 0–14 latch when the corresponding big switch is hit. For mapped doors, the unlock hook reports the AP switch check and calls the game's transition-completion function without granting the native connection. `NO_UNLOCK` and unknown indices keep their selected native callback. The Big Switch initializer masks an AP-owned world-props entry to zero until that physical switch has been collected, so item ownership does not remove its check object. Native unlocks never imply physical switch checks. AP bit order: Peppermint West, RR East, RR South, Cabbage Center, RR West, Carrot, RR North, Mustard, Cabbage West, Radish, Peppermint East, Moonlight, Cabbage East, Olive, Candy. Mapping source of truth is `data/hub_switch_contract.json`; payload consumes generated `kirby_ap_payload/generated_hub_switch_worldmap_cases.inc`. Payload ignores `WORLDMAP_NO_UNLOCK` (0), preventing false Peppermint West check sends from non-unlock dispatches (Issue #750). Rainbow Route North is bit 6; bit 15 is not a switch. |
| 0x50   | 0x0203B050 | 4B | starting_kirby_color_id | u32 | ROM ← Client | Live recovery copy of the resolved starting color (`0..64` in catalog 4). The generated ROM carries versioned color/mode configuration at `0x15F694`. The payload resolves random-per-room > owned saved paint choice > static AP color > Pink. Runtime application refreshes OBJ and HUD BG bank 15 together when the gameplay HUD is safe. |
| 0x54   | 0x0203B054 | 4B | one_hit_mode_runtime | u32 | ROM ← Client | Health Down Trap suppression: the client writes `1` when resolved minimum health is 1, otherwise `0`. This word does not select health bounds. Initialized to `0xFFFFFFFF` by payload on cold boot; overwritten by the Python client each connection. |
| 0x58   | 0x0203B058 | 4B | no_extra_lives_runtime | u32 | ROM ← Client | Challenge-mode runtime config: no-extra-lives flag (`0`=off, `1`=on). Initialized to `0xFFFFFFFF` by payload on cold boot; overwritten by the Python client each connection. |
| 0x5C   | 0x0203B05C | 4B | ability_reroll_source_kind_runtime | u32 | ROM → Client | Source-pointer classifier for the **most recent** ability telemetry event: `0` unknown/unspecified, `1` r5 looked like an `Object2*` in EWRAM and source type was sampled at `+0x82`, `2` r5 was null, `3` r5 was non-null but outside EWRAM, `4` ability statue event (`ability_star`) using `ability_reroll_source_addr_runtime` as the native statue ability ID (`0..31`) instead of a ROM source-table address. Helps distinguish swallow-source events from helper/statue call paths. |
| 0x60   | 0x0203B060 | 4B | ability_reroll_callsite_pc_runtime | u32 | ROM → Client | Return-site discriminator for the **most recent** reroll event. Payload records caller PC derived from `lr` (`(lr & ~1) - 4`) so telemetry can distinguish call families that route into the same ability transition function. |
| 0x64   | 0x0203B064 | 4B | ability_randomization_mode_runtime | u32 | ROM ← Client | Enemy copy-ability randomization mode (`0`=off, `1`=shuffled, `2`=completely_random). Written once per connection by the Python client from `slot_data`. |
| 0x68   | 0x0203B068 | 4B | ability_randomization_seed_lo_runtime | u32 | ROM ← Client | Low 32 bits of the 64-bit seed used for per-swallow completely-random rerolls. |
| 0x6C   | 0x0203B06C | 4B | ability_randomization_seed_hi_runtime | u32 | ROM ← Client | High 32 bits of the 64-bit seed used for per-swallow completely-random rerolls. |
| 0x70   | 0x0203B070 | 4B | ability_randomization_no_ability_weight_runtime | u32 | ROM ← Client | 0–100 weight for no-ability outcomes in completely-random reroll mode. |
| 0x74   | 0x0203B074 | 4B | ability_randomization_allowed_mask_runtime | u32 | ROM ← Client | Bitmask of allowed ability IDs (bit N = ability ID N, bits 1–31). |
| 0x78   | 0x0203B078 | 4B | ability_randomization_rng_state_runtime | u32 | ROM internal | Running xorshift RNG state for per-swallow completely-random rerolls. Reset to 0 by the client when config changes to force a deterministic reseed. |
| 0x7C   | 0x0203B07C | 4B | ability_reroll_event_counter_runtime | u32 | ROM → Client | Incremented by the payload each time an ability telemetry event fires (enemy-swallow rerolls plus statue ability-grant events). Client polls for rises in this counter to detect that one or more events occurred since the previous poll. |
| 0x80   | 0x0203B080 | 4B | ability_reroll_source_addr_runtime | u32 | ROM → Client | Source identifier for the **most recent** ability telemetry event only. Normally this is the ROM address of the enemy/source-table byte; for source kind `4` (`ABILITY_STATUE`) this instead stores the native statue ability ID (`0..31`). This is a single-slot mailbox field; if multiple events happen between polls, earlier values are overwritten. |
| 0x84   | 0x0203B084 | 4B | ability_reroll_ability_id_runtime | u32 | ROM → Client | Final ability ID selected/applied for the **most recent** ability telemetry event only. Pairs with `ability_reroll_source_addr_runtime` as a best-effort snapshot; if multiple events happen between polls, intermediate values are overwritten. The client logs how many events were missed when `ability_reroll_event_counter_runtime` advances by more than 1. |
| 0x88   | 0x0203B088 | 4B | ability_reroll_kirby_index_runtime | u32 | ROM → Client | Current player/Kirby slot index (`0..3`) for the **most recent** ability telemetry event. The payload writes the active player index directly to this field and initializes it to `0`. |
| 0x8C   | 0x0203B08C | 4B | minor_chest_event_counter | u32 | ROM → Client | Monotonic counter for exact small-chest collection events. Increments every time the native small-chest collect call fires. |
| 0x90   | 0x0203B090 | 32B | minor_chest_event_ring | u32[8] | ROM → Client | Ring buffer of exact small-chest source pointers. Slot `N = event_counter & 7` stores the live chest object's source pointer from `object+0xB0`; the client matches it against one verified ROM file offset for each active physical minor-chest check. |
| 0xB0   | 0x0203B0B0 | 4B | ability_gate_mask_runtime | u32 | ROM ← Client | Bitmask of ability IDs that are currently configured as gateable (`safe_to_gate`) in `abilities.json`. |
| 0xB4   | 0x0203B0B4 | 4B | ability_unlock_mask_runtime | u32 | ROM ← Client and ROM internal | Bitmask of ability IDs currently unlocked by AP ability items. Client sync writes canonical state; payload also sets bits when ability unlock AP items are applied to preserve runtime continuity. |
| 0xB8   | 0x0203B0B8 | 4B | starting_kirby_color_applied | u32 | ROM internal | EWRAM latch (0 pending, 1 applied, `0x43535441` only during synchronous native scene construction before the HUD exists). Set after both the player-one OBJ and HUD BG palettes are refreshed. Cleared by mailbox initialization, gameplay startup, a treasure-menu confirmation or a client room-color request. Unsafe HUD/menu/fade states defer without consuming it. This replaces an invalid mutable C static that would otherwise be linked into ROM-backed payload memory. |
| 0xBC   | 0x0203B0BC | 4B | lever_activation_flags | u32 | ROM ↔ Client | Bits 0–3 latch physical activation of the Moonlight Mansion Room 11, Olive Ocean Room 13, Carrot Castle Room 05, and Radish Ruins Room 12 levers respectively. The chest-collection hook recognizes four exact reward-0x63 lever sources; their delayed popup counter grants are suppressed. This transport is the physical AP lever-location authority (Issues #859, #911, #912). The client also merges active, server-acknowledged checks from the current authenticated slot after reset; writes guard the old latch, initialized mailbox cookie and ROM auth token (Issue #949). |
| 0xC0   | 0x0203B0C0 | 4B | area_key_bitfield_runtime | u32 | ROM ← Client and ROM internal | Client Area Key mirror. Bits `1..9` map directly to AP areas. New Area Keys-on seeds initialize Rainbow Route bit 1 from the ROM token before the client connects; delivery of precollected item `3860056` also sets it. Areas 2–9 use the seed-authenticated save ledger, not this mirror, for gate authority. |
| 0xC4   | 0x0203B0C4 | 4B | transition_event_counter_runtime | u32 | ROM → Client | Monotonic sequence for transition-attempt telemetry. Each event records source/destination rooms, native method code, allow/deny result, and decision reason. |
| 0xC8   | 0x0203B0C8 | 96B | transition_event_ring_runtime | 3×u32[8] | ROM → Client | Eight-slot sequence-tagged ring. Slot `N = sequence & 7` stores sequence, packed source/destination room IDs, and method/decision/reason flags. Method codes: `0` unknown/scripted, `1` Warp Star, `2` cannon, `3` wind chute, `5` door/special transition. The client logs all available attempts to the file and reports overwritten records. |
| 0x130  | 0x0203B130 | 4B | transition_event_telemetry_cookie_runtime | u32 | ROM → Client | `0x54524E31` (`TRN1`) marks a ROM with the transition telemetry ABI. The client ignores the ring until this cookie is present, avoiding garbage reads from older ROM builds. |
| 0x134  | 0x0203B134 | 4B | hub_connection_item_mask | u32 | Client → ROM | Complete ReceivedItems mask for WorldMapDoor enum indices 1–15 (bit N = door N). The mask corroborates an offered Hub item; it cannot grant or revoke native ownership on its own. `0xFFFFFFFF` means the client has not synchronized ownership yet. |
| 0x138  | 0x0203B138 | 4B | hub_switch_init_state_scratch | u32 | ROM internal | Zero-valued scratch WorldProps entry returned during Big Switch initialization when AP owns its connection item but the matching physical switch check is not complete. This keeps AP-owned route state separate from switch-check object visibility. |

**Total: 316-byte span (0x0203B000 - 0x0203B13B)**

#### Area Key transition runtime contract (Issue #42)

The generated ROM stores immutable Area Keys flags at file offset `0x15F688`. Under `0x414B0100` base version 1, bit 0 enables Area Keys, bit 1 selects the Random Starting Mirror, bit 2 enables Rainbow Route area-mirror gating and its guaranteed starting ownership, and bit 3 (`0x08`) enables combined Area Keys + Areas 2–9 Hub Connections. New enabled seeds write `0x414B0105` (or `0x414B0107` with Random Starting Mirror, and `0x414B010D` / `0x414B010F` when combined mode is also active); legacy seeds without bit 2 retain the old unlocked Rainbow return. Receiving Area Key 2–9 with bit 3 active persists both its Area Key bit and all associated Areas 2–9 Hub Connection progress bits via `ap_progress_receive_mask`. Missing or invalid words preserve the historical Areas 2–9 gating policy. With Area Keys off, the shared Area Key predicate is bypassed before connection and across native saves/resets; no key is granted and Hub, lever, ability and Dimension Mirror gates are unchanged. The client ignores stale key bits when disabled and suppresses missing-key overlays. Gates for Areas 2–9 use durable save ownership, not the client runtime mirror. Rainbow Route is precollected, so its usable ownership begins at ROM boot and does not require an earned-item save entry. Telemetry reason 6 means Area Keys disabled.

Newly generated ROMs also store an immutable enemy-source eligibility config at file offset `0x100FFDC` (runtime address `0x0900FFDC`). Its 36 bytes contain little-endian version marker `0x41534501` followed by eight 32-bit words, one bit per native Object2 type. The generator uses the same source inclusion policy as static enemy-table patching. In Completely Random mode, verified ordinary-swallow sources reroll only when their bit is set; excluded sources preserve their native grant before independent ability gating. Ability stars and unverified callers retain their previous behavior. The base-patch marker `0x41534500` and absent/unknown versions preserve legacy source behavior. New patch procedures validate the base marker before writing tokens. The linker reserves these bytes inside the existing 64 KiB ROM extension; this adds no RAM mailbox or save field.

The payload derives both endpoints from native room IDs and reads each room's native area byte from `gUnk_08D6CD0C[room_id]->unk46`. A transition is Area-Key-gated only when the source and destination areas differ and the destination native area is `1..8`, which maps to AP Area Key bits `2..9`. With bit 2 enabled, the explicitly enumerated return mirrors into Rainbow Route (native area `0`) also check its precollected key. Other Rainbow returns, Tutorial (`9`), Dimension Mirror (`10`), same-area transitions, and invalid/unknown room metadata preserve native behavior. This destination-based rule means `Area A → Area B` requires Area B's key while the reverse edge requires Area A's key.

Functional denial occurs before native transition state mutates on the patched automatic special-tile, button-entry, explicit/AI, warp-star, cannon-boarding, and Unknown 83 transport paths described above. The cannon guard replaces the four native eligibility calls before passenger bits are set. The Unknown 83 callback reproduces its observed room/spawn pending writes only after the shared destination-key predicate allows them; it is labeled `unknown/scripted` because its native object name does not establish a more precise method. The ROM emits attempts to an eight-entry telemetry ring; the client records source/destination, method, decision, and reason in its file log. Identical collision polls are debounced for 30 frames. Warp Stars and cannons have precise method labels; generic door and scripted transitions are labeled `door/special transition` or `unknown/scripted` when their origin cannot be distinguished safely. The client requires the current Area Key slot-data contract before gameplay and the telemetry cookie before polling the ring. Some scripted/follower paths remain outside these hooks and must not be treated as audited runtime coverage. The patch builder validates all 263 `rooms.json` `doorsIdx` area assignments against the retail native room metadata, requires the exact retail automatic-guard bytes and exact visual/button/explicit/warp-star/cannon callsite counts plus the original Unknown 83 callback pointer, and aborts rather than emitting a mismatched or partially gated ROM when any contract drifts.

Wind chute admission resolves the four verified `(source, chute, spawn)` tuples to the room at the end of the entered lane: `743→180 (5,3)` checks Olive (`824`), `824→180 (12,49)` checks Moonlight (`743`), `170→181 (5,3)` checks Radish (`619`), and `619→181 (12,49)` checks Carrot (`170`). Permission and telemetry use that endpoint; native execution retains the original chute destination and spawn. This denies entry before forced motion, while the eventual automatic exit retains its destination gate. Cannon objects may reside in IWRAM or EWRAM; both validated ranges use the destination predicate before native boarding. All four currently inventoried retail cannon jumps remain same-area and require no new key.

Visual state is independent of functional denial. Calls to native `sub_08002BA8` are wrapped only to report the Area Key predicate for keyed inter-area edges; all other queries return the native visited-door result. Consequently keyed mirrors remain instantiated and use the door object's existing visible inactive/active variants (including `0x294` variants `0xA`/`9` for boarded area doors and `3`/`2` for regular mirrors). Sprite hiding and the former runtime-only `doorsIdx` warp blacklist are not part of this contract.

#### Item Sanity runtime contract (Issue #382)

- **ROM slots (`rom_profiles/*.json`):**
  - `ground_item_source_table` (`0x0900C9C0`, 742 bytes): 371 sorted `uint16_t` 4-byte word offsets relative to `KIRBY_GROUND_ITEM_SOURCE_BASE` mapping each static ground/floating pickup (`OBJ_SMALL_FOOD`..`OBJ_INVINCIBLE_CANDY`, types `0x5E`..`0x64`, `subtype2 == 0`, excluding rooms `{804, 911, 913, 915, 951}`) to its bit index `0..370` (Location ID `3962000 + bit_index`).
  - `item_sanity_hook_info` (`0x0900EE78`, 8 bytes): `"AIB1"` magic + patched-in `orig_create_bonus` Thumb pointer from `gSpawnFuncTable1[0x5E..0x64]`.
  - `item_sanity_config` (`0x0900EE80`, 384 bytes): `"AIS1"` magic, `u8 enabled`, `u8 reserved`, `u16 count (371)`, `u8 variants[371]` (`RewardArt` enum per bit), `u8 pad[5]`. Base patches leave `enabled = 0` and all variants `0`.
- **EWRAM transport (`ground_item_state` @ `0x0203B490`, 112 bytes):**
  - `+0x00` `u32 magic` (`0x31494741` / `"AGI1"`), `+0x04` `u32 event_nonce` (ROM → Client), `+0x08` `u32 sync_nonce` (Client → ROM), `+0x0C` `u32 native_idle_fn` (ROM internal), `+0x10` `u32 collected_bits[12]` (48 B, ROM → Client), `+0x40` `u32 synced_bits[12]` (48 B, Client → ROM).
  - Uncollected static items display AP reward art and suppress their native consumable effect on first pickup while setting their `collected_bits` bit and incrementing `event_nonce`. Once collected (in `collected_bits` or server-reconciled `synced_bits`), subsequent spawns render and behave as vanilla consumables.

### Native Game State (Referenced by AP; some fields are client-reconciled)

| Addr     | Size | Name                    | Description |
|----------|------|-------------------------|-----------|
| 0x02038970 | 1B | KIRBY_SHARD_FLAGS       | Native mirror shard bitfield (bits 0-7) |
| 0x0203897C | 4B | big_chest_bitfield_native | gTreasures.bigChestField; bit N = area ID N (enum AreaId): bit 1=Rainbow Route, 2=Moonlight Mansion, 3=Cabbage Cavern, 4=Mustard Mountain, 5=Carrot Castle, 6=Olive Ocean, 7=Peppermint Palace, 8=Radish Ruins, 9=Candy Constellation. This is the native map-ownership field. AP major-chest checks use `major_chest_flags` in the transport block, and the BizHawk client may reassert AP-owned map bits here from `start_with_all_maps` plus confirmed delivered map items to recover from reconnect/save-state drift. |
| 0x02038960 - 0x0203896F | 16B | other_chest_flags_native | Native small-chest/switch persistence block (128 chest bits). Small-chest bits are preserved by the payload but are not used to identify AP minor-chest checks because their mapping can be shared. |
| 0x02038962 / 0x02038968 / 0x02038969 | 1B each | lever_*_flag_native | Native lever-controlled wall state. The four Lever Wall AP items set these bits using chest/state IDs 18 (Moonlight), 65 (Olive), 77 (Carrot), and 74 (Radish). Physical lever activation no longer sets these bits directly; AP lever locations use `lever_activation_flags` instead (Issue #859). |
| 0x02028C14+ |  -  | Boss/Mirror table       | Native location flags (TBD - not yet mapped). The BizHawk client may probe rising edges here for diagnostics, but boss-defeat AP checks are transport-authoritative via `boss_defeat_flags`. |
| 0x02028C50 | 8B | `world_props_miniboss_flags` (`WORLD[16..17]`) | Seed-authenticated optional mini-boss defeat bitfield (`bits 0..31` in word 16, `bits 32..33` + `0x4D420000 \| (slot << 8)` tag in word 17) |
| 0x02028CA0 | 576B | gVisitedDoors (`room_visit_flags_native`) | Native room-visit array (`u16[0x120]`); bit 15 marks visited state by `doorsIdx` |
| 0x02023B28 | 2B | current_room_native | Current native room ID (`gCurLevelInfo[0].currentRoom`) used for room-entry diagnostics |
| 0x0203AD2C | 4B | AI_KIRBY_STATE          | Runtime phase classifier (Issue #56 gameplay gate) |
| 0x0203AD10 | 4B | DEMO_PLAYBACK_FLAGS     | Native title-demo discriminator (`demo_playback_flags_native`; bit `0x10` indicates title-screen demo playback) |
| 0x0203ADE0 | 2B | KIRBY_SELECTED_COLOR    | Native signed 16-bit `gUnk_0203ADE0` selected-color state. `sub_08123FD4` copies its low byte into the player color table before starting single-player gameplay. |
| 0x02020FBF | 1B | KIRBY_PLAYER_1_COLOR     | `gKirbys[0].color` (`struct Kirby` offset `0xDF`). Changing this field does not update the already-loaded OBJ palette; the payload calls `sub_0803E558(0)` after writing it. |
| 0x02020FE0 | 1B | KIRBY_HP                | Kirby HP (`s8`) used for DeathLink runtime receive/apply and local death transition detection |
| 0x02020FE1 | 1B | KIRBY_MAX_HP            | Kirby max HP (`s8`) used for health-range enforcement (player 0 struct) |
| 0x02020FE2 | 1B | KIRBY_LIVES             | Native extra-life counter (`u8`) used for `no_extra_lives` enforcement |
| 0x02038980 | 2B | KIRBY_VITALITY_COUNTER  | Native vitality counter (`u16`); incremented by ROM payload on Vitality Counter item delivery and clamped to 4 (the shipped AP vitality item count) to prevent reset/replay over-grants; read by health-range enforcement |

## Item ID Ranges

KirbyAM item IDs start at **BASE_OFFSET = 3860000**. The authoritative catalog is [`data/items.json`](data/items.json).

| Item Type         | ID Range | Description |
|-------------------|----------|-------------|
| 1_UP              | 3860001  | Single extra life |
| SHARD_1 .. SHARD_8 | 3860002 - 3860009 | Mirror shards (8 items) |
| MAP_MUSTARD_MOUNTAIN .. MAP_RADISH_RUINS | 3860010 - 3860017 | Useful map rewards |
| VITALITY_COUNTER_1 .. VITALITY_COUNTER_4 | 3860018 - 3860021 | Original unique vitality rewards |
| VITALITY_COUNTER_5 .. VITALITY_COUNTER_9 | 3860224 - 3860228 | Additional format-2 unique vitality rewards |
| MAP_RAINBOW_ROUTE | 3860024 | Useful map reward |
| SOUND_PLAYER      | 3860025 | Useful unlock reward (applies native Sound Player unlock on receipt) |
| SMALL_FOOD, BATTERY, MAX_TOMATO, INVINCIBILITY_CANDY | 3860026 - 3860029 | Filler consumable rewards |
| ENERGY_DRINK, HUNK_OF_MEAT | 3860030 - 3860031 | Filler consumable health rewards |
| TRAP_HEALTH_DOWN | 3860032 | Trap item: reduces Kirby's current HP by 2 |
| TRAP_LIFE_DOWN | 3860033 | Trap item: removes one extra life if any remain |
| TRAP_BOMB | 3860034 | Trap item: sets Kirby's current HP to 0 |
| TRAP_BATTERY_DRAIN | 3860035 | Trap item: empties the cell phone battery to 0 |
| TRAP_LIFE_WIPEOUT | 3860036 | Trap item: sets Kirby's lives count to 0 |
| LEVER_WALL_MOONLIGHT_MANSION_2_11 .. LEVER_WALL_RADISH_RUINS_8_12 | 3860037 - 3860040 | Progression items that independently set the four native lever-controlled wall bits (Issue #859) |
| AREA_KEY_1 | 3860056 | Rainbow Route key (bit 1); included once in starting inventory, not a randomized award. Gates the directed area mirrors into Rainbow Route, not boss or Goal Game return stars. |
| AREA_KEY_2 .. AREA_KEY_9 | 3860041 - 3860048 | Progression items that unlock inter-area mirror destinations for Moonlight Mansion through Candy Constellation (bits `2..9` in `area_key_bitfield_runtime`) |
| HUB_CONNECTION_RAINBOW_ROUTE_EAST .. HUB_CONNECTION_CANDY_CONSTELLATION | 3860401 - 3860415 | Progression items mapped in `WorldMapDoor` enum order; IDs `BASE_OFFSET + 400 + door_index` for native door indices 1..15 |
| ABILITY_UNLOCK_* | 3860101 - 3860125 | Explicit ability items in `data/items.json`, preserving `BASE_OFFSET + 100 + runtime_ability_id`: 21 gateable unlocks and four guaranteed starting abilities. `Normal`, `Master`, and `Wait` have no AP item. |
| SPRAY_PAINT_01 .. SPRAY_PAINT_14 | 3860200 - 3860213 | Unique useful collection items; OR native Spray Paint ownership bits 0..13 |
| MUSIC_SHEET_01 .. MUSIC_SHEET_10 | 3860214 - 3860223 | Unique useful collection items; OR native Music Player/Sheets bits 1..10, leaving bit 0 unchanged |
| TRAP_HUB_TELEPORT | 3860300 | Native warp-star return with receipt deferral |
| TRAP_SLEEP | 3860301 | Native Sleep transition with receipt deferral |
| TRAP_RANDOM_TELEPORT | 3860302 | Teleport to an eligible Hub mirror, with receipt deferral |
| TRAP_AMNESIA | 3860303 | Strips current Copy Ability (no star) and blocks learning/transforming into copy abilities for 20s (stacking up to 60s), with receipt deferral |
| HUB_CONNECTION_STARTING_MIRROR | 3860416 | Starting Mirror connection, separate from native door indices 1–15 |
| COPY_ABILITY_ROOM_ACCESS | 3860500 | Copy Ability Room access |
| *Retired Phone a Friend* | 3860501 | Reserved ID; replaced by `PROGRESSIVE_CELL_BATTERY` (`3860502`, 3 copies) |
| PROGRESSIVE_CELL_BATTERY | 3860502 | Progressive cell phone battery (`3` copies; copy 1 unlocks Phone a Friend + 1 bar, copies 2–3 raise max capacity to `2`–`3`) |
| *Retired Hub draft* | 3860049 - 3860055 | Not current item IDs. Draft IDs 3860041–3860048 are now used for Area Keys, distinguished by the slot protocol. |

Check [`data/item_id_reservations.json`](data/item_id_reservations.json) and validate candidate catalogs before assigning new IDs.

Hub Connection item gates are declared on area-region exits in `data/regions/areas.json` using the `{"item": "<item label>"}` requirement. The watcher waits until the current connection's item history is known before writing the full door ownership mask or polling checks/delivering items. On a standard Archipelago server, a non-empty history is replayed as `ReceivedItems` index zero in the `Connected` websocket batch; if the batch contains no such packet, the client treats the history as empty after that batch has drained. An explicit index-zero packet remains authoritative, including if it is empty. A reconnect clears the payload mask to the unknown sentinel until the new connection's batch is processed, and clears stale `items_received` state if the batch confirms empty. That completed history also allows Vitality reconciliation to repair a stale save when the current slot has no delivered upgrades. The payload acknowledges each new item only after a successful native save, then projects durable ownership into native door words. It does not infer a switch check from item-granted state. Runtime behavior has code and regression coverage. See the dated integration evidence for the distinction between historical and refreshed-build emulator acceptance.

#### Durable Area Keys and Hub Connections (issue #1123)

WORLD word 21 (`0x02028C64`) stores tag `0xA8000000`, native file number
(bits 24–25, zero-based), Area Key bits 0–7 for areas 2–9, and Hub item bits
8–22 for native WorldMapDoor indices 1–15. The record shares the existing
four-word ROM auth token and record validation in WORLD words 22–26.

#### Progressive Cell Battery contract (issue #1147)

Always enabled in every v1.1+ seed (`battery_capacity_config` extension slot at
`0x0901F000`, 16 bytes: `"APBAT02\0"`, `u32 enabled = 1`, `u32 reserved`),
replacing the single `Phone a Friend` (`3860501`) item with three copies of
`Progressive Cell Battery` (`3860502`):
- **0 copies owned:** Phone a Friend is locked and battery capacity outside the
  tutorial rooms (`803..805`) is `0` charges (tutorial rooms temporarily retain
  vanilla 3-charge tutorial behavior and drop back to `0` on entering Central
  Circle).
- **1 copy owned:** Unlocks Phone a Friend (`RECORD[4] & 2`) and sets maximum
  cell phone battery capacity to `1`.
- **2–3 copies owned:** Raises maximum cell phone battery capacity to `2` then
  `3` charges and grants `+1` charge per gained copy up to the new cap.

Persisted ownership count (`0..3`) lives in WORLD word 19 (`0x02028C5C`) as
`0x42430000 | (slot << 8) | count`, saved atomically with `RECORD[4] |= 2`
upon reaching `>= 1` (with rollback on `NATIVE_SAVE` failure and reset on
foreign/cleared files). `ApPhoneContext.owned` exposes `0..3` so both client
ownership sync and EnergyLink / `/battery` enforce the exact active ceiling.
Session replay counter `AP_BATTERY_SESSION_UPGRADES` at EWRAM `0x0203B1C8`
prevents reconnect replays from double-counting already persisted items, while
AI CPU Kirbys remain vanilla (`0..3`).
Native WORLD sections, sizes, duplicate offsets and checksum remain unchanged;
physical Big Switch/lever records (words 27–31) are independent.

#### Ability Decay runtime contract (issue #410)

The immutable `ability_decay_config` extension slot (`0x0901F500`, 16 bytes:
`"APAD01\0\0"`, `u8 mode`, `u8 reserved`, `u16 timer_seconds`,
`u16 transition_limit`, `u16 pad`) defaults to `mode = 0` (`off`) across all
regional base patches so vanilla seeds incur zero behavior change. When `mode`
is `1` (`timer`, `10..300` seconds × 60 fps) or `2` (`transitions`, `1..20` room
transitions), live telemetry resides at EWRAM `ability_decay_state`
(`0x0203B500`, 40 bytes, magic `0x31444141` / `"AAD1"`), resetting whenever
Kirby swaps abilities, clears to Normal, reloads a save epoch, or dies. Pauses,
title/demo frames, and room transitions freeze the timer; `Sleep` and `Master`
in the Dark Mind finale (`rooms 909..919`) are exempt, and Mini tunnel clearance
/ non-neutral attack states defer stripping via `pending_strip` until safe.
Stripping calls retail HUD/sprite cleanup (`0x08035E28`, `0x08034C9C`,
`0x08035E40`, `0x0806F260`, `0x0806EFF8`, `0x0803E558`) directly with no star
spawn, updating `decay_event_counter` for client OSD countdown and reason notices.

#### Amnesia Trap runtime contract (issue #1209)

The fixed ROM capability marker `amnesia_info` (`0x0901F510`, 4 bytes `"APA1"`)
must match before the client reserves a transient receipt for `TRAP_AMNESIA`
(`3860303`). When delivered safely (deferring during Sleep, Mini tunnels,
Dark Mind finale `rooms 909..919`, paused/cutscene/transition/attack states),
`ap_trap_amnesia()` strips any active Copy Ability via
`ap_strip_kirby_ability()` (without spawning a re-inhalable star) or flashes
the empty HUD ability box + drop SFX when Normal, and activates 1,200 frames
(20s, stacking up to 3,600 frames / 60s) of ability-learning lock at EWRAM
`amnesia_state` (`0x0203B540`, 32 bytes, magic `0x414D4E31` / `"AMN1"`). While
active, `ap_amnesia_filter_ability()` intercepts enemy swallows, dropped ability
stars, direct Copy Ability statues, and ability roulette commits for P1 human
Kirby—returning `Normal` without mutating `ability_unlock_mask_runtime`—while
leaving CPU Kirbys and `Master` (`26`) in Dark Mind untouched. Pauses and
transitions freeze the countdown; death, entering Dark Mind, session/epoch reset,
or timer expiry clear Amnesia cleanly and drive client OSD notices.

#### Skip to Dark Mind Eye Phase runtime contract (issue #585)

The fixed ROM configuration slot `dark_mind_eye_skip_config` (`0x0901F530`, 4
bytes) defaults to `0x444D4500` (`"\\x00EMD"`, disabled) and is patched to
`0x444D4501` (`"\\x01EMD"`, enabled) when `skip_to_dark_mind_eye` is true.
When enabled, `ap_on_warp_star_transition()` intercepts only boarding Central
Circle's Dimension Mirror Warp Star (`source_room == 801`, `destination_room ==
909`), updating `destination_room` and the live Warp Star object's destination
room (`+0xBE`) and spawn coordinates (`+0xC0`, `+0xC2`) directly to Dark Mind
Eye Phase (`room 918`, verified multi-region default spawn `(4, 4)`). Entering
the Shooter Finale (`room 919`) on an active Adventure epoch backfills native
`gVisitedDoors` bits for the eight bypassed Dimension Mirror rooms (`909..916`).

#### Optional Mini-Boss Defeat Checks runtime contract (issue #1149)

The fixed ROM configuration slot `miniboss_config` (`0x0901F540`, 4 bytes) defaults
to `0x4D423100` (`"\\x001BM"`, disabled) across all regional base patches and is
patched to `0x4D423101` (`"\\x011BM"`, enabled) when `miniboss_checks` is true.
Both native callers of `miniboss_defeat(void *obj)` (US `0x0809D060`, EU
`0x0809D0A8`, JP-Rev1 `0x0809CFD8` — combat HP <= 0 and pit-fall KO) route
through `ap_on_miniboss_defeat()`, which calls the native handler and (when
enabled on an active single-player Adventure epoch) validates `obj[0x82]` in
`0x38..0x3F`, `obj->room == gKirbys[0].room`, `tmpl->state_bank == 0`,
`tmpl->state_bit != 31`, and exact `(native_room, state_bit)` match against
the 34-entry manifest (`AP_REWARD_MINIBOSS = 5`, location IDs `3960800..3960833`,
splitting `nr=210` `state_bit` 10 vs 13). On first defeat, bits `0..31` are
persisted in `WORLD[16]` (`0x02028C50`) and bits `32..33` + tag
`0x4D420000 | (slot << 8)` in `WORLD[17]` (`0x02028C54`) via `NATIVE_SAVE`.

Only an active native single-player Adventure context can grant ownership.
The connected client fences an offer against the current ROM authentication
and native file epoch. The native code cancels any pending offer when the
file loads or clears without asserting a receipt. It writes a new bit via
native WORLD serialization before clearing the receipt flag and incrementing
the counter; an unsuccessful write does not acknowledge or leave the bit
in RAM. Replayed, already-owned items do not write again.

Without an emulator restart, the transport cursor can carry across a native
file switch. Before offering another receipt, the client checks only
journal-confirmed Area Keys and Hub Connections whose exact authenticated
receipt occurs before that cursor. It sends missing bits through the dedicated
mask/epoch request at `0x0203B1F0`, fenced by ROM token and Adventure file
epoch. The native hook drops stale requests and saves accepted bits in the
active Adventure file before projecting Hub mirrors. This recovery never
acknowledges an ordinary receipt, changes its cursor/counter, replays
consumables, or sends another item notification.

On file load, Hub mirror words 1–15 are rebuilt from the authenticated record,
including clearing stale native bits. A legacy/foreign record, another file's
record, or a history-only mask grants nothing. Previously earned items from
before this layout require delivery while connected, rather than trusting raw
native door words. Area Keys remain required on the same edges when enabled;
unkeyed routes, physical switch checks and Copy Ability Room/Phone ownership
are not granted by this record. A ROM receipt ACK means the native save routine
succeeded; physical storage and emulator battery-flush policy remain outside
the protocol.

### Current filler effect contract

Current shipped filler generation uses a weighted active filler pool.
Configured whole-number weights (sum = 100):

| Item | Weight |
|------|--------|
| `Cell Phone Battery` | 25 |
| `Energy Drink` | 17 |
| `1-Up` | 15 |
| `Max Tomato` | 15 |
| `Small Food` | 14 |
| `Hunk of Meat` | 9 |
| `Invincibility Candy` | 5 |

When one-hit/no-extra-lives filters remove filler labels from the active pool,
generation preserves these relative weights across the remaining labels.

| Item | Effect |
|------|--------|
| `1-Up` | Grants 1 life, saturating at 255 |
| `Small Food` | If Kirby is alive (`hp > 0`), normalizes `hp > max_hp` down to `max_hp` and then increments active Kirby HP by 1, capped at `max_hp`; no effect for `hp <= 0` |
| `Energy Drink` | If Kirby is alive (`hp > 0`), normalizes `hp > max_hp` down to `max_hp` and then increments active Kirby HP by 2, capped at `max_hp`; no effect for `hp <= 0` |
| `Hunk of Meat` | If Kirby is alive (`hp > 0`), normalizes `hp > max_hp` down to `max_hp` and then increments active Kirby HP by 3, capped at `max_hp`; no effect for `hp <= 0` |
| `Cell Phone Battery` | Adds one live charge, including above three; defers without ACK at the checked uint32 limit or outside an authenticated live context |
| `Max Tomato` | Sets active Kirby HP to max HP if Kirby is alive (`hp > 0`); no effect for `hp <= 0` |
| `Invincibility Candy` | Applies the native invincibility state using the decomp-backed 1000-tick helper path |

### Current trap effect contract

Current shipped trap generation uses a weighted active trap pool.

| Item | Effect |
|------|--------|
| `Health Down Trap` | Reduces Kirby's current HP by 2, but never kills Kirby (minimum HP stays at 1) |
| `Life Down Trap` | Removes one extra life if any remain |
| `Bomb Trap` | Sets Kirby's current HP to 0 |
| `Battery Drain Trap` | Empties the cell phone battery to 0 |
| `Life Wipeout Trap` | Sets Kirby's lives count to 0 |

All trap items are sourced directly from `worlds/kirbyam/data/items.json` and are part of the active trap pool.

Seed-time trap pool filtering:
- When `no_extra_lives` is enabled, `Life Down Trap` and `Life Wipeout Trap` are removed from trap selection.
- When resolved `minimum_health` is 1, `Health Down Trap` is removed from trap selection.

## Location ID Ranges

All location IDs use **BASE_OFFSET + 100_000** as the auto-assignment start (= 3,960,000).

| Location Type | ID Range | Description |
|---------------|----------|-------------|
| GOAL_DARK_MIND | auto-assigned | Internal goal metadata entry for Dark Mind completion. Generation uses an addressless runtime event; the client sends `CLIENT_GOAL` when the selected goal’s requirements pass. |
| GOAL_ANY_AREA_BOSS | auto-assigned | Internal goal metadata entry for the "Defeat Any Area Boss" mode. When `require_dark_mind` is false, completion triggers on any acknowledged `BOSS_DEFEAT_1 .. BOSS_DEFEAT_8` check; when `require_dark_mind` is true, bosses keep their native Mirror Shards and completion requires defeating an area boss and then Dark Mind. |
| GOAL_100_PERCENT | 3960013 | Addressless 100% Game Completion event; exact native components plus 99 physical acknowledgements, with no Vitality ownership requirement. |
| GOAL_AREA_BOSS_COUNT | 3960012 | Internal metadata for "Defeat a Number of Area Bosses". Generation creates an addressless locked event in Rainbow Route. Completion requires `required_area_bosses` distinct area bosses (plus Dark Mind when `require_dark_mind` is true). |
| GOAL_GOAL_ROOM_COUNT | 3960014 | Internal metadata for "Clear a Number of Goal Rooms". Generation creates an addressless locked event in Rainbow Route. Completion requires `required_goal_rooms` distinct acknowledged `GOAL_GAME_*` checks. |
| GOAL_CONFIGURED_AREA_BOSS | auto-assigned | Internal goal metadata entry for the canonical "Defeat Area Boss" mode. Target is carried via `goal_configured_area_boss_key` (`BOSS_DEFEAT_1 .. BOSS_DEFEAT_8`), plus Dark Mind when `require_dark_mind` is true. |
| BOSS_DEFEAT_1 .. BOSS_DEFEAT_8 | auto-assigned | Area boss defeat locations (8 locations) |
| MAJOR_CHEST_CABBAGE_CAVERN | 3960200 | Cabbage Cavern big chest (bit 3, gTreasures.bigChestField) |
| MAJOR_CHEST_OLIVE_OCEAN | 3960201 | Olive Ocean big chest (bit 6, gTreasures.bigChestField) |
| MAJOR_CHEST_PEPPERMINT_PALACE | 3960202 | Peppermint Palace big chest (bit 7, gTreasures.bigChestField) |
| MAJOR_CHEST_RAINBOW_ROUTE | 3960203 | Rainbow Route big chest (bit 1, gTreasures.bigChestField) |
| MAJOR_CHEST_MOONLIGHT_MANSION | 3960204 | Moonlight Mansion big chest (bit 2, gTreasures.bigChestField) |
| MAJOR_CHEST_MUSTARD_MOUNTAIN | 3960205 | Mustard Mountain big chest (bit 4, gTreasures.bigChestField) |
| MAJOR_CHEST_CARROT_CASTLE | 3960206 | Carrot Castle big chest (bit 5, gTreasures.bigChestField) |
| MAJOR_CHEST_RADISH_RUINS | 3960207 | Radish Ruins big chest (bit 8, gTreasures.bigChestField) |
| MAJOR_CHEST_CANDY_CONSTELLATION | 3960208 | Candy Constellation big chest (bit 9, gTreasures.bigChestField) |
| MAJOR_CHEST_WORLD_MAP | 3960209 | Tutorial world map big chest (bit 0, gTreasures.bigChestField) |
| VITALITY_CHEST_CARROT_CASTLE | 3960300 | Carrot Castle Room 23 vitality big chest (transport vitality bit 0) |
| VITALITY_CHEST_OLIVE_OCEAN | 3960301 | Olive Ocean Room 21 vitality big chest (transport vitality bit 1) |
| VITALITY_CHEST_RADISH_RUINS | 3960302 | Radish Ruins Room 04 vitality big chest (transport vitality bit 2) |
| VITALITY_CHEST_CANDY_CONSTELLATION | 3960303 | Candy Constellation Room 08 vitality big chest (transport vitality bit 3) |
| SOUND_PLAYER_CHEST | 3960304 | Candy Constellation Sound Player chest (transport sound_player_chest bit 0) |
| HUB_SWITCH_* | 3960400 - 3960414 | Hub big-switch checks mapped to `hub_switch_flags` bits 0..14 (bit 0 = Peppermint West, bit 11 = Moonlight; others sequential) |
| LEVER_* | 3960415 - 3960418 | Physical lever checks sourced only from `lever_activation_flags` bits 0..3. Native chest bits are separate AP wall ownership and never imply a check. |
| AREA_VISIT_* | 3960451 - 3960459 | First-visit checks for gameplay areas 1..9 (Rainbow Route through Candy Constellation), derived from first visited room per area via native `gVisitedDoors` |
| MINOR_CHEST_SPRAY_PAINT_* / MINOR_CHEST_MUSIC_NOTE_* | 3960500 - 3960523 | 24 active fixed-collection checks with exact USA sources/rooms. Candy location 3960505 is in the Room 01 entry compartment; location 3960519 is in upper Carrot Castle Room 13 entered from Room 14. All historical identities/IDs are preserved. |
| `MINOR_CHEST_*` (verified ordinary small chests) | 3960566 - 3960606 | 41 ordinary item chests, each matched to one exact ROM object pointer and AP room. |
| *Reserved/retired minor chest IDs* | 3960524 - 3960565 | Do not reuse historical minor-chest location IDs. |
| MINIBOSS_DEFEAT_* | 3960800 - 3960833 | 34 optional Adventure mini-boss defeat checks mapped by `miniboss_manifest.json` `bit_index` (`0..33`) to `WORLD[16..17]` |
| ROOM_SANITY_* | 3961000+ | Room visit checks (`<Area> - <RoomLabel>`) keyed by native `doorsIdx` and polled from `gVisitedDoors[doorsIdx]` bit 15; includes designed goal/warp rooms |
| GROUND_ITEM_* | 3962000 - 3962370 | 371 static ground/floating consumable checks (`<Area> <RoomLabel> - <Item>[ #N]`) mapped by `ground_item_manifest.json` `bit_index` (`0..370`) to `ground_item_state.collected_bits` / `synced_bits` |
| *Reserved*    | 3960460 - 3960499, 3960607 - 3960699, 3960834 - 3960999 | Future location families |

Minor chest status:
- Fixed-item integration extends the active set to 64 verified small chests: 41 ordinary rewards plus 14 Spray Paint and 9 Music Sheet sources (now named `<Area> <RoomLabel>[ (<Compartment>)] - Small Chest[ #N]` without spoiling vanilla contents). `MINOR_CHEST_SPRAY_PAINT_06` (`Candy Constellation Chest Room 2 - Small Chest`) is isolated to `Candy Constellation - Chest Room 2 (Entry from Room 01)`. Music Sheet #6 remains native and excluded from the generated pool because its Carrot logical-region attribution is unresolved. Collection item numbers denote native collection indices, not the starting-color palette IDs.
- The initial rollout activates the 41 ordinary item chests found in the USA ROM room-object list. Each has one stable AP location ID (3960566-3960606) and one exact, distinct source-object offset; 14 IDs 3960566-3960579 remain stable from the earlier draft.
- `source_rom_offset` stores the normalized ROM file offset of the object record; the AMR payload entry points at its type field at `record + 0x0C`, while the runtime hook records the object's source pointer. The client accepts an exact match only and does not guess nearby pointer aliases.
- The payload preserves native chest persistence and reports prompt checks from exact source pointers in the event ring, with recovery from audited physical chest flags. For the 41 ordinary item chests, it marks the live chest object and suppresses the native consumable at the delayed popup; the AP mailbox grants the assigned item. Spray Paint and Music Sheet rewards retain their native paths only for unknown/non-AP sources; mapped fixed chests suppress their collection calls. Sound Player retains its separate existing AP check and item.
- The `NativeRewardConsumable` tag records the reward profile for the item-logic PR; it does not change location identity. `NativeRewardCollection` marks the 23 active fixed chests, whose existing IDs now resolve through the same exact-source event transport. Ownership bits never imply chest checks, so receiving a collection item first cannot consume its physical location.
- Exact events and saved physical `chestFields` bits are filtered against the authenticated slot's active locations. The complete USA inventory has 84 unique flags (0..83); `data/chest_recovery.json` maps 79 reward checks. The four lever flags are excluded because delivered wall items own them, and Music Sheet 6 remains dormant. Map, paint, music and other reward-ownership bitfields never imply physical checks.
- Once observed, exact-source checks stay pending in the client until the server acknowledges them. They are retried even when the ring counter is unchanged, after ring overwrite, and across transient reconnects in the same authenticated seed/team/slot. Pending checks are cleared on ROM/client initialization or session identity changes. Saved physical flags recover checks after unobserved ring overwrite, process exit, and transport reset; big map/Vitality/Sound Player checks use the same recovery. Native save/load acceptance in BizHawk is still required. The eight-entry ring is not durable storage, and power loss before the native game saves is not guaranteed recoverable.

## Client Protocol

### 1. Connection & Initialization

```
Client → Server: Connect with game="Kirby & The Amazing Mirror", slot="<player>"
Server → Client: ConnectionRefused | Connected
                 (with items_received, checked_locations, slot_data)

`slot_data` currently includes:

- `tracker` (object): Universal Tracker schema version 3, resolved Kirby options and effective precollected item counts. Version 3 standardizes all AP item, location, region, subroom, and entrance names; earlier schemas are unsupported and require regeneration. See `docs/universal-tracker.md`.
- `world_version` (str): world release/version identifier from `KirbyAmWorld.world_version` (for example, `0.2.0`), emitted for log/tracker/version diagnostics.
- `goal` (int): selected canonical goal option (`0=Dark Mind`, `1=Defeat Any Area Boss`, `2=Defeat Area Boss`, `4=Defeat a Number of Area Bosses`, `5=100% Game Completion`, `6=Clear a Number of Goal Rooms`). Value `3` is reserved for legacy hidden seeds. The removed `defeat_random_hidden_area_boss` must be replaced with `goal: defeat_area_boss` plus `configured_area_boss: random`.
- `require_dark_mind` (bool): when true (default) on an Area Boss goal (`1`, `2`, `4`), all 8 boss checks are removed from the AP pool and all 8 Mirror Shards are omitted from the AP item pool; area bosses retain their vanilla Mirror Shard rewards, the ROM grants all outstanding Mirror Shards once the area boss objective is met (encoded in `area_boss_goal_config` at ROM offset `0x1006FF4` / runtime `0x09006FF4` and persisted with tag `0x58000000` in physical save storage), the client notifies when it is time to defeat Dark Mind, and victory requires defeating Dark Mind. Ignored on `0=Dark Mind`, `5=100% Game Completion`, and `6=Clear a Number of Goal Rooms`, which keep boss checks and shards in the pool per `shards`.
- `skip_to_dark_mind_eye` (bool): when true (default `false`), boarding Central Circle's Dimension Mirror Warp Star (`room 801` -> `909`) redirects straight to the Dark Mind Eye Phase fight (`room 918` at `(4, 4)`), and entering the Shooter Finale (`room 919`) backfills native `gVisitedDoors` bits for the eight bypassed Dimension Mirror rooms (`909..916`) so 100% completion remains attainable without granting early victory.
- `required_goal_rooms` (int): threshold from `1` to `16`, default `8`. Used only by `goal=6` (`Clear a Number of Goal Rooms`); ignored by all other goals.
- `full_completion_version` (int): `1` for goal 5. Requires exact native room/chest/switch/shard/final-clear obligations, all 99 physical AP acknowledgements, and authenticated required unlock ownership. Vitality ownership is excluded. Missing/unknown versions disable this goal.
- `physical_check_save_version` (int): `2` on new seeds, requiring marker `APFULL02` at ROM offset `0x1000018`; older ROMs or slots must be regenerated. Version 2 protects the authenticated save format used for both physical Hub/lever checks and cosmetic boss-sprite history. The latter never counts as physical progress. Old clients reject version 2 before gameplay polling/writes and their existing save writes are guarded by `APFULL01`, so they cannot overwrite a version-2 ROM’s checks. Use the updated KirbyAM APWorld/client with new patches.
- `required_area_bosses` (int): threshold from 1 to 8, default 3. Used only by `goal=4`; all other goals ignore it. Missing, malformed or out-of-range values disable count-goal reporting rather than defaulting.
- `configured_area_boss` (int): concrete area-boss option (`0=King Golem`, `1=Moley`, `2=Kracko`, `3=Mega Titan`, `4=Gobbler`, `5=Wiz`, `6=Dark Meta Knight`, `7=Master Hand + Crazy Hand pair`). Only used when `goal` is `defeat_area_boss`. The literal YAML value `random` is resolved by Archipelago to one of these concrete values before generation.
- `goal_configured_area_boss_key` (str | null): internal boss-defeat key selected for `defeat_area_boss` (`BOSS_DEFEAT_1 .. BOSS_DEFEAT_8`). The field name is retained for compatibility. Default target is `BOSS_DEFEAT_3` (Master Hand + Crazy Hand pair).
- `shards` (int): shard randomization mode.
- `start_with_all_maps` (bool): when true, all map items are precollected and removed from randomized placement, and the BizHawk client reasserts all native area-map bits during gameplay reconciliation.
- `retain_ability_on_hit` (bool): when true, human players (`kirby->base.unk56 < gNumHumanPlayers`) keep their current Copy Ability across all seven native non-lethal damage/knockback/grab drop paths instead of spawning an ability star. Writes `01 48 41 52` (`0x52414801`) at ROM offset `0x1006FFC` (runtime address `0x09006FFC`); the stock base-patch marker `00 48 41 52` (`0x52414800`) keeps vanilla behavior. Sleep (including Sleep Trap), Select drops, single-use abilities, Droppy's ability steal, death, CPU Kirbys, and room-transition strips stay vanilla; UFO recovery/water/palette and Sword/Master/Hammer/Parasol hurt-body animations are guarded natively. Requires no EWRAM mailbox field and works offline.
- `random_starting_mirror` (bool): when true, the native starting exit needs its Hub Connection and `Tutorial - Big Chest` supplies one eligible connection. Tracker schema 3 records this choice as `tracker.starting_mirror_tutorial_item`.
- `kirby_color_catalog_version` (int): `4` enables the 65-color catalog after the client verifies the ROM extension marker `APCOL04\0` at file offset `0x1000000`. Only catalog 4 is supported. The catalog includes 14 native and 51 custom colors. Custom logical IDs still use native fallback Pink and never become paint ownership/save IDs.
- `starting_kirby_color` (int): resolved Kirby starting color ID (`0..64` in catalog 4, or `240..247` when a player custom palette is selected) after Archipelago option parsing. The ID and per-room mode are encoded into the ROM configuration; startup resolves precedence before creating Kirby.
- `starting_kirby_color_name` (str): resolved Kirby starting color display name for logs/tracker surfaces.
- `starting_kirby_color_key` (str): canonical starting palette key (e.g., `pink`, `cotton_candy`, or the player palette `key`).
- `starting_kirby_color_source` (str): origin classification for the resolved starting palette (`"native"`, `"curated"`, or `"player"`).
- `player_kirby_palette_count` (int): number of player-provided custom palettes (`0..8`) embedded in the seed ROM extension table (`0x0901F100`, marker `APPLP01\0`).
- `player_kirby_palettes` (list, optional): present only when `player_kirby_palette_count > 0`; contains compact `{"id": int, "key": str, "name": str}` metadata entries (`240..247`) without raw RGB pixel blobs.
- `starting_kirby_color_randomize_on_room_transition` (bool): true when `starting_kirby_color` was configured as `random_color_per_room`. The connected BizHawk client keeps the first observed room as a baseline; each later native room-ID change chooses a different supported color, writes it to `starting_kirby_color_id`, and clears `starting_kirby_color_applied` so the payload refreshes Kirby's live OBJ and matching HUD BG palettes, including Pink. Reconnect alone does not reroll the color.
- `starting_kirby_color_randomize_on_hit` (bool): true when `starting_kirby_color` was configured as `random_color_per_hit`. During active gameplay while Kirby remains alive (`HP > 0`), each observed HP drop (including Health Down traps and incoming `DamageLink` hits) chooses a different supported color and clears `starting_kirby_color_applied`, without re-triggering on invulnerability frames, continuous contact, healing, or health-range clamping.
- `starting_kirby_color_randomize_on_death` (bool): true when `starting_kirby_color` was configured as `random_color_per_death`. Observing Kirby dead (`HP <= 0` / `non_gameplay_kirby_dead`, including organic deaths, Bomb Traps, and `DeathLink`) arms a pending respawn reroll that triggers once on the first alive active gameplay tick after respawn.
- `no_extra_lives` (bool): when true, exclude `1-Up` filler generation and have the BizHawk client clamp the native life counter to `0` during gameplay.
- `goal_game_protocol_version` (int): `3` enables sixteen Goal Game checks with `APGOAL3\0` at ROM offset `0x1000010`; version 1 single-save prototypes must regenerate.
- `copy_ability_room_protocol_version` (int): `2` requires the native three-file Copy Room ROM capability and authenticated ownership mailbox; prototype version `1` must regenerate.
- `starting_copy_ability_room_access` (bool): true only when the access item was explicitly precollected; false by default.
- `health_protocol_version` (int): `2` for newly generated ROMs; requires the format-2 client and `KIRBYAM APV2` ROM header. Missing or different versions are rejected.
- `hub_connection_protocol_version` (int): `2` for Hub seeds; requires ROM marker `APHUB02\0` at file offset `0x1000008`. Earlier Hub drafts without this version must regenerate seed and patch together.
- `minimum_health` (int): starting HP capacity (`1..10`, default `6`), embedded in new ROMs for native initialization and reconciled by the connected client after the tutorial. This is not a current-HP floor.
- `maximum_health` (int): final HP capacity (`1..10`, default `10`). Must be at least `minimum_health` and no more than nine HP above it. The difference determines how many of the nine unique Vitality Counter items are generated.
- `enable_traps` (bool): when true, trap items may appear in the randomized item pool.
- `trap_fill_percentage` (int): percentage (`0..100`) of eligible filler slots that are replaced by trap items when `enable_traps` is true.
- `enemy_health_multiplier` (int): generation-resolved enemy HP percentage (`50..500`, default `100`). The value is baked into the `.apkirbyam` patch procedure; the client receives it for diagnostics/logging only.
- `death_link` (bool): enables/disables AP DeathLink tag synchronization in the client.
- `damage_link` (bool): enables/disables AP `SharedDamage` (Damage Link) synchronization in the client.
- `energy_link` (bool): enables/disables AP `EnergyLink` cell phone battery pool synchronization in the client.
- `knockback_link` (bool): enables/disables AP `KnockbackLink` synchronization in the client.
- `ability_randomization_mode` (int): enemy copy-ability mode (`0=off`, `1=shuffled`, `2=completely_random`).
- `ability_randomization_boss_spawns` (bool): include/exclude ability-granting boss-spawned objects.
- `ability_randomization_minibosses` (bool): include/exclude mini-boss ability grants.
- `ability_randomization_passive_enemies` (bool): when true, enemies that natively grant no ability participate in copy-ability randomization. Default: `true`.
- `ability_randomization_no_ability_weight` (int): percentage chance from `0` to `100` that an included randomized enemy grant resolves to no ability instead of a copy ability. Default: `55`.
- `ability_randomization_statues` (bool): include/exclude ordinary world statues; excluded statues remain native, including the Master Sword stand and all statues in the Copy Ability Room (native room 970). Shuffled world statues display the assigned ability using native or Aarcayne Art's custom tiles; Completely Random world statues show the question mark without revealing or changing the eventual grant. The matching runtime assignment mode and 19 native subtype grants are written to the immutable `APST01` seed config at ROM `0x100EE00`; Copy Ability Room grants use the unchanged stock ability table. Ability gating still applies.
- `room_sanity` (bool): enables/disables the full room-visit location set (`Room X-<room code>`, 263 checks). The eight keyed-area hub landmarks remain active when this option is off.
- `item_sanity` (bool): enables/disables the 371 static ground/floating item locations (`GROUND_ITEM_*`, location IDs `3962000..3962370`).
- `miniboss_checks` (bool): enables/disables the 34 eligible Adventure mini-boss defeat locations (`MINIBOSS_DEFEAT_*`, location IDs `3960800..3960833`).
- `area_keys` (bool): default-on Area Key destination gates. Off removes the eight shuffled keys and the guaranteed Rainbow Route key and rebalances filler while retaining Hub, lever, ability and Dimension Mirror rules. The slot must provide an explicit boolean.
- `combine_area_keys_and_hub_connections` (bool): when true alongside `area_keys`, absorbs the eleven Areas 2–9 Hub Connection items into their matching Area Key items (Areas 2–9) while keeping Rainbow Route's four Hub Connections and all fifteen Big Switch checks independent. Sets bit 3 (`0x08`) in the ROM Area Keys word at `0x15F688`; when `area_keys` is false, this option is inactive.
- `ability_decay_mode` (int): Ability Decay mode (`0=off`, `1=timer`, `2=transitions`). Default: `0`.
- `ability_decay_timer` (int): configured countdown in seconds (`10..300`, default `60`) when `ability_decay_mode` is `timer`.
- `ability_decay_transitions` (int): configured room transition limit (`1..20`, default `5`) when `ability_decay_mode` is `transitions`.
- `starting_area_key_bitfield` (int): Area Key bits already owned at generation, including user starting inventory, the guaranteed Rainbow Route key and any early Moonlight Mansion fallback. Bits `1..9` correspond to Areas `1..9`; this value is zero when `area_keys` is false.
- `core_landmark_location_ids` (list[int]): the eight always-active keyed-area hub landmark checks. The client derives the canonical eight room-visit bits from its location catalog when full Room Sanity is off and filters reports against the server’s active locations. This exported list is informational and cannot suppress those checks.
- `phone_protocol_version` (int): Phone ownership protocol version, currently `2` for all new seeds (`0..3` `Progressive Cell Battery` progression levels).
- `starting_phone_access` (bool): whether precollected inventory grants Phone ownership (`starting_battery_capacity >= 1`).
- `starting_battery_capacity` (int): precollected `Progressive Cell Battery` capacity level (`0..3`).
- `advanced_logic` (int): `0` off (default), `1` on. Enabling Advanced Logic allows only reviewed Crash-dependent traversal witnesses; it does not change physical ability sources or client permissions.
- `ability_gating` (bool): enables safe-to-gate ability lock/unlock behavior. Default on.
- `gate_master_ability` (bool): when true, adds `Master Ability` (`3860126`) to the ability unlock pool (`ability_gateable_abilities` includes `"Master"`) and requires unlocking it to use the Master Sword outside Dark Mind (`rooms 909..919`), while Dark Mind's finale grant remains exempt and requires ROM capability marker `master_gate_info` (`0x0901F520`, `"APM1"`). Default off.
- `enemy_copy_ability_whitelist` (list[str]): validated ability pool (must exclude `Wait`).
- `enemy_copy_ability_policy` (dict): deterministic policy payload used by runtime hooks. Rare Shuffled Room 4-16 fallbacks store the eligible donor enemy key as `room16_foley_swap`; this swaps that enemy type's grant with Foley's in the ROM, spoiler and tracker logic. Policies without the field retain their original assignments.
- `candy912_linked_west_fuse` (optional bool): When no proven native Candy 9-12 chest route has a guaranteed local grant and minor chests are enabled, a separate top-level `true` records the seed’s Normal witness and writes `01 31 39 43` at ROM `0x1006FF8`. The default marker `00 31 39 43` leaves both fuses independent. The immutable seed value affects only the native west Bomb Block’s on-hit callback, not enemy grants or location receipts.
- `ability_gateable_abilities` (list[str]): abilities from `data/abilities.json` gated in this seed (`safe_to_gate` enemy-copy abilities when `ability_gating` is true, plus `"Master"` when `gate_master_ability` is true).
- `ability_unlock_items` (dict[str, str]): all 26 ability item labels from `data/items.json` (25 enemy-copy abilities plus `Master`), including starting abilities. Exported as informational metadata with any gating setting. The client gets unlock identities from the local item catalog and ownership from ReceivedItems. The `abilities.json` catalog continues to define gateability.
- `stake_breaking_abilities` (list[str]): reusable hammer-peg/stake ability group used by transition logic (currently `Hammer`, `Master`, `Smash`, `Stone`).
- `stake_gated_transitions` (list[str]): directional entrance names that require the shared hammer-peg/stake gate, derived from the normalized directional `exits` requirements in the region JSONs.
- `locations` (dict): tracker-facing location metadata keyed by KirbyAM location key.
- `rooms` (dict): tracker-facing room metadata keyed by room region key, exported regardless of `room_sanity` option.
- `unique_items` (list[str]): tracker-facing list of KirbyAM unique item labels.
- `experimental_room_transition_randomization` (int): Experimental Room Transition Randomization mode (`0=off`, `1=coupled`, `2=uncoupled`).
- `experimental_room_transition_hub_mirrors` (bool): when true, Central Circle <-> Hub and Hub <-> Hub mirrors join the two-way shuffle pool.
- `experimental_room_transition_bosses` (int): Boss Arena door handling (`0=keep_with_lobby`, `1=shuffle_bosses`, `2=mix_one_way`).
- `experimental_room_transition_warp_stars` (bool): when true, one-way Warp Stars are included in the room transition shuffle.
- `experimental_room_transition_cannons` (bool): when true, Fuse Cannons are included in the room transition shuffle.
- `room_transitions` (optional dict): exported when `experimental_room_transition_randomization` is enabled; contains `schema`, `mode`, `coupled`, `hub_mirrors`, `bosses`, `warp_stars`, `cannons`, `portal_assignments`, and `entrance_pairs` for ROM patching, Universal Tracker passthrough, and `/entrances` validation.

Minny always grants Mini:
- Minny is excluded from randomized assignments and from the native enemy-source bitmap. The generator writes zero to its reserved ROM option word. No YAML option or slot flag changes this behavior.
- Mini can still appear in unrelated enemy output pools; the default world-statue pool excludes it.
- See `docs/traversal-logic.md` for exact activated routes and remaining draft acceptance gaps.

Goal runtime behavior contract:
- Goal mode `full_completion` reports the addressless `GOAL_100_PERCENT` event through `CLIENT_GOAL` directly after its conditions pass. Native AI10000 alone is insufficient. See [the full completion contract and acceptance limits](dev-docs/full-completion.md).
- Goal mode `dark_mind` reports completion after the native Dark Mind clear signal.
- Area Boss goal modes (`defeat_any_area_boss`, `defeat_area_boss`, `defeat_area_boss_count`):
  - When `require_dark_mind` is `true` (default), `BOSS_DEFEAT_1 .. BOSS_DEFEAT_8` are addressless locked events (not sent as `LocationChecks`), area bosses drop their native Mirror Shards, and defeating the required boss(es) causes the ROM (`.apareaboss` + `0x58000000` physical save tag) to grant all outstanding Mirror Shards (`0xFF`). The client notifies the player once when the boss objective is satisfied and sends `CLIENT_GOAL` after Dark Mind is defeated.
  - When `require_dark_mind` is `false`, completion reports immediately after the server acknowledges the required `BOSS_DEFEAT_1 .. BOSS_DEFEAT_8` check(s); `shards` controls Mirror Shard randomization normally.
- Goal mode `defeat_area_boss` resolves its boss target from `goal_configured_area_boss_key`. Setting `configured_area_boss` to the literal `random` uses Archipelago's standard `Choice` randomization and still emits one concrete target.
- Goal mode `clear_goal_rooms` (`goal=6`) counts distinct server-acknowledged `GOAL_GAME_*` checks against `required_goal_rooms` (`1..16`); all 16 Goal Game checks stay in the AP pool and `require_dark_mind` is ignored.

Count-goal contract (`goal=4`):
- Count the intersection of this slot's server-acknowledged checks with the eight canonical
  `BOSS_DEFEAT_1 .. BOSS_DEFEAT_8` IDs. Repeated defeats, resends, reconnects and unrelated checks cannot add credit.
- Master Hand + Crazy Hand count once. Radish Ruins' Dark Meta Knight counts; the later Dimension Mirror encounter,
  Dark Mind, minibosses, Mirror Shards and received items do not. Server-restored checks retain credit, as in other boss goals.
- The selected locked goal event is reachable when at least N distinct boss locations are reachable in AP logic.
  Unselected goal events remain inert. The count is an alternative goal, never an extra requirement for other modes.
- The client sends `CLIENT_GOAL` after the required physical boss checks are acknowledged. `/goal` only displays the requirement.
- Use the updated KirbyAM APWorld/client for count-goal seeds. Older clients interpret unknown goal values as Dark Mind;
  the framework minimum-client version does not enforce a KirbyAM plugin version. Updated clients disable reporting
  for missing, malformed or unknown goal values. Goals 0–2 do not use the count field.

Retired goal value:
- Goal value `3` and `goal_hidden_area_boss_key` are not supported by the current client. Regenerate those seeds using `goal: defeat_area_boss` with `configured_area_boss: random`.

Seed health is defined by the canonical minimum and maximum fields only.

DeathLink runtime behavior contract:
- Incoming DeathLink packets (`Bounced` with `DeathLink` tag) are queued and only applied when gameplay-active gate is true. Echoes of locally sent events are ignored, including after a transport reconnect for the same authenticated slot.
- Replays are identified by sender and timestamp together, not by comparing
  wall clocks. The client remembers up to 64 incoming and 64 outgoing event
  identities, and retains the pending defeat across transport reconnects for
  the same authenticated session. A different session clears them; multiple
  arrivals before gameplay resumes can coalesce into one pending defeat.
- Application writes `kirby_hp_native` to `0` to trigger local defeat.
- Outgoing DeathLink uses alive->dead transitions on `kirby_hp_native` and sends once per transition.
- Outgoing DeathLink cause text is selected randomly from `worlds/kirbyam/data/deathlink_flavor_text.json`.
    Each template should use the `{player}` placeholder for the sender name.
- Incoming-application echo suppression prevents immediate re-broadcast loops.

DamageLink runtime behavior contract:
- Opt-in via `damage_link` slot option or `/damagelink [on|off|status]`, using Archipelago's `SharedDamage` Bounce protocol (`20` damage points per Kirby HP).
- Incoming `SharedDamage` packets are deduplicated by `(source, uuid, time)` with self-filtering (`uuid` or local player name fallback), capped at `60` damage points per packet and `120` buffered points total, and applied with a `1.0s` cooldown only when gameplay is safe (alive, above `1` HP, without Invincibility Candy or active i-frames, and outside menus/cutscenes/doorways/dying states).
- Incoming DamageLink damage is always clamped to leave at least `1` HP so it never directly kills Kirby or triggers `DeathLink`.
- Outgoing `SharedDamage` reports organic HP drops (and organic HP lost on death) while subtracting attribution from local `Health Down Trap`, `Bomb Trap`, incoming `DamageLink`, incoming `DeathLink`, and client health-range reconciliation.

EnergyLink runtime behavior contract:
- Opt-in via `energy_link` slot option or `/energylink [on|off|status]`, subscribing to DataStorage key `EnergyLink{team}` (`EnergyLink` tag) with `SetNotify`/`Get` and backing Kirby's cell phone battery at `500_000_000` J (`500 MJ`) per charge (`375_000_000` J / `375 MJ` credited per deposit after the 25% transfer tax).
- Battery reads and guarded writes validate `ApCopyContext`, `ApPhoneContext`, `ApBatteryContext`, and Kirby's native battery byte (`+0xDC`) atomically.
- Excess battery charges above the active battery ceiling (`0..3` from `ApPhoneContext.owned` / `WORLD[19]`) are auto-deposited into `EnergyLink{team}` after decrementing WRAM via `guarded_write`; once at least one Progressive Cell Battery is owned (`>= 1`) and battery reaches `0`, the client auto-withdraws `1` charge when the pool holds at least `500 MJ` (respecting a `2.0s` cooldown and a `5.0s` cooldown after a `Battery Drain Trap`).
- Concurrent withdrawal races against `EnergyLink{team}` compute confirmed whole charges via `original_value - value` and automatically refund unspent partial remainder joules; `/battery [status|deposit [n]|withdraw [n]]` and `/energy` allow manual transfers during active gameplay once `Progressive Cell Battery` is owned, and already-paid queued grants continue delivering even if EnergyLink is toggled off mid-flight.

KnockbackLink runtime behavior contract:
- Opt-in via `knockback_link` slot option or `/knockbacklink [on|off|status]`, using Archipelago's `KnockbackLink` Bounce protocol.
- Outgoing `KnockbackLink` fires on rising edges into hurt animation indices (`39`, `123`, `124`, `125`) with a `1.5s` cooldown, scaling Kirby's velocity vector (or facing fallback) to magnitude `40.0`.
- Incoming `KnockbackLink` packets are deduplicated by `(source, uuid, time)` with a `30s` seen window, expire after `3.0s`, observe a `1.5s` receive cooldown, map/clamp onto Kirby's native `movementOverride` (`s16, s16`) without dealing damage or dropping Copy Abilities, and only apply when gameplay is safe and `movementOverride == (0, 0)`.

`no_extra_lives` runtime behavior contract:
- Generation removes `1 Up` from the active filler pool when the option is enabled.
- During gameplay, the BizHawk client clamps `kirby_lives_native` to `0` so the player starts with zero extra lives and native/in-game life gains are overwritten.
- Any `no_extra_lives` runtime diagnostics are emitted as file-only logs (`NoStream=True`).

`minimum_health` / `maximum_health` runtime behavior contract:
- Only the canonical health pair is supported. Use explicit 1/1 or 1/5 bounds in place of retired one-hit presets.
- `1 <= minimum_health <= maximum_health <= 10` is required after normalization. All 55 ordered pairs are supported by format 2; the difference is the number of unique Vitality Counters.
- Equal bounds generate no Vitality Counter items. Fixed 1/1 also removes healing filler; starts at 1 HP remove Health Down Trap. Vitality Chest checks remain available.
- Generation keeps the first `maximum - minimum` stable unique Vitality Counter IDs (`3860018..3860021`, then `3860224..3860228`), each exactly once; unused counter slots receive filler/traps under the existing fill policy. All four vitality-chest locations remain. The first four IDs and physical locations remain unchanged; five additional unique identities provide the wider ranges.
- The retained mailbox word at 0x54 carries trap suppression derived from minimum health, not a second health setting.
- During active gameplay, the connected BizHawk client bounds native vitality to `maximum - minimum` and sets player 0's capacity to `minimum + bounded_vitality`. Alive HP above that cap is clamped. When raising native capacity (for example, an 8 HP start over the native 6 HP start), the same increase is applied to alive HP, preserving the existing damage deficit. An already-correct cap does not heal on repeated polls. Dead/negative HP is never revived.
- HP/cap/vitality writes are guarded by the exact read snapshot so an intervening hit, death, respawn, or item delivery is not overwritten. A failed guard waits for a fresh read on the next gameplay tick.
- The default `6..10` range keeps four upgrades. Invalid health pairs received in slot data cause no health writes.
- Format 2 embeds the resolved bounds in the existing health config ROM word for native initialization. The connected client reconciles AP ownership after the tutorial. This option consolidation adds no new mailbox ABI, ROM hook or native save field. Runtime acceptance remains separate from host tests.
- Custom `1..1` health also excludes healing filler; custom starts at 1 HP exclude Health Down Trap from selection.
- Dead/negative HP states (`current_hp <= 0`) are preserved; only alive Kirby's HP is clamped.
```

**Preconditions before gameplay watchers run:**
- `ctx.server` is not `None` and the socket is open.
- `ctx.slot_data` is not `None` (world-specific config was received).
- Runtime gameplay-active gate classifies `ai_kirby_state_native` before polling/delivery.

Both conditions are checked at the top of `game_watcher`. If either fails,
no RAM reads, location sends, item writes, or goal reports occur.

When runtime gate classifies non-gameplay:
- Defer location polling and boss-defeat polling.
- Defer new mailbox item writes, except explicit copy-ability start inventory receipts during a live tutorial (native rooms 803–805, AI state 100, positive HP, demo flags zero). This exception accepts only Archipelago-origin `location=-2, player=0` receipts at the current history cursor; it never skips an intervening item or equips an ability. Seeds grant no copy-ability permissions automatically. Other precollects and ordinary items remain deferred. Permission masks already synchronize before this receipt processing.
- Continue mailbox ACK/recovery handling for already-pending deliveries.
- Continue goal polling (goal signal can occur in post-clear non-gameplay states).

Runtime gate classification details:
- `ai_kirby_state_native` below normal gameplay thresholds is non-gameplay (tutorial/menu and cutscene phases).
- Goal-clear AI states (`ai_kirby_state_native in {9999, 10000}`) are non-gameplay.
- Title-screen demo playback (`demo_playback_flags_native`) is non-gameplay even when AI state reports normal gameplay.
- `kirby_hp_native <= 0` is treated as non-gameplay to avoid transient dead-state check bursts (including DeathLink-triggered defeats).

Issue #223 status note:
- In-game unsafe delivery windows (major boss, miniboss, cannon travel, warp-star travel) are not yet part of the enforced protocol contract.
- Current client behavior is research-first: only observational candidate probing is allowed until stable native signals or hook points are verified.

### Runtime Gameplay-Active Gate (Issue #56)

Primary signal:
- `ai_kirby_state_native` (`0x0203AD2C`, u32)

POC classification contract:
- Non-gameplay tutorial/menu: `ai_state < 200`
- Non-gameplay cutscene band: `200 <= ai_state < 300`
- Non-gameplay title demo: `ai_state == 300` when native demo playback flag `demo_playback_flags_native` (underlying symbol `gUnk_0203AD10`, bit `0x10`) is set
- Non-gameplay goal-clear states: `ai_state in {9999, 10000}`
- Gameplay-active: all other observed states (including non-demo `300` and unknown post-300 values)

Fail-open behavior:
- If `ai_kirby_state_native` is unavailable in address mappings, watcher defaults to gameplay-active behavior for compatibility.
- Unknown post-300 states fail open as gameplay-active to avoid blocking mailbox item receipt (Issue #419).
- Demo discrimination uses the mapped native key `demo_playback_flags_native` (`0x0203AD10`, bit `0x10`) based on katam decomp evidence that title-screen demos set this flag before forcing `gAIKirbyState = AI_KIRBY_STATE_NORMAL`.
- Runtime gate batches AI/demo native reads in one BizHawk call and treats missing `demo_playback_flags_native` as inactive (fail open).

**On initial (or re-)connection, the following resync occurs automatically:**

| State | Resync behavior |
|---|---|
| Location checks | Level-based poll resends any RAM-derived checks missing from `checked_locations`. |
| Item delivery | Cursor rewind still uses ROM `debug_item_counter`; forward reconciliation is only trusted as a pending-delivery ACK signal (`flag == 0` while delivery is pending). |
| Goal reporting | Idempotent: the client re-sends `CLIENT_GOAL` on reconnect when `finished_game` is set. Normal addressed checks still require their own server acknowledgement when a goal depends on them. |
| Boss probe | Probe snapshot and staged room-scoped fallback checks re-baseline on BizHawk stream-identity change (reconnect safe). |
| Watcher transient state | On first tick after AP session becomes ready (`server/socket/slot_data`), reconnect diagnostics/probe caches are reset to clean baselines. |

The watcher includes an AP session-readiness transition hook that resets
transient diagnostics/probe caches exactly once per reconnect. Core gameplay
state still converges through level-based polling and cursor reconciliation on
every watcher tick.

### 2. Location Polling

**Active State:** Every frame (or periodic)

```python
# Run only when gameplay-active gate is true.

# Boss-defeat checks (transport mailbox bitfield)
boss_bits = RAM[0x0203B024] as u32
for bit in mapped_boss_bits:
    if (boss_bits >> bit) & 1:
        mapped_checked.add(boss_location_id_for_bit(bit))

# Major-chest checks (transport major_chest_flags)
chest_bits = RAM[0x0203B028] as u32
for bit in mapped_major_chest_bits:
    if (chest_bits >> bit) & 1:
        mapped_checked.add(major_chest_location_id_for_bit(bit))

# Vitality-chest checks (transport vitality_chest_flags)
vitality_bits = RAM[0x0203B02C] as u32
for bit in mapped_vitality_chest_bits:
    if (vitality_bits >> bit) & 1:
        mapped_checked.add(vitality_chest_location_id_for_bit(bit))

# Sound Player chest checks (transport sound_player_chest_flags)
sound_player_bits = RAM[0x0203B030] as u32
for bit in mapped_sound_player_chest_bits:
    if (sound_player_bits >> bit) & 1:
        mapped_checked.add(sound_player_chest_location_id_for_bit(bit))

# Hub switch checks (transport hub_switch_flags)
hub_switch_bits = RAM[0x0203B04C] as u32
hub_switch_baseline = 0
if first_hub_switch_poll and server_checked_locations is empty and hub_switch_bits != 0:
    # Treat pre-existing transport bits as baseline to avoid stale cross-session resend.
    # This baseline applies only before *any* server checks are acknowledged.
    hub_switch_baseline = hub_switch_bits
effective_hub_switch_bits = hub_switch_bits & ~hub_switch_baseline
for bit in mapped_hub_switch_bits:
    if (effective_hub_switch_bits >> bit) & 1:
        mapped_checked.add(hub_switch_location_id_for_bit(bit))

# Room sanity checks (native gVisitedDoors)
room_visits = RAM[0x02028CA0 : 0x02028CA0 + 0x240] as u16[0x120]
for doors_idx in mapped_room_sanity_doors_indices:
    if room_visits[doors_idx] & 0x8000:
        mapped_checked.add(room_sanity_location_id_for_doors_idx(doors_idx))

# Area-first-visit checks (native gVisitedDoors)
for doors_idx, area_id in mapped_room_doors_idx_to_area_ids:
    if room_visits[doors_idx] & 0x8000:
        mapped_checked.add(area_first_visit_location_id_for_area(area_id))

# Room-entry tracker updates (best-effort)
current_room_native = RAM[0x02023B28] as u16
if current_room_native changed:
    doors_idx = ROM[gRoomProps + current_room_native * gRoomPropsStride + doorsIdxOffset] as u16
    room_region_key = rooms_json_region_key_for_doors_idx(doors_idx)
    room_label = rooms_json_label_for_doors_idx(doors_idx)
    log_room_entry(room_label, current_room_native, doors_idx)
    send Bounce(
        slots=[self_slot],
        data={
            "type": "RoomUpdate",
            "nativeRoomId": current_room_native,
            "doorsIdx": doors_idx,
            "roomRegionKey": room_region_key,
            "roomLabel": room_label,
        },
    )

# Level-based, reconnect-safe resend:
# Send only checks that RAM reports as collected but the server has not acknowledged.
# This means checks are re-sent on reconnect until the server reflects them back,
# preventing permanent loss from dropped or early-session message failures.
missing_on_server = sorted(mapped_checked - server_checked_locations)
if missing_on_server:
    send LocationChecks(missing_on_server)
```

Mirror shard bitfields (`shard_bitfield_native` / `shard_bitfield`) are progression-state signals only. `delivered_shard_bitfield` is the authority used by scrub logic to enforce that `KIRBY_SHARD_FLAGS` (and therefore all `HasShard()` / `NumShardsCollected()` gate checks) reflects AP-owned shard state (Issue #478 / #505): it is seeded from native shard save state on mailbox init, then extended by AP `SHARD_N` item delivery. Boss defeats are reported through `boss_defeat_flags`, major chest openings are reported through `major_chest_flags`, vitality chest openings are reported through `vitality_chest_flags`, Sound Player chest openings are reported through `sound_player_chest_flags`, and world-map big switch unlocks are reported through `hub_switch_flags`. Native boss shard / native big-chest map / native vitality grants are intercepted so progression, map ownership, and vitality growth come only from AP item delivery, and native Sound Player unlock is similarly intercepted so unlock ownership comes only from AP `SOUND_PLAYER` receipt.

Boss shard scrub timing contract (Issue #505):
- Boss hook writes temporary native shard state for cutscene safety and marks `boss_temp_shard_bitfield`.
- During non-gameplay boss/cutscene states, payload may decrement `shard_scrub_delay_frames` but does not scrub pending boss-temp bits.
- On gameplay resume, payload scrubs only `boss_temp_shard_bitfield & ~delivered_shard_bitfield`, leaves persistence to native save flow, and clears `boss_temp_shard_bitfield` + delay.

**Behavior notes:**
- Detection is **level-based** (current bitfield state), not edge-based, to be reconnect-safe.
- Hub-switch polling suppresses only pre-session baseline bits on first poll when no checks are yet acknowledged by the server, preventing stale EWRAM bits from being resent as fresh checks while preserving reconnect resends.
- No checks are sent for bits already in `server_checked_locations`.
- No checks are sent for reserved/unmapped bits even when set.
- Boss-defeat, major-chest, vitality-chest, sound-player-chest, hub-switch, and room-sanity polling follow the same resend/dedupe diagnostic contract.
- Boss-defeat AP checks are transport-authoritative from ROM payload signaling. Native probe rises in `boss_mirror_table_native` are diagnostic only and never emit checks by themselves.
- Diagnostics are transition-based to avoid per-tick log spam when mapped state is unchanged.

Tracker room update contract:
- The BizHawk client sends a slot-targeted `Bounce` packet when `current_room_native` changes.
- `data.type` is `RoomUpdate`.
- Payload fields are:
    - `nativeRoomId` (`u16` widened to int): current native room ID from `gCurLevelInfo[0].currentRoom`.
    - `doorsIdx` (`u16` widened to int): room index read from `gRoomProps[current_room].doorsIdx`.
    - `roomRegionKey` (`str`): KirbyAM room key from `rooms.json` for the resolved `doorsIdx` (empty string when unknown).
    - `roomLabel` (`str`): formatted tracker-facing room label for the resolved `doorsIdx` (fallback `<unknown doorsIdx=N>` when unknown).
- De-dupe rule: unchanged `nativeRoomId` does not emit additional `Bounce` packets.
- Reconnect/session-reset rule: client reconnect transient reset clears the last-seen room so the first post-reconnect watcher tick re-emits the current room.

### 3. Item Delivery (Mailbox Protocol)

**Precondition:** `incoming_item_flag == 0` (mailbox empty)

```python
# Write next item
item = items_received[delivered_item_index]
RAM[0x0203B008] = item.item_id  # u32
RAM[0x0203B00C] = item.player    # u32
RAM[0x0203B004] = 1              # Set flag (signal ROM)

# Wait for ROM to ACK
await ROM clears RAM[0x0203B004] to 0
delivered_item_index += 1
```

Behavior note:
- If `incoming_item_id` is not recognized by the shipped payload handler, ROM does not ACK by clearing the flag.
- Client timeout recovery then clears/retries conservatively and logs the timeout reason.

**State Machine:**
1. **Idle** (flag == 0): wait
2. **Pending** (flag == 1): ROM is processing, poll for flag == 0
3. **Acknowledged** (flag cleared): advance index, return to Idle
4. **Recovery** (pending too long): client timeout path clears stale flag and retries same delivery index

`debug_item_counter` reconciliation contract:
- The ROM counter counts applied mailbox requests; `delivered_item_index` counts AP history entries, including skipped session-acknowledged effects and malformed entries. They need not be equal.
- Track the previous physical count and the history/count offset. Only a physical count regression resets that offset; skipping a history entry does not increment the ROM counter.
- Consume a pending mailbox ACK at that request's history index before cursor reconciliation. A physical count cannot acknowledge unrelated history entries or erase a pending request just because skipped entries put the history index ahead.
- Restore the persisted cursor together with the physical count. A stable count/history gap must not trigger repeated rewinds, skip logs, or fresh item writes.
- Existing ahead-counter and missing-counter fallbacks remain supported. Session receipt tracking does not provide a durable journal across arbitrary client process loss.

Research-first note for Issue #223:
- Delivery remains gated only by the gameplay-active contract from Issue #56.
- Candidate miniboss/travel probes must not suppress delivery until their semantics are repeatably verified.

### 3.1 Player Notification Pipeline (Issue #83)

KirbyAM now defines a player-facing notification pipeline for item traffic,
using BizHawk text rendering for Phase 1.

Event sources:
- Receive notifications: emitted on mailbox ACK completion for a delivered
    `ctx.items_received` index.
- Send notifications: emitted from `PrintJSON` packets when `type == "ItemSend"`
    and the local slot is the sender.

Display strategy:
- Phase 1: BizHawk connector text path (`display_message`).
- Phase 2 (future): native ROM/UI display only after stable hooks are verified.

Reconnect-safe dedupe:
- Receive dedupe key: delivered index.
- Send dedupe key: `(item_id, sender_id, receiver_id, location_id)`.
- Dedupe state is session-local and suppresses reconnect replay spam.

Receive-specific contract (Issue #73):
- Receive notification is emitted only after mailbox ACK for the pending index.
- Malformed/skipped `ReceivedItems` entries do not emit notifications.
- Cursor fast-forward/rewind reconciliation without a pending delivery does not emit notifications.
- A cleared pending mailbox is acknowledged at its recorded history index, including when the physical count is lower because earlier receipts were skipped. A detected physical counter regression instead initiates replay under the existing persistent/transient item policy.

Optional slot-data toggles (default: enabled when absent):
- `enable_receive_notifications`
- `enable_send_notifications`

Notification rendering is non-blocking for gameplay protocol behavior.
Delivery, location checks, and goal reporting continue even if notification
rendering fails.

Send-specific contract (Issue #74):
- Send notifications emit only for `PrintJSON` `ItemSend` packets where local
    slot is the sender.
- Unrelated ItemSend packets between other players are ignored.
- Burst rate limit policy:
    - at most 5 send notifications per 2-second window
    - additional sends in the same window are suppressed
    - a summary message reports suppressed count when the window rolls over

Send notification message format (Issue #432):
- If location is available: `"You sent <item_name> to <receiver_name> at <location_name>"`
- If location unavailable: `"You sent <item_name> to <receiver_name>"`
- Sender name is omitted: the local player already knows who sent the item.
- Item names resolved from AP item-name context for the relevant slot; if unavailable, from KirbyAM world item data; finally falling back to `"Item <id>"`.
- Location names resolved from AP location address mappings, with fallback to `"Location <id>"`.
- Receiver names resolved from AP `player_names` context, with fallbacks: Archipelago (player 0), or `"Player <id>"`.

Receive notification message format:
- Format: `"Received <item_name> from <sender_name>"`
- Phrasing is optimized for readability within BizHawk's short display window.
- Item and player names use same resolution as send notifications above.
Other player-visible client popups:
- ROM validation failures show concise load errors, for example:
  - `Unable to load ROM: base ROM detected. Please use a patched ROM.`
  - `Unable to load ROM: invalid Kirby and the Amazing Mirror ROM.`
  - `Unable to load ROM: missing patch metadata. Rebuild your patched ROM.`
- Runtime gate transitions:
  - `Item sending paused by game state`
  - `Item sending resumed`
- Goal completion status:
  - `Goal complete`
### 4. Goal Reporting

**Current Implementation (native AI-state polling):**
```python
# World rules use explicit goal location in REGION_DIMENSION_MIRROR/MAIN:
# - Defeat Dark Mind

# Native signal source:
# ai_kirby_state_native @ 0x0203AD2C (u32)
# - Trigger goal completion on value 9999
# - Accept 10000 as a fallback post-clear signal if 9999 was missed live
#
# Note: 10000 remains post-clear progression, but the client accepts it as a
# fallback completion signal to avoid missing goal reporting when 9999 is transient.
```

**Client StatusUpdate:**
```python
# The selected goal is an addressless event. Check its full requirements,
# including any physical-check acknowledgements, before reporting completion.
if selected_goal_requirements_pass:
    send StatusUpdate(status=CLIENT_GOAL)
```

## ROM Payload Contract

### Entry Point

- Symbol: `ap_poll_mailbox_c()` (C function)
- Called by: GBA ROM hook (typically injected into main game loop)
- Frequency: Every frame (ideally)

### Responsibilities

1. **Poll mailbox flag** — Check if incoming_item_flag != 0
2. **Apply item** — Parse item_id, call `ap_apply_item(item_id)`
3. **Store debug state** — Update debug_item_counter, debug_last_item_id, debug_last_from
4. **Clear flag** — Set incoming_item_flag = 0 to signal ACK
5. **Mirror shard state** — Copy native KIRBY_SHARD_FLAGS to shard_bitfield
6. **Increment frame counter** — frame_counter++

### Item Application (`ap_apply_item`)

| Item Type | Behavior |
|-----------|----------|
| 1_UP | Increment KIRBY_LIVES (cap at 255) |
| SHARD_N | Set bit N-1 in KIRBY_SHARD_FLAGS (both native and mailbox mirror) |

## Timing Assumptions

- **Mailbox polling cadence:** Every frame (60 FPS assumed for GBA)
- **Client watcher tick:** ~0.125 second (BizHawk default), polling mailbox every tick
- **Frame counter wrap:** u32 @ 60 FPS wraps in ~2.4 weeks (acceptable for testing)
- **Item delivery latency:** Should observe ACK within frame(s) of flag write

## Error Handling

### Client Resilience

- **Corrupt item_id?** Log warning, skip to next index
- **Out-of-range player_id?** Log warning, still mark as delivered
- **Flag stuck HIGH?** After N frames (e.g., 30), warn, clear mailbox flag client-side, and retry the same delivery index conservatively
- **Bitfield bit flickers?** De-duplicate: only check new transitions (bit 0 → 1), ignore 1 → 0

### ROM Payload Resilience

- **Flag not cleared by client?** After N frames, reset (in case client crashed)
- **Invalid item_id?** Skip, do not apply, just clear flag and advance
- **Items delivered faster than ROM can process?** Mailbox protocol handles backpressure (client waits for ACK)

## Detection & Debugging

### Verifying Mailbox Communication

```bash
# BizHawk LUA script or address watch:
for addr in [0x0203B000, 0x0203B004, 0x0203B008]:
    print(f"RAM[{hex(addr)}] = {read(addr)}")
```

### Frame Counter Validation

- Should always increment (never decrease)
- Verify every frame with ~±10% tolerance (accounting for frame skips)

### Address Persistence Test

On client startup (cold boot):
1. Write a test pattern to delivered_item_index
2. Restart client
3. Verify pattern is still there (EWRAM preserved across soft resets)
4. If not: EWRAM may be cleared on ROM boot; adjust strategy

## References

- **Upstream Protocol:** See `docs/network protocol.md` in Archipelago root
- **AP Mailbox Spec:** See `worlds/kirbyam/data/addresses.json`
- **ROM Payload:** See `worlds/kirbyam/kirby_ap_payload/ap_payload.c`
- **Test Address Validator:** See `worlds/kirbyam/tools/validate_addresses.py` (TBD)

### Lever object and final ability guards (v0.4.0)

Lever wall ownership is applied once to the live room counter by a lever-only
object callback; native initialization handles already-owned walls on room entry.
The physical lever remains usable if its wall item arrived first. No additional
mailbox fields are used. The final native ability state callback also reapplies
the gate/unlock masks after roulette or other late pending-ability writes. See
[`lever-runtime-regressions.md`](dev-docs/lever-runtime-regressions.md) for exact
hooks, source provenance, and remaining emulator acceptance checks.

### Native-save recovery and Vitality replay

Use a fresh native save for every generated ROM/seed. Resume only that seed's
save; importing vanilla or another seed's save is unsupported. Native saves
have no AP seed identifier, so their origin cannot be inferred automatically.
Recovery uses the accepted `Connected` packet for the exact AP socket and
slot, plus the verified ROM and emulator transport. The AP socket must still be
open; the closing handshake is not an active session. A late pending status
from the login send cannot undo that receipt; an open replacement socket with
retained slot data cannot supply one. The watcher checks the same binding
around awaited gameplay I/O, so a read from an old slot or ROM cannot publish
checks or drive a write in a new one. Preserve queued same-slot DeathLink
events when an interrupted poll has not delivered them. Recovery intersects
the active server locations (tutorial polling stays limited to its map).
No saved native bits are reinterpreted as item ownership.

After index-zero `ReceivedItems`, the complete authenticated history defines
unique Vitality ownership, including duplicates and precollects. The client
atomically reconciles transport identity bits, native count, max HP and living
HP, preserving damage deficit and dead states. It waits for full history rather
than treating an initially empty list as zero ownership. This is also the
migration policy for saves inflated by the earlier replay bug: confirmed AP
ownership corrects the count; no identities are guessed from a numeric save
count. Replayed prefixes in the payload only raise count to the distinct IDs
seen so far; they never increment the retained count or shrink partial history.
Physical Vitality chest popup healing/cap writes are suppressed; health comes
from AP ownership. No real gameplay or ARM ABI acceptance is implied by host tests.

### Starting inventory and delivery-history upgrades

The client requests `items_handling=0b111`: ordinary local/remote items and remote
starting inventory. Stock server history prepends every starting item, not only
Vitality. This lets ownership reconciliation and normal mailbox delivery agree
on one ordering. The persisted client index addresses that history; the native
counter counts only applied requests and can lag when known receipts are skipped.

Bit 31 at `delivered_vitality_item_bits` marks the prefixed cursor format. The
client sets it with an atomic guarded write only after the payload has initialized
and the received counter, persisted index and incoming flag are all zero. It is
preserved while reconciling the nine low Vitality identity bits, along with the
other reserved high bits. A marked live cursor resumes normally on reconnect.
An unmarked nonzero cursor pauses work with a restart message; the client
does not translate its indices. Cold-start the current ROM from its same-seed
native save rather than loading an old savestate. This does not add durable
consumable receipt storage or promise recovery from power loss before saving.

Stock Connect/Sync sends no `ReceivedItems` packet for a truly empty history.
The client therefore leaves native Vitality state unchanged until an actual
index-zero history arrives; silence is not zero-ownership authority. The first
normal receipt will supply that history. Empty-packet unit simulations describe
packet handling only, not stock-server migration acceptance. Starting inventory
alone is nonempty and does produce an index-zero history with the new flags.

#### Fast-advance and burst-drain delivery (#1194)

Before offering a precollected entry (`location == -2, player == 0`) through the
single-slot mailbox during normal gameplay (`allow_new_writes=True`), the client
may fast-advance a contiguous prefix of non-transient precollects whose state is
continuously reconciled on every tick regardless of `delivered_item_index`, but
only after reading the target RAM bitfield and verifying the bit is already set:

- Area Maps (`MAP_*`), only when `start_with_all_maps` is enabled and native
  `big_chest_bitfield_native` has the area's bit set;
- `Rainbow Route - Area Key` (`3860056`), only when `area_keys` is enabled with
  bit 1 in `starting_area_key_bitfield` and `area_key_bitfield_runtime` has
  bit 1 set;
- Ability Unlocks (`ABILITY_UNLOCK_*`) when `ability_unlock_mask_runtime` has
  the ability's bit set;
- Vitality Counters (`VITALITY_COUNTER_*`) when `delivered_vitality_item_bits`
  has the item's unique identity bit set.

All other items—including `AREA_KEY_2..9`, `HUB_CONNECTION_*`,
`HUB_CONNECTION_STARTING_MIRROR`, `COPY_ABILITY_ROOM_ACCESS`, `PROGRESSIVE_CELL_BATTERY`,
`SHARD_1..8`, `LEVER_WALL_*`, `SOUND_PLAYER`, `SPRAY_PAINT_*`, `MUSIC_SHEET_*`,
maps when `start_with_all_maps` is off, and all `TRANSIENT_ITEM_IDS`—always
traverse the normal mailbox protocol with existing native-file fencing and
write-ahead reservations. Fast-advanced entries are committed in one silent
`ReceiptJournal` batch (`state='acked', notified=1`, never overwriting a
`'pending'` row), advance `delivered_item_index` and `_delivery_counter_offset`
together, and persist `delivered_item_index` once.

For remaining items during active gameplay, the watcher drains ready mailbox
items in a bounded burst (capped at 16 items and 0.15 s wall-clock per watcher
tick). Each iteration rechecks session/ROM validity, DeathLink state, retry
backoff, receipt journal errors, and live `_runtime_gameplay_state`, and exits
immediately on deferred offers (`incoming_item_flag == 1` across `>= 2` frames
or preflight deferral). When a burst exits at its item/time cap with remaining
backlog, it signals `ctx.watcher_event` to resume without waiting out the
idle watcher timeout. Precollected starting items (`location == -2, player == 0`)
claim notice in the journal without emitting per-item HUD `display_message`
popups, matching `ReceiptSounds` and `ReceiptVisuals`.

### Shard save integrity

Shard delivery, boss collection and post-cutscene scrub update native EWRAM only.
The former candidate SRAM offsets overlapped native save headers, not shard data,
and could invalidate checksums. They are removed. The payload does not invoke a
native save routine from an unverified frame-hook context. Normal native save flow
owns serialization, checksums, slot selection and duplicate records. A reset before
that save needs authenticated AP history replay; immediate power-loss persistence
is not guaranteed. Host SRAM-integrity tests do not certify emulator save/load.


### Format-2 health contract (#947)

New patches use the 12-byte GBA title `KIRBYAM APV2` and recompute the header
checksum. The game code, maker, seed authentication token and save layout remain
unchanged. The ROM word at `0x0815F690` is `0xA902MMmm`, where `mm` and `MM`
are the resolved minimum and maximum.
The client requires slot `health_protocol_version=2` and exact matching bounds.
It rechecks title/config/authentication before every watcher iteration, before
runtime flags, DeathLink, location reports or mailbox writes. Mismatches pause
writes and require regeneration with the matching APWorld/client. The old
ROM title and four-counter slot contract are not supported.

The native initializer reads these bounds before the client connects. Its u16
saved count remains unchanged on initialization. The collection-room getter
clamps to four display icons before the original u8 truncation; all nine AP
ownership identities still contribute to configured capacity. No SRAM offsets
or serializer formats change. Normal native save points or authenticated replay
remain necessary to persist newly received ownership; receipt ACK alone does
not prove a native save flush. Complete history may correct an inflated saved
count; partial replay retains it up to the configured upgrade limit. Only a
real increase heals living Kirby; duplicate/replayed receipts cannot revive or
heal. Physical chest flags never establish item ownership.

### DeathLink and in-flight Vitality delivery (#944)

The gameplay snapshot can precede an incoming DeathLink HP write. If a link was
pending when that write phase began, or arrived during later location polling,
the watcher processes mailbox ACK/recovery but does not offer another item in
that tick. A later gameplay snapshot must show living Kirby before new delivery.
An already offered request is not cleared or discarded to enforce this gate.

The existing native Vitality grant preserves HP at zero and all negative signed
death values while updating ownership/capacity; a successfully processed request
still increments the application counter and clears its mailbox flag. Thus a
Vitality consumed before DeathLink is followed by the death write, while one
consumed after that write cannot heal dead Kirby. Client health reconciliation
retains its guarded HP writes. The client ordering change needs no new ROM patch.
Regression coverage executes actual client ordering and native grant/ACK source
with stand-in RAM; live death-animation/save-load acceptance remains unrun.

### Local receipt journal and reopen behavior (#952)

The client records acknowledged transient receipts and receive-notice decisions in
an authenticated seed/ROM/team/slot-scoped local SQLite journal. This survives
client reinitialization and zeroed transport RAM. Persistent ownership receipts
remain replayable for native-save restoration, without repeated notices. Delivery
policy is explicit rather than derived from filler classification.

An interrupted write-ahead transient receipt pauses delivery until the user resolves
its outcome with `/receipt received` or `/receipt retry` after clearing the mailbox
through a native-save restart. The client never treats a raw counter as proof of an
ambiguous effect. Journal IO failures also pause delivery. See
[reopening-receipts.md](dev-docs/reopening-receipts.md) for migration, portability,
crash-window limits and recovery semantics. ROM/save formats are unchanged.

### Area Key branch payload layout

The combined payload starts at ROM file offset `0x15DB00`, extending the old window backward by 1,280 bytes. The patcher requires every added byte through `0x15DFFF` to match the retail zero padding. The payload ends at `0x15F6A0`; Minny/health/color/gate/statue config remains fixed at `0x15F68C..0x15F69F`. Transition helpers share the existing ROM extension at `0x09000000`; short native calls land on verified long-call entries in the fixed window. Hook destinations are resolved from the rebuilt ELF. This branch requires newly generated patches; offline patch validation does not establish transition gameplay acceptance.

### Acknowledged lever reset recovery (v0.4.1)

The client reconstructs physical lever bits only from `checked_locations` after
`Connected`, filtered to the current slot's active locations. It repeats this
reconciliation during normal gameplay, so a reset does not require a client
restart. The guarded merge preserves concurrent physical pulls and retries
after mailbox initialization or a changed latch; the ROM auth guard prevents
a swapped ROM from receiving another slot's state. No native wall bit is written.

The lever auxiliary callback refreshes variant 3 and the opened callback only
when the current callback is the native waiting state. Native pulls/popups and
the existing once-only wall-counter contribution remain untouched. Newly
generated patches are required for this immediate live-object refresh; older
payloads use the restored latch on the next room load. Offline/unacknowledged
pulls are still session-only and can be lost on reset.

### Color precedence and saved paint choice (v0.4.1)

The color word at ROM `0x0815F694` is `0xC0100000 | (per_room << 8) | initial_color`, with ID `0..13`. Old concrete words `0..13` remain static configurations; an absent/invalid configuration falls back to Pink. This does not move the health, gate or statue configuration words. Framework `random` resolves once at generation and is static thereafter. The existing client mailbox remains a plain color ID; no client-side palette writes are added.

An explicit A-button confirmation on an owned spray-paint entry records `0xC600 | (color << 4) | (color ^ 15)` in the two unused tail-padding bytes of native `Treasures` (`0x02038982`). Those bytes already belong to the native 0x24-byte checksummed save descriptor. The menu hook validates the owned bit, then uses native `UpdateSaveBufferByOffset(WORLD_PROPS, gSaveID)` for both copies in the selected slot. No raw SRAM writes or per-frame saves occur. AP color/configuration writes and item receipt never create a manual-choice marker. Legacy zero/unrecognized padding and markers whose paint is no longer owned are ignored. Existing saves cannot distinguish a historical manual choice from an AP default; choose the owned paint once with the updated patch to record it, even if it already matches the displayed color.

The menu's always-available default swatch clears the marker, allowing the AP static color to win. A collected Pink paint is an explicit owned choice like every other paint. Random-per-room overrides but does not erase a marker. Native save/load and resets restore the marker per slot; savestates restore their older marker/mailbox/latch state. Reconnect alone does not reroll. Startup clears the palette latch and resolves the current valid runtime color (per-room mode), saved owned choice, configured static color or Pink before `CreateKirby`.

HUD refresh uses the native color-specific HUD table and BG+backup loader, then sets the BG upload flag. It waits for the active single-player gameplay HUD, valid Kirby task/ability and completed hardware brightness fades. Native BG/OBJ RGB-transformation enables (`gMainFlags & 0x30000`) can persist during ordinary gameplay and do not defer a color request. The OBJ refresh retains native transformation behavior; the HUD keeps its raw resolved backup row and uses native `LoadBgPaletteWithTransformation` for its working row when BG transformation is enabled. It does not reinitialize HUD tasks or touch health, lives, battery counts, other players or paint ownership. Changes require a newly generated ROM patch; old ROMs retain their previous color behavior.

### Random Teleport (item 3860302)

The client checks `APR2` at ROM offset `0x0100FFC4`. It offers the item,
request word at `0x0203B1C0`, and native Adventure epoch at `0x0203B1C4` in
a guarded write bound to the loaded file/epoch, ROM identity, authenticated Hub
mask, and empty mailbox. The same live native save context used for Copy
Room must still be valid when the ROM takes the request. A file load or
restart invalidates the offer without advancing the ACK counter; an
unresolved journal entry uses the existing explicit receipt recovery. Request bits 29–31 authorize
East/South/West connections from the already-delivered ReceivedItems prefix;
bits 0–28 carry a nonzero lottery word derived from the durable receipt identity.
An old ROM, missing ownership history or failed guard never offers the trap.
The ROM clears the request on mailbox initialization, epoch invalidation, or completed consumption.

The only remote destinations are the reciprocal Rainbow Route Hub mirrors:
East 190 (9,3), South 194 (9,3), West 192 (13,3). The live Hub mask and native
unlock entry must both still authorize the same destination. Central Circle
(801,24,12) is the unconditional fallback if no different remote mirror is
eligible; in Central Circle the fallback is an acknowledged no-op. No room
visit bits participate. The same receipt chooses the same ordinal for the
same eligible set. Movement, pause, death and ongoing transitions defer;
special rooms/restricted ability bodies acknowledge without moving. The AP
transition wrapper and retail transition routine still validate the warp and
retain the native file, ability, and health rather than loading a new save.

### Sleep Trap deferral (item 3860301)

The client requires the ROM's `APN1` marker at ROM offset `0x0100FFC0` before
reserving Sleep Trap. The native hook leaves the mailbox pending during
transitions, death and other incompatible states, so the normal journal and
native acknowledgment preserve delivery order. The local player's next
eligible grounded state (or stable, dry UFO hover) starts the stock Sleep transition, without granting
ability ownership or leaving a recovery star. An already sleeping player
acknowledges an additional trap without restarting Sleep.

### Hub Teleport Trap deferral (item 3860300)

This trap retains the existing incoming flag and receipt index until the main-thread scheduler wrapper observes native warp-star charge enter takeoff (or safely observes Kirby already in the hub). The input mailbox poll leaves it pending. Scripts, pause, death, demo, multiplayer and transition states defer it. Its client ACK timeout retains the flag instead of clearing/reoffering it; later receipts remain ordered behind it. It is transient/non-replayable after observed ACK, and uses the existing ambiguous-receipt recovery after process loss. No mailbox or native save layout changes. See [native evidence and emulator acceptance](dev-docs/hub-teleport-trap.md).

Hub draft compatibility: IDs 3860401–3860415 and ownership/scratch words at `0x0203B134`/`0x0203B138` supersede earlier #932 IDs 3860041–3860055 and words at `0x0203B0C0`/`0x0203B0C4`. Regenerate old draft seeds and ROM patches together; do not reconnect an old draft seed with this client. Area Key and telemetry fields in `0x0203B0C0..0x0203B133` are listed in the memory map above.


## Hub physical-check save format (version 2)

Physical switch checks use native world-state words 27–31, bound to the complete
ROM authentication token. The existing native save section, checksums, duplicate
copies and file policy are unchanged. The client reports restored checks even on
its first connection; it does not suppress them as a stale transport baseline.
See [allocation, compatibility, graph and validation evidence](docs/hub-save-and-graph.md).

Hub item names match physical destinations: 3860401 is Rainbow Route East (801↔190), and 3860402 is Moonlight Mansion (801↔790). Correcting these names does not change numeric receipt routing, native enum aliases, protocol 2, or save layout. Existing generated seeds retain their serialized labels; regenerate seeds for corrected display names. Historical draft ID reservations remain historical.


### Invincibility Candy delivery eligibility

The client waits before reserving or offering Candy (`3860029`) while its native effect cannot start. Native code independently checks the live player, normal gameplay, positive HP, an inactive Candy effect, and the retail room restrictions before acknowledging. Room 801, rooms 324/710/417/822/219/516/738/129, and IDs above 899 reject the native effect. The patcher verifies the retail exclusion table. If a room transition races client preflight, the mailbox remains pending in order; Candy shares Hub Teleport Trap's timeout protection against clearing and reoffering a still-pending item. Two legitimate Candy receipts remain separate and wait for the preceding effect to finish.

This preserves existing conservative transient-receipt recovery. A reset that loses a pending native offer can still require explicit receipt resolution; it does not establish exactly-once delivery across unsaved power loss.


## Copy Ability Room access (issue #1002, protocol 2)

**Copy Ability Room** (`3860500`) is one progression item replacing one
filler. It gates only Adventure Central Circle 801 → 970. There is no new
RoomSanity check: the optional catalog remains 263. No starting grant is added;
explicit precollection and complete received-item history use the same permanent
grant path. Access permits entering the room, not acquiring individual copy
abilities. Ordinary statues, Hub Connections, Big Switch checks, Collection and
Boss Endurance 950 remain independent.

The native three-file selector, mode-menu Back behavior, slot validation, WORLD
descriptors, 788-byte saved WORLD copies, checksum rules and backup offsets are
unchanged. Each selected native file stores its own seed-authenticated ownership
in previously unused WORLD words 22–26 (`0x02028C68`): words 22–25 hold the full
16-byte ROM auth token, word 26 is `0x43500000 | (goal_flags << 1) | owned` with ownership exactly
zero or one and sixteen Goal Game completion bits. Ownership grants preserve the
Goal Game flags; completions preserve ownership. Existing protocol-2 records with
zero Goal Game flags remain valid. Native WORLD word 18 is derived, never authority. A vanilla unlock,
a mismatching seed, or the old prototype record never grants access. Hub words
27–31 are untouched. There is no single-save bypass, 4 KiB extension or shared-save
protocol dependency. Preserve original saves; the deferred prototype's expanded
save format is not migrated by this feature.

The ROM capability marker `APCPY04\0` is at file offset `0x100FFD4`, immediately
before the existing source configuration. Slots require
`copy_ability_room_protocol_version: 2`. Prototype version 1, mixed ROM/slot
capabilities and a shared-save slot fail closed. Regenerate seeds and patches
and update clients together. Slots missing the Copy Ability Room protocol are
not supported.

The runtime uses `0x0203B13C`–`0x0203B15F` for nine 32-bit context words:
`epoch`, `serial`, `slot`, `dirty`, `loaded_slot`, `task`, `owned`, `cookie`,
`retry`. Epoch zero is inactive. A valid context requires a successful native
WORLD load/clear and an actual single-player Adventure start in the same native
file 0, 1 or 2, a live local Kirby task, matching seed auth and no demo/linked or
non-Adventure mode flags. Exact-site wrappers preserve the original load, clear
and Adventure startup behavior. File previews deactivate before loading; they
never publish a context or accept ownership commands. Invalid slots never fall
back to File 1.

The feature mailbox occupies `0x0203B160`–`0x0203B16F`:
- `0x160`: client request epoch, written last; zero is idle.
- `0x164`: grant request, exactly one. Zero and all other values are ignored.
- `0x168`: last accepted epoch.
- `0x16C`: last accepted ownership.

The client waits for the current socket's complete item history and uses positive
receipt or explicit precollection evidence to grant access. It never sends a
revocation: empty history produces no write, and a saved grant is permanent
within its authenticated seed and native file. Session identity, history, native
epoch, selected file and ROM authentication are fenced before a guarded mailbox
write. The runtime checks the live context again and accepts only a grant value
of one; even a current-epoch zero cannot clear ownership. The ordinary
item-delivery mailbox only acknowledges this item after authenticated ownership
has arrived; a stale receipt cannot grant access. Disconnect and incomplete or empty replay preserve authenticated offline
ownership. Duplicate grants do not make new dirty saves. Changing files or
leaving Adventure deactivates only the live context, not its saved grant. A fresh
file or a mismatching seed initializes a separate unowned record; this prevents
identity leakage and does not revoke ownership in a matching saved file. Native save failures retry only the active file; changes
not yet saved can be lost on reset or leaving that context. Arbitrary save-state
rollback is not a durability guarantee.

The special mirror lookup at USA `0x0801E5B2` is intercepted before collision
mutation, and the actual 801 → 970 transition checks authenticated ownership.
Receipt while already in 801 opens the still-active native mirror initializer.
Ownership is grant-only; there is no live revocation or cosmetic-closing path.
The actual transition still rejects inactive, mismatched-seed or wrong-file
contexts. No forced respawn or live tile rewrite is used. The vanilla all-switch branch at ROM
`0x12630C` changes from `46 D1` to `46 E0`: switch saving has already occurred,
and cleanup at `0x12639C` runs without the automatic word-18 grant, redundant save
or misleading unlock presentation. Exact retail-byte guards reject unexpected
sources. Native linked-GBA multiplayer is unsupported; AP multiworld is separate.

Host lifecycle/transport regressions are not native emulator or real-server
acceptance. See [native acceptance and limits](dev-docs/copy-room-native-save-acceptance.md)
for the tested patch identity and actual replay coverage.


## Goal Game completion checks (issue #1000, protocol 3)

All sixteen physical Goal Games are default item checks, including zero-prize
completions. Checks are independent of Room Sanity and chests; they add no new
100% goal condition. Exact source doors and exit-route rules identify each game.
Native `gVisitedDoors` indices are not completion evidence.

The capability is `APGOAL3\0` at ROM offset `0x1000010` and
`goal_game_protocol_version: 3`. The former protocol-1 APSHR02 single-save
prototype is rejected. Regenerate matching seeds, clients and ROM patches.
The native three-file selector, 788-byte WORLD copies, checksums and layout are
unchanged. No 4 KiB save extension or File 1 bypass is restored.

Goal flags occupy bits 2–17 of WORLD word 26, with Copy Room ownership at
bit 0, Phone ownership at bit 1 and layout tag `0x43540000`. All share full
seed authentication in words 22–25 and the Copy Room active native-file
context. Each grant ORs only its own bits; no Goal Game grants Phone access.

Protocol 2 used bit 1 for its first Goal Game, which is ambiguous with main's
Phone permission. This layout deliberately rejects both older record tags;
it does not infer ownership or migrate Goal Game flags. On Adventure startup,
an incompatible record is reinitialized with all flags clear. The connected
client can redeliver authenticated Copy Room and Phone ownership. Preserve old
saves and regenerate matching seeds, clients and patches. Old Goal Game progress
is not imported. Do not load a new save in an older payload. Native WORLD size,
three-file selection and checksums are unchanged.

The transient run at `0x0203B1A4` (after Phone/battery state) records exact source-door identity, context
epoch, scene, participant star and phase. Entry alone, abort, death, another
file/epoch, a wrong participant or another doorway cannot award completion.
The native landing callback after the completion delay awards the bit, including
zero prizes, then the existing context saves both native checksummed copies.
Failed saves retry in the same active file. Unsaved completion can be lost on
power loss or leaving the context; arbitrary rewind is not a durability promise.

The client reads active context, full saved record and ROM auth twice, fences
native file/epoch and AP session/socket identity, and only reports matching
currently missing checks. It rereads persistent bits after reconnect; no pending
RAM-derived queue crosses a connection. Hub words 27–31 and the Copy Room
ownership mailbox are unchanged. Linked-GBA native multiplayer is unsupported.

The historical `dev-docs/goal-game-evidence.json` describes the old single-save
prototype, not acceptance of this three-file integration. Current host tests
cover all sixteen completion events, three-file save/reload, grant preservation,
failed-save retries, seed isolation and reconnect fencing. Fresh emulator
acceptance of the integrated three-file payload remains outstanding.

### Phone progression capability

All newly generated slots carry `phone_protocol_version: 2`,
`starting_phone_access` as an exact boolean, and `starting_battery_capacity`
(`0..3`) from actual precollected `Progressive Cell Battery` ownership.
They require authenticated Copy Room protocol 2 and matching `APPHN01` enabled ROM
configuration. Old slots without this contract are not supported.
Patch archives validate the disabled base marker, then compare the final Phone
configuration with the exact 12-byte enabled `phone_config.bin` seed intent
after applying tokens and updating the header.
Ownership gates new local single-player R calls only; L return and tutorial calls
remain native. Complete-history, pairing and three-file persistence fences are unchanged.

### Live Phone charges and HUD

New payloads keep a live uint32 charge count in the AP-reserved EWRAM interval
`0x0203B190..0x0203B1A4`, bound to the authenticated Adventure task and epoch.
The native byte is a saturating proxy for native availability checks, not the
bank. All selected native spend/refill/pickup writers update the wide count.
Native pickups retain their native below-three limit; AP Battery grants do not.
Before current-file Phone ownership, the eligible single-player HUD displays
empty without modifying charges. Owned HUD counts zero, one, two, then full
for three or more. Its cached comparisons use the same displayed value, so
ownership alone refreshes the display. Excluded/invalid contexts retain native
HUD behavior and cannot resurrect a stale bank.

There is no new save format or lifetime-receipt reconstruction. Cold reload
and game-over retain native refill-to-three behavior, intentionally discarding
live surplus; the ordinary-death zero-to-one refill and battery drain remain.
Same-epoch reconnect/ownership polling never resets or replays charges. A grant
at `UINT32_MAX` or without a valid live context remains pending, with no mailbox
ACK/counter advancement. The client preserves that in-flight command on timeout
rather than clearing/reoffering it; Phone ownership has its separate queue.
This can delay later consumables until delivery is possible. Already-ACKed
batteries are not replayed after reload. Three is initial, not an AP charge cap.

### Optional native item receipt cues

The ROM marker `APCUE01\0` at file offset `0x1000020` enables this protocol.
An old ROM continues to receive items without cues. The shared client queues a
cue only on the first durable, identity-specific acknowledgement of a live
multiworld receipt. Delivery and ownership recovery do not depend on audio.
Starting inventory and restoring previously acknowledged receipts are silent.
The host queue is scoped to the authenticated seed, ROM, team and AP slot.

| Address | Owner | Purpose |
| --- | --- | --- |
| `0x0203B1B0` | Client → ROM | Single offered cue: `(frame & 0x1fffffff) << 2` OR cue 1, 2 or 3. |
| `0x0203B1B4` | ROM → Client | The offer token on mixer start, or the token with bit 31 set on definite rejection. |
| `0x0203B1B8` | ROM → Client | Ready mask, one bit per cue ID. Zero in unsafe gameplay states or while another receipt cue is active. |
| `0x0203B1BC` | ROM internal | Active receipt cue's native effects player (or zero). |

The client guards an offer with the validated ROM identity and empty request.
The payload rechecks the frame deadline, live gameplay state and native effects
player after game tasks update. It publishes a disposition before clearing the
request; only explicit rejection is retried. A missing result after a reset or
load is ambiguous and is not reoffered. This protocol does not add a native save
field or queue. An emulator savestate taken at the moment of an in-flight audio
command still contains transient emulator/audio state; loading that exact
snapshot is not equivalent to reprocessing an AP receipt.

Cue 1 starts `0x227` (progression), cue 2 starts `0x20D` (useful and filler),
and cue 3 starts `0x251` (trap). Trap wins over progression for mixed flags.
The native mixer gate serializes AP cues and does not suppress vanilla effects.
A chest's native sound followed by a genuine self-receipt may therefore be
audible as two cues.


### Random Starting Mirror

With `random_starting_mirror` enabled, `Tutorial - Big Chest` retains
its native map unlock and also reports its original Archipelago check
(3960209). That check holds one equally weighted, eligible Central Circle
Hub Connection, including the new `Rainbow Route Room 01 - Hub Connection` (3860416). An alternate
connection that also requires an Area Key is ineligible while keys are enabled.
The selected copy is locked at the chest, not added to starting inventory or
duplicated in the pool. Without a potential pool-backed plando conflict, the
world locks it while building the item pool. Otherwise it keeps the chest
reserved and first tries to lock a legal player-owned copy outside every
active plan. If a plan only needs some of its alternatives and no unplanned
reward is available, Kirby can defer the draw. It freezes a whitelist of
legal copies unaffected by Item Link before links run and then draws from
that whitelist after plando. The worst-case plan count must leave at least
one whitelisted copy; a new link replacement is never a tutorial fallback.

For a deferred draw, Archipelago resolves `early_locations` and
`non_early_locations` from the opening state without assuming the unresolved
tutorial reward. Kirby checks actual Item Link grants and private inventory
before normal fill. The same audit checks coded pool-backed items, not only
connections, even when the plando warning mode is silent. A real random
refill can count toward inventory; a possible refill cannot. An explicit off-pool placement only
counts toward the audit when Archipelago's result proves it; use distinct
targets if otherwise-ambiguous optional off-pool and from-pool blocks request
the same item. Leave one legal local connection available, exclude a needed
copy from Item Link, or disable Random Starting Mirror if no safe reward is
possible. Disable it also to plando another reward at this chest.

The existing configuration word at ROM offset `0x15F688` uses bit 1 for this
option; bit 0 continues to control Area Keys independently. Hub ownership
mask bit 16 refers to Starting Mirror only, not a native WorldMapDoor index.
The history mask authenticates delivery, not ownership. The payload only acknowledges
the receipt once it saves the existing authenticated native file record (WORLD word 26,
bit 19); failed writes roll back the bit and may retry. Native load and clear abandon
any unacknowledged offer from the previous file. The transition and decoration hooks gate only Central Circle (801) to Rainbow Route Room 01
(101). The lock uses the same four-piece, boards-only overlay as PR #1101
(animation `0x294`, variant 11); the original mirror frame is unchanged. With the option off that exit and the chest's reward pool behave as
before.
