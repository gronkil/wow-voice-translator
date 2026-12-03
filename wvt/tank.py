"""Tank assistant: speaks the alerts of the Tank Commander addon (TYPE_TANK packets) in Polish.

The addon passes on three things: a mob goes for the healer (HEALER), the tank has lost aggro (LOST), somebody is
about to take it (WARN).  This module turns each into one short sentence and says it with a local Windows voice
(SAPI, no internet, no fees).  Nothing here touches the game: the app only listens and speaks.

Urgent sentences come from templates so the delay is only the speech itself.  ``TankAssistant.advisor`` is the
place for the language model (it can add a longer comment after the urgent sentence); it is off until it is set.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

from . import protocol

log = logging.getLogger(__name__)

CLASS_NAMES = {1: "wojownik", 2: "paladyn", 3: "łowca", 4: "łotrzyk", 5: "kapłan", 6: "rycerz śmierci", 7: "szaman",
               8: "mag", 9: "czarnoksiężnik", 10: "mnich", 11: "druid", 12: "łowca demonów", 13: "przywoływacz"}

# higher number = more urgent; an urgent alert may cut off a less urgent sentence that is still being spoken
PRIORITY = {protocol.TANK_HEALER: 3, protocol.TANK_LOST: 2, protocol.TANK_WARN: 1}
# Tuned on two real Stockade runs (2026-12-02): with 6 / 8 s the voice still spoke 3.5 times a minute.
DEFAULT_COOLDOWNS = {protocol.TANK_HEALER: 4.0, protocol.TANK_LOST: 15.0, protocol.TANK_WARN: 30.0}
SAME_CLASS_SECONDS = 45.0  # lost / about-to-lose aggro about a class said this recently is not said again
SAME_SENTENCE_SECONDS = 15.0  # "Straciłeś aggro: paladyn!" again only after this (a busy pull repeats it)


def _classes(alerts: list) -> list[str]:
    """The class names of the group mates an alert is about, each once, in the order the alerts came."""
    out: list[str] = []
    for al in alerts:
        role = CLASS_NAMES.get(al.class_id, "")
        if role and role not in out:
            out.append(role)
    return out


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " i " + names[-1]


def sentence(alerts) -> str:
    """One short Polish sentence for a group of alerts that arrived together ('' = nothing worth saying).

    No nicknames: players know their party by class.  The most urgent kind wins and the rest is left out, so two
    mobs gone at once give one sentence, not two ("Straciłeś aggro: łowca i szaman.").
    """
    if isinstance(alerts, protocol.TankAlert):
        alerts = [alerts]
    kinds = [al.kind for al in alerts if al.kind in PRIORITY]
    if not kinds:
        return ""
    top = max(kinds, key=lambda k: PRIORITY[k])
    group = [al for al in alerts if al.kind == top]
    who = _classes(group)
    if top == protocol.TANK_HEALER:
        return "Healer pod atakiem!"
    if top == protocol.TANK_LOST:
        if len(who) > 3:
            return "Straciłeś aggro na kilku!"
        return f"Straciłeś aggro: {_join(who)}!" if who else "Straciłeś aggro!"
    if who:
        return f"{_join(who).capitalize()} {'przebija' if len(who) == 1 else 'przebijają'} aggro."
    return "Zaraz stracisz aggro."


class SapiSpeaker:
    """One long-lived PowerShell that speaks lines it reads from its stdin (System.Speech, SAPI voices).

    Starting PowerShell takes about a second, so it is done once, in the background; ``say`` only writes a line.
    """

    SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice = $env:WVT_TTS_VOICE
if ($voice) { try { $s.SelectVoice($voice) } catch { } }
$s.Rate = [int]$env:WVT_TTS_RATE
$s.Volume = [int]$env:WVT_TTS_VOLUME
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::Out.WriteLine('ready'); [Console]::Out.Flush()
while (($line = [Console]::In.ReadLine()) -ne $null) {
  if ($line -eq '!cancel') { $s.SpeakAsyncCancelAll() }
  elseif ($line.Length -gt 0) { $null = $s.SpeakAsync($line) }
}
"""

    def __init__(self, voice: str = "Microsoft Paulina Desktop", rate: int = 2, volume: int = 100):
        self.voice, self.rate, self.volume = voice, rate, volume
        self.proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        import os

        env = dict(os.environ, WVT_TTS_VOICE=self.voice, WVT_TTS_RATE=str(self.rate), WVT_TTS_VOLUME=str(self.volume))
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", self.SCRIPT],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                creationflags=0x08000000)  # CREATE_NO_WINDOW
        except OSError as exc:
            log.warning("tank voice: cannot start PowerShell (%s)", exc)
            return False
        threading.Thread(target=self._wait_ready, name="wvt-tank-voice", daemon=True).start()
        return True

    def _wait_ready(self) -> None:
        try:
            line = self.proc.stdout.readline() if self.proc and self.proc.stdout else b""
            log.info("tank voice %s", "ready" if line.strip() == b"ready" else "did not start")
        except Exception:
            log.exception("tank voice start failed")

    def _write(self, text: str) -> bool:
        with self._lock:
            if self.proc is None or self.proc.poll() is not None or self.proc.stdin is None:
                return False
            try:
                self.proc.stdin.write((text.replace("\r", " ").replace("\n", " ") + "\n").encode("utf-8"))
                self.proc.stdin.flush()
                return True
            except OSError:
                return False

    def say(self, text: str) -> bool:
        return self._write(text)

    def cancel(self) -> bool:
        return self._write("!cancel")

    def stop(self) -> None:
        with self._lock:
            if self.proc is not None:
                try:
                    self.proc.terminate()
                except OSError:
                    pass
                self.proc = None


def gain_for(volume: int) -> float:
    """Volume 0..100 as a gain.  Squared, because the ear hears loudness roughly on a curve: 50 is clearly quieter than 100."""
    v = max(0, min(100, int(volume))) / 100.0
    return v * v


class PiperSpeaker:
    """A neural Polish voice (Piper, MIT licence) that runs on the CPU, so it does not compete with the game for the GPU.

    The model is loaded once in the background (about 1.5 s); a sentence then takes well under 0.2 s to synthesize.
    Only the newest sentence waits: an older one that nobody has heard yet is dropped.
    """

    def __init__(self, model_path: str, volume: int = 40, length_scale: float = 1.0):
        self.model_path, self.volume, self.length_scale = model_path, volume, length_scale
        self._voice = None
        self._pending: Optional[str] = None
        self._cond = threading.Condition()
        self._epoch = 0  # raised by cancel(): speech that started before it is thrown away
        self._stop = False
        self.ready = False

    def start(self) -> bool:
        import os

        if not os.path.exists(self.model_path):
            log.warning("tank voice: no Piper model at %s", self.model_path)
            return False
        try:
            import piper  # noqa: F401
            import sounddevice  # noqa: F401
        except ImportError as exc:
            log.warning("tank voice: Piper is not installed (%s)", exc)
            return False
        threading.Thread(target=self._run, name="wvt-tank-piper", daemon=True).start()
        return True

    def _run(self) -> None:
        import numpy as np
        import sounddevice as sd
        from piper import PiperVoice, SynthesisConfig

        try:
            self._voice = PiperVoice.load(self.model_path)
            self.ready = True
            log.info("tank voice ready (Piper)")
        except Exception:
            log.exception("tank voice: Piper failed to load")
            return
        cfg = SynthesisConfig(length_scale=self.length_scale)
        while True:
            with self._cond:
                while self._pending is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                text, self._pending, epoch = self._pending, None, self._epoch
            try:
                chunks = [c.audio_float_array for c in self._voice.synthesize(text, cfg)]
                rate = self._voice.config.sample_rate
                if not chunks or epoch != self._epoch:
                    continue  # cancelled while it was being made
                audio = np.concatenate(chunks) * gain_for(self.volume)
                sd.play(audio.astype("float32"), rate)
            except Exception:
                log.exception("tank voice: speaking failed")

    def say(self, text: str) -> bool:
        with self._cond:
            if self._stop:
                return False
            self._pending = text
            self._cond.notify()
        return True

    def cancel(self) -> bool:
        with self._cond:
            self._epoch += 1
            self._pending = None
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            return False
        return True

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify()
        self.cancel()


NO_HEALER_TEXT = "Tank Commander nie wie, kto leczy. Wpisz slash tc healer i imię healera."


def healer_marked_text(alert: protocol.TankAlert) -> str:
    role = CLASS_NAMES.get(alert.class_id, "")
    who = f"{role} {alert.name}" if role else alert.name
    return f"Oznaczyłam healera: {who}. Jeśli to pomyłka, wpisz slash tc healer {alert.name}."


def no_healer_text(alert: protocol.TankAlert) -> str:
    """The reminder; with the one party member whose class can heal, a ready suggestion (/wvt healer marks them)."""
    if alert.name:
        role = CLASS_NAMES.get(alert.class_id, "")
        who = f"{role} {alert.name}" if role else alert.name
        return f"Tank Commander nie wie, kto leczy. W grupie jest {who}. Jeśli leczy, wpisz slash wvt healer."
    return NO_HEALER_TEXT


class TankAssistant:
    """Collects the alerts that arrive within ``window`` seconds and speaks ONE sentence for them."""

    def __init__(self, speaker, cooldowns: Optional[dict] = None, min_gap: float = 1.2, window: float = 0.3,
                 clock: Callable[[], float] = time.monotonic, enabled: bool = True,
                 schedule: Optional[Callable[[float, Callable[[], None]], None]] = None,
                 same_class: float = SAME_CLASS_SECONDS, only_in_dungeons: bool = True):
        self.speaker = speaker
        self.same_class = same_class
        self.only_in_dungeons = only_in_dungeons  # lost / about-to-lose aggro only inside an instance
        self.in_instance = False  # from the game state (SFLAG_INSTANCE)
        self.cooldowns = dict(DEFAULT_COOLDOWNS if cooldowns is None else cooldowns)
        self.min_gap = min_gap
        self.window = window
        self.clock = clock
        self.enabled = enabled
        self.schedule = schedule or self._timer
        self.advisor = None  # later: the language model, for a comment after the urgent sentence
        self._pending: list[protocol.TankAlert] = []
        self._timer_on = False
        self._lock = threading.Lock()
        self._last_kind_at: dict[int, float] = {}
        self._last_text_at: dict[str, float] = {}
        self._last_class_at: dict[int, float] = {}  # class id -> when an alert about it was last said
        self._speaking_until = 0.0
        self._speaking_priority = 0
        self.spoken = 0
        self.skipped = 0

    @staticmethod
    def _timer(delay: float, fn: Callable[[], None]) -> None:
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()

    def on_packet(self, pkt: protocol.Packet) -> Optional[str]:
        """Take a TYPE_TANK packet.  With a window the sentence comes later (returns None); without one, at once."""
        if pkt.type != protocol.TYPE_TANK or pkt.tank is None or not self.enabled:
            return None
        if self.only_in_dungeons and not self.in_instance and pkt.tank.kind in (protocol.TANK_LOST, protocol.TANK_WARN):
            self.skipped += 1
            return None  # group quests outside: aggro jumps all the time, that is not news; the healer alarm still is
        with self._lock:
            self._pending.append(pkt.tank)
            if self.window > 0:
                if not self._timer_on:
                    self._timer_on = True
                    self.schedule(self.window, self.flush)
                return None
        return self.flush()

    def flush(self) -> Optional[str]:
        """Speak one sentence for everything collected so far; returns it, or None when nothing was said."""
        with self._lock:
            alerts, self._pending, self._timer_on = self._pending, [], False
        text = sentence(alerts)
        if not text:
            return None
        top = max((al.kind for al in alerts if al.kind in PRIORITY), key=lambda k: PRIORITY[k])
        prio = PRIORITY[top]
        now = self.clock()
        if now - self._last_kind_at.get(top, -1e9) < self.cooldowns.get(top, 3.0):
            self.skipped += 1
            return None  # the same kind of alert again too soon
        if now - self._last_text_at.get(text, -1e9) < SAME_SENTENCE_SECONDS:
            self.skipped += 1
            return None  # the very same sentence was said a moment ago
        classes = {al.class_id for al in alerts if al.kind == top and al.class_id}
        if top != protocol.TANK_HEALER and classes and all(
                now - self._last_class_at.get(c, -1e9) < self.same_class for c in classes):
            self.skipped += 1
            return None  # aggro trouble with the same class again: the tank already knows who it is
        busy = now < self._speaking_until
        if busy and prio <= self._speaking_priority:
            self.skipped += 1
            return None  # something at least as urgent is being said
        if busy:
            self.speaker.cancel()  # a more urgent sentence replaces the one still being spoken
        if not self.speaker.say(text):
            self.skipped += 1
            return None
        self._last_kind_at[top] = now
        self._last_text_at[text] = now
        for c in classes:
            self._last_class_at[c] = now
        self._speaking_priority = prio
        self._speaking_until = now + self.min_gap + 0.06 * len(text)
        self.spoken += 1
        log.info("tank: %s  [%s]", text, ", ".join(f"{a.kind}:{a.name or '?'}/{a.class_id}" for a in alerts))
        return text

    def setting(self, value: str) -> Optional[str]:
        """/wvt glos: "off" / "on" / a volume 0..100.  Returns what was done (said aloud), None when not understood."""
        v = value.strip().lower()
        if v in ("off", "wyl", "wył", "cisza"):
            text = "Asystent tanka wyciszony."
            self.speaker.say(text)
            self.enabled = False
            return text
        if v in ("on", "wl", "wł"):
            self.enabled = True
            text = "Asystent tanka włączony."
            self.speaker.say(text)
            return text
        if v.isdigit() and 0 <= int(v) <= 100:
            if hasattr(self.speaker, "volume"):
                self.speaker.volume = int(v)
            self.enabled = True
            text = f"Głośność {int(v)}."
            self.speaker.say(text)
            return text
        return None

    def say_info_later(self, text: str, tries: int = 3, every: float = 5.0) -> None:
        """A calm sentence that must not get lost (the healer reminder): if an alert is being said, try again."""
        if self.say_info(text) or tries <= 1:
            return
        self.schedule(every, lambda: self.say_info_later(text, tries - 1, every))

    def say_info(self, text: str) -> bool:
        """A calm sentence (the dungeon guide, the assistant's answer): never over an alert, cut off by any alert."""
        if not text or not self.enabled:
            return False
        now = self.clock()
        if now < self._speaking_until and self._speaking_priority > 0:
            return False  # an alert is being said: the info would only get in the way
        if now < self._speaking_until:
            self.speaker.cancel()  # a newer info replaces an older one
        if not self.speaker.say(text):
            return False
        self._speaking_priority = 0
        self._speaking_until = now + 0.07 * len(text)
        return True
