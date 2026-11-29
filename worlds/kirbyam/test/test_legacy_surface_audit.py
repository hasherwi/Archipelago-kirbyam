"""Keep Normal movement, covered targets and unresolved route evidence distinct."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from .. import rules
from ..tools.audit_legacy_ability_surfaces import build_audit, classify


@pytest.mark.parametrize('token', ['can_fly', 'can_swim', 'can_climb'])
def test_normal_movement_does_not_call_pending_equipment_fallback(monkeypatch, token):
    def forbidden(*args):
        raise AssertionError('Normal movement must not request an ability fallback')
    monkeypatch.setattr(rules, '_allow_pending_ability_gate', forbidden)
    assert rules.evaluate_room_logic_requirement(token, SimpleNamespace(), 1)
    state = SimpleNamespace(has=lambda item, player: False)
    assert not rules.evaluate_room_logic_requirement({'all': [token, {'item': 'Cutter Ability'}]}, state, 1)
    assert rules.evaluate_room_logic_requirement({'any': [token, {'item': 'Cutter Ability'}]}, state, 1)


def test_saved_audit_matches_normalized_surfaces_without_declaring_completion():
    record = json.loads((Path(__file__).resolve().parents[1]
                         / 'dev-docs/legacy-ability-surface-audit.json').read_text())
    assert record == build_audit()
    assert not record['complete']
    assert record['counts'] == {'installed_witness': 29, 'lever_item': 9, 'normal_movement': 224,
                                'policy_scoped_witness': 2, 'declared_normal_alternative': 5,
                                'unresolved_action_context': 145}
    assert record['policy_fallback_targets'] == ['bomb_517_chocolate', 'bomb_733_yellow', 'switch_310_mustard_map']
    assert 'switch_533_room16' not in record['policy_fallback_targets']


def test_audit_matches_exact_direction_and_preserves_boolean_alternatives():
    requirement = {'any': ['can_use_mini', {'all': ['can_fly', {'item': 'Key'}]}]}
    surface = {'owner': 'A', 'kind': 'exit', 'target': 'B', 'requirement': requirement}
    snapshot = deepcopy(surface)
    target = {'id': 'mini', 'region': 'B', 'exit': 'A'}
    report = classify([surface], [target])
    assert report['counts']['unresolved_action_context'] == 1
    assert surface == snapshot and report['surfaces'][0]['requirement'] == requirement
    target.update(region='A', exit='B')
    report = classify([surface], [target])
    assert report['counts']['installed_witness'] == 1
    assert report['counts']['normal_movement'] == 1
    assert report['surfaces'][0]['installed_targets'] == ['mini']


@pytest.mark.parametrize('movement', ['can_fly', 'can_swim', 'can_climb'])
@pytest.mark.parametrize('reverse', [False, True])
def test_normal_alternative_is_independent_of_pending_branch_order(monkeypatch, movement, reverse):
    monkeypatch.setattr(rules, '_allow_pending_ability_gate',
                        lambda *args: pytest.fail('unneeded pending ability gate'))
    terms = ['can_break_block', {'all': [movement, movement]}]
    if reverse:
        terms.reverse()
    state = SimpleNamespace(has=lambda item, player: False)
    alternative = {'any': terms}
    assert rules.evaluate_room_logic_requirement(alternative, state, 1)
    assert not rules.evaluate_room_logic_requirement({'all': [alternative, {'item': 'Key'}]}, state, 1)
    assert not rules.normal_movement_satisfies_requirement({'all': [alternative, {'item': 'Key'}]})


def test_normal_branch_with_its_own_key_is_not_an_unconditional_alternative(monkeypatch):
    monkeypatch.setattr(rules, '_allow_pending_ability_gate', lambda *args: False)
    requirement = {'any': ['can_break_block', {'all': ['can_swim', {'item': 'Key'}]}]}
    assert not rules.normal_movement_satisfies_requirement(requirement)
    assert not rules.evaluate_room_logic_requirement(requirement, SimpleNamespace(has=lambda *a: False), 1)
    assert rules.evaluate_room_logic_requirement(requirement, SimpleNamespace(has=lambda *a: True), 1)


def test_all_declared_normal_alternatives_work_without_pending_fallback(monkeypatch):
    report = build_audit()
    rows = [row for row in report['surfaces']
            if any(token['category'] == 'declared_normal_alternative' for token in row['tokens'])]
    assert len(rows) == 5
    monkeypatch.setattr(rules, '_allow_pending_ability_gate',
                        lambda *args: pytest.fail('declared Normal alternative used pending gate'))
    for row in rows:
        assert not row['installed_targets']
        assert rules.evaluate_room_logic_requirement(row['requirement'], SimpleNamespace(), 1)


def test_declared_normal_alternative_does_not_replace_installed_target_classification():
    requirement = {'any': ['can_break_block', 'can_swim']}
    surface = {'owner': 'A', 'kind': 'exit', 'target': 'B', 'requirement': requirement}
    report = classify([surface], [{'id': 'actual', 'region': 'A', 'exit': 'B'}])
    assert report['counts']['installed_witness'] == 1
    assert 'declared_normal_alternative' not in report['counts']


@pytest.mark.parametrize('requirement', [
    {'all': ['can_swim', 'can_break_block']},
    {'any': [{'all': ['can_swim', 'can_break_block']}, {'item': 'Key'}]},
])
def test_normal_movement_does_not_discharge_a_required_action(monkeypatch, requirement):
    calls = []
    def denied(*args):
        calls.append(args)
        return False
    monkeypatch.setattr(rules, '_allow_pending_ability_gate', denied)
    assert not rules.normal_movement_satisfies_requirement(requirement)
    assert not rules.evaluate_room_logic_requirement(requirement, SimpleNamespace(has=lambda *a: False), 1)
    assert len(calls) == 1


def test_obstacle_fallback_cli_distinguishes_catalog_mapping_from_approval(monkeypatch, tmp_path):
    from ..tools.audit_priority_obstacle_rules import main

    output = tmp_path / "pending.md"
    monkeypatch.setattr("sys.argv", ["audit_priority_obstacle_rules", "--pending-fallbacks", "--output", str(output)])
    main()
    report = output.read_text(encoding="utf-8")
    pending = report.split("## Declared Normal alternative", 1)[0]
    assert "no exact overlay (145)" in pending
    assert "Cabbage Cavern Map - Big Chest (3960200)" in pending
    assert "| exit | Pinned retail tile port | 11 |" in pending
    assert "| exit | Reviewed non-tile/parallel record | 10 |" in pending
    assert "| exit | Single retail tile candidate | 89 |" in pending
    assert "| exit | Multiple retail tile candidates | 2 |" in pending
    assert "| exit | Same native room; no directed port reviewed here | 24 |" in pending
    assert "| location | Chest template | 1 |" in pending
    assert "| location | Goal Game door | 8 |" in pending
    cabbage_goal, = [line for line in pending.splitlines() if "(3960705)" in line]
    assert "Goal bit 5" in cabbage_goal and "n981 (3, 74)" in cabbage_goal
    assert "(2, 28)" in cabbage_goal and "(3, 28)" in cabbage_goal
    assert "Chest template" not in cabbage_goal
    cabbage_map, = [line for line in pending.splitlines() if "(3960200)" in line]
    assert "Chest template 0x088CAD10 at (184, 80) px; native flag 59" in cabbage_map
    assert "Goal bit" not in cabbage_map
    assert "n512 → n529" in pending and "(23, 18) → (24, 3); ordinary-529-directional-topology.md" in pending
    assert "single tile candidate; not a verified physical port" in pending
    assert "declared normal alternative" in report.lower() and "no physical proof claimed" in report
    policy = report.split("## Policy-scoped permissive fallbacks", 1)[1]
    for target, label, address, room in (
        ("bomb_517_chocolate", "Cabbage Cavern 3-06 - Spray Paint #12 Chest", 3960511, "n517"),
        ("switch_310_mustard_map", "Mustard Mountain Map - Big Chest", 3960205, "n310"),
        ("bomb_733_yellow", "Carrot Castle 5-16 - Spray Paint #2 Chest", 3960501, "n733"),
    ):
        line, = (row for row in policy.splitlines() if target in row and f"({address})" in row)
        assert label in line and f"| {room} |" in line
        assert "Retained when no reviewed scope applies" in line
    assert "`hub4_crash_entry` (Advanced-only)" in policy
    scopes = policy.split("### Admission scopes and evidence needed", 1)[1]
    chocolate, = (row for row in scopes.splitlines() if row.startswith("| `bomb_517_chocolate`"))
    assert all(term in chocolate for term in (
        "`WADDLE_DOO`", "`STATUE:353906`", "Completely Random with enabled world-statue mask",
        "`hub2_statues_entry`", "shielded Bomb Block", "repeatable legal acquisition",
    ))
    mustard, = (row for row in scopes.splitlines() if row.startswith("| `switch_310_mustard_map`"))
    assert all(term in mustard for term in (
        "`SIR_KIBBLE`: Cutter", "`mustard_map_hub4_live_cutter`", "0x088B6908",
        "`ability_randomization_no_ability_weight=100`", "`minimum_health=6`", "before it closes",
    ))
    yellow, = (row for row in scopes.splitlines() if row.startswith("| `bomb_733_yellow`"))
    assert all(term in yellow for term in (
        "`SPARKY`: UFO", "`carrot_yellow_cupid`", "guaranteed `SPARKY`: Cupid",
        "exact source-policy SHA-256", "`ability_gating=0 or 1`", "both shielded triggers",
    ))
    assert "`minimum_health=6`" not in yellow  # Historical fixture HP, not a Yellow admission guard.
    assert "baseline rule remains; it is not an" in policy
    assert "switch_533_room16" not in policy
    assert "Generation / Tracker agreement: Not evaluated" in report


def test_pending_audit_has_explicit_missing_native_mapping(monkeypatch):
    from ..tools import audit_priority_obstacle_rules as tool

    owner = "REGION_CABBAGE_CAVERN/ROOM_3_04"
    target = "REGION_CABBAGE_CAVERN/ROOM_3_03"
    monkeypatch.setattr(tool, "_room_catalog", lambda: ([], None, None))
    monkeypatch.setattr(tool, "build_inventory", lambda: {"edges": []})
    monkeypatch.setattr(tool, "build_coverage", lambda: {
        "regions": [{"region": owner, "native_room": 512}, {"region": target, "native_room": None}],
        "surfaces": [{"owner": owner, "kind": "exit", "target": target, "requirement": "can_break_block"}],
    })
    assert "n512 → unresolved" in tool.audit_pending_fallbacks()

def test_obstacle_check_mapping_refuses_a_same_room_wrong_check_and_the_wrong_rom():
    from ..tools import audit_priority_obstacle_rules as tool

    rom_sha1 = json.loads(tool.DOOR_INVENTORY.read_text(encoding="utf-8"))["rom_sha1"]
    chests, goals = tool._index_check_records(rom_sha1)
    assert tool._physical_check_endpoint("MAJOR_CHEST_CABBAGE_CAVERN", 531, chests, goals)[0] == "Chest template"
    assert tool._physical_check_endpoint("GOAL_GAME_3_GOAL", 531, chests, goals)[0] == "Goal Game door"
    assert tool._physical_check_endpoint("GOAL_GAME_1_GOAL_2", 531, chests, goals)[0] == "No exact award record"
    assert tool._physical_check_endpoint("MAJOR_CHEST_CABBAGE_CAVERN", 176, chests, goals)[0] == "No exact award record"
    with pytest.raises(ValueError, match="retail ROM"):
        tool._index_check_records("0" * 40)
