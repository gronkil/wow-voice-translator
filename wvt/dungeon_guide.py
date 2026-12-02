"""Dungeon guide for the tank: which boss is next, what is on the way, what to watch for in each fight.

The guides are made ONCE per dungeon from the Warcraft Wiki pages of the knowledge base (data/kb/raw) by the local
language model and saved as JSON in data/kb/dungeon_guides, so nothing waits for the model in the game:

    python -m wvt.dungeon_guide build "Deadmines" "Stormwind Stockade"
    python -m wvt.dungeon_guide build --all          # every dungeon the knowledge base knows
    python -m wvt.dungeon_guide show "Deadmines"

In the game (see :class:`DungeonGuide`): entering an instance -> how many bosses and which is first; targeting a boss
out of combat -> its tactics; a boss down -> which one is next and what is on the way.  Nothing is said in combat.
The game gives no position inside instances, so the guide follows the bosses, not the map; for "where now?" the
player asks the assistant, which gets :meth:`DungeonGuide.status` and :meth:`DungeonGuide.answer`.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from . import protocol

log = logging.getLogger(__name__)

GUIDE_SECTIONS = ("guide", "encounter", "boss", "strateg", "tactic", "notes", "walkthrough", "instigator")
BOSS_SECTIONS = ("instigator", "boss")
MAX_SOURCE_CHARS = 9000

BUILD_SYSTEM = """You turn a Warcraft Wiki article about a World of Warcraft dungeon into a short spoken guide for the
group's TANK.  Answer with JSON only, no other text:
{"bosses": [{"name": "...", "optional": false, "before": "...", "tactics": "..."}]}
Rules:
- "bosses": the bosses in the order the group meets them.  Only named bosses and rare elites, never ordinary mobs
  (names like "Defias Miner", "Goblin Engineer" are ordinary mobs).  A rare or skippable boss has "optional": true.
- "name": exactly as in the game, in English.
- "before": in Polish, ONE short sentence: what is on the way to this boss and matters (patrols, a door to open, an
  item to loot, a choice).  "" when the text says nothing.
- "tactics": in Polish, at most TWO short sentences for the tank: what the boss does and what to do about it.
  "" when the text says nothing.
- Only facts from the article.  Never invent abilities, patrols or numbers.
- Polish as players speak it: "addy" (not "dodatki"), "grupa", "pull", "aggro".
- If a list of bosses is given, include EVERY boss of it, with exactly those names."""

ANSWER_SYSTEM = """Jesteś asystentką tanka w World of Warcraft.  Gracz jest w dungeonie {zone} i pyta, co dalej.
Przewodnik (bossowie po kolei; [pokonany] = już zabity):
{lines}
{next_line}
Odpowiedz po polsku, jednym lub dwoma krótkimi zdaniami, do powiedzenia na głos.  Korzystaj tylko z przewodnika.
Nazwy z gry podawaj po angielsku.  Jeśli przewodnik nic o tym nie mówi, powiedz to wprost i nie zgaduj."""

DUNGEON_QUESTION = re.compile(
    r"\b(co dalej|gdzie dalej|gdzie teraz|ktoredy|którędy|droga|drogi|utknal|utknęł|utknal|nie ma mobow|nie ma mobów|"
    r"nastepny boss|następny boss|kolejny boss|gdzie boss|jaki boss|ktory boss|który boss|ilu boss|ile boss|"
    r"jak przejsc|jak przejść|drzwi|taktyk|na co uwaz|na co uważ)", re.I)


def _guide_dir() -> Path:
    from .kb import KB_DIR

    return KB_DIR / "dungeon_guides"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _names(zone: str) -> list[str]:
    """The game says "The Deadmines", the wiki "Deadmines": try both."""
    bare = re.sub(r"^the\s+", "", zone, flags=re.I)
    return [zone] if bare == zone else [zone, bare]


def plural_bosses(n: int) -> str:
    if n == 1:
        return "1 boss"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} bossy"
    return f"{n} bossów"


# --------------------------------------------------------------------------- building (offline, once)

def find_page(zone: str) -> Optional[dict]:
    """The cached wiki page of a dungeon: the "(Classic)" / "(Forever)" version first, then the plain title."""
    from .kb import RAW_DIR
    from .kb.wiki import _cache_path

    for title in (t for z in _names(zone) for t in (f"{z} (Classic)", f"{z} (Forever)", f"{z} (instance)", z)):
        path = _cache_path(RAW_DIR, title)
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
    return None


def source_text(page: dict) -> str:
    """The parts of the article a tank needs: the walkthrough, the encounters, the notes."""
    from .kb.wiki import html_to_sections

    parts = [f"## {head}\n{text}" for head, text in html_to_sections(page.get("html", ""))
             if head and any(k in head.lower() for k in GUIDE_SECTIONS)]
    return "\n\n".join(parts)[:MAX_SOURCE_CHARS]


def _strip_tags(html: str) -> str:
    import html as _html

    return _html.unescape(re.sub(r"<[^>]+>", "", html)).strip()


def wiki_bosses(page: dict) -> list[tuple[str, bool]]:
    """The bosses the article lists itself: (name, optional), in its order.

    Two layouts are known: an "Encounters" table whose first column holds the bosses ("(Rare)" = optional), and a
    section of bosses as a plain list ("The instigators" in the Stockade).  Nothing is guessed from the prose.
    """
    from .kb.wiki import html_to_sections

    out: list[tuple[str, bool]] = []
    html = page.get("html", "")
    i = html.find('id="Encounters"')
    if i >= 0:
        table = re.search(r"<table.*?</table>", html[i:], re.S)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(0) if table else "", re.S):
            first = re.search(r"<td[^>]*>(.*?)</td>", row, re.S)
            for li in re.findall(r"<li[^>]*>(.*?)</li>", first.group(1) if first else "", re.S):
                links = re.findall(r"<a [^>]*>(.*?)</a>", li, re.S)
                name = _strip_tags(links[-1]) if links else ""
                if name:
                    out.append((name, "(rare)" in _strip_tags(li).lower()))
    if not out:
        for head, text in html_to_sections(html):
            if head and any(k in head.lower().split(">")[-1] for k in BOSS_SECTIONS):
                for line in text.splitlines():
                    m = re.match(r"^-\s+(.+?)\s*(\((.*)\))?$", line.strip())
                    if m:
                        out.append((m.group(1).strip(), "rare" in (m.group(3) or "").lower()))
    seen: set[str] = set()
    return [(n, o) for n, o in out if not (n.lower() in seen or seen.add(n.lower()))]


def complete_guide(bosses: list[dict], listed: list[tuple[str, bool]]) -> list[dict]:
    """Every boss the article lists is in the guide: the model's order first, a boss it left out is added after
    the one listed before it; "optional" follows the article when it marks a boss as rare."""
    by_name = {b["name"].lower(): b for b in bosses}
    rare = {n.lower() for n, o in listed if o}
    out = list(bosses)
    for idx, (name, optional) in enumerate(listed):
        if name.lower() in by_name:
            continue
        entry = {"name": name, "optional": optional, "before": "", "tactics": ""}
        prev = next((by_name[n.lower()] for n, _ in reversed(listed[:idx]) if n.lower() in by_name), None)
        out.insert(out.index(prev) + 1 if prev in out else len(out), entry)
        by_name[name.lower()] = entry
    for b in out:
        if b["name"].lower() in rare:
            b["optional"] = True
    return out


def parse_guide(raw: str) -> list[dict]:
    """The model's JSON -> a clean list of bosses (anything malformed is dropped, never repaired by guessing)."""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("no JSON in the answer")
    data = json.loads(m.group(0))
    out = []
    for b in data.get("bosses", []):
        name = str(b.get("name", "")).strip()
        if not name or any(x["name"].lower() == name.lower() for x in out):
            continue
        out.append({"name": name, "optional": bool(b.get("optional", False)),
                    "before": str(b.get("before", "") or "").strip(),
                    "tactics": str(b.get("tactics", "") or "").strip()})
    if not out:
        raise ValueError("no bosses in the answer")
    return out


def build_guide(zone: str, llm, out_dir: Optional[Path] = None) -> Optional[Path]:
    page = find_page(zone)
    if page is None:
        log.warning("no wiki page for %s in the knowledge base", zone)
        return None
    text = source_text(page)
    if not text:
        log.warning("the wiki page of %s has no guide / encounter sections", zone)
        return None
    listed = wiki_bosses(page)
    names = "; ".join(n + (" (rare, optional)" if o else "") for n, o in listed)
    prompt = f"Dungeon: {zone}\n" + (f"Bosses listed by the wiki: {names}\n" if names else "") + f"\n{text}"
    raw, _ = llm.chat([{"role": "system", "content": BUILD_SYSTEM},
                       {"role": "user", "content": prompt}], max_tokens=1800, timeout=600)
    bosses = complete_guide(parse_guide(raw), listed)
    out_dir = out_dir or _guide_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{_slug(zone)}.json"
    path.write_text(json.dumps({"zone": zone, "source": page.get("title", ""), "made": time.strftime("%Y-%m-%d"),
                                "bosses": bosses}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- in the game

class DungeonGuide:
    def __init__(self, say: Callable[[str], object], guide_dir: Optional[Path] = None):
        self.say = say
        self.guide_dir = guide_dir or _guide_dir()
        self.zone = ""
        self.bosses: list[dict] = []
        self.killed: set[str] = set()
        self.told: set[str] = set()
        self.in_combat = False
        self._cache: dict[str, Optional[list]] = {}

    # ---- data
    def load(self, zone: str) -> Optional[list]:
        if zone not in self._cache:
            self._cache[zone] = None
            for name in _names(zone):
                path = self.guide_dir / f"{_slug(name)}.json"
                if not path.exists():
                    continue
                try:
                    self._cache[zone] = json.loads(path.read_text(encoding="utf-8"))["bosses"]
                except (OSError, ValueError, KeyError):
                    log.warning("broken dungeon guide %s", path)
                break
        return self._cache[zone]

    def match(self, name: str) -> Optional[dict]:
        key = name.strip().lower()
        if not key:
            return None
        for b in self.bosses:
            if b["name"].lower() == key:
                return b
        return None

    def next_boss(self) -> Optional[dict]:
        for b in self.bosses:
            if b["name"] not in self.killed and not b["optional"]:
                return b
        return None

    # ---- what is said
    def intro(self) -> str:
        n = len(self.bosses)
        opt = [b["name"] for b in self.bosses if b["optional"]]
        text = f"Jesteś w {self.zone}. {plural_bosses(n)}"
        if opt:
            text += f", w tym {'opcjonalny' if len(opt) == 1 else 'opcjonalne'}: {', '.join(opt)}"
        first = self.next_boss()
        if first:
            text += f". Pierwszy: {first['name']}."
            if first["before"]:
                text += " " + first["before"]
        return text if text.endswith((".", "!")) else text + "."

    def status(self) -> str:
        """One line for the assistant's context ('' outside a dungeon with a guide)."""
        if not self.bosses:
            return ""
        nxt = self.next_boss()
        done = [b["name"] for b in self.bosses if b["name"] in self.killed]
        return (f"dungeon {self.zone}, pokonani: {', '.join(done) or 'nikt'}"
                + (f", następny boss: {nxt['name']}" if nxt else ", wszyscy bossowie pokonani"))

    # ---- events
    def on_state(self, st: protocol.GameState) -> Optional[str]:
        self.in_combat = bool(st.flags & protocol.SFLAG_COMBAT)
        zone = st.zone or ""
        if zone == self.zone:
            return None
        self.zone = zone
        bosses = self.load(zone) if zone else None
        self.bosses, self.killed, self.told = list(bosses or []), set(), set()
        if not self.bosses:
            return None
        text = self.intro()
        self.say(text)
        log.info("dungeon guide: %s", text)
        return text

    def on_tank(self, alert: protocol.TankAlert) -> Optional[str]:
        if not self.bosses:
            return None
        boss = self.match(alert.name)
        if boss is None:
            return None
        if alert.kind == protocol.TANK_TARGET:
            if self.in_combat or boss["name"] in self.told or boss["name"] in self.killed or not boss["tactics"]:
                return None
            self.told.add(boss["name"])
            text = f"{boss['name']}. {boss['tactics']}"
        elif alert.kind == protocol.TANK_BOSS_DOWN:
            if boss["name"] in self.killed:
                return None  # the addon may report one kill twice (encounter end + target death)
            self.killed.add(boss["name"])
            nxt = self.next_boss()
            text = f"{boss['name']} pokonany."
            if nxt:
                text += f" Następny: {nxt['name']}." + (f" {nxt['before']}" if nxt["before"] else "")
            else:
                text += " To był ostatni boss."
        else:
            return None
        self.say(text)
        log.info("dungeon guide: %s", text)
        return text

    # ---- questions ("co dalej?")
    def wants(self, polish: str) -> bool:
        return bool(self.bosses) and bool(DUNGEON_QUESTION.search(polish))

    def answer(self, polish: str, llm_text: Callable[..., str]) -> str:
        lines = []
        for b in self.bosses:
            mark = " [pokonany]" if b["name"] in self.killed else ""
            opt = " (opcjonalny)" if b["optional"] else ""
            bits = [f"- {b['name']}{opt}{mark}"]
            if b["before"]:
                bits.append(f"po drodze: {b['before']}")
            if b["tactics"]:
                bits.append(f"walka: {b['tactics']}")
            lines.append("; ".join(bits))
        nxt = self.next_boss()
        next_line = (f"Następny boss do zabicia (bossowie opcjonalni są do pominięcia): {nxt['name']}."
                     if nxt else "Wszyscy obowiązkowi bossowie są pokonani.")
        system = ANSWER_SYSTEM.format(zone=self.zone, lines="\n".join(lines), next_line=next_line)
        out = llm_text([{"role": "system", "content": system}, {"role": "user", "content": polish}],
                       max_tokens=140, temperature=0.2)
        return out or "Nie wiem, przewodnik nic o tym nie mówi."


# --------------------------------------------------------------------------- command line

def _build_llm(cfg):
    """A llama-server of its own, with room for a whole wiki article (the app's runs with a small context)."""
    from .llm import LocalLLM

    llm_cfg = dict(cfg["llm"])
    llm_cfg.update({"port": int(llm_cfg.get("port", 39281)) + 7, "context": 8192, "parallel": 1,
                    "request_timeout_s": 600})
    llm = LocalLLM(llm_cfg)
    llm.start()
    return llm


def main(argv: list[str]) -> int:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(prog="python -m wvt.dungeon_guide")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("zones", nargs="*")
    b.add_argument("--all", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("zone")
    args = ap.parse_args(argv)
    if args.cmd == "show":
        path = _guide_dir() / f"{_slug(args.zone)}.json"
        print(path.read_text(encoding="utf-8") if path.exists() else f"brak przewodnika: {path}")
        return 0
    zones = list(args.zones)
    if args.all:
        from .advisor import dungeon_list, load_instances
        from .kb import INSTANCES_PATH

        zones += [d["name"] for d in dungeon_list(load_instances(INSTANCES_PATH))]
    if not zones:
        ap.error("podaj nazwy dungeonów albo --all")
    from .config import Config

    llm = _build_llm(Config.load())
    ok = 0
    try:
        for zone in zones:
            t0 = time.perf_counter()
            try:
                path = build_guide(zone, llm)
            except Exception as exc:  # one bad answer must not stop the rest
                print(f"  {zone}: BŁĄD {exc}")
                continue
            if path:
                ok += 1
                print(f"  {zone}: {path.name} ({time.perf_counter() - t0:.0f} s)")
    finally:
        llm.stop()
    print(f"Gotowe: {ok}/{len(zones)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
