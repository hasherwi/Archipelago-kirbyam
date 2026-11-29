"""Reverse only the exact Advanced Fire addition, retaining historical pins."""
from copy import deepcopy
from .kibble310_history import digest

TARGET = 'frozen_825_sound_effects'
WITNESS = 'fire_entry'


def before_fire_target(row):
    result = deepcopy(row)
    if result['id'] == TARGET:
        assert result['advanced_graphs'] == ['generated_ice', WITNESS]
        result['advanced_graphs'] = ['generated_ice']
        assert digest(result['graphs'].pop(WITNESS)) == '4f86f3bb282e6decbcb9e526a75e8e9930a3029a5cf3e440bfe87fe66ab014c3'
    return result
