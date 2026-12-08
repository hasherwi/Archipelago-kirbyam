"""Strictly project the shared Hub2 statue addition out of frozen native records."""
from copy import deepcopy
from .kibble310_history import digest
from .gsheet_playtest_history import before_gsheet_playtest_target

TARGET = 'bomb_517_chocolate'
WITNESS = 'hub2_statues_entry'
OLD = {
    'source_key': 'WADDLE_DOO',
    'abilities': ['Beam', 'Smash', 'Fire', 'Missile', 'Parasol', 'Spark', 'Ice', 'Sword', 'Fighter', 'UFO'],
}
NEW = [OLD, *[{**OLD, 'source_key': key} for key in ('STATUE:353906', 'STATUE:353901')]]


def before_cabbage_statues_target(row):
    result = deepcopy(row)
    if result['id'] == TARGET:
        if 'central_master' in result.get('graphs', {}):
            result = before_gsheet_playtest_target(result)
        # Test callers may have already projected the later retry admission.
        if 'renewable_applicability_graphs' in result:
            assert result.pop('renewable_applicability_graphs') == [WITNESS]
        assert result.pop('requires_any_guaranteed_source') == NEW
        assert 'requires_guaranteed_source' not in result
        result['requires_guaranteed_source'] = deepcopy(OLD)
        assert result['graphs']['hub2_entry'].pop('requires_guaranteed_source') == {
            'source_key': 'WADDLE_DOO', 'ability': 'Beam',
        }
        assert digest(result['graphs'].pop(WITNESS)) == (
            'fae025115955fe018e1244abc7365438c0b5c39b4ae9296a04b2d1b42f6327de'
        )
    return result
