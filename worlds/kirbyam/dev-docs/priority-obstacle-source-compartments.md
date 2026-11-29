# Priority obstacle source compartments

These are physical-side annotations for exact placements already in
[`ability_source_inventory.json`](../data/ability_source_inventory.json).
The vanilla grants below identify the stock objects, not a randomized seed's
grant. A verified source side does not establish access under arbitrary AP
settings, an unlock, a short carry, universal repeatability, or an AP check
acknowledgment. The placement records retain their unresolved access status.
The existing room graphs and source profiles remain the logic rules.

## Rainbow Route 1-06 Wheel Race and Moonlight Mansion 2-20

- **Native 140 Wheelie**, `0x088B765C` at pixel `(680,56)`, is the stationary
  source reached from Normal hub arrival `(43,9)` before the `(1,8)` exit to
  the native 108 lower-right approach. The reviewed race detours through native
  110 and returns through `(7,7)` to fresh native 108 at `(34,19)`: three
  native crossings before racing. The gate and chest at pixel `(40,216)`
  belong to the narrow lower approach and chest region, not arbitrary native
  108 arrivals (AP check `3960567`). The fresh unoccupied room-instance
  opportunity is qualified, not guaranteed on every return.
- **Native 149 Giant Rocky**, `0x088BC434` at pixel `(344,64)`, occupies the
  stationary source pocket before peg `(35,18)`, not the lower-right
  chest pocket. The reviewed viewport loop retreats via `(328,56)` and
  `(328,40)` to `(96,40)` and reverses to respawn that exact template
  without another native room transition. The peg path leads to 1-Up chest
  `0x088BC4A0` (AP check `3960569`); the separate underwater approach
  remains unproven. The local loop does not imply other Giant Rocky or
  Wheelie placements are renewable.

See [Wheel Race evidence](../docs/traversal-logic.md#wheel-evidence-rainbow108-race-and-source-carry),
[local viewport retries](../docs/traversal-logic.md#local-wheelie-and-giant-rocky-retries),
and the [room-owned witnesses](../data/regions/rooms.json) `wheel_108_chest`
and `peg_149_35_18`.

### Wheel Race: source-side cutoff at 100% No Ability Weight

In the [generated-archive/Tracker replay](standard-carry-seed-replay.md#wheel-race-fill-fixed-carry-rollout-held),
all three existing source approaches were reachable. Isolating each source in
its existing graph and varying only the carry ceiling identifies where the
candidate fails:

| Source at acquisition | Completely Random 1197, randomized statues | Shuffle 105100, fixed / randomized statues | Crossings on the reviewed Wheel route |
| --- | --- | --- | ---: |
| n140 Wheelie `0x088B765C`, pocket before exit `(1,8)` | No copy outcome; the live enemy pool is empty | Normal / Normal | 3 if it gives Wheel |
| n190 east statue `0x088B7CEC`, `STATUE:353900` | Wheel is possible on repeat touch | Stone / Stone | 4 |
| n190 west statue `0x088B7DA0`, `STATUE:3538FC` | Wheel is possible on repeat touch | Beam / Smash | 4 |
| n970 fixed Wheel statue `0x088D6078`, `STATUE:353904` | Wheel | Wheel / Wheel | 6 |

The first failure is at acquisition, before carrying: retrying the n140
Wheelie cannot roll Wheel from an empty pool. The n190 alternatives do not
fail because of ownership or fill: the first legal race position on their
reviewed path appears after `190 -> 140 -> 108 -> 110 -> 108`. Shuffle 105100
has a separate useful distinction: moving or reserving Wheel on an n190
world statue in randomized-statue mode would still leave that path at four
crossings. A reservation cannot change a fixed statue, and the n970 statue
cannot be moved by world-statue shuffle. A grant override on the enemy would
contradict the configured 100% No Ability Weight.

The [directed native tile-door inventory](native-tile-door-inventory.json)
gives these rooms within three raw crossings into n108, including n108:
101, 106, 107, 108, 110, 140, 143, 190, 503, 507, 554, 801. This is a
tile-door superset, not a compartment or traversal proof. The canonical
ability-source inventory lists only the two n190 statues within that set;
neither gives vanilla Wheel. The other stock Wheelie, n503 `0x088B8FF0`
at `(80,760)`, is a separate unverified source approach via n110 but uses
the same `WHEELIE` grant. It cannot solve the 100% profile.

**Next native test (randomized world statues only):** acquire Wheel from
the n190 west statue `0x088B7DA0` on its actual Wheel outcome. Carry it
through n190 exit `(1,8)` to n140 `(43,9)`, then n140 exit `(1,8)` to a
fresh n108 at `(58,12)`. From this lower-right arrival, try the n108
`(44,17)` opening and `(36,18)` race directly, **without** using the
`(34,18)` door to n110. Record which side of the closing pillars Wheel
starts on, Wheel retention, and the n108 chest `0x088B7288` / AP
`3960567`. The existing witness resets via n110 and returns on the race
side at `(34,19)`; tile adjacency cannot prove that reset is avoidable.
A direct success would help randomized statues, not fixed statues where
that landing has no known short Wheel source.

## Rainbow Route 1-39 Beginning Notes

- **Native 190 Stone statue**, `0x088B7CEC` at pixel `(200,48)`, is on the
  reachable Rainbow Route Hub 1 statue platform, upstream of door `(14,8)` to
  native 143. The carrier is `190 → 143 → 141 → 543 → 542 → 536 → 537`:
  six native crossings to the dry downward Stone action before chest
  `0x088B5FA8` (AP check `3960514`). This does not certify the upstream
  AP access prefix or supply a Standard-distance Stone witness.
- The existing **defeated Bombar parent** at native 539 is recorded
  separately. Do not treat projectiles, other minibosses, or the ability
  permission itself as substitutes for the native 190 placement.

See the [Stone source/carrier contract](ordinary-537-source-carrier-contract.md)
and its [native acceptance record](native-537-stone-source-carrier-acceptance.json).
The source-side annotation does not activate stricter carry enforcement.

## Radish Ruins 8-03 peg and Chest 1

- **Native 592 Stone statue**, `0x088CEFEC` at pixel `(208,48)`, is on the
  Cabbage Hub 3 statue platform before door `(1,6)`. It is not the neighboring
  Burning statue. The exact short east route is
  `592 → 620 → 621 → 605`, reaching native 605 via `(44,5)` and working
  around the native route obstacles before peg `(12,24)` (`0x088CF8B8`).
- **Native 604 lower-west Wheelie**, `0x088CF704` at pixel `(1168,136)`,
  is reached from the reviewed lower-right arrival `(78,9)` from native
  606. Its Wheel action opens the F4 and concealed F1 `(49,8)`. It is
  not the eastern Wheelie. The revealed mirror `(48,8)` is taken as
  Normal into native 623 upper `(3,3)`, not the lower compartment.
- **Native 623 upper Bonkers**, `0x088D0330` at pixel `(200,120)`, is the
  defeated parent swallowed after the Normal fight, not a coconut or other
  projectile. The Hammer carrier takes `(34,7)` to native 606 lower-west at
  `(2,28)` and then `(16,43)` to west native 605 at `(7,17)`:
  two native crossings before the standing peg strike.

Both reviewed alternatives drive the same peg. The separate Normal suffix
takes the changed door `(11,28)` into native 610, proving that visit
(`3961206`) and the Vitality chest `0x088CFD64` (`3960302`). No access via
other approaches or arbitrary ability assignments is inferred. See
[`peg_605_12_24`](../docs/traversal-logic.md#peg_605_12_24) and the exact
[existing source profiles](../data/traversal_source_scopes.json).

## Cabbage Cavern 3-09 peg and chest

The existing native 528 east-shaft Rocky (`0x088C93A0`) has a separately
reviewed real acquisition. From the east-shaft approach, carry Stone
`528 → 513 → 509 → 510`, arriving at `(4,6)` on the peg side.
The target is n510 peg `(7,7)` (`0x088C90F0`) and chest
`0x088C9114` at pixel `(96,456)` (AP check `3960576`).
The [native capability fixture](ordinary-510-stone-peg-chest-acceptance.json)
uses granted Stone at startup: it confirms the exact peg and chest, not a
production acquisition. The [source profile](../data/traversal_source_scopes.json)
contains the distinct real Rocky witness.

In the [isolated seed replay](standard-carry-seed-replay.md), Standard Shuffle
seed `105100` held the Peppermint Palace East hub connection at this chest.
Re-evaluating its unchanged placements with only this peg's carry cap active
lost 95 checks and the goal. This is not a fresh generation result and does
not invalidate the stock Rocky witness; a randomized source's grant and
reachable entrance have to qualify separately.

### Cabbage 3-09 active-generation comparison

The [paired Cabbage test](../test/test_cabbage_309_carry_replay.py) preserves
the original placed items in both the generator and Tracker, then separately
generates fresh archives with **only** the Cabbage peg cap active. No new
obstacle behavior or source placement is assumed.

In unchanged Standard Shuffle seed `105100`, both short starting regions
are independently reachable and the Cabbage Cavern Area Key is present
when enabled. The blocker is the actual grants, not a missing key or inaccessible enemy:

| Exact source | Seed grant | Why the witness does or doesn't count |
| --- | --- | --- |
| n528 east-shaft Rocky `0x088C93A0` | Smash | Three native transitions through n513 and n509 to n510. The current witness proves only Stone on this carry and peg, not Smash. |
| n515 upper Bonkers `0x088C9FB4`, defeated parent | Spark | Three native transitions through the lower n513 arrival and n509 to n510. The current witness requires Hammer. Spark was also absent from the final swept progression inventory, but granting permission would not turn it into Hammer. |
| n592 Stone statue `0x088CEFEC` | Stone | Existing accepted fallback: n592 → n528 → n513 → n509 → n510. Four crossings before the peg, so it fails at three. The sibling n592 statue gives Wheel in this seed. |

The unchanged keys-on seed has Peppermint Palace East's Hub Connection in
the target chest. With just the three-room cap applied to those archived
placements, **95 checks and the selected goal** become unreachable.
Tracker matches; raising just this probe's crossing ceiling to four restores
every original check and the goal. This is a replay of old placements, not
the result of fresh restricted generation.

Fresh capped generation in Shuffle seed `105100` with keys on **or** off
used existing roster repair to make Bonkers give Hammer; all checks and the
goal were reachable, and Tracker reconstructed the same three-crossing
source. Off passed with the stock Rocky and Bonkers short witnesses.
Four previously supported samples still refuse under that isolated cap:

- Completely Random `517` (0%, keys on, Full) lacks a reviewed short
  guaranteed/repeatable source, so rule installation refuses. The finite
  Rocky and Bonkers draws are not equivalent to the n592 statue retouch.
- Completely Random `1197` (100%, keys off, Minimal) reaches the final
  audit and refuses because just this chest is impossible even with all
  inventory.
- Fixed-statue Shuffle `1197` at 100% refuses in source assignment with
  either sampled profile: keys on/Minimal or keys off/Full. The real n592
  Stone statue still works uncapped; both short enemy grants are suppressed.

The production cap therefore stays off. The 100% fixed-statue case will not
be solved by a roster swap, an unlock reclassification, or a proof that
Smash can pound this peg when granted.

**Next exact playtest for the unchanged Shuffle seed:** approach the original
n528 Rocky at `(248,312)` from the n513 west door `(2,5)` into the east
shaft `(21,32)` as Normal. Naturally swallow it in seeded Shuffle and
verify its actual Smash grant. Retain Smash through n528 `(21,31)` →
n513 `(4,6)`, n513 `(8,2)` → n509 `(43,17)`, and n509 `(41,3)` →
n510 `(4,6)`. From the dry left upper approach, try Smash's Down+B Stone
move on peg `(7,7)` and verify the exact native chest `0x088C9114` opens.
Record the unaltered three crossings, equipment before each crossing, the
peg mutation, and native chest flag separately from any AP acknowledgment.
A Stone-function similarity in another room or a cheat that bypasses the
real acquisition is not a full witness for this seed.

**Independent no-enemy candidate with randomized statues only:** test an
actual Stone draw at a permanent n194 statue, then preserve Stone through
n194 `(1,6)` → n127 `(44,12)`, n127 lower `(10,17)` → n509 `(21,8)`,
and n509 `(41,3)` → n510 `(4,6)`, followed by the exact dry peg/chest.
Tile records put this line at three crossings, but do not establish that
the n127 lower entrance and n509 departure can be reached **while keeping**
Stone. The n194 fixed grants are Cutter/Laser, not a solution for the
fixed-statue profile. Do not promote this candidate from topology alone.
