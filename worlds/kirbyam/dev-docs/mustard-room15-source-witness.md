# Mustard Room15: bounded Bomb placement and timed gate

This is one complete solo alternative for native533's small switch, not a general ranged-attack or Phone provider list. It adds only the native533→325 exit rule when the actual Foley source is guaranteed to grant Bomb. A separate [UFO top-charge graph](mustard-room15-ufo-source-witness.md) now covers guaranteed UFO from the same source. Other assignments now remain out of logic unless covered by a complete reviewed alternative (see issue #1099 below). Bomb is already a progression item and remains subject to the ROM's ability-permission gate.

## Actual source and entry

The accepted cold-boot fixture changes startup coordinates to Rainbow Hub4/native590 and moves AI starts to101. It does not replace enemies, abilities, terrain, doors or payloads. From Normal, the replay enters534 through its actual lower-left Hub4 door. It inhales the native Twister, spits that payload away, then inhales the native Waddle Dee and spits it into the lower Bomb Block barrier. It climbs around the right side, deflates while moving left to dodge Bronto Burt, and uses Normal air puffs to open the upper Bomb Block barrier and clear the star at the533 doorway. These are actual payload/action sequences, not Copy Ability inventory grants.

The actual534→533 arrival is(616,264.996). The replay flies around the lower obstacles and returns through the upper-right viewport before approaching Foley at(224,64), template0x088C2714. The earlier falling Foley is not treated as an inexhaustible randomized source. One final physical acquisition grants Bomb. The graph starts at independently reachable REGION_RAINBOW_ROUTE/ROOM_1_HUB_4; generic534 or533 reachability cannot supply this approach.

## Attack and completed crossing

At frame4457 the player presses B for one frame, then Down+B for30frames. This places Bomb beside the barrier rather than merely crouching or throwing it away. After retreat, the explosion activates small-switch template0x088C26F0 at(312,144). The player crosses the timed gate0x088C26CC and enters the actual325 door at frame4890. The graph's terminal pose represents this completed sequence. It does not give persistent switch credit or gate other exits, checks or RoomSanity.

Matched controls remove only B from those two placement segments. They acquire the same Bomb and follow all other inputs but remain in533. Both positive and control runs were repeated with production enemy-health scaling at100% and500%. Every gameplay frame1085–4958 has HP6, no decreases, no runtime writes and no state restoration. This supports a no-damage movement sequence; it is not a direct1HP or patched-AP-ROM replay. Health scaling is applied before boot, not by editing live health.

The compact acceptance manifest is [mustard-room15-bomb-acceptance.json](mustard-room15-bomb-acceptance.json). It retains input/reproducer/ROM/bridge hashes, full positive input sequence, selected checkpoints and matched control results. Original USA SHA1 is274b102b6d940f46861a92b4e65f89a51815c12c. Native source revision is7d969fbce14fdc838d2c1ea01389717fb96c3189.

## Limits and alternative composition

The source condition is guaranteed FOLEY→Bomb, including equivalent shuffled assignments, not a prediction of finite random rolls. No other attack's carry, placement, range or timer is inferred. Foley's own environmental explosion is a separate unproven alternative. The upper534 fixture-only experiments are superseded by this Hub4 approach.

Future reviewed ranged, environmental or Phone alternatives for this same exit belong in the same target row, switch_533_room16, as alternative complete graphs. Separate add_rule calls would combine with AND and must not be used to require both Bomb and Phone. Ordinary solo alternatives remain part of the outstanding investigation; this bounded subset is not completion of PR1052's broad scope.

## All-policy access rule (issue #1099)

The timed Room15 → Room16 edge now always enforces reviewed source-backed access.
Policies outside the guaranteed-source subset explicitly close the edge; supported
policies use the existing reviewed traversal graphs.
Unsupported Foley assignments, mixed live-random results, and failable finite
sources no longer bypass that rule. Ability ownership alone does not equip Kirby,
and Phone is not assumed to supply an unreviewed alternative. Missing source-policy
data also keeps this edge closed. Supported Bomb/UFO/Ice and Advanced-only Crash/Magic
witnesses retain their existing entry, equipment, permission and crossing checks.

This is an optional progression route, not an unconditional generation constraint:
the existing Room15 → Room17 → Room18 route bypasses Room16. Room16 itself contains
only its optional RoomSanity check; the bypass does **not** grant access to it.
RoomSanity and the 100% Game Completion goal independently require this visit.
Issue #1124 adds the Room16 visit to the early source feasibility filter for
either obligation, in both Full and Minimal accessibility. Selecting 100%
does not enable RoomSanity AP checks. Shuffled mode searches
the same bounded deterministic policy stream; a candidate must pass this witness
and the existing source checks together. The accepted mapping is shared by logic
and ROM patching. Off retains vanilla Foley Bomb. Completely Random cannot
guarantee an eligible finite Foley grant, so this combination reports an early
error. Shuffled with 100% no-ability weight also reports an early error. With
RoomSanity off and a different goal selected, the source filter still does not
resample to qualify this optional exit. Final validation continues to check every enabled check, including actual
entry and progression. This is not proof that unreviewed routes are impossible.

The applicability check uses the unfiltered source policy. It must not infer a
guaranteed finite grant from the currently owned subset of ability permissions:
collecting another permission could widen the live-random pool and invalidate
that inference, violating monotone access rules.


### Fuzzer rejection evidence

The final all-check validator still rejects unsafe outputs. For an exact,
single-player Room16 source/Advanced-option exclusion, it also logs the actual
raw source policy and seed. The optional fuzzer classifier reconstructs that
policy independently and checks the current target contract, rolled options,
terminal exception, and reproducer. Qualified sources, missing proof, other
infeasible checks, and full-accessibility placement failures remain unclassified.
Raw failure counts and the minimum 50% playable-generation floor are unchanged.
See `issue1099-fuzz-replay.json` for the bounded 119-case replay audit and the
separate fresh local fuzz result; neither establishes native gameplay coverage.

The normal-logic [Ice alternative](mustard-room15-ice-source-witness.md) also
requires guaranteed Foley→Ice, natural acquisition and one witnessed camera
respawn for a distinct finite frozen projectile. It does not qualify arbitrary
carried Ice, mixed/failable grants or unlimited source retries.

## East Hub4 stock timer Bomb

The fixed-Shuffle seed 176 controller witness starts at the canonical lower
Hub4 landing, native 590 (8,8), x120/y136.996, with Normal and 6 HP. The
matching real AP-owned Central portal (native 801 at (15,4)) was separately
replayed on seed 1259. The controller-only seed 176 fixture moves the startup
pose only; it touches the exact original east statue 0x088B6908
(`STATUE:353903`), acquiring Bomb at f1268. Carry it through n534 (f1450)
and into n533 (f3130). No local Foley grant is used.

The native switch delay at ROM 0x8C2708 remains `00 00`. In the two cold
repeats, the switch opened at f4587, Kirby crossed at f4653, and the original
mirror entered n325 at f4887. The damage guard was off for the timed switch
and mirror. Omitting Bomb placement left the gate closed; omitting the last
mirror input left Kirby in n533. Canonical public-safe controller digest:
`03b5ba222149047bc8959c29a7a4d4028902b66b8f164cbecb2767fa69ea40db`.

The rule accepts only a matching fixed Shuffle grant and independently
reachable Central upper platforms with the **Rainbow Route North Hub
Connection**. It respects the Mustard Area Key when enabled and requires the
Bomb unlock under gating. This witness is for the Room 4-16 entrance only:
no live statue rolls, no timer patch, no generic ranged-switch whitelist, no
Mustard Map chest, and no AP acknowledgement in the controller trace.


## West Hub4 stock timer UFO

This fixed Shuffle alternative starts from the same independent Central
upper-platform mirror, Rainbow Route North Hub Connection and Mustard
Mountain Area Key if enabled. Standard seed 171 starts the seamless native
replay at the exact canonical lower n590 landing (8,8), as Normal. The
original west statue `0x088B6830`, `STATUE:3538FC`, equips fixed UFO. It
takes n590 (14,6) → n534 (3,19) at f1769 and n534 (3,4) → n533 (39,17)
at f3346. Clear the early Twister and dry F0/linked chain with UFO while
flying; neither ladder climbing nor a weighted floor is used.

At the reviewed dry shot lane, fully charge and fire left. The original
switch `0x088C26F0` activates f4302 and the gate `0x088C26CC` opens f4303.
Use actual n533 (7,3) → n325 (4,20) at f4525. The stock timer field remains
zero: there is no retiming, standing-weight workaround, or exported open
state. Kirby keeps UFO and 6 HP throughout without guard or runtime writes.
Two matching cold runs and exact omissions of the west source, early
Twister clearance, switch charge, and final Up were sealed together.
Controller SHA-256:
`6ffaf4cea5c6ccf15ce2756a4589bc84e1e2763b34bc2e83c2fc4eb40b2dea09`.

The native replay did not collect AP access items or test One-Hit. The
route is available only to fixed Shuffle with that exact original statue
grant and UFO permission when gated. The enemy no-ability weight does
not in itself supply or forbid a fixed statue grant. Unsupported,
nonrandomized-west, or arbitrary live outcomes do not gain this route;
the separate live Normal timer and local Foley logic stay unchanged.


A separate generated seed 171 optional-visit policy at 100% enemy
no-ability weight was replayed just as cleanly, with original Foley
granting Normal and the fixed west statue still granting UFO. Its
two cold runs and four omission controls are sealed as SHA-256
`7373d66a0f1727e9c316a8a9ce1847119980065f61719f1e10a80f1b5af4afd7`.
That does not make all required-visit profiles at that weight valid.
Exact generation seed 218 with RoomSanity on and weight 100 starts with
the qualifying fixed west grant, reaches the required Room 4-16 check
in Generator and Tracker, and still emits a zero stock timer token.
Removing only the west route makes that exact profile fail the unchanged
source preflight. No cross-mode patch option changed.


## East Hub4 stock timer UFO

A second fixed Shuffle witness uses the original east n590 statue
`0x088B6908` / `STATUE:353903`. This is not the east Bomb route:
its qualifying immutable assignment is UFO. Generated seed 193 with
100% enemy no-ability weight, unchanged stock timer, and optional
Room 4-16 starts Normal at the canonical Central-to-Hub4 landing
(x120/y136.996). The original east statue equips UFO at f1268;
n590 (14,6) → n534 (3,19) occurs at f1405 and n534 (3,4) →
n533 (39,17) at f2982. The same legal dry charge lane activates the
original switch at f3938 (gate f3939) and n533 (7,3) → n325 (4,20)
is observed at f4161. HP remains 6 without guard or memory writes;
no ladder, floor-weight mechanic, west-statue grant, AP acknowledgment
or native One-Hit qualification is implied.

Two identical cold runs and matched omissions of the exact source,
early Twister clearance, charged switch attack and final Up are sealed
with SHA-256
`0177ec9e740680ba6d9670e5269e3ed71971f1df455ab336c1eb92dd3795d96a`.
The graph shares the existing Central/Hub4 and Area Key conditions,
but matches the actual east fixed grant independently of the west.
The native trace has keys/gating and RoomSanity off. The required-visit
software replay turns RoomSanity on and checks Generator and Tracker
without changing the zero stock timer token.

### Stock Mustard Hub Fire

Two cold replays of original US retail use the actual n541 (3,4) to
n390 (14,6) mirror at f1162, touch original Fire statue `0x088C56B0`
(`STATUE:3538FF`) and equip at f1493, then activate the original Big
Switch `0x088C568C` at f1745. Fire is retained through native
n390→590 (f2460), n590→534 (f3244) and n534→533 (f4694): exactly three
equipped crossings before the switch. With true stock timer bytes
`00 00`, release Fire and retreat left; the delayed attack activates
the original switch at f5963, then Kirby crosses the closing divider
at f6043. After crossing, ordinary Select discards Fire at f6205; Up
enters original n325 as Normal at f6241 (6 HP), and the native visit bit
rises f6247. Omitting Fire boost or attack stops the route. Omitting
final Up clears the gate but does not visit n325. No AP receipt,
invincibility, new timer, or gameplay writes are part of the retail replay.
Controller SHA-256
`2409f1913a691f97cafaf880fb3cde91bd23ee8cee45bfdeb909834ac7a9cd36`.

The new mode-2 stock option is intentionally narrow: world statue
randomization must be off, enemy health must be the stock 100%, there can be no item plando, and explicit starting
inventory must contain the Mustard Hub Connection, the Area Key if
enabled, and Fire's unlock if gated. The source graph still requires
independent Room 4-04 access and checks these relevant items when used.
Live or possible Fire is not a fixed acquisition. New qualified slots
store a literal zero timer marker; old slots without a marker still
imply no reviewed mode-2 stock route, and other new mode-2 worlds keep
the existing 600-frame Normal fallback. In particular, forcing the
Fire unlock or the Mustard Hub Connection at Room 4-16 can be legal
with the fallback and would self-lock this stock route. Visiting n325
is separately witnessed but exports no extra capability.

A separate real emitted seed 252 with mode 2, No Ability Weight 100,
fixed statues, stock enemy health and RoomSanity verified timer bytes
`00 00` and original fixed Fire acquisition at f1493 on two cold
starts. With no connected AP session, the precollected Mustard Hub
authorization was not delivered and the n390→590 portal remained
closed, so that emitted ROM establishes only the stock setting and
source. Generator and reconstructed Tracker validate the filled
archive including Room 4-16; the retail controller trace separately
establishes the complete unretimed native movement and visit.
SHA-256 `c7b798c6259b43f0ad4931ed5ecc5506c84813cadec6aae20b3f59d89b60ed8f`.

### Fuzz case 51: rejection is intentional

Seed 64519974 uses Standard Shuffle, 100% enemy No Ability Weight,
fixed statues, Area Keys, Ability Gating, RoomSanity, 251% enemy HP,
and the area-boss-count goal. With empty explicit starting inventory
the current generator raises the Room 4-16 source error before fill and
does not emit an archive. The fuzzer classifies it as a supported
rejection, not a placement failure. Random starting unlocks cannot
supply a copy source or establish access to the gated statue route.

Do not admit this profile on the strength of the retail Fire run. A
separate 251% Standard Shuffle comparison with keys and gating off,
RoomSanity off and 0% No Ability Weight verified stock timer bytes and
Fire from the original statue, but its isolated replay stopped at the
undelivered Hub Connection before the combat segment. The separate
251% Completely Random comparison generated the existing 600-frame
fallback, not evidence for stock timing. A future admission needs
stock combat and the native Room 4-16 visit, plus a verified way for
Generator and Tracker to place the required progression before the
statue and gate without retiming or adding starting items.
