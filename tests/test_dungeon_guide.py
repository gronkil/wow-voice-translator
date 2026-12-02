import json

import pytest

from wvt import protocol as P
from wvt.dungeon_guide import DungeonGuide, parse_guide, plural_bosses

BOSSES = [
    {"name": "Rhahk'Zor", "optional": False, "before": "", "tactics": "Bije mocno, trzymaj go z dala od grupy."},
    {"name": "Miner Johnson", "optional": True, "before": "", "tactics": ""},
    {"name": "Sneed's Shredder", "optional": False, "before": "Po Rhahk'Zorze po sali chodzą patrole.",
     "tactics": "Po zniszczeniu Shreddera wyskakuje Sneed."},
    {"name": "Mr. Smite", "optional": False, "before": "Weź proch, żeby otworzyć drzwi do doków.",
     "tactics": "Przy 75% i 50% HP ogłusza całą grupę."},
]


@pytest.fixture()
def guide(tmp_path):
    (tmp_path / "deadmines.json").write_text(json.dumps({"zone": "Deadmines", "bosses": BOSSES}), encoding="utf-8")
    said = []
    return DungeonGuide(said.append, guide_dir=tmp_path), said


def state(zone, combat=False):
    return P.GameState(zone=zone, flags=P.SFLAG_COMBAT if combat else 0)


def alert(kind, name):
    return P.TankAlert(kind, 0, 0, name)


def test_entering_the_dungeon_gives_the_bosses_and_the_first_one(guide):
    g, said = guide
    g.on_state(state("The Deadmines"))  # the game's name: the guide file is "Deadmines"
    assert said == ["Jesteś w The Deadmines. 4 bossy, w tym opcjonalny: Miner Johnson. Pierwszy: Rhahk'Zor."]
    g.on_state(state("The Deadmines"))
    assert len(said) == 1  # the same zone again: nothing new


def test_targeting_a_boss_out_of_combat_says_its_tactics_once(guide):
    g, said = guide
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_TARGET, "Mr. Smite"))
    g.on_tank(alert(P.TANK_TARGET, "Mr. Smite"))
    g.on_tank(alert(P.TANK_TARGET, "Defias Miner"))  # not a boss
    assert said[1:] == ["Mr. Smite. Przy 75% i 50% HP ogłusza całą grupę."]
    g.on_state(state("Deadmines", combat=True))
    g.on_tank(alert(P.TANK_TARGET, "Rhahk'Zor"))  # in combat: quiet
    assert len(said) == 2


def test_a_boss_down_names_the_next_one_and_what_is_on_the_way(guide):
    g, said = guide
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "rhahk'zor"))  # reported twice: said once
    assert said[1:] == ["Rhahk'Zor pokonany. Następny: Sneed's Shredder. Po Rhahk'Zorze po sali chodzą patrole."]
    assert "pokonani: Rhahk'Zor" in g.status() and "następny boss: Sneed's Shredder" in g.status()
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Sneed's Shredder"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Mr. Smite"))
    assert said[-1] == "Mr. Smite pokonany. To był ostatni boss."  # the optional boss is not waited for


def test_leaving_the_dungeon_forgets_the_run(guide):
    g, said = guide
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    g.on_state(state("Westfall"))
    assert g.status() == "" and not g.wants("co dalej?")
    g.on_state(state("Deadmines"))
    assert g.killed == set()


def test_dungeon_questions_go_to_the_guide_with_the_progress(guide):
    g, _ = guide
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    assert g.wants("jestem w bibliotece, nie ma mobów i droga się kończy, co dalej?")
    assert not g.wants("ile mam złota")
    seen = {}

    def fake_llm(messages, **kw):
        seen["system"] = messages[0]["content"]
        return "Idź do Mast Room, tam czeka Sneed's Shredder."

    assert g.answer("co dalej?", fake_llm).startswith("Idź do Mast Room")
    assert "Rhahk'Zor [pokonany]" in seen["system"] and "Miner Johnson (opcjonalny)" in seen["system"]


def test_the_models_json_is_checked_not_trusted():
    raw = 'Oto: {"bosses": [{"name": "Gilnid", "optional": false, "before": "", "tactics": "3 addy."},' \
          ' {"name": "gilnid"}, {"name": ""}]} koniec'
    assert parse_guide(raw) == [{"name": "Gilnid", "optional": False, "before": "", "tactics": "3 addy."}]
    with pytest.raises(ValueError):
        parse_guide("nie wiem")
    with pytest.raises(ValueError):
        parse_guide('{"bosses": []}')


def test_polish_plurals():
    assert [plural_bosses(n) for n in (1, 2, 4, 5, 9, 12, 22)] == \
        ["1 boss", "2 bossy", "4 bossy", "5 bossów", "9 bossów", "12 bossów", "22 bossy"]


def test_bosses_come_from_the_wiki_table_or_list_not_from_the_prose():
    from wvt.dungeon_guide import wiki_bosses

    table = ('<h3><span id="Encounters">Encounters</span></h3><table><tr><th>Bosses</th><th>Monsters</th></tr>'
             '<tr><td><p><b>Hideout</b></p><ul><li><a href="/wiki/Mob" title="Boss"><img/></a> '
             '<a href="/wiki/R">Rhahk&#39;Zor</a></li><li><a href="/wiki/Mob">x</a> <a href="/wiki/M">Miner Johnson</a>'
             ' (Rare)</li></ul></td><td><ul><li><a href="/wiki/D">Defias Miner</a></li></ul></td></tr></table>')
    assert wiki_bosses({"html": table}) == [("Rhahk'Zor", False), ("Miner Johnson", True)]
    listing = ('<h2><span id="D">Dungeon denizens</span></h2><h3><span id="I">The instigators</span></h3>'
               '<ul><li>Bazil Thredd (Final Encounter)</li><li>Hamhock</li></ul>')
    assert wiki_bosses({"html": listing}) == [("Bazil Thredd", False), ("Hamhock", False)]


def test_a_boss_the_model_left_out_is_added_after_the_one_before_it():
    from wvt.dungeon_guide import complete_guide

    model = [{"name": "Rhahk'Zor", "optional": False, "before": "", "tactics": "t"},
             {"name": "Gilnid", "optional": False, "before": "", "tactics": ""}]
    listed = [("Rhahk'Zor", False), ("Miner Johnson", True), ("Sneed", False), ("Gilnid", False), ("Cookie", False)]
    names = [(b["name"], b["optional"]) for b in complete_guide(model, listed)]
    assert names == [("Rhahk'Zor", False), ("Miner Johnson", True), ("Sneed", False), ("Gilnid", False),
                     ("Cookie", False)]
