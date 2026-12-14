"""Keep explicit partial-coverage declarations honest against the real installer.

These isolated rules are not generated seeds or native route replays. Repair a
coverage gap by changing implementation and declaration together, not by keeping
the old permissive outcome as a permanent requirement.
"""
from __future__ import annotations

import hashlib
import unittest
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import patch

from test.param import classvar_matrix

from Options import Accessibility
from worlds.kirbyam import traversal_rules
from worlds.kirbyam.data import format_region_label
from worlds.kirbyam.tools import build_ranged_completion_status as status_tool
from worlds.kirbyam.tools.build_ranged_target_coverage import ROOT
from worlds.kirbyam.conditional_routes import CANDY_FUSE as candy912_fuse
from worlds.kirbyam.traversal import SourcePolicy
from worlds.kirbyam.traversal_data import _room_catalog, graph_items
from worlds.kirbyam.master_source import CENTRAL_REGION, CENTRAL_RETURN_EVENT

CONTRACT = status_tool.load_contract()
TARGETS = {row["id"]: row for row in _room_catalog()[0]}
PUBLIC = status_tool.policy_profiles()
SYNTHETIC = status_tool.policy_profiles(synthetic=True)
REPORT = status_tool.build_status()


def installer_probe(row: dict[str, Any], policy: SourcePolicy, *,
                    gating: bool = True, area_keys: bool = False, owned: frozenset[str] = frozenset(),
                    reachable: frozenset[str] = frozenset(),
                    linked_fuse: bool = False) -> tuple[bool, bool]:
    """Actual installation; defaults have no items or independent source access."""
    target = SimpleNamespace(access_rule=lambda state: state.base)
    original_rule = target.access_rule
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=policy.policy, _candy912_linked_west_fuse=linked_fuse,
        _ability_gating_enabled=lambda: gating, _area_keys_enabled=lambda: area_keys,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                                accessibility=Accessibility(Accessibility.option_minimal)),
        multiworld=SimpleNamespace(get_entrance=lambda name, player: target,
                                   get_location=lambda name, player: target,
                                   get_region=lambda name, player: name,
                                   register_indirect_condition=lambda region, entrance: None),
    )
    state = SimpleNamespace(base=False, has=lambda name, player: name in owned,
                            can_reach_region=lambda name, player: name in reachable)
    with patch.object(traversal_rules, "extra_traversal_targets", return_value=(row,)):
        traversal_rules.install_extra_traversal_rules(world)
    assert target.access_rule(state) is False, "Installer relaxed an existing closed base rule"
    state.base = True
    return target.access_rule is not original_rule, target.access_rule(state)


class TestRangedCompletionContract(unittest.TestCase):
    def test_declaration_matches_current_sources_and_stays_partial(self) -> None:
        self.assertEqual(REPORT["declaration_errors"], [])
        self.assertEqual(REPORT["completion"], CONTRACT["completion_claim"])
        self.assertEqual(REPORT["completion"], "partial")
        self.assertTrue(REPORT["limits"])
        self.assertEqual({row["id"] for row in REPORT["targets"]}, set(CONTRACT["bounded_targets"]))

    def test_profiles_retain_real_public_pool_and_explicit_synthetic_boundary(self) -> None:
        self.assertTrue(all(len(policy.policy["allowed_abilities"]) == 25 for policy in PUBLIC.values()))
        self.assertEqual({policy.mode for policy in PUBLIC.values()}, {0, 1, 2})
        self.assertEqual({PUBLIC[name].policy["ability_randomization_no_ability_weight"]
                          for name in ("full_live_normal0", "full_live_normal99", "full_live_normal100")}, {0, 99, 100})
        self.assertIn("no public custom-whitelist option", REPORT["synthetic_boundary"])
        self.assertIn("not generation acceptance", REPORT["profile_boundary"])

    def test_fingerprints_include_runtime_policy_and_declaration_sources(self) -> None:
        for name in ("traversal_rules.py", "traversal.py", "traversal_data.py", "ability_randomization.py",
                     "enemy_ability_runtime_patch.py", "rules.py", "master_source.py", "data.py",
                     "data/regions/rooms.json", "dev-docs/ranged-completion-scope.json"):
            self.assertEqual(REPORT["input_sha256"][name], hashlib.sha256((ROOT / name).read_bytes()).hexdigest())
        self.assertTrue(all(not name.startswith("/") and "\\" not in name for name in REPORT["input_sha256"]))
        self.assertEqual(len(REPORT["input_fingerprint_sha256"]), 64)

    def test_missing_declaration_cannot_hide_new_fallback(self) -> None:
        declaration = status_tool.load_contract()
        declaration["policy_fallback_targets"] = ["bomb_733_yellow"]
        declaration["public_profile_fallbacks"] = {"native": ["bomb_733_yellow"]}
        with patch.object(status_tool, "load_contract", return_value=declaration):
            report = status_tool.build_status()
        self.assertEqual(len(report["declaration_errors"]), 2)
        self.assertEqual(report["completion"], "partial")

    def test_clear_inventory_is_not_automatic_gameplay_certification(self) -> None:
        declaration = status_tool.load_contract()
        declaration["completion_claim"] = "complete"
        declaration["unresolved_evidence"] = []
        with patch.object(status_tool, "load_contract", return_value=declaration):
            report = status_tool.build_status()
        self.assertIn("cannot certify completion", report["declaration_errors"][0])
        self.assertEqual(report["completion"], "partial")

    def test_chocolate_and_sound_effects_remain_separate_or_witnesses(self) -> None:
        rows = {row["id"]: row for row in REPORT["targets"]}
        self.assertEqual(len(rows["bomb_517_chocolate"]["witnesses"]), 12)
        sound = rows["frozen_825_sound_effects"]
        self.assertEqual(len(sound["witnesses"]), 8)
        self.assertEqual(sound["target_source_conditions"], [])
        self.assertEqual(sound["public_fallback_profiles"], [])
        self.assertEqual(rows["bomb_538_beam_left_exit"]["public_fallback_profiles"], [])

    def test_carrot_current_union_is_installed_but_late_source_is_not_automatic(self) -> None:
        target = TARGETS["bomb_719_room13"]
        row = next(row for row in REPORT["targets"] if row["id"] == target["id"])
        self.assertEqual(status_tool.source_conditions(target), [])
        self.assertEqual(row["coverage"], "bounded_installed")
        self.assertEqual(row["public_fallback_profiles"], [])
        self.assertNotIn(target["id"], CONTRACT["policy_fallback_targets"])
        self.assertEqual(set(target["graphs"]), {
            "room5_entry", "room5_fighter_entry", "room5_sword_entry", "room5_fire_entry",
            "room5_ufo_entry", "room5_ice_entry", "room5_smash_entry", "central_master",
        })
        for keys in (False, True):
            from worlds.kirbyam.traversal_data import room_traversal_graph
            graphs = traversal_rules.target_graphs(target, keys)
            self.assertEqual(
                {g.required_guaranteed_source for g in graphs},
                {("WADDLE_DOO", ability) for ability in ("Beam", "Fighter", "Sword", "Fire", "UFO", "Ice", "Smash")}
                | {None},
            )
            master = room_traversal_graph(target["id"], "central_master", keys)
            owned = graph_items(master)
            self.assertIn(CENTRAL_RETURN_EVENT, owned)
            for policy in PUBLIC.values():
                self.assertTrue(traversal_rules.target_applies(target, policy))
                self.assertEqual(installer_probe(target, policy, area_keys=keys), (True, False))
            policy = PUBLIC["full_live_normal100"]
            access = frozenset({format_region_label(CENTRAL_REGION)})
            self.assertEqual(installer_probe(target, policy, area_keys=keys, owned=owned,
                                             reachable=access), (True, True))
            self.assertEqual(installer_probe(target, policy, area_keys=keys, owned=owned), (True, False))
            for missing in owned:
                self.assertEqual(installer_probe(target, policy, area_keys=keys, owned=owned - {missing},
                                                 reachable=access), (True, False))

    def test_green_normal_is_unconditional_but_requires_exact_independent_access(self) -> None:
        target = TARGETS["bomb_138_green"]
        self.assertEqual(status_tool.source_conditions(target), [])
        self.assertNotIn(target["id"], CONTRACT["policy_fallback_targets"])
        row = next(row for row in REPORT["targets"] if row["id"] == target["id"])
        self.assertEqual(row["witnesses"], ["upper_left_entry", "upper_left_normal_slide"])
        self.assertEqual(CONTRACT["policy_fallback_targets"], [])
        access = frozenset({format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_27_UPPER_LEFT")})
        wrong = frozenset({
            format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_27"),
            format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_27_UPPER_RIGHT"),
            format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_28"),
        })
        for keys in (False, True):
            for policy in (*PUBLIC.values(), *SYNTHETIC.values()):
                self.assertEqual(installer_probe(target, policy, area_keys=keys, reachable=access), (True, True))
                self.assertEqual(installer_probe(target, policy, area_keys=keys, reachable=wrong), (True, False))

    def test_mustard_map_local_fire_requires_its_independent_approach_and_permission(self) -> None:
        target = TARGETS["switch_310_mustard_map"]
        approach = frozenset({format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_HUB_4")})
        owned = frozenset({"Fire Ability"})
        policy = SYNTHETIC["singleton_Fire"]
        for keys in (False, True):
            self.assertEqual(installer_probe(target, policy, area_keys=keys, reachable=approach, owned=owned),
                             (True, True))
            self.assertEqual(installer_probe(target, policy, area_keys=keys, reachable=approach), (True, False))
            self.assertEqual(installer_probe(target, policy, area_keys=keys, owned=owned), (True, False))

    def test_summary_is_bounded_and_deterministic(self) -> None:
        summary = status_tool.format_summary(REPORT)
        self.assertEqual(summary, status_tool.format_summary(status_tool.build_status()))
        self.assertIn("PARTIAL", summary)
        self.assertIn("not counts of missing gates", summary)
        self.assertIn("does not prove a physical softlock", summary)
        self.assertLess(len(summary.splitlines()), 30)


@classvar_matrix(target_id=CONTRACT["bounded_targets"], profile=PUBLIC, area_keys=(False, True))
class TestPublicProfileInstaller(unittest.TestCase):
    target_id: ClassVar[str]
    profile: ClassVar[str]
    area_keys: ClassVar[bool]

    def test_declaration_matches_installed_rule(self) -> None:
        expected_fallback = self.target_id in CONTRACT["public_profile_fallbacks"][self.profile]
        row = next(row for row in REPORT["targets"] if row["id"] == self.target_id)
        self.assertEqual(self.profile in row["public_fallback_profiles"], expected_fallback)
        installed, base_true_result = installer_probe(
            TARGETS[self.target_id], PUBLIC[self.profile], area_keys=self.area_keys,
            linked_fuse=candy912_fuse.needs_linked_fuse(PUBLIC[self.profile].policy, minor_chests=True),
        )
        self.assertIs(installed, not expected_fallback)
        self.assertIs(base_true_result, expected_fallback)


@classvar_matrix(target_id=CONTRACT["bounded_targets"], profile=SYNTHETIC)
class TestSyntheticProfileInstaller(unittest.TestCase):
    target_id: ClassVar[str]
    profile: ClassVar[str]

    def test_diagnostics_not_public_options(self) -> None:
        row = TARGETS[self.target_id]
        conditions = status_tool.source_conditions(row)
        resolver = SYNTHETIC[self.profile]
        # Independent reading of the declared raw-source condition, not accepting
        # arbitrary installer outcomes or treating a permission filter as equipment.
        expected_base = not conditions or any(
            len(grant := resolver.grant(entry["source_key"], lambda _: True).guaranteed) == 1
            and grant <= set(entry.get("abilities", [entry.get("ability")])) for entry in conditions
        )
        recorded = next(row for row in REPORT["targets"] if row["id"] == self.target_id)
        # Evaluate authored conditional profiles independently of the production
        # graph selector. A mode match alone does not qualify the local Fire
        # witness: it needs the guaranteed fixed grant from its named source.
        expected_mode_scoped = False
        for route in row.get("conditional_routes", ()):
            activation = route["activation"]
            if resolver.mode not in activation.get("fixed_source_modes", ()):
                continue
            if any(type(resolver.policy.get(key)) is not type(value) or resolver.policy.get(key) != value
                   for key, value in activation.get("source_policy_values", {}).items()):
                continue
            for witness in route["witnesses"]:
                source = witness["graph"].get("requires_guaranteed_source")
                if not activation.get("requires_guaranteed_witness") or source is None:
                    expected_mode_scoped = True
                    break
                ability_grant = resolver.grant(source["source_key"], lambda _: True)
                if (ability_grant.guaranteed == frozenset({source["ability"]})
                        and not (source.get("fixed") and ability_grant.randomized)):
                    expected_mode_scoped = True
                    break
        expected = expected_base or expected_mode_scoped
        self.assertEqual(self.profile in recorded["synthetic_base_applicable_profiles"], expected_base)
        self.assertEqual(self.profile in recorded["synthetic_mode_scoped_profiles"], expected_mode_scoped)
        self.assertEqual(self.profile in recorded["synthetic_applicable_profiles"], expected)
        installed, base_true_result = installer_probe(row, resolver)
        self.assertIs(installed, expected or bool(row.get("fail_closed")))
        self.assertIs(base_true_result, not expected and not bool(row.get("fail_closed")))
        self.assertNotIn(self.profile, REPORT["public_profiles"])
