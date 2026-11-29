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
cap on and off before comparing the real archives. Sixteen sampled profile
pairs generated, with every enabled check and the selected goal reachable in
both generation and Tracker reconstruction. The Radish entrance, Vitality
chest `3960302` and Room Sanity visit `3961206` (when enabled) agree. The
paired archives have identical placements, slot data, and precollected items.
This includes Off, Shuffle and Completely Random; both Area Keys settings;
Full and Minimal accessibility; Dark Mind and supported Full Completion;
and 99%/100% No Ability Weight with fixed and randomized statue settings.

Three Completely Random profile pairs were refused identically before an
archive: two 99%/100% Minimal cases hit the existing all-check guard, and
100% Full Completion hit its existing option guard. They do not count as
successful Radish playthroughs or generated archives. These finite samples
test the model, not universal seed coverage or new physical routes.
