# Native216: statue-backed Burning chest branch

This checkpoint binds only `MINOR_CHEST_PEPPERMINT_PALACE_7_19` in
`REGION_PEPPERMINT_PALACE/ROOM_7_19`, target `metal_216_chest`. Native object
`0x088C1380` at(608,72) is the1-Up chest with flag36. The two ordinary exits and
the physical RoomSanity check remain unchanged. Starting Burning and Stone are
not removed, and no other metal provider or arrival is certified here.

## Real source and independent access

One target has two OR access graphs, not two independently ANDed bindings:

- `central_statues` starts Normal at `hub_801` with independent Central Circle
  access. Its minimal native route needs Peppermint East and West Hub Connection
  items, plus the Peppermint Area Key when area keys are enabled.
- `peppermint291_statues` starts Normal at `hub_291` with independently reached
  Peppermint Hub2 access. That start does not need either connection or another
  area-entry key before using its own statue and ordinary overland departure.

Both reuse `ordinary_hub_statues`. Native291 Burning statue `0x088C263C` has
source key `STATUE:3538FD`; other reachable hub statues may substitute only when
their actual source policy supplies Burning and their physical hub guards pass.
Fixed/excluded statues retain their native assignment. Shuffled statues use the
final runtime assignment. Included live statues use the existing documented
permanent-retouch fairness, not a finite-enemy RNG guarantee. Enemy no-ability
weight does not change a statue's mask. Permission is checked at acquisition and
does not itself equip Burning.

The target is unconditional. An unsupported assignment cannot fall back to the
previous ungated chest. Existing bounded whole-policy resampling handles shuffled
feasibility without rewriting individual sources or changing user options. Other
unreviewed routes are not declared impossible, but they are not credited.

## Reused carrier and exact accepted suffix

The existing `rope_217_6_5` contract supplies the ordinary carrier:

`291 ->215 spawn(27,29) ->212 spawn(74,9) ->216 spawn(44,18)`.

It uses ordinary block clearing and avoids the metal chest branch before arrival.
This prefix remains at its previously reviewed source/geometry evidence level.
It is not relabeled as a new complete291-to-chest controller replay. The shared
hub source graph and four-node source-free suffix avoid duplicating policy logic.
The final Burning-only action requires the same equipment to survive the carrier;
there are no suffix sources, dropped-star recovery or room-reset assumptions.

The [native acceptance](ordinary-216-imported-burning-acceptance.json) starts in212
and supplies imported Burning by replacing Waddle Doo template `0x088C103C` with
an essence at(40,40), type0x92/subtype1. **That synthetic essence is not a production
source.** Actual212-to216 transition reaches(696,280.996);216's objects are unchanged.

Kirby crosses the lower corridor, climbs the shaft and lands at(441.996,104.996).
The low rightward dash clears all six F5 cells at x28..30/y5..6. Higher dashes
hit the solid cap; this is not evidence for downward Burning or arbitrary aerial
attacks. After floating to(608.394,72.996), holding Up30 frames then releasing90
sets flag36 mask16. Earlier one-frame Up attempts and apparent visual absence
were not accepted as collection or a spawn failure.

Fresh100% and500% enemy-health runs each have ten post-boot segments and1,305
frames audited continuously: minimum6HP, zero decreases, Burning retained after
fixture acquisition. The500% fixture applies the pinned production scaler once
before fresh boot, not a single-enemy substitution. Its module Git blob and
SHA256 match the checked-in scaler; the record also checks native enemy type0x22
HP2 to10. These are native source-equivalent fixtures, not full AP-patched/server
acceptance or a direct one-HP replay.

The bounded Normal/Burning source reasoning in
[742 health scope](ordinary-742-health-scope.md), combined with the continuous
zero-loss trace, supports positive-HP movement without damage boosts or hit
invulnerability. Prefix evidence retains its original scope. Endpoint durability
acceptance is not an exhaustive replay of every intermediate multiplier or timing.

The target node is terminal. It records successful collection, not a reusable
Burning-equipped state, persistent destroyed blocks, or access from217's opposite
arrival. Extending that node would require a separate reviewed postcondition.

## Regression coverage and bounded cost

Tests cover exact291 source identity, Central/291 access alternatives, minimal
hub/key requirements, fixed and live statue policy, permission-versus-equipment,
disabled gating and location categories, no-source and source-behind-target
negatives, whole-policy resampling, all other providers, underwater rejection,
and actual AP permission/hub items placed behind their own chest. Ordinary exits
and the existing RoomSanity location are explicitly preserved.

Each expanded graph contains20 nodes,34 routes and30 renewable statue placements.
Graph/catalog compilation and per-evaluation grant memoization remain unchanged.
There is no new result cache, source-pool pruning or kernel feature. The benchmark
records minimal native, all-items native and full live-pool cases alongside707
using the same evaluator; it measures bounded graph cost rather than a speedup
or whole-generation runtime. See `source_backed_216` in
[the benchmark](ordinary-metal-kernel-benchmark.json).

The ordinary-metal benchmark above records the pre-optimization baseline. The
subsequent per-evaluation source-expansion optimization preserves all 477 live
Positions while reducing this graph from 19,284 to 2,004 dequeues. See
[source-expansion measurements](source-expansion-optimization.md) for the paired
post-integration timings and complete-result equivalence tests.

## Local Sir Kibble Missile alternative

[Trial 187](https://docs.google.com/spreadsheets/d/1DTuy6sDTIiph2MuMsZTJnaZ-kygAi637APy6V6wfVII/edit#gid=10584002&range=A187:L187)
starts in native 212 in Shuffled seed 1074. Normal takes the actual east
arrival into native 216, slides through two ordinary blocks, then swallows
the original fallen Sir Kibble at template 0x088C13EC. The parent itself grants
Missile, so there is no projectile-source exception or carry after acquisition.
Missile clears all six F5 tiles and opens the original chest 0x088C1380,
setting flag 36 mask 16, with 6 HP retained. No AP acknowledgement is claimed.

The generation witness starts only from independently reachable Peppermint
Hub 2 and composes the existing mapped 291→215→212 ordinary feeder with that
reviewed east arrival. The predecessor was not part of the same controller
replay. The exact finite parent must guarantee Missile under the raw source
policy; a mixed RNG pool, an unlock without acquisition, or another entrance
does not qualify. When gating is on, the Missile unlock may be progression
for this chest. This adds one Standard OR alternative, not a new exit or a
replacement for either statue-backed Burning route.

The old seed-fuzz case 141 no longer has a single-target Burning shortage at
this chest. Its fixed enemy roster still contains just one Burning grant,
while the reviewed native 141 left-forward and native 176 Goal 2 drink routes
require Burning on disjoint Flamer and Batafire source families. The generation
audit reconstructs this conservative shared-roster capacity conflict rather
than counting bounded-search exhaustion or a rejected seed as success.

## Local fixed Sir Kibble Smash

Seed 191 (Standard fixed Shuffle, gating and Area Keys off) twice reached
the original n212 east feeder, entered n216 and swallowed original Sir
Kibble body 0x088C13EC. Smash equipped at f1606. No ability is carried
between rooms after acquiring it. Grounded side attacks broke the actual
six F5 cells by f2382; Up at original chest 0x088C1380 set native flag 36
at f2703, still Smash and 6 HP. Omitting inhale leaves Normal; omitting
the strikes leaves the six cells intact; omitting Up leaves the cleared
chest unopened. The only P1 hurt guard was on the initial Normal approach
[f1206, f1403); it did not affect swallow, terrain, or the reward.
Controller trace SHA-256:
`fe23f1b840ac472e8ae3366c9c62262d520df9c197ec4b6e0b8f9a782afefbef`.

The exact route reuses the existing independent Peppermint Hub 2 feeder,
tests the actual fixed source and permission (when gated), and does not
assume a modern live random draw, AP server credit, or a projectile grant.
The independent Hub 2 feeder was also replayed twice in full from the n291
west arrival, with original mirrors into n215 (f1152), n212 (f4485), and the
exact n216 east landing (f5825). The source then equips Smash at f6334,
clears the six F5s by f7110 and awards the exact native chest at f7431.
The omitted actions remain negative; approach hurt prevention is off during
mirrors, swallow, the bank and the award. This does not grant n291 access.
Full-source trace SHA-256
`fc9769adb17ace4ede6aec6b2acc3fda0bf1749a0e95dde9bc7dcb07e4d85f3e`.

## Peppermint Hub 2 east statue, fixed UFO

Seed 279, Standard fixed Shuffle with randomized statues and gating/keys off,
starts at the exact canonical Normal n291 arrival (136,40.996), not at the
statue. Original east statue 0x088C263C at (200,48), STATUE:3538FD, equips UFO
at f1454. D-pad flight and the original mirrors carry it n291(1,8) to
n215(27,29) at f1671, n215(1,2) to n212(74,9) at f2987, and n212(1,2) to the
n216 east landing (44,18) at f4019. This takes exactly three carried room
transitions, no ladder climbing or weight-dependent floor, and leaves the
two ordinary F0 blocks intact.

At x416, Kirby releases fully charged horizontal UFO beams at y104.996 and
y88.996 on dry ground. The six original F5 tiles (x28–30, y5–6) clear by
f4622/f4915. Up opens original chest 0x088C1380, check #3960572, native flag 36
mask 16/event 1 at f5180. Approach/charge hurt prevention is off before
each release, bank contact and the award. Two cold replays match; no statue
contact, no charge, and low charge each fail to open the bank, while omitting
Up leaves the bank clear but earns no award. No AP receipt or One-Hit claim.
Controller SHA-256 `1ce90f6eb6af2fdbf138a8a3504edcd38ed258705a482708790c5433a63c905b`.

The route starts only when the existing Peppermint Hub 2 region is reachable
and respects the Peppermint key and UFO permission when enabled. A fixed
grant on the exact east statue is required; a live roll, the other statue,
or reachability of the target room is not a substitute. The fixture does
not assert AP synchronization or independently verify opening the n290
connector. No other route or UFO movement rule changes.

## Two-crossing fixed Foley Hammer route

On Standard fixed-Shuffle seed 176 with gating and Area Keys off, two cold
controller runs took original n291(1,8) to n215(27,29) at f1152 as Normal.
At the upper feeder Kirby directly inhaled original Foley 0x088C125C after
its fall (callback f3532), and equipped Hammer at f3644. The original Foley
changes from type 0x22 to 0x2E without overwriting its initialized grant.
The fixed-Shuffle patch for this seed includes the original type, not the
fall phase. The separate type 0x9D leaves are not a copy source. The proof
covers the original parent's stable Hammer result, not a live roll or
renewal.

Kirby retained Hammer via n215(1,2) to n212(74,9) at f4472 and n212(1,2) to
the n216 east landing (44,18) at f5812. Hammer clears the two lower dry
ordinary blocks at f6024/f6138, then two unguarded grounded side swings
clear the six upper stock F5 tiles by f7060. Up at original chest
0x088C1380 sets event 1 and the native flag 36 mask 16 at f7368 with
6 HP. The omission controls stop at the expected step without the source,
the lower ordinary-block hits, upper F5 hits, or final Up. No other n216
arrival or AP receipt is claimed. Controller SHA-256
`dcbd5c1c10c3750d880572abf5f260f036b7fffb65f585e03541dcd77af674db`.

The generator starts from independently reachable Peppermint Hub 2 and
requires the Peppermint key and Hammer permission when enabled. Only this
exact two-crossing route is added.
