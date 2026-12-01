# Standard carry replay on generated seeds

The [replay test](../test/test_standard_carry_seed_replay.py) generates six
single-player profiles with Standard Logic and ability gating enabled. It
restores the actual archived placement and precollected items in the Tracker
reconstruction. It compares both worlds before and after applying the cap to
each of the 28 flagged targets **individually**. It counts checks reachable with
items obtainable in play order, not with all items assumed available.

| Seed | Ability mode | No Ability Weight | Area Keys | Accessibility | Changed targets | Distinct lost checks | Goal-blocking target probes |
| --- | --- | ---: | --- | --- | ---: | ---: | ---: |
| 105100 | Off | 0% | Off | Minimal | 4 | 1 | 0 |
| 105100 | Off | 0% | On | Minimal | 4 | 1 | 0 |
| 105100 | Shuffle | 0% | Off | Minimal | 24 | 18 | 3 |
| 105100 | Shuffle | 0% | On | Minimal | 24 | 96 | 4 |
| 517 | Completely Random | 0% | On | Full | 17 | 32 | 1 |
| 1197 | Completely Random | 100% | Off | Minimal | 19 | 20 | 2 |

A target can change because it loses a directed entrance even if no check is
lost. Distinct lost checks are a union of the separate probes for a profile.
These are not simultaneous cutoff effects or claims about every seed.
27 of the 28 targets changed at least once. Raising the carry ceiling to 12,
without restoring Advanced-only abilities, recovered the baseline for every
changed probe.

- **Wheel Race lower chest (3960567):** the cap stranded the chest in both
  Shuffle profiles and in the 100% Completely Random profile. It also stopped
  the selected goal in both Shuffle profiles.
- **Rainbow 1-39 Beginning Notes (3960514):** the cap stranded the check in
  both Shuffle and both Completely Random profiles. The two Off profiles kept
  their route. Do not assume the finite Bombar grant is stable under shuffle or
  guaranteed under Completely Random.
- **Cabbage 3-09 (3960576):** in the Shuffle profile with Area Keys on, this
  chest held Peppermint Palace East's Hub Connection. Capping just this target
  stranded 95 checks and the selected goal. The 96 reported above are the
  union across individual target probes.
- **Radish peg 605 (12,24):** the only target with no change in this sample.
  The existing short Stone and Wheel-to-Hammer witnesses make this a better
  candidate for an enabled generation trial than a global cutoff.

These experiments do not re-fill the seeds or repair the grants. The replay
does not change production rule admission. Before enabling a stricter rule,
prove a short source for the supported options, then generate and reconstruct
seeds with the policy active.

Reproduce: `python -m pytest -q -s worlds/kirbyam/test/test_standard_carry_seed_replay.py`.

## Radish: generation with the cap active

The follow-up enabled the three-native-crossing Standard cap only for
`peg_605_12_24` at the Radish Chest 1 entrance. The three-crossing Stone
route and the separate two-crossing Hammer leg of the Wheel-to-Bonkers route
were already reviewed. The old four-crossing carry remains available in
Advanced Logic.

The [Radish test](../test/test_radish_carry_cap.py) generates and fills with the
cap on and off before comparing the real archives. Twenty-four sampled profile
pairs generated, with every enabled check and the selected goal reachable in
both generation and Tracker reconstruction. The Radish entrance, Vitality
chest `3960302` and Room Sanity visit `3961206` (when enabled) agree. The
paired archives have identical placements, slot data, and precollected items.
This includes Off, Shuffle and Completely Random; both Area Keys settings;
Full and Minimal accessibility; Dark Mind and supported Full Completion;
and 99%/100% No Ability Weight with fixed and randomized statue settings.
The additional Standard samples use Capture the Flag or an area-boss goal;
the additional Advanced sample in each mode verifies that the target flag
is ignored, with identical archives whether it is present or absent.

Two previously refused Completely Random Minimal profiles (99% and fixed
100% No Ability Weight) now emit archives on this branch and are tested
like other successful profiles. The Completely Random 100% Full
Completion profile still hits its existing option guard identically
before an archive. These finite samples test the model, not universal
seed coverage or new physical routes.

## Wheel Race: fill fixed, carry rollout held

A staged three-crossing cap on the Wheel Race made seed **105100** work
with the current fill hook: Standard Shuffle, 0% No Ability Weight, fixed
statues, passive enemies/minibosses/boss-spawn randomization off, ability
gating on, RoomSanity off, Minimal accessibility, and Area Keys either on
or off. The first replay repaired Wheel onto the reviewed n140 Wheelie; the
current catalog instead keeps Wheelie on Fighter and uses original east
n108 Hot Head (0x088B7144) with the actual fixed Wheel grant. The native
Normal n140 entry precedes acquisition; no carry or room reset follows it.
Actual generated placements and reconstructed Tracker still reach all checks
and the goal. The requested Minimal option is restored after fill.

As a negative control, disabling only the existing temporary
restrictive-fill upgrade under the capped Area Keys-on profile lets 26
checks strand behind placed progression. All checks remain feasible with
all inventory. The final safety audit rejects the seed before archiving it.
That control is a fill problem, not evidence the local Wheelie is unusable.
The Area Keys-off sample did not need the upgrade for that particular fill.

Standard Completely Random **1197** at 100% No Ability Weight with
randomized statues, gating on, Area Keys and RoomSanity off, and Minimal
accessibility formerly failed the isolated cap with no all-inventory
route to the n108 lower chest `3960567`. The n140 enemy is still unable
to give Wheel at this weight. The newly verified western n190 live statue
now supplies a two-crossing direct lane in this exact profile; the staged
cap succeeds and Tracker reaches the same enabled checks and goal.
Suppressing only the new lane reproduces the original source rejection.

The old n190 detour (four crossings) and n970 fallback (six crossings) are
unchanged. The matched fixed-statue Off control passed; Shuffle 105100 at
100% formerly newly rejected with either statue setting. The live-profile
proof is not a Shuffle or fixed-statue proof. The cap is not live across modes.

The [Wheel fill replay](../test/test_standard_carry_rollout_matrix.py) stages
the cap only in the test. Production retains the independently verified west lane without applying
the cap. Advanced Missile and native timing are unchanged.

## Wheel and Moonlight Warp staged rollout matrix

Run `pytest worlds/kirbyam/test/test_standard_carry_rollout_matrix.py -q`.
The cap is staged for the named target only. The matrix reuses a finite set of
known profiles; it does not turn on the cap, model new routes, change timers, or
prove that a rejected option set is globally impossible.

| Target and profile under Standard | Candidate outcome |
| --- | --- |
| Wheel Race 3960567, Off or Shuffle 0%, seed 105100, keys off/on | Generated and rebuilt Tracker agree; the original Wheelie qualifies in Off and local fixed Hot Head qualifies in Shuffle. In the keys-on Shuffle control only, deliberately disabling restrictive fill strands placed progression but leaves a route with all inventory. |
| Wheel Race 3960567, Completely Random 100%, seed 1197, live statues | With the exact verified west n190 live-statue lane, candidate generation and Tracker reach the chest. Suppressing that lane reproduces the old final-audit source gap even with all inventory; no placed-fill stranding. |
| Moonlight n742 lower-to-Warp entrance, Off and Shuffle 0–99% controls | Baseline and candidate generated/Tracker routes agree; capped candidate obtains Burning at the eligible short source. |
| Moonlight n742, Shuffle 100%, seed 1197, fixed or live statues | Baseline reaches the entrance. Candidate source search cannot satisfy this reviewed target within its assignment search. |
| Moonlight n742, Completely Random 0% Minimal (517) or 100% live-statue Minimal (1197) | Both archives and Trackers keep all checks and the goal, but the candidate loses the exact directed entrance. |
| Moonlight n742, Completely Random 0% Full, seed 517, keys on | Candidate refuses at rule installation: the reviewed short source is chance-only, not a qualifying witness. |

Tracker replays actual placed locations, slot data, and precollected items only
for emitted archives. Candidate refusals verify that no archive was written;
there is no candidate Tracker state to reconstruct in those cases. The
separate Advanced regression checks bypass and archive equivalence.


## Candy Sound Player staged rollout

The existing original Rocky/Stone and east Hub statue/Smash routes remain
unchanged. Staging the same cap only on `peg_401_28_30` kept the peg entrance,
Sound Player chest `3960304`, every enabled check, and the goal reachable in
fresh generation and reconstructed Tracker for five samples: Off, fixed
Shuffle, 100% Shuffle with randomized statues, Completely Random at 0%,
and Completely Random at 100% with live statues.

In contrast, uncapped seed 1197 with Standard Completely Random, 100% enemy
No Ability Weight, fixed statues, Area Keys and gating on, and Minimal
accessibility succeeded. Capping only this peg made the final audit reject
exactly the Sound Player chest even with all inventory (no item-placement
stranding and no archive). The original east n490 statue is Cupid under
fixed grants, not Smash; no enemy can roll a copy ability in this profile.
Existing uncapped traversal remains available. No new cap or route is
enabled; close the source gap before proposing that rollout.
