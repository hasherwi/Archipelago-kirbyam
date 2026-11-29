"""Remove only the exact migrated profiles from frozen historical target pins."""
from copy import deepcopy

from .kibble310_history import digest

_AUTHORED = {'switch_533_room16': '84f89152f578286ea8976706cae7b5f7d8fa3a85c83c67b625f0c897587e98a9', 'bomb_733_yellow': '99c9e1aed71ea20a3c8f83d137b41b67ba01dc64664f2641401fc31c71af2424', 'bomb_402_candy_chest': 'bf9fb7fe9dc305529c1e85cfc03a6e8f6de4b17fb55dce8b2fbf18b4c052ed77'}
_AUTHORED["switch_310_mustard_map"] = "9b25b5323c4d6137c5038764d8833e1da5547a63bd1ac2b5f1fe253a3f127d5d"
_AUTHORED["wheel_108_chest"] = "dcb880961e3f0189cabfa2ef1bf2dde70b249295a982b568e8ea4016d6103fa6"


def before_conditional_routes_target(row):
    if row["id"] not in _AUTHORED:
        assert "conditional_routes" not in row
        return row
    projected = deepcopy(row)
    profiles = projected.pop("conditional_routes")
    if row["id"] == "bomb_733_yellow":
        routes = [route for profile in profiles for witness in profile["witnesses"]
                  for route in witness["graph"]["routes"]
                  if (route["from"], route["to"]) == ("bomb_733_yellow:ladder_top",
                                                      "bomb_733_yellow:lower_source")]
        assert len(routes) == 1 and routes[0].pop("movement") == "ladder"
        routes = projected["graphs"]["room14_entry"]["routes"]
        ladder, = (route for route in routes if route["from"] == "bomb_733_yellow:ladder_top"
                   and route["to"] == "bomb_733_yellow:lower_source")
        assert ladder.pop("movement") == "ladder"
    assert digest(profiles) == _AUTHORED[row["id"]]
    return projected
