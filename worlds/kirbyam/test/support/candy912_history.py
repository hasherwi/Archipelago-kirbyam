"""Project only the exact Candy 9-12 addition out of historical evidence."""
from copy import deepcopy

from .kibble310_history import digest
from .conditional_route_history import before_conditional_routes_target
from .gsheet_playtest_history import before_gsheet_playtest_target

TARGET = 'bomb_402_candy_chest'


def before_candy912_targets(rows):
    added, = [row for row in rows if row['target']['id'] == TARGET]
    predecessor = deepcopy(added)
    target = predecessor['target']
    if 'central_master' in target['graphs']:
        target = predecessor['target'] = before_gsheet_playtest_target(target)
    if 'conditional_routes' in target:
        target = predecessor['target'] = before_conditional_routes_target(target)
    assert target['requires_guaranteed_source']['abilities'].pop() == 'Smash'
    assert digest(target['graphs'].pop('local_smash')) == (
        'cd649464aff26bcf3dcf2350e69c98167b7b573a9d047736a8d23adc10330b39')
    assert digest(predecessor) == '3afef6b75dde16a0b975ea5414dbe3df65ab648e79e32596a96f0df77e2df720'
    return [row for row in rows if row is not added]
