"""Loot rules for the group leader: who chose Need on an item that is not for them.

The addon sends the items of group loot rolls (TYPE_LOOT, with their stats and kind), the classes of the party
(TYPE_TANK kind MEMBER) and every "X has selected Need for: Y" line (TYPE_TANK kind NEED).  When a member's class
cannot use the item, or the item clearly suits another class of the party better, the leader hears one short
sentence.  Nothing is done in the game: kicking or reminding the rules is the player's own decision.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from . import protocol
from .loot import CLASS_PL, RANGED_LOCS, score, usable
from .tank import CLASS_NAMES

log = logging.getLogger(__name__)

WEAPON_CLASS, ARMOR_CLASS = 2, 4
SUITS_LESS = 0.5  # the roller's stat score is under half of the best class's: the item is for someone else
ITEM_MEMORY_SECONDS = 600  # roll items are kept this long (a roll lasts at most a minute or two)
# class tokens of the addon (UnitClass) and the class ids used by the loot module
CLASS_FILE_ID = {"WARRIOR": 1, "PALADIN": 2, "HUNTER": 3, "ROGUE": 4, "PRIEST": 5, "SHAMAN": 7, "MAGE": 8,
                 "WARLOCK": 9, "DRUID": 11}


class LootRules:
    def __init__(self, say: Callable[[str], object], clock: Callable[[], float] = time.time):
        self.say = say
        self.clock = clock
        self.members: dict[str, int] = {}  # party member name (also without the realm) -> class id
        self.items: dict[str, tuple[float, protocol.LootItem]] = {}  # item name (lower) -> (when, item)
        self.level = 0
        self.player_class = 0
        self.warned: set[tuple[str, str]] = set()

    # ---- input
    def on_state(self, st: protocol.GameState) -> None:
        self.level = st.level or self.level
        if not st.in_group:
            self.members.clear()

    def on_player(self, info: protocol.PlayerInfo) -> None:
        self.player_class = info.class_id

    def on_loot(self, item: protocol.LootItem) -> None:
        if item.picked or item.from_bag or not item.name:
            return  # only the items of group rolls
        now = self.clock()
        self.items[item.name.lower()] = (now, item)
        for k in [k for k, (t, _) in self.items.items() if now - t > ITEM_MEMORY_SECONDS]:
            del self.items[k]

    def on_tank(self, alert: protocol.TankAlert) -> Optional[str]:
        if alert.kind == protocol.TANK_MEMBER:
            if alert.name and alert.class_id:
                self.members[alert.name] = alert.class_id
                self.members[alert.name.split("-")[0]] = alert.class_id
            return None
        if alert.kind == protocol.TANK_NEED and "\t" in alert.name:
            who, item = alert.name.split("\t", 1)
            return self.on_need(who.strip(), item.strip())
        return None

    # ---- the rule
    def _group_classes(self) -> list[int]:
        classes = set(self.members.values())
        if self.player_class:
            classes.add(self.player_class)
        return sorted(c for c in classes if c)

    def verdict(self, who: str, item: protocol.LootItem) -> Optional[str]:
        """The sentence for a Need of ``who`` on ``item`` (None = nothing wrong, or not enough data)."""
        cls = self.members.get(who) or self.members.get(who.split("-")[0])
        if not cls or item.class_id not in (WEAPON_CLASS, ARMOR_CLASS):
            return None  # unknown class, or not equipment (recipes, bags, materials: Need is common there)
        role = CLASS_NAMES.get(cls, "ktoś").capitalize()
        ok, _ = usable(item, cls, self.level or item.min_level or 60)
        if not ok:
            return f"{role} dał need na {item.name}, a nie może tego używać."
        if not item.stats:
            return None
        ranged = item.equip_loc in RANGED_LOCS
        scores = {c: score(item.stats, c, ranged) for c in self._group_classes()
                  if usable(item, c, self.level or 60)[0]}
        mine = score(item.stats, cls, ranged)
        best = max(scores, key=scores.get) if scores else None
        if best and best != cls and scores[best] > 0 and mine < SUITS_LESS * scores[best]:
            return f"{role} dał need na {item.name}, a to raczej przedmiot dla {CLASS_PL.get(best, 'innej klasy')}."
        return None

    def on_need(self, who: str, item_name: str) -> Optional[str]:
        got = self.items.get(item_name.lower())
        if got is None:
            return None  # the roll's item never arrived: no stats, no verdict
        key = (who, item_name.lower())
        if key in self.warned:
            return None
        text = self.verdict(who, got[1])
        if text:
            self.warned.add(key)
            self.say(text)
            log.info("loot rule: %s", text)
        return text
