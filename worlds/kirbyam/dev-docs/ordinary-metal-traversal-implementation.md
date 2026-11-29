> Historical development checkpoints follow. For the current reconstructed
> candidate, see `reconstructed-release-review.md`, the source contracts for
> goal Burning/825, and the recovered environmental route contract. Statements
> below about mandatory Stone/Burning starts describe earlier checkpoints.

# Ordinary-metal traversal implementation checkpoint

This checkpoint prepares directional ordinary-metal rules without pretending
that the complete 33-room audit is finished. **Native 557, native 176 and three directed native 141 passages now have
bounded conditional witnesses. Removing forced Stone/Burning is not safe on
this incomplete evidence.** Other assignments and rooms remain unvalidated. Runtime
patches, starting inventory and item classification are unchanged here. The
foundation baseline is `1cdde1a`.

## Reuse the existing state model

Metal attacks use the existing equipped-ability, source-policy, room-instance,
and consumed-object planner. There is no new dynamic facing, charge, jump or
water-phase state. A reviewed action sequence is one directed edge whose
geometry and controller proof live in an acceptance record. Compilation checks
an explicit provider list and one evidence reference per provider. It does not
claim that nonempty text proves native physics.

The seven direct providers are Burning, Hammer, Stone, Missile, UFO, Smash and
Master. Throw remains the eighth metal-breaking ability, but uses the separate
`metal_throw` physical-object action. A one-use enemy is captured and released
from the reviewed source compartment. The shared `uses_object`/`consumed`
mechanism prevents swallowing it for an ability and then also throwing it.
Unavailable or already-consumed ammunition, another compartment's enemy,
statues, registry-ineligible enemies, renewable objects, and cross-room capture
transport are rejected. The generic enemy eligibility flag is a conservative
minimum, not proof that every remaining enemy is grabbable by Throw; the
room-specific capture witness is still required.
Throw cannot start from swimming. No held-object movement is inferred.

Both direct and Throw sequences remain within one native room. A subsequent
door crossing is a separate edge. Direction, airborne clearance, UFO charge,
Stone transformation completion, and Missile dry launch into water must be
supported by each provider's exact accepted sequence. These details are not
universal capability claims. Unproven reverse routes remain absent.

The `metal` target kind joins the shared installer and source feasibility
checks. The existing conditional-source mechanism now accepts validated enemy
source keys and non-Normal ability names rather than a hard-coded single boss.
Its meaning is unchanged: a partial witness applies only when the finalized
source policy guarantees that output. This applicability test never equips
Kirby, creates an enemy placement, or proves access to that source. An
unreviewed assignment remains unvalidated; such a conditional witness cannot
justify broad starting-inventory removal.

At this baseline, no serialized production route uses `metal`, so separating
Throw from direct attacks does not change an existing accepted room witness.
Existing frozen-enemy identity semantics are preserved through the shared
projectile validator.

## Exhaustive coverage worklist

[The coverage matrix](ordinary-metal-coverage.json) accounts for all **358 F5
tiles in 81 four-neighbor clusters across 33 native rooms**. Tests compare every
coordinate to the independent presence inventory, check exact connected
components, and preserve current AP checks, compartments, logical room-check
helpers and exits. This is a worklist, not a 81-gate implementation.

The [role review](ordinary-metal-role-review.json) gives provisional roles to all
47 initially unknown clusters. Current totals are 25 with no required AP passage,
21 optional non-AP-loot clusters, 17 clusters in three reviewed Normal-bypass
rooms, 11 potential AP exit clusters and seven potential AP check clusters.
A role classification does not certify a whole-room route or accept a provider.
In particular, native502 overhead clearance and native736's top-left exit retain
explicit unresolved questions. Native529 now has fresh default/500% no-loss
Normal Bomb/swim proofs: lower/right approaches join, while fresh upper-left
entry remains a distinct compartment with only its512SUB return.

Native312 F5 uses orange ruin masonry artwork, so collision identity rather
than silver-looking pixels defines this inventory. Native736 cannon-ring F5 is
physical terrain that the native launch attack can break before self-transition;
it is not dismissed as decorative teleport scenery and needs no invented copy
ability requirement. This role review does not add controller shot acceptance.
Public composites omit the final two native tile rows; those crops cannot
prove a safe bottom route. Native510's metal tunnel is an alternate approach to
the existing peg-access chest, not an additional universal requirement.

There are **nine**, not ten, directed legacy edges containing
`can_break_metal` or `can_break_metal_throw`. They cover native 141, 205, 707,
708 and 742. Those permissive tokens are not an exhaustive AP-target inventory:
metal-protected minor chests in 176, 216, 228, 229, 537 and 557 are untagged.
Starting-inventory removal must cover actual checks and routes, not just replace
these nine strings.

The matrix also audits all compact block placeholders: 137 `can_break_block`
alias occurrences, 18 `can_break_floating_block`, eight `can_break_metal`, one
`can_break_metal_throw`, and no literal `CanBreakBlocks` bindings. The alias
still calls the permissive `CanBreakBlocks` helper; many uses describe ordinary
Normal-breakable terrain, so these counts are not metal-gate counts. The shared
eight-ability constant is descriptive and never supplies equipment or Throw
ammunition. Native collision geometry and actual AP targets remain authoritative.

Important unresolved examples:

- Native 205 has two clusters. The accepted aerial-Hammer floor plug is only
  `(21–22,8–9)`; `(24–26,3–4)` and the source/whole chest-room route are separate.
- Native 537 Beginning Notes is behind a floor plug, not a generic horizontal
  wall. The proposed Normal drop-shaft bypass from native 538's reverse entrance
  at `(44,3)` failed controller testing: the `0x0F` shaft cap could not be
  descended with Down/Down+A. Do not infer a bypass from an apparent grid opening.
- Native 557 now has the bounded, layered witness below. A combined actual
  defeat, acquisition and chest-collection replay remains uncompleted.
- Native 814 and 819 retain their existing controller-proven Normal exits.
  Those proofs do not grant access to their optional metal-protected loot.
- Native 707 has no capture object at the upper firing position. Throw cannot
  carry a lower enemy up to the shaft.

## Native 557 Goal 1 tomato: bounded conditional witness

`metal_557_goal1_tomato` targets only
`MINOR_CHEST_RAINBOW_ROUTE_1_GOAL_1_OBJECT_01`. The original local witness
applies when the finalized `MASTER_HAND` source policy guarantees Smash,
including native/excluded sources and a deterministic Smash assignment.
A multi-outcome live-random source or possible Normal outcome does not
qualify for that witness. The independently reviewed Burning paths are
separate alternatives; unsupported approaches are not declared impossible.

[The acceptance record](ordinary-557-smash-acceptance.json) separates three layers:

1. **Actual-entry controller access.** Native556 door `0x87C31C` transitions to
   557 at `(24,72.996)` as Normal. Rightward descent, the shelf and ladder reach
   the actual, unchanged Master Hand arena. A continuation reaches the boss
   floor and walks left to `(268.656,328.996)` as Normal with four HP remaining.
2. **Native source/capture proof with the existing ordinary-combat assumption.**
   Master Hand template `0x088B9358`, type `0x3E`, starts at `(440,264)` before
   the metal barrier. `InitObject` reads its ability from table `0x351C1E`,
   native value22 (Smash). Shared defeated-miniboss and inhale code retains a
   capture interval and passes its current `kirbyAbility` to `sub_080547C4`.
   This is the usual defeatable/swallowable miniboss-source assumption used by
   existing traversal witnesses, not a newly completed Normal fight replay.
   After successful in-arena capture, the open floor corridor x15–30/y19–20,
   solid floor y21, and walk-off platforms connect to the launch position with
   no extra copy ability, water or metal barrier. No claim covers every possible
   knockback/body position.
3. **Isolated AP-patched move and collection.** A disclosed physical Smash
   essence replaces Master Hand in this separate fixture. From the right-hand
   floor, two grounded Left+B Hammer swings while advancing clear13 of14 F5
   tiles. Only `(10,18)` remains. Walking into the pocket and pressing Up sets
   native chest flag6 and emits local AP event `0x088B9280` (counter0 to1), with
   Smash equipped and six HP. The essence is not proof of actual Hand acquisition.

The four-node graph starts Normal, reaches the arena source, carries the acquired
Smash along the reviewed common floor, and performs that exact dry attack
sequence. It adds no persistent opening, retry, reverse traversal, or free
ability start. The Goal exit and room visit remain independent of the chest
rule; a Normal Goal-door replay is not claimed here.

The record does not establish a combined actual Hand defeat/swallow/chest run,
randomization/unlock gameplay, server acknowledgement, battery-save reload,
damage-free access or one-hit-mode acceptance. Python policy/gating tests are
separate from the isolated fixture, whose ability gate was disabled. The source
contract was independently reread at native revision
`7d969fbce14fdc838d2c1ea01389717fb96c3189` in
[`object.c`](https://github.com/jiangzhengwenjz/katam/blob/7d969fbce14fdc838d2c1ea01389717fb96c3189/src/object.c):
`InitObject`, `sub_0809C48C`, and `sub_0809D060`/`sub_0809D1E0`.

### Native 557 local Sparky Burning

A generated Standard Shuffle seed 183 physically equips Burning from the
original n556 Sparky (`0x088B90F0`). It is a direct fixed copy grant, not a
live roll, retryable source or projectile. The native route relies on
independently reachable Rainbow Room 1-10. The actual n554 (44,26) mirror
arrives in upper n555 (8,3), x120/y40.996. As Normal Kirby, descend and
spray the original underwater Bomb cluster, then slide through the original
lower F0 packing. The native n555 (11,58) mirror reaches n556 (2,6),
x24/y88.996, as Normal. P1 hurt protection was used only on the hazard
approach, frames [1251,3838), and was off at the native portals. The
underwater Bomb cluster changes at f2737-f2749, the lower F0 breaks at
f3576/f3673, and n556 arrives at f3915. Two cold repeats reproduce it;
omitting the downward water attack, slides, or last mirror blocks that
prefix. Controller SHA-256:
`29ba170d6a9fe43304ec1190672d296e87fd9da5d20f1afa2e6905dc6835dc8b`.

In the separate continuous lower-n555-to-chest replay, inhale the exact
original Sparky (callback f1654, Burning f1724), retain Burning through the
original n556 (74,8) mirror to n557 (2,5) at f2379, then defeat original
Master Hand `0x088B9358` with Burning retained (zero HP f4305). The guard
is off before the decisive dry bank attack at f4520. The bank is clear by
f4555 and the exact tomato chest `0x088B9280` sets native bit 6/event 1
(AP check `3960581`) at f4642, with 6 HP and Burning still equipped.
Two cold repetitions match; omitting source, combat, final bank attack
or Up yields no reward. Controller SHA-256:
`ba32d8e6ed2fca962e19aaf7dc9861572ff63f6b1ae5c3f9f55af41ed0b8c62d`.

A stronger uninterrupted replay from n554 also reproduces the whole route.
The original Sparky equips Burning at f4478; n557 is entered at f5133.
Master Hand has zero HP at f6638, the final external guard is cleared at
f6883, the bank is fully open at f6925, and the exact native chest awards
at f7005. Both cold runs matched; four controlled omissions did not award
the chest. Whole controller SHA-256:
`b95088c2cbff7df06955c8c189fe909e0235208ffce4c4e7a70dddcc3985a45d`.
The shorter feeder replay separately records the physical Bomb and F0
omissions in finer detail.

The new chest-only path requires the exact fixed Sparky grant, permission
when gated, and the independent n555 entrance. It has one room crossing
while carrying Burning and all mirrors are within Rainbow Route. It neither
exports any persistent arena/bank state nor changes the existing exits,
visit check, local Smash or long Burning routes. The native replay is
ungated and keys off; no AP acknowledgement, One-Hit or exhaustive
enemy-health claim. Tracker reconstructs the saved seed 183 policy with
Sparky set to Burning. Current Generator/Tracker archive verification uses
seed 186, which naturally chooses the same fixed grant, rather than
assuming that later source planning retains the saved seed 183 assignment.

### Native 557 first Rocky Hammer

In fixed-Shuffle seed 205, the actual native n110 lower mirror (12,68)
takes Normal Kirby to n554 (4,4) at f1162. This begins at the same landing
obtained from the existing n110 gate, not at a presumed unrestricted n110
start. The independently reachable AP source region is Rainbow Room 1-09;
its only incoming edge is the existing Room 1-08 exit. The source or chest
cannot supply that entrance's requirements.

Normal swallows the exact first original Rocky `0x088B8AF8` (callback f1218,
Hammer f1323) before the first equipped crossing. Keep Hammer through
n554 (44,26) to upper n555 (8,3) at f2025, use the ordinary underwater
Down+B and original low F0 sequence while retaining Hammer, then take
n555 (11,58) to n556 (2,6) at f4778. The exact n556 (74,8) mirror arrives
at n557 (2,5) at f5849. Three crossings carry Hammer; no other grant is used.

Kirby defeats the original Master Hand with Hammer retained (zero HP
f7783). The P1 hurt guard is off by f8068; an unguarded approach trial
lost Hammer near the arena, so this is not a no-hit combat proof. Three
ordinary grounded left-facing hammer swings clear all 14 original F5 by
f8195; Up at the
original `0x088B9280` sets native bit 6 and event 1 at f8383 for exact
check `3960581`, with 6 HP. Two cold runs match. Omitting source, combat,
bank swings, or Up yields no reward. Controller SHA-256:
`f5a2d523195551b4c0e88be437f8ddcb1786888a740ec45b094e9eb4afa22336`.

The witness only adds a chest alternative for a matching fixed Rocky
grant, with Hammer permission when gated. The original mirrors and
upstream gating remain authoritative. No live roll, reverse path, new
exit, AP acknowledgment, or One-Hit/high-health guarantee is claimed.

## Native 176 Goal 2 drink: defeat boundary and Burning

`metal_176_goal2_drink` binds only
`MINOR_CHEST_RAINBOW_ROUTE_1_GOAL_2_OBJECT_01`, when finalized `BATAFIRE`
guarantees Burning. Its four nodes distinguish entry, defeated arena, launch and
chest. Fixed-Hammer and the separate Giant Rocky-to-Throw alternatives are
supported below; other source assignments remain unvalidated. The nine upper-left F5
singletons and the existing goal exit are not gated by this witness.

[The acceptance record](ordinary-176-burning-acceptance.json) keeps these layers
separate:

1. Actual 175 door `0x880934` enters 176 at `(456,40.996)`. Controller-only Normal
   descent reaches the native boss floor `(184.652,616.996)` and walks to the
   active arena boundary `(248,592.996)`, still at 6 HP.
2. Native Batafire `0x088BAE50`, type `0x3B`, uses table `0x351BD6` (Burning 3),
   subject to the actual randomized source policy. Shared defeated-miniboss
   handling and swallowing supply the copy. Defeat also increments matching room
   state slot 1. `sub_0811D508` consumes that state and deletes scroll lock
   `0x088BAEBC`; `ScrollLockDestroy` restores camera and motion boundaries.
   Ordinary boss combat and successful in-arena capture remain explicit source
   assumptions. This is not a combined defeat/acquisition replay.
3. The isolated AP-patched fixture substitutes a Burning essence and relocates
   only that scroll lock outside the room to simulate the source-proven
   post-defeat state. Terrain, attacks and chest are unchanged. Walk to
   `(249.996,591)`, press A for two frames, then Right+B. One airborne horizontal
   charge clears all six F5 tiles at `(16–18,35–36)`. Walking right and Up emits
   chest event `0x088BAEE0` and sets native flag 9. The negative essence-only
   control stayed clamped at x248 despite clearing the first column, showing why
   the defeat boundary cannot be omitted.

A separate [actual-source replay](ordinary-176-burning-acceptance.json) now
verifies the same route using the original objects. Two identical runs start
beside the lower n176 Waddle Doo using only a startup-position fixture. Kirby
gets Beam from Waddle Doo, lands 15 two-damage hits against the original
Batafire, drops Beam, and inhales the defeated body to copy Burning at frame
8461. The P1 hurt guard used during acquisition and combat is removed before
the Burning launch. The original six F5 tiles clear at frames 8547, 8554 and
8561; Up opens the original chest at frame 8702 and sets native flag 9
(AP check 3960583). Omitting Right+B leaves all six tiles and the reward
unchanged; omitting Up clears the tiles without awarding the chest.

This complements, rather than replaces, the historical split fixture. It does
not join the older n175 entry trace to the lower Beam acquisition, establish
an AP server acknowledgment, validate One-Hit Mode or live grants, or add a
generation route.

### Native 176 defeated Batafire Throw payload

The Standard Shuffle seed 173 sets the original near-west Giant Rocky
(`0x088BABC0`, n175) to a fixed Throw grant. The independent logical
entrance is Rainbow Room 1-19, entered from n173 (1,38) to n175 (87,6).
The stock corridor is traversed west as Normal from that far-right landing;
it is not necessary to open the Goal 2 chest or obtain any ability in n176
to reach Giant Rocky. After swallowing it, carry Throw through the original
n175 (3,2) mirror to n176 (29,3): just one carried room crossing. The
canonical ingress/capture witness watches the original swallow callback
at f2335, Throw at f2392 and actual n176 entry at f2754, with 6 HP.
The hurt guard is confined to hostile n175 approach/retention and is off
before the last mirror. Two cold repeats match; omitting the inhale or the
last mirror breaks the reproduced prefix. Controller digest:
`d04965644834d45f3c2e85c9a02f7d9764380ee38e399e0f62afc0c8a1e2c084`.

A separate cold source-to-check fixture starts by the same original Giant
Rocky and enters the same n176 mirror. Retaining Throw, Kirby catches six
Batafire fireballs as ammunition for three damage hits (12, 12 and 6).
These are Throw captures, not projectile copy grants. Defeat releases the
arena. Catch the original `0x088BAE50` defeated body at f12459, the one-use
payload for the bank. The hurt guard is off at f12468. A four-frame jump
and dry horizontal throw at f12469 clear all six F5 at x16-18/y35-36 by
f12494. Walk right and press Up at `0x088BAEE0`: one native event and flag
9/mask 2 at f12733, AP check `3960583`, with 6 HP.

Two cold endpoint repetitions match. Omitting source, combat, original-body
capture, terminal throw or chest input produced no award. There are no
door/timer/enemy patches beyond the disclosed startup. Endpoint controller
digest: `dddd685a205914d29bbdd7855ae491b52a8baaf0175d5f6274a219932c8c3374`.
The canonical whole-source replay independently joins both boundaries.
It starts at n173, takes the real n175 entrance at f1162, observes original
Giant Rocky captured at f2335 and Throw awarded at f2392, then enters n176
at f2754. Batafire reaches zero HP at f14404 and its original type-59
(0x3B) corpse capture occurs at f14594. The guard is off at f14603,
the horizontal throw releases at f14604, and all six tiles clear at f14644.
Up at the original chest sets native flag 9 and event count 1 at f14915.
Two cold repetitions matched and five omission controls yielded no award.
Canonical controller SHA-256:
`d8fb519ddf0862ca56e102fe1090884b92a40d22bf7e364b86c36453f73a0581`.
The shorter controller packets are corroborating fixtures, not a substitute
for the uninterrupted evidence.

This branch requires actual fixed Giant Rocky Throw and the Throw permission
when gated. Merely reaching n176, carrying an unproven projectile, or
possessing the unlock does not grant the route. The original local Burning,
local Hammer, and carried Burning witnesses, RoomSanity, Goal Game and
the exiting portal are unchanged. This proves no live RNG drop, AP event
receipt, One-Hit run, or exhaustive enemy-health profile.

A separate generated seed 219 matched the archived settings and kept the fixed
Throw grant (Area Keys on, gating off, 84% No Ability, 10 HP and 234% enemy HP).
Two whole cold runs from n173 matched: after six successful hits the original
Batafire's 70 HP reached zero at f57605, the hurt guard was off at f57786,
and the original corpse throw cleared all six F5 cells at f57828. The exact
chest set flag 9 at f58104 with Throw and 10 HP. Omitting the source, body
capture, release or final Up left the chest unawarded. Controller SHA-256:
`e10e94988c5bdc113ef7f302031f45a31d4461253fc49c4d056955d7ce4ead6c`.
This is not a playthrough of archived seed 314579376 or proof of access before
n173; the exact archive replay is verified in Generator and Tracker separately.

Burning remains runtime-ungated/precollected at this checkpoint. Tests separately
simulate later Burning gating to check missing permission, physical source and
self-lock behavior without changing production inventory or classification.
The fixture does not prove randomized unlock handling, server acknowledgement,
battery reload, or a full actual-source playthrough.


An exact fixed-Shuffle Hammer alternative also works. In seed 105100 with
gating and keys off, native Batafire produced Hammer from the original
defeated body (table 0x351BD6). Two identical controller replays cleared the
six F5 cells using grounded forward Hammer and opened the same native flag-9
chest. The P1-only hurt guard was removed before the stance, bank and reward.
Omitting Hammer left all six tiles intact; omitting Up left the chest unopened.
The recorded offline Beam-assisted combat does not prove Beam availability in
every generated profile and is not an added logic prerequisite. The alternate
requires the exact fixed grant and ability permission if gated. A live roll,
other grant, or ownership of Hammer by itself does not qualify.

Source release logic was independently checked at native revision
`7d969fbce14fdc838d2c1ea01389717fb96c3189` in `src/object.c` and
[`src/scroll_lock.c`](https://github.com/jiangzhengwenjz/katam/blob/7d969fbce14fdc838d2c1ea01389717fb96c3189/src/scroll_lock.c).

## Native 141: directed banks and preserved arrival sides

Current source coverage is extended by [the carried-Burning contract](carried-burning-source-contract.md).
All three target rows now OR the local witnesses below with independently
accessible hub-source itineraries. The reverse row's new alternatives reach the
lower destination before either bank; they are not physical reverse attacks.
The following paragraphs describe the original conditional local-source checkpoint.

Three metal targets apply only when actual `FLAMER` guarantees Burning:

- `metal_141_left_forward`: lower to inner corridor through F5 `(5–6,7–8)`.
- `metal_141_right_forward`: inner to east corridor through F5 `(27–28,9–10)`.
  This uses the complete lower-source carry and explicitly requires independent
  access to the lower compartment. Reaching inner does not equip Burning.
- `metal_141_left_reverse`: inner to lower, using the separate upper Flamer and
  an independently demonstrated leftward attack.

The two forward graphs reuse one finite lower-source fragment. Neither an
inventory unlock nor a previously opened bank becomes starting equipment or a
persistent event. The second graph's lower-region dependency is registered for
AP reachability reconsideration. Unknown source assignments retain prior
placeholders and remain unvalidated.

[The controller record](ordinary-141-directed-burning-acceptance.json) proves
actual 543 entry, lower Flamer `0x088B78E8` capture, retained Burning and both
forward banks, with all eight F5 cleared and 6 HP. A separate actual 545 entry
uses a Normal slide to activate the right Bomb trigger, captures upper Flamer
`0x088B7810`, drops beside the `0x0F` cap and clears the left bank in reverse.
That chain ends with 5 HP and leaves the right bank closed. Both copies are
acquired from unchanged native enemies, without essence or imported equipment.
[The second lower arrival](ordinary-141-lower-arrival-join.json) proves actual
143 entry joins the lower-left platform as Normal, with all eight F5 intact,
ending at 5 HP. These are not damage-free or one-hit-mode acceptance claims.

[Native door records](ordinary-141-door-topology.json) establish four arrival
sides: 543/143 enter lower, 144 enters east of the second bank, and 545 enters
the top-right Mustard corridor. Two logical subregions preserve the latter
arrivals instead of placing them in lower. The physical room retains one
room-sanity check in a sink reachable from every compartment; that sink never
unlocks another compartment.

Explicitly Normal flight proves east to top through the `0x0F` caps upward.
There is no reverse downward-cap edge. Normal flight/drop beside the left cap
connects inner to the upper-left source pocket. Actual 545 entry proves the
right Bomb trigger opens top-right to that pocket. The separate
[fresh-wall reverse acceptance](ordinary-141-reverse-bomb-acceptance.json) now
proves the opposite direction: after dropping Burning, Normal floats beside
the cap, uses an air puff on the left trigger21,1 and crosses to the Mustard
side at544.914,56.996 with6HP. Both Bomb triggers and the wall are read intact
before the action and cleared afterward; the right F5 bank stays closed. This
is not reuse of the previously opened top-entry wall. The existing
`can_break_floating_block` edge already permits the demonstrated Normal action
and needs no new ability gate.

The accepted forward metal route stops in the east compartment. Outward Mirra
and native 144 doorway traversal remain unresolved by this record. Their
original `can_mirra` requirement is preserved on the separate doorway edge,
not certified by standing near it. The native 144 incoming record establishes
its arrival side, not an accepted outward crossing.

## Native742: source carry, clean history and joint completion

The local witnesses below are now ORed with the source-backed 707 → 712 → 741
carrier in [the current contract](carried-burning-source-contract.md). The two
clean target rows no longer retain a conditional fallback. The unvalidated dirty
upper-return-to-Warp shortcut is omitted from the AP graph.

`metal_742_sparerib` and `metal_742_lower_to_warp` share a finite main-Flamer
prefix from actual712 access (`ROOM_2_13`), through741 source `0x088BD8AC`, to the
first742 lower arrival. Each target then uses a separate atomic Burning-required
sequence through the timed120-frame door, shaft Bomb11,9 and top F5 row20..21,6.
The lower F5 row, outer Bomb19,12, door Bomb26,12 and roof24/25,8 remain unchanged.
Inventory permission alone cannot equip Burning or invent the source prefix.

The [no-loss native record](ordinary-742-no-loss-source-acceptance.json) replaces
an earlier damaged trace. The [full500% enemy-HP record](ordinary-742-all500-acceptance.json)
uses the exact production scaler, prompt avoidance and Normal inhale/spit rather
than relying on a one-hit kill of durable Doos. Chest flag17 changes0 to2; the
separate Warp branch actually enters705. The chest variant may deliberately
end Normal. Both outcome nodes are terminal, and regression tests forbid using
the abstract success as a reusable Burning-equipped postcondition.

Separate target queries alone would not prove that one finite copy supports
both checks. The [same-visit continuation](ordinary-742-all500-combined-checks.json)
resumes the collected chest as Normal, handles a Doo that reappears on camera
return and reaches705 without reset, reentry or another copy. It preserves the
chest flag and avoids the roof spike at26,4. All accepted replacement chains
have per-frame zero-loss audits, not just sampled final health. The
[health scope review](ordinary-742-health-scope.md) explains source-backed
positive-HP equivalence without claiming a direct AP1HP or network replay.

Native741 lower and upper doors now land in distinct742 compartments. The upper
return is `UPPER_RETURN`, with no edge to canonical lower or the chest. Both
arrivals reach one room-check sink; that sink has no outgoing edges. The former
disconnected `UPPER_LEDGE_SPAWN` alias is retired. The former upper-return-to-Warp
edge used a permissive legacy token rather than an accepted route. It is removed;
a pure graph regression restores that shortcut counterfactually and demonstrates
that it bypasses the source-backed lower rule. The lower742-to-upper741 route
retains its older requirements and remains unvalidated. No dirty-return witness
or clean-layout reset assumption is installed, and starting abilities are unchanged.

Applicability requires a globally guaranteed Flamer-to-Burning policy. Mixed
live pools and unsupported assignments retain prior rules and remain unvalidated.
No Flamer renewal is inferred from a Doo's observed camera respawn. Starting
inventory removal still requires complete supported-source and remaining-room
coverage. The original design and its synthetic dirty-state fixture remain
available in [the742 design](moonlight-742-implementation-design.md).

## Cost and verification

The [paired Python 3.12 benchmark](ordinary-metal-kernel-benchmark.json) compares
this kernel with `1cdde1a`, excluding imports and graph compilation. Existing
Mini 134, peg 605 and Heave-Ho 102 keep exactly 7, 18 and 4 reached states.
Twelve warmed paired samples gave median evaluation times of 16.25 vs 16.12,
47.32 vs 49.97, and 8.01 vs 8.28 microseconds respectively (new vs baseline).
Ranges overlap; this is no speedup claim or whole-generation benchmark.
A synthetic two-node Throw action reaches four states and takes 10.34
microseconds median. It measures kernel cost, not native room acceptance.
The new conditional557 graph reaches nine states and takes 18.01 microseconds
median with the reviewed source assignment and owned Smash permission.
The native176 graph also reaches nine states; a separate twelve-sample warm
measurement is 19.38 microseconds median. The kernel is unchanged, so the earlier
paired baseline samples are retained rather than presented as a new comparison.

Focused tests cover provider narrowing, unreachable sources, permission versus
equipment, source-policy uncertainty, physical ammunition availability and
consumption, no reverse or cross-room capture transport, swimming rejection,
per-provider evidence, and exhaustive worklist consistency. Native and AP-ROM
acceptance are separate from these Python semantic tests.

Native141 adds no kernel dimensions. Its forward-left, full lower-source
forward-right, and reverse-left graphs visit 9, 13, 9 states, respectively.
Twelve warmed samples measure 19.58, 28.63, 22.04 microseconds median. These are fixed-point
evaluation costs, not whole-generation or AP reachability benchmarks.

Native742 adds no kernel fields or global flags. Each target uses four nodes,
three routes and one finite source, visiting nine states. Twelve warmed samples
measure19.07 microseconds for chest and20.16 for Warp (median fixed-point cost).
The prefix is serialized once; each terminal action cites its own accepted
continuation and the joint-completion proof. This is not a whole-generation
performance measurement.

## Native707: unconditional statue-backed exit

[The707 contract](ordinary-707-source-carrier-contract.md) adds one target with
two OR graph alternatives, using independent Central Circle or Cabbage592 access.
Both reuse actual ordinary hub statues and exact hub/key guards, then import
Burning through790→706→707 to the712 exit. The physical suffix has no source,
recovery, reset or persistent-open credit. Its terminal action accepts only Burning.
Unsupported policies remain closed, with existing bounded shuffled-policy search
and documented live-statue retouch fairness; there is no legacy fallback here.

Default and production-scaled500% native carrier traces retain Burning without
health loss through the actual712 transition. They supply imported equipment via
a disclosed synthetic790 statue and do not impersonate the separate real592
acquisition/hub-prefix proof. No local enemy or alternate709 arrival is accepted.
Starting-inventory removal still awaits remaining route and option coverage.

Each graph reuses19 nodes,33 routes and30 renewable statue placements. Minimal
vanilla items visit27/25 states in129/116 microseconds median; all route items
visit290 states in1.72/1.64 milliseconds. Five warmed1,000-evaluation samples
measure fixed-point cost only. The larger bounded search preserves legitimate
shuffled statue alternatives without duplicating policy or adding state dimensions.
The full live-statue pool with documented retries visits452 states and costs
19.31/18.70 milliseconds median (five samples of200 evaluations). Compilation and
per-evaluation grants are cached, not the inventory-dependent fixed point. There
is no existing post-guarantee output filter; permission-based pruning would be
unsound for mixed finite grants. This bounded cost is disclosed rather than hidden
behind a new kernel feature or duplicated source-specific paths.

### Native 557 local Flamer Burning

In genuine fixed Shuffle seed 182 at 253% enemy health, Normal takes the
n555 to n556 west mirror (frame 1162) and directly swallows the first
original west Flamer `0x088B9114` (callback 1529, Burning by 1567).
The independent n554→n555 arrival is already witnessed by the shared west
approach. Burning crosses one mirror, n556 (74,8)→n557 (2,5), by frame 2211.
The same ladder, original Master Hand fight, and dry F5 bank as the Sparky
alternative lead to the exact tomato `0x088B9280` (AP #3960581). Master Hand
falls from 101 HP at frame 4477, the F5 bank is fully clear at 4825, and the
native award event and bit 6 rise at 4915 with Burning and all six HP. Both
cold replays were hitless without damage protection or writes during play;
omitting the source, boss attack, final bank attack, or chest input
prevents the corresponding milestone. The seal certifies this native
source and enemy health multiplier, not the exact hosted case 399 native
playthrough or an AP receipt. Controller SHA-256:
`4c6fa7b1f9661dbe4934c574145d5e5dd85e8032c729217160a7e7b582d1700e`.

A second genuine seed 182 build at 1 minimum/maximum HP and 253% enemy
health also produces the exact hitless frame-4915 award with 1 HP and
Burning retained. Both cold runs and the same omission controls pass.
Controller SHA-256:
`e403c0d22a0103ccd5feb915482097beecde8f4b95f94ab5a33110a3ee0443d2`.
