# Metal, peg, fuse, and rope solver targets

Generated from the compiled room and traversal catalogs. Region names below omit the common
`REGION_` prefix; the arrow is directional. A check row includes its AP location ID.
An exact match uses the same obstacle family, AP owner, and exit or location—not merely the same native room.

| Family | Explicit compact sites | Same-family exact matches | Catalog targets |
| --- | ---: | ---: | ---: |
| Metal | 6 | 6 | 16 (9 exits, 7 checks) |
| Peg | 7 | 7 | 11 (6 exits, 5 checks) |
| Fuse | 2 | 2 | 5 (4 exits, 1 check) |
| Rope | 2 | 2 | 6 (2 exits, 4 checks) |

## Metal

| Door / check | Catalog target and witness notes | Compact token |
| --- | --- | --- |
| `RAINBOW_ROUTE/ROOM_1_41` → `RAINBOW_ROUTE/ROOM_1_41_UPPER` | `metal_141_left_forward` | `can_break_metal` |
| `RAINBOW_ROUTE/ROOM_1_41_UPPER` → `RAINBOW_ROUTE/ROOM_1_41` | `metal_141_left_reverse` | `can_break_metal` |
| `RAINBOW_ROUTE/ROOM_1_41_UPPER` → `RAINBOW_ROUTE/ROOM_1_41__LOGIC__EAST_MOONLIGHT` | `metal_141_right_forward` | `can_break_metal` |
| `RAINBOW_ROUTE/ROOM_1_GOAL_2` → Rainbow Route Goal 2 - Small Chest #1 (3960583) | `metal_176_goal2_drink` | — |
| `PEPPERMINT_PALACE/ROOM_7_07` → `PEPPERMINT_PALACE/ROOM_7_CHEST` | `metal_205_to_209_top` | `can_break_metal` |
| `PEPPERMINT_PALACE/ROOM_7_19` → Peppermint Palace 7-19 - Small Chest (3960572) | `metal_216_chest` | — |
| `PEPPERMINT_PALACE/ROOM_7_09` → Peppermint Palace 7-09 - Small Chest (3960571) | `metal_228_chest` | — |
| `PEPPERMINT_PALACE/ROOM_7_10` → Peppermint Palace 7-10 - Small Chest #2 (3960593) | `metal_229_left1up` | — |
| `RAINBOW_ROUTE/ROOM_1_39` → Rainbow Route 1-39 - Music Sheet #1 Chest (3960514) | `metal_537_beginning_notes` | — |
| `RAINBOW_ROUTE/ROOM_1_GOAL_1` → Rainbow Route Goal 1 - Small Chest #1 (3960581) | `metal_557_goal1_tomato` | — |
| `MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL` → `MOONLIGHT_MANSION/ROOM_2_13` | `metal_707_to_712` | `can_break_metal` |
| `MOONLIGHT_MANSION/ROOM_2_01_PAST_METAL_BLOCKS` → `MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_RIGHT` | `metal_708_743_dead_end` | — |
| `MOONLIGHT_MANSION/ROOM_2_01_PAST_METAL_BLOCKS` → `MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_LEFT` | `metal_708_743_main` | — |
| `MOONLIGHT_MANSION/ROOM_2_01` → `MOONLIGHT_MANSION/ROOM_2_01_PAST_METAL_BLOCKS` | `metal_708_forward` | — |
| `MOONLIGHT_MANSION/ROOM_2_15` → `MOONLIGHT_MANSION/ROOM_2_WARP` | `metal_742_lower_to_warp` | `can_break_metal` |
| `MOONLIGHT_MANSION/ROOM_2_15` → Moonlight Mansion 2-15 - Small Chest #1 (3960585) | `metal_742_sparerib` | — |

## Peg

| Door / check | Catalog target and witness notes | Compact token |
| --- | --- | --- |
| `MOONLIGHT_MANSION/ROOM_2_20` → Moonlight Mansion 2-20 - Small Chest (3960569) | `peg_149_35_18` | — |
| `PEPPERMINT_PALACE/ROOM_7_12` → `PEPPERMINT_PALACE/ROOM_7_06__LOGIC__HAPPY_NOTES_ENTRY` | `peg_204_62_4` | `can_pound_pegs` |
| `PEPPERMINT_PALACE/ROOM_7_22` → Peppermint Palace 7-22 - Spray Paint #1 Chest (3960500) | `peg_221_41_12` | — |
| `CANDY_CONSTELLATION/ROOM_9_06` → `CANDY_CONSTELLATION/ROOM_9_CHEST_1` | `peg_401_28_30` | `can_pound_pegs` |
| `CANDY_CONSTELLATION/ROOM_9_08` → `CANDY_CONSTELLATION/ROOM_9_09` | `peg_411_4_3` | `can_pound_pegs` |
| `CABBAGE_CAVERN/ROOM_3_09` → Cabbage Cavern 3-09 - Small Chest (3960576) | `peg_510_7_7` | — |
| `CABBAGE_CAVERN/ROOM_3_13` → `CABBAGE_CAVERN/ROOM_3_13_LOWER` | `peg_513_4_7` | `can_pound_pegs` |
| `CABBAGE_CAVERN/ROOM_3_14` → Cabbage Cavern 3-14 - Spray Paint #8 Chest (3960507) | `peg_527_18_13` | — |
| `CABBAGE_CAVERN/ROOM_3_14` → `CABBAGE_CAVERN/ROOM_3_15_LOWER_ENTRY` | `peg_527_56_16` | `can_pound_pegs` |
| `RADISH_RUINS/ROOM_8_03` → `RADISH_RUINS/ROOM_8_CHEST_1` | `peg_605_12_24` | `can_pound_pegs` |
| `OLIVE_OCEAN/ROOM_6_CHEST_2` → Olive Ocean Map - Big Chest (3960201) | `peg_816_26_3` | `can_pound_pegs` |

## Fuse

| Door / check | Catalog target and witness notes | Compact token |
| --- | --- | --- |
| `CANDY_CONSTELLATION/ROOM_9_12` → Candy Constellation 9-12 - Small Chest (3960575) | `bomb_402_candy_chest`; conditional on source policy; block-family target with a profile-specific linked-fuse fallback | — |
| `RAINBOW_ROUTE/ROOM_1_32` → `RAINBOW_ROUTE/ROOM_1_33_LEFT` | `fuse_126`; has Advanced-only variants | `can_light_fuses` |
| `MUSTARD_MOUNTAIN/ROOM_4_13__LOGIC__CANNON_LEFT` → `MUSTARD_MOUNTAIN/ROOM_4_14__LOGIC__CANNON_LEFT` | `fuse_323` | `can_light_fuses` |
| `RADISH_RUINS/ROOM_8_16` → `RADISH_RUINS/ROOM_8_17` | `fuse_502` | — |
| `OLIVE_OCEAN/ROOM_6_07` → `OLIVE_OCEAN/ROOM_6_05__LOGIC__ENTRY_FROM_6_07` | `fuse_827` | — |

## Rope

| Door / check | Catalog target and witness notes | Compact token |
| --- | --- | --- |
| `RAINBOW_ROUTE/ROOM_1_42` → `RAINBOW_ROUTE/ROOM_1_42_CUT` | `rope_143_23_14` | `can_cut_ropes` |
| `PEPPERMINT_PALACE/ROOM_7_20` → `PEPPERMINT_PALACE/ROOM_7_21` | `rope_217_6_5` | `can_cut_ropes` |
| `PEPPERMINT_PALACE/ROOM_7_06` → Peppermint Palace 7-06 - Small Chest #3 (3960591) | `rope_227_20_12` | — |
| `PEPPERMINT_PALACE/ROOM_7_09` → Peppermint Palace 7-09 - Small Chest #2 (3960592) | `rope_228_11_21` | — |
| `MUSTARD_MOUNTAIN/ROOM_4_10` → Mustard Mountain 4-10 - Small Chest #1 (3960597) | `rope_316_35_5` | — |
| `OLIVE_OCEAN/ROOM_6_16` → Olive Ocean 6-16 - Small Chest (3960578) | `rope_553_26_7` | — |

### Standard and Advanced route classification (#1170)


A reviewed route can be evaluated under Standard rules from the shared
traversal capability catalog. Count directed native room transitions since
the equipment was acquired, not screen sections or same-room mirrors. A
fresh physical acquisition restarts the count. Standard allows a copy
action after at most three transitions and never requires Crash or Magic.
Advanced removes those two restrictions; named exceptions still require
their own reviewed graph and actual source.

The generator enforces the three-transition Standard carry limit on
`metal_141_left_forward`, `metal_141_right_forward`, universally on
`metal_707_to_712`, and in Off/vanilla mode (`ability_randomization_mode = 0`,
`enforce_standard_carry_limit_modes: [0]`) across 20 verified `<= 3`-transition
targets (`bomb_719_room13`, `metal_176_goal2_drink`, `metal_205_to_209_top`,
`metal_216_chest`, `metal_228_chest`, `metal_229_left1up`,
`metal_537_beginning_notes`, `metal_557_goal1_tomato`,
`metal_708_743_dead_end`, `metal_708_743_main`, `metal_708_forward`,
`metal_742_lower_to_warp`, `metal_742_sparerib`, `peg_510_7_7`, `peg_527_18_13`,
`peg_605_12_24`, `peg_816_26_3`, `fuse_126`, `fuse_827`, and `wheel_108_chest`)
(#1090). Remaining leads still retain their pre-existing comparison notes:

| Target | Reviewed Standard evidence needed |
| --- | --- |
| Beginning Music Notes (`metal_537_beginning_notes`) | Local or shorter metal-breaking route |
| Moonlight past-metal (`metal_708_*`) | Verified forward metal crossing; right-side C portals are separate |
| Moonlight 2-13 (`metal_707_to_712`) | Local or shorter metal-breaking route |

Three peg cases from the original audit now have verified short source paths
in the shared traversal profile catalog: Cabbage n528 Rocky (three carries to
the chest), Peppermint n210 Bonkers (two carries to the peg, three to the Happy
Notes chest), and Radish n592 Stone statue (three carries to the peg, followed
by Normal to the room and Vitality chest). Longer existing alternatives are
not yet globally excluded by generation. The independent Radish Bonkers route is
also proven and admitted: wheel open in n604 without a room carry, defeat
Bonkers as Normal, carry Hammer two rooms and strike the same peg. It does
not make Hammer alone sufficient and does not gate the Stone route.

New stock Standard witnesses in this batch:

- **Peppermint 7-09 and 7-10 left 1-Up:** original n210 Bonkers gives
  Hammer after the Normal fight. The stock n205 bypass reaches n228 in two
  carried crossings; the exact left n229 suffix reaches the second chest
  in three. Witness SHA-256
  `4fbd43e33801e1f10da5b2b55ad1c0d1e95b67da6612b0a52f7dff56a024a65e`.
  Only AP checks 3960571 and 3960593 are admitted. The long Bonkers and
  imported statue witnesses remain separate.
- **Moonlight 2-01 right-side C portals:** exact west n702 Flamer
  `0x088BDE80` → n706 lower → n708 RIGHT_TOP; descend from the right and
  use Burning at C. Two carries to the action, with the original separate
  doors to n743 Main and Dead End. Witness SHA-256
  `ade29938d68606f4a9f5506f9090683d7b27af961ae5b89385372ad98039d404`.
  F5 stays intact. The proven return to n706 already has a directed edge.

Remaining leads, not yet accepted for Standard:

- **Rainbow Music Sheet #1:** original n543 Flamer `0x088B62EC` and all
  three carries to n537 are proven. Two Burning approaches left the F5
  floor and the exact chest untouched, so the carrier does not prove the
  award. Retain the existing Stone rule.
- **Moonlight 2-01 past-metal:** the right-side routes do not prove a
  left-to-right F5 crossing.
- **Moonlight 2-13:** n706's lower arrival cannot pass the east divider;
  the tested n709 alternate lands below the ceiling that separates its
  upper-left exit. The n707→712 approach remains unresolved.

These are gaps in reviewed data, not proof of impossibility in the game.
Do not make a long route Standard solely to satisfy seed validation, and do
not enable a hard gate before the affected Standard generation profiles can
still succeed. The Missile Wheel Race exception separately needs a verified
directed source path connected to the race and exact chest.

### Standard Shuffled source assignment (#1170)

With Advanced Logic **off**, check the initial deterministic enemy and world
statue assignment against the existing required acquisition graphs. If a
source cannot supply a legal action, try bounded swaps of existing grants in
the same enabled pool, preferring assignments that leave the other verified
targets satisfied. Do not consume another world RNG draw. Off, Completely
Random and Advanced Shuffled continue using their previous assignment path.

For Standard Shuffled with randomized world statues and enemy No Ability
Weight 100 only, a needed ability can be absent from the initial world
statue roster: there are more eligible abilities than slots. If swaps alone
fail, reserve the missing grant in an existing statue slot before applying the
swap plan. Do not add slots, add starting items, change enemy grants, or
randomize the Copy Ability Room. Preserve all counts in the resulting roster
when moving grants. Other settings do not reserve an absent grant; a bounded
failure with the available multiset is diagnostic, not a claim no other seed
or route can work.

The persisted plan drives ROM tokens, tracker reconstruction and the
spoiler; the same underlying witness predicates and final all-check audit
still run. The separate world-wide three-transition migration remains gated
on the Standard evidence gaps above.


### Physical source sides for the short and long comparisons

These are labels for existing physical templates, not new traversal witnesses.
The room graphs retain the acquired grant, actual source permission and
independent entry prerequisites. A native placement is not a seed guarantee.

- Rainbow Hub 2's west Laser statue `0x088B854C` in 194 and Olive Hub's west
  Bomb statue `0x088CE274` in 890 are the reviewed ordinary statue platforms
  for the three-crossing carries to the 126 and 827 cannon fuses, respectively.
  Cabbage Hub 3's west Burning statue `0x088CEFC8` in 592 is the longer
  comparator in both graphs. Its presence on that platform gives no automatic
  credit to the two cannon routes in Standard.
- Peppermint's original Bonkers `0x088BF730` in 210 is swallowed after the
  stock fight, before the existing 205 bypass to the 228 peg. The second
  chest's route through 229 is a separate recorded suffix, not a new source.
- Cabbage's original Bonkers `0x088C9FB4` is in the 515 arena reached through
  the reviewed upper-left entry; the room graphs require swallowing the parent
  after the fight. Those Hammer witnesses carry three native room crossings
  to the peg in 510 or 527. The n528 Rocky `0x088C93A0` is on the east-arrival
  approach before the return into 513; the n527 Giant Rocky `0x088CA568` at
  (752,288) is swallowed before the east or west peg in the stock seed 1197
  witnesses. Acquiring a parent never certifies any of its projectiles.

## Remaining permissive action surfaces (#1122)

Regenerate the exact directed entrance/check report rather than maintaining a
second list:

```sh
python -m worlds.kirbyam.tools.audit_priority_obstacle_rules --pending-fallbacks --output pending-obstacles.md
```

At the current baseline (#1122), the 20 proven Normal surfaces (8 Goal/Chest
checks, 7 matching Goal-to-Central return exits, 2 Cabbage `3-09` exits, and 3
Peppermint `7-09` exits) have had their redundant pending block tokens removed
from `rooms.json`, and `rules.py` strips pending/alias ability tokens from all
overlaid traversal surfaces at rule installation so no overlaid surface calls
`_allow_pending_ability_gate` at runtime. Across the remaining compact surfaces,
125 (124 directed entrances and 1 check) retain a pending action without a
direct overlay, and 5 have a declared Normal alternative (not new physical proof).
All 26 exact overlay bindings remain tracked in the obstacle report. Separately, the
report joins the exact AP labels and IDs for Cabbage Cavern 3-06 - Spray Paint
#12 Chest (Chocolate, n517, 3960511), Mustard Mountain Map - Big Chest (n310,
3960205), and Carrot Castle 5-16 - Spray Paint #2 Chest (Yellow, n733, 3960501).
Those categories count different layers and should not be added together.

For those three checks, the report separates the guaranteed grants, any
reviewed live retry, and exact conditional profile from the retained baseline
rule. It reads the options and source-policy conditions from the compiled room
catalog; it does not maintain its own admission list. The follow-up for each
check names what still needs a replay: stock Bomb Block geometry and an
obtainable grant for Chocolate; switch-to-gate timing and exact map award for
Mustard; and the independent feeder, two acquisitions or a demonstrated
substitute, Normal ladder, both triggers, and exact award for Yellow. A
successful replay under one scope is not approval for the fallback settings.
Before replacing a fallback, pin the source and entry for the newly covered
scope, retain negative controls, and verify generation and Tracker parity.

The report quotes the authored Boolean expression and joins the *same directed*
AP edge to the existing native port reconciliation. Of the 124 remaining
pending entrances, 8 use pinned retail tile ports and 3 have separately reviewed
non-tile or parallel records; 87 have a single retail tile candidate, two
have multiple candidates, and 24 are same-room links without a separately
reviewed port in this audit. Candidate trigger and landing tiles are printed
but do not identify a particular AP compartment as reachable.

The single remaining pending check endpoint is `MOONLIGHT_MANSION/ROOM_2_GOAL_2`
Goal Game 2 (`3960704`, Goal bit 4, `(6, 11)/(7, 11) → n981 (3, 73)`), which
remains unproved for Normal baseline play alongside the provenance-retained
unproven entrances (`4_11 → 4_12 → 4_13`, etc.). All evidence catalogs use the
same retail ROM hash.

These are endpoint identifications, not proofs of the as-yet unspecified
obstacle, approach, ability source, activation or clear. Room 4-16's
fail-closed behavior is not a permissive fallback.

Generation and Tracker parity are not implied by the inventory. Separately,
three real archives agreed with the Kirby Tracker world reconstructed from
their JSON wire slots: Chocolate 3960511 (seed 517, completely random mixed
statues, gating on), Mustard 3960205 (seed 1259, reviewed weight-100 live
Cutter profile), and Yellow 3960501 (seed 8, vanilla grants, one HP and gating
off). In each pair the named check was unreachable before progression and
reachable with the same complete progression inventory. These observations
neither establish physical routes for the fallback settings nor validate other
profiles, endpoints or external Tracker clients. The seed 1054 Tracker suite
separately checks whole-world reconstruction across all three assignment modes.
All other rows and settings remain not evaluated by this audit.
