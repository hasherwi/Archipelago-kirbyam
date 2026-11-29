# Supported source-policy monotonicity boundary

Earlier traversal code was **not monotone for arbitrary narrowed live
ability pools**. With a finite Hammer/Stone pool, owning only Hammer could
filter its support to a guaranteed Hammer. Adding Stone could remove that
guarantee. AP region caching assumes monotone reachability, so a cached
crossing could let a checker acquire an item needed by another route.

Current finite acquisition requires the permitted outcomes to match the raw
outcomes and the raw grant not to fail. Renewable sources with reviewed retry
evidence are a distinct case. The supported public pool and cache regressions
below do not certify arbitrary custom policies.

## Why the current supported options do not permit that example

1. `KirbyAmWorld.generate_early` uses the default `VALID_ENEMY_COPY_ABILITIES`
   whitelist for both the initial draw and whole-policy redraw. There is no
   public whitelist/ability-pool option. Source-category switches change which
   native objects are randomized, not the live pool. Beam is in this default
   raw pool and follows Ability Gating like the other copy abilities. It is not
   automatically granted; the permission filter may remove it.
2. A nonempty live randomized enemy grant includes Beam before permission filtering.
   Positive Normal weight can additionally prevent certainty; weight 100 gives
   no live enemy ability. Randomized statues ignore enemy Normal weight and
   exclude Mini, but retain Beam before filtering. A finite live source cannot become a
   guaranteed metal, peg, fuse, rope, Wheel, Mini or frozen-enemy provider just
   because only one such permission is owned.
3. The combined catalog has three dry Beam-accepting witnesses: the optional
   538 crossover, the Chocolate chest's Beam entry and the Carrot Room13 Beam
   entry. The 538 and Carrot Beam graphs each require a raw Waddle Doo-to-Beam
   singleton. Carrot's other finite branches likewise have graph-local conditions;
   its independent late Master branch keeps the target installed. Chocolate still
   has a target-wide raw singleton Doo condition. These tests
   evaluate raw source policy with every permission available, never the
   transient permission-filtered live grant. A supported mixed live pool cannot
   activate those conditional witnesses merely by starting with Beam alone.
   Swimming Water Gun at `underwater_819_exit/local` succeeds without sources.
   The separate 110 swimming spray also uses Normal, after an exact finite Knight
   mouth-payload route. Its capture/spit does not depend on the randomized pending
   ability. It cannot create a live copy guarantee or ordinary projectile stock.
   Ranged movement edges additionally retain their explicit carried-equipment
   guards. Their raw source conditions and fixed assignments do not disappear
   when source expansion is deduplicated.
4. Both recovery-required edges are Mini corridors. Original Minny remains
   invariant under all public source switches; raw Mini recovery is the special
   native Mini contract, not the growing general live pool.
5. Off/shuffled or excluded-source grants have fixed single assignments. Added
   permission can enable that fixed assignment but does not replace it with
   other outcomes. Documented renewable retries expose eligible outcomes as
   alternatives; adding permission retains the previously eligible choices.

These facts give the combined installed catalog a monotone target-reachability argument,
not a claim that every intermediate equipment-state set is monotone. A finite
Beam-containing uncertain grant cannot supply a previously missing reviewed
ability gate. Its ordinary traversal can instead be performed without taking
that source, preserving at least as many unspent physical objects.

## Regression scope

`test_supported_source_monotonicity.py` pins the public builder call sites,
Beam's pool/gate status, every compiled capability/recovery edge, and all 48
live source-switch/statue/Normal-weight combinations. It separately exercises
finite goal witnesses and static assignments. A bounded installed205/209/210
AP fixture compares cached and fresh states after adding Stone, with a hub
connection behind its own target. Neither state may bootstrap that connection;
independently obtaining it must enable the real permanent Stone alternative.
These are structural/logical tests, not new native gameplay or full-seed proofs.

A future custom-pool option, change to Beam permissions, unguarded Beam-dependent route, new
recovery edge or different finite-source semantics requires a new soundness review and
may require evaluator redesign. The narrowed custom-policy issue must not be
silently treated as fixed by this release's public-option invariant.

## On-demand compiled report

Generate the current structural census from the repository root; the output
must not exist, so the tool cannot overwrite evidence or source files.

```sh
python -c "import os; os.environ['AP_TEST_WORLDS']='kirbyam'; import unittest; from worlds.kirbyam.tools.build_supported_source_monotonicity_catalog import main; main()" --output supported-source-audit.json
```

The report enumerates each installed witness with Area Keys off and on, and
records exact source identities, finite/renewable variants, capability providers,
water dispatch, source conditions, carried-equipment guards and recovery edges.
It is not native acceptance or placement closure. Live invariant tests inspect the
compiled graph and the supported public source policies, including the cached
state regression. A small fixture preserves exact compiled fingerprints for
selected historical witnesses. There is no checked-in generated census or broad
source-file hash map to refresh when unrelated code changes.

## Installed custom-policy counterexample, outside supported generation

A historical, independently bounded AP replay installed the complete production room 205 target
with all its OR alternatives and the actual 205/209/210 compartment edges. It
then replaced the generated policy with a custom live Hammer/Stone whitelist.
Starting with Hammer permission and Rainbow East connection made the finite
Bonkers path true. After adding Stone permission, its direct entrance rule was
false, but AP's cached top-region and chest reachability remained true. A fresh
state with identical items correctly reported both false.

Placing Peppermint East connection in that top chest demonstrated a real bootstrap:
the cached state collected it and thereby enabled the independent permanent
Stone alternative; the fresh state could not collect it. Repeating the same
bounded setup with the unchanged supported generated pool kept both cached and
fresh states blocked throughout. The regression above preserves this supported
no-bootstrap contrast and its independently enabled positive control.

A second custom Master Hand Smash/Burning replay made the installed chest rule
true with Smash alone and false after Burning was added. The supported generated
pool was false in both states. These were counterexamples in the
earlier installed rules, not generated seeds or evidence of a supported
public-option failure. Client compatibility with custom/older slot
policies does not turn those policies into supported generation configurations.
