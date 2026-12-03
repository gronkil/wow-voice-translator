from wvt import protocol as P
from wvt.tank import TankAssistant, sentence


class FakeSpeaker:
    def __init__(self):
        self.said, self.cancelled = [], 0

    def say(self, text):
        self.said.append(text)
        return True

    def cancel(self):
        self.cancelled += 1
        return True


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def pkt(kind, name="", cls=0):
    return P.Packet(type=P.TYPE_TANK, seq=1, tank=P.TankAlert(kind, cls, 0, name))


def make(**kw):
    sp, clock = FakeSpeaker(), Clock()
    kw.setdefault("window", 0)  # no waiting in tests: every packet is spoken at once
    a = TankAssistant(sp, clock=clock, **kw)
    a.in_instance = True  # most tests are about a dungeon; the dungeon-only rule has its own test
    return a, sp, clock


def test_sentences_use_classes_never_nicknames():
    assert sentence(P.TankAlert(P.TANK_HEALER, 5, 0, "Rey")) == "Healer pod atakiem!"
    assert sentence(P.TankAlert(P.TANK_LOST, 3, 0, "Legolas")) == "Straciłeś aggro: łowca!"
    assert sentence(P.TankAlert(P.TANK_LOST)) == "Straciłeś aggro!"
    assert sentence(P.TankAlert(P.TANK_WARN, 7, 0, "Mono")) == "Szaman przebija aggro."
    assert sentence(P.TankAlert(P.TANK_WARN)) == "Zaraz stracisz aggro."
    assert sentence(P.TankAlert(P.TANK_CLEAR)) == ""


def test_two_lost_mobs_give_one_sentence_with_both_classes():
    two = [P.TankAlert(P.TANK_LOST, 3), P.TankAlert(P.TANK_LOST, 7)]
    assert sentence(two) == "Straciłeś aggro: łowca i szaman!"
    assert sentence(two + [P.TankAlert(P.TANK_LOST, 3)]) == "Straciłeś aggro: łowca i szaman!"  # a class once
    many = [P.TankAlert(P.TANK_LOST, c) for c in (3, 7, 8, 9)]
    assert sentence(many) == "Straciłeś aggro na kilku!"


def test_the_worst_alert_of_a_group_wins():
    group = [P.TankAlert(P.TANK_LOST, 3), P.TankAlert(P.TANK_HEALER, 5), P.TankAlert(P.TANK_WARN, 7)]
    assert sentence(group) == "Healer pod atakiem!"
    assert sentence([P.TankAlert(P.TANK_WARN, 7), P.TankAlert(P.TANK_LOST, 3)]) == "Straciłeś aggro: łowca!"


def test_alerts_within_the_window_are_spoken_as_one_sentence():
    waiting = []
    sp, clock = FakeSpeaker(), Clock()
    a = TankAssistant(sp, clock=clock, window=0.5, schedule=lambda d, fn: waiting.append(fn))
    a.in_instance = True
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) is None and a.on_packet(pkt(P.TANK_LOST, cls=7)) is None
    assert len(waiting) == 1 and sp.said == []  # one timer, nothing said yet
    assert a.flush() == "Straciłeś aggro: łowca i szaman!"
    assert sp.said == ["Straciłeś aggro: łowca i szaman!"]


def test_same_alert_is_not_repeated_before_its_cooldown():
    a, sp, clock = make()
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) == "Straciłeś aggro: łowca!"
    clock.t += 10.0
    assert a.on_packet(pkt(P.TANK_LOST, cls=2)) is None  # any lost aggro: at most every 15 s
    clock.t += 6.0
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) is None  # the hunter again within 45 s
    assert a.on_packet(pkt(P.TANK_LOST, cls=2)) == "Straciłeś aggro: paladyn!"  # another class after 15 s: said
    clock.t += 50.0
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) == "Straciłeś aggro: łowca!"
    assert len(sp.said) == 3 and a.skipped == 2


def test_less_urgent_alert_waits_but_a_healer_alert_cuts_in():
    a, sp, clock = make()
    a.on_packet(pkt(P.TANK_LOST, cls=3))
    clock.t += 0.3  # still speaking
    assert a.on_packet(pkt(P.TANK_WARN, cls=7)) is None  # warn must not talk over a lost-aggro sentence
    assert a.on_packet(pkt(P.TANK_HEALER, cls=5)) == "Healer pod atakiem!"
    assert sp.cancelled == 1 and sp.said[-1] == "Healer pod atakiem!"


def test_disabled_assistant_and_other_packets_say_nothing():
    a, sp, _ = make(enabled=False)
    assert a.on_packet(pkt(P.TANK_HEALER)) is None and sp.said == []
    b, sp2, _ = make()
    assert b.on_packet(P.Packet(type=P.TYPE_POS, seq=1)) is None and sp2.said == []


def test_volume_is_a_curve_and_stays_in_range():
    from wvt.tank import gain_for

    assert gain_for(100) == 1.0 and gain_for(0) == 0.0
    assert gain_for(50) == 0.25 and gain_for(40) < gain_for(60)
    assert gain_for(500) == 1.0 and gain_for(-3) == 0.0


def test_assistant_comments_are_not_read_by_the_local_voice_only_answers():
    from wvt.assistant import Assistant

    said = []
    a = Assistant.__new__(Assistant)  # only _speak is under test
    a.cfg = type("C", (), {"get": lambda self, k, d=None: d})()
    a.voice_getter = lambda: None
    a.local_say = said.append
    a._warned_no_voice = False
    a._speak("Jesteś w Burning Steppes.", spontaneous=True)
    a._speak("Następny boss to Gilnid.")
    assert said == ["Następny boss to Gilnid."]


def test_about_to_take_aggro_is_dropped_right_after_any_alert_about_that_class():
    a, sp, clock = make()
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) == "Straciłeś aggro: łowca!"
    clock.t += 35  # past the WARN cooldown, but the hunter was talked about 35 s ago
    assert a.on_packet(pkt(P.TANK_WARN, cls=3)) is None
    assert a.on_packet(pkt(P.TANK_WARN, cls=8)) == "Mag przebija aggro."  # someone else: said
    clock.t += 40
    assert a.on_packet(pkt(P.TANK_WARN, cls=3)) == "Łowca przebija aggro."


class VolSpeaker(FakeSpeaker):
    volume = 25


def test_wvt_glos_sets_the_volume_and_mutes_the_assistant():
    sp, clock = VolSpeaker(), Clock()
    a = TankAssistant(sp, clock=clock, window=0)
    a.in_instance = True
    assert a.setting("15") == "Głośność 15." and sp.volume == 15
    assert a.setting("off") == "Asystent tanka wyciszony." and a.enabled is False
    assert a.on_packet(pkt(P.TANK_HEALER)) is None  # muted: no alerts
    assert a.setting("on") == "Asystent tanka włączony." and a.enabled is True
    assert a.on_packet(pkt(P.TANK_HEALER)) == "Healer pod atakiem!"
    assert a.setting("głośniej") is None and a.setting("150") is None
    assert sp.said[:3] == ["Głośność 15.", "Asystent tanka wyciszony.", "Asystent tanka włączony."]


def test_the_healer_reminder_names_the_suggested_member():
    from wvt.tank import NO_HEALER_TEXT, no_healer_text

    assert no_healer_text(P.TankAlert(P.TANK_NO_HEALER, 5, 0, "Rey")) == \
        "Tank Commander nie wie, kto leczy. W grupie jest kapłan Rey. Jeśli leczy, wpisz slash wvt healer."
    assert no_healer_text(P.TankAlert(P.TANK_NO_HEALER)) == NO_HEALER_TEXT


def test_the_healer_reminder_is_said_later_when_an_alert_is_being_said():
    waiting = []
    sp, clock = FakeSpeaker(), Clock()
    a = TankAssistant(sp, clock=clock, window=0, schedule=lambda d, fn: waiting.append(fn))
    a.in_instance = True
    a.on_packet(pkt(P.TANK_LOST, cls=3))  # an alert is being said
    a.say_info_later("Przypomnienie.")
    assert sp.said == ["Straciłeś aggro: łowca!"] and len(waiting) == 1
    clock.t += 10  # the alert is over
    waiting.pop()()
    assert sp.said[-1] == "Przypomnienie."


def test_aggro_alerts_only_in_dungeons_but_the_healer_alarm_everywhere():
    a, sp, clock = make()
    a.in_instance = False
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) is None  # group quests outside: no aggro chatter
    assert a.on_packet(pkt(P.TANK_WARN, cls=8)) is None
    assert a.on_packet(pkt(P.TANK_HEALER)) == "Healer pod atakiem!"
    a.in_instance = True
    clock.t += 20
    assert a.on_packet(pkt(P.TANK_LOST, cls=3)) == "Straciłeś aggro: łowca!"
    b, _, _ = make(only_in_dungeons=False)
    assert b.on_packet(pkt(P.TANK_LOST, cls=3)) == "Straciłeś aggro: łowca!"  # the switch in config.json


def test_the_automatic_healer_mark_is_said_with_how_to_undo_it():
    from wvt.tank import healer_marked_text

    assert healer_marked_text(P.TankAlert(P.TANK_HEALER_MARKED, 5, 0, "Morgulon")) == \
        "Oznaczyłam healera: kapłan Morgulon. Jeśli to pomyłka, wpisz slash tc healer Morgulon."
