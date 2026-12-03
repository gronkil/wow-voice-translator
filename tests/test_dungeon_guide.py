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
    return DungeonGuide(said.append, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json"), said


def state(zone, combat=False, instance=True):
    return P.GameState(zone=zone, flags=(P.SFLAG_COMBAT if combat else 0) | (P.SFLAG_INSTANCE if instance else 0))


def alert(kind, name):
    return P.TankAlert(kind, 0, 0, name)


def test_entering_the_dungeon_gives_the_bosses_and_the_first_one(guide):
    g, said = guide
    g.on_state(state("The Deadmines"))  # the game's name: the guide file is "Deadmines"
    assert said == ["Jesteś w The Deadmines. 3 bossy i opcjonalny Miner Johnson. Pierwszy: Rhahk'Zor."]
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
    assert said[1:] == ["Rhahk'Zor pokonany. Następny: Sneed's Shredder. Po Rhahk'Zorze po sali chodzą patrole. "
                        "Po drodze opcjonalnie: Miner Johnson."]
    assert "pokonani: Rhahk'Zor" in g.status() and "następny boss: Sneed's Shredder" in g.status()
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Sneed's Shredder"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Mr. Smite"))
    assert said[-1].startswith("Mr. Smite pokonany. To był ostatni boss.")  # the optional boss is not waited for


def test_leaving_the_dungeon_forgets_the_run(guide):
    g, said = guide
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    g.on_state(state("Westfall", instance=False))
    assert g.status() == "" and not g.wants("co dalej?")
    g.clock = lambda: 1e12  # back much later: a new run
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


def test_bosses_follow_the_walkthrough_and_the_final_boss_goes_last():
    from wvt.dungeon_guide import order_bosses

    b = [{"name": n, "optional": False, "before": "", "tactics": ""}
         for n in ("Bazil Thredd", "Gilnid", "Sneed's Shredder", "Rhahk'Zor", "Miner Johnson")]
    prose = "The first boss is Rhahk'Zor. Then Sneed and his Shredder. Gilnid is the boss here."
    names = [x["name"] for x in order_bosses(b, prose, {"bazil thredd"})]
    # Miner Johnson is never named: it keeps its place after the boss before it (Rhahk'Zor)
    assert names == ["Rhahk'Zor", "Miner Johnson", "Sneed's Shredder", "Gilnid", "Bazil Thredd"]
    assert [x["name"] for x in order_bosses(b, "", set())] == [x["name"] for x in b]  # no walkthrough: as listed


def test_the_final_encounter_is_read_from_the_wiki_list():
    from wvt.dungeon_guide import wiki_finals

    html = ('<h3><span id="I">The instigators</span></h3><ul><li>Bazil Thredd (Final Encounter)</li>'
            '<li>Hamhock</li></ul>')
    assert wiki_finals({"html": html}) == {"bazil thredd"}


def test_hand_made_fixes_are_laid_over_the_generated_guide(tmp_path):
    from wvt.dungeon_guide import apply_overrides

    fixes = tmp_path / "o.json"
    fixes.write_text(json.dumps({"deadmines": {
        "bosses": {"Mr. Smite": {"before": "Weź proch."}, "Cookie": {"optional": False}},
        "order": ["Rhahk'Zor"], "warnings": ["Patrole po bossach."]}}), encoding="utf-8")
    gen = [{"name": "Mr. Smite", "optional": False, "before": "", "tactics": "Stun."},
           {"name": "Rhahk'Zor", "optional": False, "before": "", "tactics": ""},
           {"name": "Cookie", "optional": True, "before": "", "tactics": ""}]
    bosses, warnings = apply_overrides("The Deadmines", gen, ["Stare."], path=fixes)
    assert [b["name"] for b in bosses] == ["Rhahk'Zor", "Mr. Smite", "Cookie"]
    assert bosses[1] == {"name": "Mr. Smite", "optional": False, "before": "Weź proch.", "tactics": "Stun."}
    assert bosses[2]["optional"] is False and warnings == ["Stare.", "Patrole po bossach."]
    assert gen[0]["before"] == ""  # the generated guide itself is not changed
    assert apply_overrides("Westfall", gen, [], path=fixes) == (gen, [])


def test_the_first_warning_is_said_on_entering(tmp_path):
    (tmp_path / "deadmines.json").write_text(json.dumps({"zone": "Deadmines", "bosses": BOSSES[:1],
                                                         "warnings": ["Uważaj na patrole."]}), encoding="utf-8")
    said = []
    g = DungeonGuide(said.append, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json")
    g.on_state(state("Deadmines"))
    assert said[0].endswith("Pierwszy: Rhahk'Zor. Uwaga: Uważaj na patrole.")


def test_the_repo_overrides_file_is_valid_and_names_real_fields():
    from wvt.dungeon_guide import _overrides_path

    data = json.loads(_overrides_path().read_text(encoding="utf-8"))
    for slug, fix in data.items():
        if slug.startswith("_"):
            continue
        assert set(fix) <= {"bosses", "order", "warnings", "replace_warnings"}, slug
        for fields in fix.get("bosses", {}).values():
            assert set(fields) <= {"before", "tactics", "optional"}, slug


def test_no_warning_sentences_are_dropped():
    from wvt.dungeon_guide import real_warnings

    assert real_warnings(["Nie podano ostrzeżeń dotyczących lochu.", "Brak informacji o patrolach.",
                          "Po bossach krążą patrole.", "", None]) == ["Po bossach krążą patrole."]


def test_the_cave_before_the_portal_is_not_the_dungeon_and_a_quick_return_keeps_the_run(guide):
    g, said = guide
    t = [1000.0]
    g.clock = lambda: t[0]
    g.on_state(state("The Deadmines", instance=False))  # the entrance cave has the dungeon's name
    assert said == []
    g.on_state(state("The Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    for _ in range(3):  # the portal flickers / a death and the run back
        t[0] += 20
        g.on_state(state("Westfall", instance=False))
        g.on_state(state("The Deadmines"))
    assert len(said) == 2  # one intro, one "pokonany"
    assert "Rhahk'Zor" in g.killed


def _guide_with(tmp_path, bosses):
    (tmp_path / "x.json").write_text(json.dumps({"zone": "X", "bosses": bosses}), encoding="utf-8")
    said = []
    return DungeonGuide(said.append, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json"), said


def _boss(name, optional=False):
    return {"name": name, "optional": optional, "before": "", "tactics": ""}


def test_intros_stay_short_for_many_optional_bosses_and_big_dungeons(tmp_path):
    g, said = _guide_with(tmp_path, [_boss("A"), _boss("B"), _boss("C", True), _boss("D", True), _boss("E", True)])
    g.on_state(state("X"))
    assert said == ["Jesteś w X. 2 bossy i 3 opcjonalnych. Pierwszy: A."]
    g2, said2 = _guide_with(tmp_path, [_boss(f"Boss {i}") for i in range(20)])
    g2.on_state(state("X"))
    assert said2 == ["Jesteś w X. Duży dungeon, 20 bossów. Pierwszy: Boss 0."]


def test_the_infobox_end_boss_is_last_and_is_the_list_when_there_is_no_other():
    from wvt.dungeon_guide import end_bosses, wiki_bosses, wiki_finals
    page = {"html": "<table><tr><th>Type</th><td>Dungeon</td></tr><tr><th>End boss</th><td>Herod</td></tr></table>"}
    assert end_bosses(page) == ["Herod"]
    assert wiki_bosses(page) == [("Herod", False)] and wiki_finals(page) == {"herod"}


def test_wvt_dalej_says_the_next_boss_with_the_way_and_tactics(guide):
    g, said = guide
    assert g.on_tank(alert(P.TANK_ASK, "")) == "Nie jesteś w dungeonie, dla którego mam przewodnik."
    g.on_state(state("Deadmines"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Rhahk'Zor"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Sneed's Shredder"))
    assert g.on_tank(alert(P.TANK_ASK, "")) == ("Następny: Mr. Smite. Weź proch, żeby otworzyć drzwi do doków. "
                                                "Przy 75% i 50% HP ogłusza całą grupę.")
    assert said[-1].startswith("Następny: Mr. Smite.")


class _FakeLLM:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def chat(self, messages, **kw):
        self.calls.append(kw.get("temperature"))
        return self.answers.pop(0), {}


def test_a_broken_answer_is_retried_and_never_replaces_a_good_guide(tmp_path, monkeypatch):
    import wvt.dungeon_guide as dg

    page = {"title": "X (Classic)", "html": "<h2><span id='G'>Guide</span></h2><p>Boss A first.</p>"
                                            "<h3><span id='E'>The instigators</span></h3><ul><li>A</li></ul>"}
    monkeypatch.setattr(dg, "find_page", lambda zone: page)
    good = '{"bosses": [{"name": "A", "optional": false, "before": "", "tactics": "Uważaj."}], "warnings": []}'
    llm = _FakeLLM(['{"bosses": [{"name" "A"}]}', good])
    path = dg.build_guide("X", llm, out_dir=tmp_path)
    assert llm.calls == [0.0, 0.3]
    assert json.loads(path.read_text(encoding="utf-8"))["bosses"][0]["tactics"] == "Uważaj."
    broken = '{"bosses": [{"name" "A"}]}'
    dg.build_guide("X", _FakeLLM([broken] * 3), out_dir=tmp_path)  # the model fails: the good guide stays
    assert json.loads(path.read_text(encoding="utf-8"))["bosses"][0]["tactics"] == "Uważaj."
    honest = '{"bosses": [{"name": "A", "optional": false, "before": "", "tactics": ""}], "warnings": []}'
    dg.build_guide("X", _FakeLLM([honest]), out_dir=tmp_path)  # fewer tactics, but a valid answer: replaces it
    assert json.loads(path.read_text(encoding="utf-8"))["bosses"][0]["tactics"] == ""


def test_the_last_boss_tells_how_long_the_run_took(guide):
    g, said = guide
    t = [1000.0]
    g.clock = lambda: t[0]
    g.on_state(state("Deadmines"))
    for name in ("Rhahk'Zor", "Sneed's Shredder"):
        g.on_tank(alert(P.TANK_BOSS_DOWN, name))
    t[0] += 24 * 60
    g.on_tank(alert(P.TANK_BOSS_DOWN, "Mr. Smite"))
    assert said[-1] == "Mr. Smite pokonany. To był ostatni boss. Dungeon zrobiony w 24 minuty."
    assert g.run_time() == " Dungeon zrobiony w 24 minuty."
    t[0] += 60
    assert g.run_time() == " Dungeon zrobiony w 25 minut."


def test_tactics_of_a_boss_the_article_only_lists_are_dropped():
    from wvt.dungeon_guide import grounded

    text = ("## Guide\nIn Tuten'kash's chamber clear the left mobs first.\n"
            "## Encounters\n- Tuten'kash\n- Plaguemaw the Rotting")
    bosses = [{"name": "Tuten'kash", "optional": False, "before": "", "tactics": "Najpierw lewa grupa."},
              {"name": "Plaguemaw the Rotting", "optional": False, "before": "", "tactics": "Zmyślona taktyka."}]
    out = grounded(bosses, text)
    assert [b["tactics"] for b in out] == ["Najpierw lewa grupa.", ""]
    assert bosses[1]["tactics"] == "Zmyślona taktyka."  # the input is not changed


def test_notes_written_as_list_items_count_as_description():
    from wvt.dungeon_guide import grounded

    text = "## Notes\n- Dealing with fear effects from Dextren Ward can go a long way.\n## Bosses\n- Hamhock"
    bosses = [{"name": "Dextren Ward", "optional": False, "before": "", "tactics": "Uważaj na strach."},
              {"name": "Hamhock", "optional": False, "before": "", "tactics": "Zmyślone."}]
    assert [b["tactics"] for b in grounded(bosses, text)] == ["Uważaj na strach.", ""]


def test_nothing_to_say_sentences_are_not_tactics():
    from wvt.dungeon_guide import parse_guide

    raw = ('{"bosses": [{"name": "Skul", "optional": true, "before": "Brak informacji.", '
           '"tactics": "Nie ma specyficznych taktyk dla tanka."}]}')
    assert parse_guide(raw) == [{"name": "Skul", "optional": True, "before": "", "tactics": ""}]


def test_clean_runs_an_existing_guide_through_the_checks(tmp_path, monkeypatch):
    import wvt.dungeon_guide as dg

    page = {"title": "X (Classic)", "html": "<h2><span id='G'>Guide</span></h2><p>Fight Tuten'kash first.</p>"
                                            "<h3><span id='E'>Encounters</span></h3><ul><li>Skul</li></ul>"}
    monkeypatch.setattr(dg, "find_page", lambda zone: page)
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"zone": "X", "warnings": ["Nie podano ostrzeżeń."], "bosses": [
        {"name": "Tuten'kash", "optional": False, "before": "", "tactics": "Najpierw on."},
        {"name": "Skul", "optional": True, "before": "", "tactics": "Zmyślone."}]}), encoding="utf-8")
    assert dg.clean_guide(path) == (2, 1)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [b["tactics"] for b in data["bosses"]] == ["Najpierw on.", ""] and data["warnings"] == []


def test_quest_levels_and_brackets_are_not_read_aloud(tmp_path):
    from wvt.dungeon_guide import spoken

    assert spoken("Następny: Bazil Thredd. Wymagany quest [22] Bazil Thredd.") == \
        "Następny: Bazil Thredd. Wymagany quest Bazil Thredd."
    assert spoken("Weź [Defias Gunpowder] z wnęki.") == "Weź Defias Gunpowder z wnęki."
    g, said = _guide_with(tmp_path, [{"name": "A", "optional": False, "before": "Quest [22] A.", "tactics": ""}])
    g.on_state(state("X"))
    assert "[" not in said[0] and "Quest A." in said[0]


def test_the_stockade_follows_the_order_of_real_runs():
    from wvt.dungeon_guide import _overrides_path, apply_overrides

    generated = [{"name": n, "optional": False, "before": "Wymagany quest [22] Bazil Thredd." if n == "Bazil Thredd" else "",
                  "tactics": ""} for n in ("Dextren Ward", "Hamhock", "Kam Deepfury", "Targorr the Dread",
                                           "Bruegal Ironknuckle", "Bazil Thredd")]
    bosses, _ = apply_overrides("Stormwind Stockade", generated, [], path=_overrides_path())
    assert [b["name"] for b in bosses] == ["Targorr the Dread", "Dextren Ward", "Kam Deepfury", "Hamhock",
                                           "Bruegal Ironknuckle", "Bazil Thredd"]
    assert bosses[-1]["before"] == "" and bosses[4]["optional"] is True


def test_learned_order_follows_the_real_kill_order_and_keeps_unseen_bosses_in_place():
    from wvt.dungeon_guide import learned_order

    b = [_boss(n) for n in ("Dextren", "Hamhock", "Kam", "Targorr", "Bruegal", "Bazil")]
    runs = [["Targorr", "Dextren", "Kam", "Hamhock", "Bazil"], ["Targorr", "Dextren", "Kam", "Hamhock", "Bazil"]]
    assert [x["name"] for x in learned_order(b, runs)] == ["Targorr", "Dextren", "Kam", "Hamhock", "Bruegal", "Bazil"]
    assert learned_order(b, []) == b


def test_a_finished_run_teaches_the_order_of_the_next_visit(tmp_path):
    bosses = [_boss(n) for n in ("B", "A", "C")]
    (tmp_path / "x.json").write_text(json.dumps({"zone": "X", "bosses": bosses}), encoding="utf-8")
    said, t = [], [0.0]
    g = DungeonGuide(said.append, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json")
    g.clock = lambda: t[0]
    g.on_state(state("X"))
    assert "Pierwszy: B." in said[-1]
    for name in ("A", "B", "C"):  # the group does A first
        g.on_tank(alert(P.TANK_BOSS_DOWN, name))
    assert json.loads((tmp_path / "runs.json").read_text(encoding="utf-8")) == {"x": [["A", "B", "C"]]}
    g.on_state(state("Elsewhere", instance=False))
    t[0] += 3600
    g.on_state(state("X"))  # a new run: the guide now starts with A
    assert "Pierwszy: A." in said[-1]
    assert [b["name"] for b in g.bosses] == ["A", "B", "C"]


def test_an_unfinished_run_is_saved_when_the_next_run_of_that_dungeon_starts(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({"zone": "X", "bosses": [_boss(n) for n in "ABCD"]}), encoding="utf-8")
    t = [0.0]
    g = DungeonGuide(lambda s: None, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json")
    g.clock = lambda: t[0]
    g.on_state(state("X"))
    g.on_tank(alert(P.TANK_BOSS_DOWN, "B")); g.on_tank(alert(P.TANK_BOSS_DOWN, "A"))
    g.on_state(state("Elsewhere", instance=False))
    t[0] += 3600
    g.on_state(state("X"))
    assert json.loads((tmp_path / "runs.json").read_text(encoding="utf-8")) == {"x": [["B", "A"]]}
    assert [b["name"] for b in g.bosses][:2] == ["B", "A"]


def test_generic_advice_is_not_a_tactic():
    from wvt.dungeon_guide import _say_something

    assert _say_something("Boss uderza mocno i ma duży pancerz. Trzymaj aggro, by uniknąć obrażeń.") == \
        "Boss uderza mocno i ma duży pancerz."
    assert _say_something("Boss ma dwóch addów. Trzymaj aggro, by kontrolować walkę.") == "Boss ma dwóch addów."
    assert _say_something("Skup się na niej.") == ""


def test_the_intro_reads_only_the_first_sentence_of_a_long_warning(tmp_path):
    long = "Uważaj na nagi rzucające czary. Zawsze przerywaj im zaklęcia. Są też niewidzialni satyrowie."
    (tmp_path / "x.json").write_text(json.dumps({"zone": "X", "bosses": [_boss("A")], "warnings": [long]}),
                                     encoding="utf-8")
    said = []
    g = DungeonGuide(said.append, guide_dir=tmp_path, overrides=tmp_path / "none.json", runs_path=tmp_path / "runs.json")
    g.on_state(state("X"))
    assert said[0].endswith("Uwaga: Uważaj na nagi rzucające czary.")


def test_the_deadmines_fixes_from_the_wiki_are_applied():
    from wvt.dungeon_guide import _overrides_path, apply_overrides

    gen = [_boss("Sneed's Shredder"), _boss("Sneed")]
    gen[0]["before"] = "Przed Shredderem walczycie z Sneedem."
    bosses, warnings = apply_overrides("Deadmines", gen, ["Nie ma tu ziół ani bestii do skórowania."],
                                       path=_overrides_path())
    by = {b["name"]: b for b in bosses}
    assert by["Sneed's Shredder"]["before"] == "" and "Wyskakuje z Shreddera" in by["Sneed"]["tactics"]
    assert warnings == ["Po każdym z pierwszych trzech bossów po sali i kopalni krąży 2–3 elitarnych Defiasów, "
                        "uważaj przy powrocie."]


def test_vague_way_descriptions_are_dropped():
    from wvt.dungeon_guide import _say_something

    assert _say_something("Na drodze do bossa są różne moby i NPC.") == ""


class _FakeWiki:
    def __init__(self, pages):
        self.pages = pages

    def resolve(self, titles):
        return {t: (t if t in self.pages else None) for t in titles}

    def page(self, title):
        return {"title": title, "html": self.pages[title]}


def test_tactics_come_from_the_abilities_of_the_bosses_own_page(tmp_path):
    from wvt.dungeon_guide import boss_text, clean_tactic, fill_tactics

    wiki = _FakeWiki({
        "Baron Silverlaine (Classic)": "<h2><span id='A'>Abilities</span></h2><ul><li>Veil of Shadow - Reduces healing "
                                       "effects by 75% for 15 sec.</li></ul><h2><span id='N'>Notes</span></h2><p>Lore.</p>",
        "Baron Silverlaine": "<h2><span id='A'>Abilities</span></h2><p>Retail abilities.</p>",
        "Arugal": "<h2><span id='N'>Notes</span></h2><p>Only lore here.</p>"})
    text, title = boss_text(wiki, "Baron Silverlaine")
    assert title == "Baron Silverlaine (Classic)" and "Veil of Shadow" in text and "Lore" not in text
    assert boss_text(wiki, "Arugal") == ("", "")
    assert clean_tactic("BRAK") == "" and clean_tactic("Raz. Dwa. Trzy.") == "Raz. Dwa."
    path = tmp_path / "sfk.json"
    path.write_text(json.dumps({"zone": "SFK", "bosses": [_boss("Baron Silverlaine"), _boss("Arugal"),
                                {"name": "Odo", "optional": False, "before": "", "tactics": "Już jest."}]}),
                    encoding="utf-8")
    llm = _FakeLLM(["Rzuca Veil of Shadow: -75% leczenia na 15 s. Healer musi to wiedzieć. Trzecie zdanie."])
    assert fill_tactics(path, wiki, llm) == 1
    data = json.loads(path.read_text(encoding="utf-8"))
    by = {b["name"]: b for b in data["bosses"]}
    assert by["Baron Silverlaine"]["tactics"] == "Rzuca Veil of Shadow: -75% leczenia na 15 s. Healer musi to wiedzieć."
    assert by["Baron Silverlaine"]["tactics_source"] == "Baron Silverlaine (Classic)"
    assert by["Arugal"]["tactics"] == "" and by["Odo"]["tactics"] == "Już jest."  # nothing made up, nothing replaced


def test_leftover_brak_and_english_sentences_are_dropped():
    from wvt.dungeon_guide import clean_tactic

    assert clean_tactic("Serpent Form: zwiększa obrażenia fizyczne. BRAK") == "Serpent Form: zwiększa obrażenia fizyczne."
    assert clean_tactic("Serra'kis leeches health from all nearby players, so kite him out of the cave.") == ""
    assert clean_tactic("Trample: zadaje obrażenia wrogom obok. Thunderclap: spowalnia ataki.") == \
        "Trample: zadaje obrażenia wrogom obok. Thunderclap: spowalnia ataki."


def test_tactics_made_from_boss_pages_are_made_again_but_dungeon_tactics_stay(tmp_path):
    from wvt.dungeon_guide import fill_tactics

    wiki = _FakeWiki({"A (Classic)": "<h2><span id='A'>Abilities</span></h2><p>Trample - hits nearby enemies.</p>",
                      "B (Classic)": "<h2><span id='A'>Abilities</span></h2><p>Bash - stuns.</p>"})
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"zone": "X", "bosses": [
        {"name": "A", "optional": False, "before": "", "tactics": "Stara rada.", "tactics_source": "A (Classic)"},
        {"name": "B", "optional": False, "before": "", "tactics": "Z przewodnika dungeonu."}]}), encoding="utf-8")
    assert fill_tactics(path, wiki, _FakeLLM(["Trample: zadaje obrażenia wrogom obok."])) == 1
    by = {b["name"]: b for b in json.loads(path.read_text(encoding="utf-8"))["bosses"]}
    assert by["A"]["tactics"] == "Trample: zadaje obrażenia wrogom obok."
    assert by["B"]["tactics"] == "Z przewodnika dungeonu."


def test_seconds_are_read_in_polish():
    from wvt.dungeon_guide import spoken

    assert spoken("Hammer of Justice: oszołamia cel na 4 sec.") == "Hammer of Justice: oszołamia cel na 4 sekund"
    assert spoken("zamraża na 2.50 sek. i tyle") == "zamraża na 2.50 sekund i tyle"
