from wvt import protocol as P
from wvt.loot_rules import LootRules


def member(name, cls):
    return P.TankAlert(P.TANK_MEMBER, cls, 0, name)


def need(who, item):
    return P.TankAlert(P.TANK_NEED, 0, 0, f"{who}\t{item}")


def roll_item(name, class_id, subclass_id, equip_loc, stats, level=45):
    return P.LootItem(roll_id=7, flags=P.LFLAG_NEED | P.LFLAG_GREED, quality=2, item_level=level, min_level=level - 5,
                      class_id=class_id, subclass_id=subclass_id, equip_loc=equip_loc, count=1, name=name,
                      stats=stats, equipped=[])


def rules(*members):
    said = []
    r = LootRules(said.append)
    r.level = 45
    for name, cls in members:
        r.on_tank(member(name, cls))
    return r, said


def test_need_on_an_item_the_class_cannot_use_is_said():
    r, said = rules(("Legolas-Kazzak", 3), ("Rey", 5))
    r.on_loot(roll_item("Plate Chestguard", 4, 4, "INVTYPE_CHEST", {"str": 10, "sta": 8}))
    r.on_tank(need("Legolas-Kazzak", "Plate Chestguard"))
    assert said == ["Łowca dał need na Plate Chestguard, a nie może tego używać."]
    r.on_tank(need("Legolas-Kazzak", "Plate Chestguard"))  # the same need again: said once
    assert len(said) == 1


def test_need_on_an_item_that_suits_another_class_much_better_is_said():
    r, said = rules(("Legolas", 3), ("Thrall", 7))
    r.on_loot(roll_item("Robe of the Tide", 4, 3, "INVTYPE_CHEST", {"int": 12, "spi": 10}))  # mail, a healer's
    r.on_tank(need("Legolas", "Robe of the Tide"))
    assert said == ["Łowca dał need na Robe of the Tide, a to raczej przedmiot dla szamana."]


def test_a_fair_need_and_missing_data_say_nothing():
    r, said = rules(("Legolas", 3), ("Thrall", 7))
    r.on_loot(roll_item("Hunting Bow", 2, 2, "INVTYPE_RANGED", {"agi": 6, "dps": 14.0}))
    r.on_tank(need("Legolas", "Hunting Bow"))  # the hunter's bow
    r.on_tank(need("Stranger", "Hunting Bow"))  # not in the party
    r.on_tank(need("Legolas", "Unknown Item"))  # the roll's item never arrived
    r.on_loot(roll_item("Recipe: Fish", 9, 0, "", {}))
    r.on_tank(need("Thrall", "Recipe: Fish"))  # not equipment
    assert said == []


def test_leaving_the_group_forgets_the_classes():
    r, said = rules(("Legolas", 3))
    r.on_state(P.GameState(level=45, flags=0))
    r.on_loot(roll_item("Plate Chestguard", 4, 4, "INVTYPE_CHEST", {"str": 10}))
    r.on_tank(need("Legolas", "Plate Chestguard"))
    assert said == []
