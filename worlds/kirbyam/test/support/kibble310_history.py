"""Strictly reverse the separate Sir Kibble witness for frozen historical records."""
from copy import deepcopy
import hashlib
import json

TARGET = 'switch_310_mustard_map'
WITNESS = 'hub4_kibble_cutter_entry'
OLD_CONDITION = {'source_key': 'TWISTER', 'abilities': ['UFO', 'Crash', 'Cupid', 'Cutter']}
NEW_CONDITIONS = [OLD_CONDITION, {'source_key': 'SIR_KIBBLE', 'ability': 'Cutter'}]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def before_kibble310(row):
    result = deepcopy(row)
    if result['id'] != TARGET:
        return result
    assert result.pop('requires_any_guaranteed_source') == NEW_CONDITIONS
    assert 'requires_guaranteed_source' not in result
    result['requires_guaranteed_source'] = deepcopy(OLD_CONDITION)
    added = result['graphs'].pop(WITNESS)
    assert digest(added) == '1639d0335b8e55335c3b0ac6aaf803661ab54e17989de0025e81ea334359016f'
    return result
