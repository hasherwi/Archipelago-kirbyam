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
