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
BUILD_ATTEMPTS = 3
INTRO_REPEAT_SECONDS = 600  # the same dungeon's intro at most every 10 minutes
BIG_DUNGEON = 15  # more bosses than this: the intro does not list, it only warns that the place is big

BUILD_SYSTEM = """You turn a Warcraft Wiki article about a World of Warcraft dungeon into a short spoken guide for the
group's TANK.  Answer with JSON only, no other text:
{"bosses": [{"name": "...", "optional": false, "before": "...", "tactics": "..."}], "warnings": ["..."]}
Rules:
- "bosses": the bosses in the order the group meets them.  Only named bosses and rare elites, never ordinary mobs
  (names like "Defias Miner", "Goblin Engineer" are ordinary mobs).  A rare or skippable boss has "optional": true.
- "name": exactly as in the game, in English.
- "before": in Polish, ONE short sentence: what is on the way to this boss and matters (patrols, a door to open, an
  item to loot, a choice).  "" when the text says nothing.
- "tactics": in Polish, at most TWO short sentences for the tank: what the boss does and what to do about it.
  "" when the text says nothing.
- "warnings": in Polish, at most THREE short sentences about dangers of the whole dungeon that matter to the
  tank: patrols, respawns, mobs that run for help, traps.  [] when the text says nothing.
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


def spoken(text: str) -> str:
    """What the voice reads: no "[22]" quest levels, no brackets around item and quest names."""
    t = re.sub(r"\[\d+\]\s*", "", text)
    t = t.replace("[", "").replace("]", "")
    t = re.sub(r"(\d+(?:[.,]\d+)?)\s*(sec|sek)\b\.?", r"\1 sekund", t)  # "na 4 sec." -> "na 4 sekund"
    return re.sub(r"\s{2,}", " ", t).strip()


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
    if not out:
        out = [(n, False) for n in end_bosses(page)]  # at least the end boss of the infobox
    seen: set[str] = set()
    return [(n, o) for n, o in out if not (n.lower() in seen or seen.add(n.lower()))]


def end_bosses(page: dict) -> list[str]:
    """The infobox's "End boss | Herod" (sometimes two, "A, B")."""
    from .kb.wiki import html_to_sections

    sections = html_to_sections(page.get("html", ""))
    lead = sections[0][1] if sections and not sections[0][0] else ""
    m = re.search(r"^End bosse?s? \| (.+)$", lead, re.M)
    return [n.strip() for n in re.split(r",| and ", m.group(1)) if n.strip()] if m else []


def wiki_finals(page: dict) -> set[str]:
    """Bosses the article marks as the last one ("Bazil Thredd (Final Encounter)"), lower case."""
    from .kb.wiki import html_to_sections

    out = {n.lower() for n in end_bosses(page)}
    for _, text in html_to_sections(page.get("html", "")):
        for m in re.finditer(r"^-\s+(.+?)\s*\((?:[^)]*\b)?final\b[^)]*\)", text, re.M | re.I):
            out.add(m.group(1).strip().lower())
    return out


def walkthrough_text(page: dict) -> str:
    """The prose that walks through the dungeon (the "Guide" section and its like), for the order of the bosses."""
    from .kb.wiki import html_to_sections

    return "\n".join(t for h, t in html_to_sections(page.get("html", ""))
                     if h and any(k in h.lower() for k in ("guide", "walkthrough", "strateg")))


def _mentions(name: str) -> list[str]:
    """Ways the prose names a boss: "Sneed's Shredder" -> also "sneed"; "Targorr the Dread" -> also "targorr"."""
    low = name.lower()
    out = [low]
    head = re.split(r"'s\b|\s+the\s+|,", low)[0].strip()
    if head and head != low and len(head) > 3:
        out.append(head)
    return out


def _name_only(line: str) -> bool:
    """A list item that is only a name ("- Plaguemaw the Rotting", "- Spiral of Thorns"), not a sentence."""
    t = line.strip()
    return t.startswith("- ") and len(t[2:].split()) <= 5 and not t.endswith((".", "!", "?"))


def grounded(bosses: list[dict], text: str) -> list[dict]:
    """Tactics only for bosses the article DESCRIBES: a boss that appears only in lists ("- Plaguemaw the Rotting")
    has no text to take tactics from, so whatever the model wrote for it was made up and is dropped.  Notes written
    as list items ("- Dealing with fear effects from Dextren Ward ...") are sentences and count as description."""
    prose = "\n".join(line for line in text.splitlines() if not _name_only(line)).lower()
    out = []
    for b in bosses:
        b = dict(b)
        if b["tactics"] and not any(m in prose for m in _mentions(b["name"])):
            log.info("dropped made-up tactics of %s: %s", b["name"], b["tactics"])
            b["tactics"] = ""
        out.append(b)
    return out


def order_bosses(bosses: list[dict], prose: str, finals: set[str] = frozenset()) -> list[dict]:
    """Bosses in the order the walkthrough first names them; one it never names keeps its place after the boss
    before it; a boss the article calls the final encounter goes last.  Without a walkthrough nothing moves
    except the final boss."""
    text = prose.lower()
    keyed = []
    last = -1.0
    for i, b in enumerate(bosses):
        found = [text.find(m) for m in _mentions(b["name"])]
        found = [f for f in found if f >= 0]
        pos = float(min(found)) if found and text else last + 0.001
        last = pos
        keyed.append((1 if b["name"].lower() in finals else 0, pos, i, b))
    return [b for *_, b in sorted(keyed, key=lambda k: (k[0], k[1], k[2]))]


def _overrides_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "dungeon_overrides.json"


def apply_overrides(zone: str, bosses: list[dict], warnings: list[str],
                    path: Optional[Path] = None) -> tuple[list[dict], list[str]]:
    """Hand-made fixes kept in the repo (wvt/data/dungeon_overrides.json), laid over a generated guide:
    per boss "before" / "tactics" / "optional", an "order" of names that come first, extra "warnings"."""
    path = path or _overrides_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        log.warning("broken dungeon overrides %s", path)
        return bosses, warnings
    fix = next((data[_slug(n)] for n in _names(zone) if _slug(n) in data), None)
    if not fix:
        return bosses, warnings
    bosses = [dict(b) for b in bosses]
    by_name = {b["name"].lower(): b for b in bosses}
    for name, fields in (fix.get("bosses") or {}).items():
        b = by_name.get(name.lower())
        if b is None:
            b = {"name": name, "optional": False, "before": "", "tactics": ""}
            bosses.append(b)
            by_name[name.lower()] = b
        for k in ("before", "tactics", "optional"):
            if k in fields:
                b[k] = fields[k]
    order = [n.lower() for n in fix.get("order", [])]
    if order:
        rank = {n: i for i, n in enumerate(order)}
        bosses = sorted(bosses, key=lambda b: (rank.get(b["name"].lower(), len(order)), bosses.index(b)))
    if fix.get("replace_warnings"):
        return bosses, list(fix.get("warnings", []))
    extra = [w for w in fix.get("warnings", []) if w not in warnings]
    return bosses, list(warnings) + extra


MAX_SAVED_RUNS = 10  # kill orders kept per dungeon


def learned_order(bosses: list[dict], runs: list[list[str]]) -> list[dict]:
    """Bosses in the order the player really kills them (their mean place in past runs); a boss never killed
    goes after every boss listed before it in the guide.  No runs: the guide's order."""
    places: dict[str, list[float]] = {}
    for run in runs:
        for i, name in enumerate(run):
            places.setdefault(name.lower(), []).append(float(i))
    if not places:
        return list(bosses)
    keyed, furthest = [], -1.0
    for i, b in enumerate(bosses):
        seen = places.get(b["name"].lower())
        # never killed: after every boss that comes before it in the guide (not only the one right before it)
        pos = sum(seen) / len(seen) if seen else furthest + 0.001
        furthest = max(furthest, pos)
        keyed.append((pos, i, b))
    return [b for *_, b in sorted(keyed, key=lambda k: (k[0], k[1]))]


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


NO_WARNING = re.compile(r"(nie podano|nie podaje|brak (ostrzeże|informacji|danych|taktyk|specyficzn)|"
                        r"nie ma (ostrzeże|informacji|specyficzn|szczegó|taktyk)|nie wspomina|nie zawiera|artykuł nie|"
                        r"tekst nie)", re.I)


def real_warnings(warnings) -> list[str]:
    """Drop the model's "no warnings given" sentences: a warning has to warn about something."""
    return [w for w in (str(x).strip() for x in warnings or [] if x) if w and not NO_WARNING.search(w)][:3]


FILLER = re.compile(r"(trzymaj aggro|utrzymuj aggro|skup się na (nim|niej|bossie)|bądź ostrożn|kontrol\w* walk|"
                    r"uważaj na obrażenia|walcz ostrożnie|różne moby)", re.I)


def _say_something(text) -> str:
    """The model's text without what says nothing to a tank: "there is nothing about it" sentences and generic
    advice ("Trzymaj aggro, by kontrolować walkę.").  '' when nothing is left: silence says that better."""
    t = str(text or "").strip()
    if NO_WARNING.search(t):
        return ""
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]
    return " ".join(x for x in sentences if not FILLER.search(x)).strip()


def clean_guide(path: Path) -> tuple[int, int]:
    """Run an existing guide through today's checks (made-up tactics, empty sentences): (tactics before, after)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    page = find_page(data.get("zone", ""))
    before = sum(1 for b in data["bosses"] if b.get("tactics"))
    bosses = [dict(b, before=_say_something(b.get("before")), tactics=_say_something(b.get("tactics")))
              for b in data["bosses"]]
    if page is not None:
        bosses = grounded(bosses, source_text(page))
    data["bosses"], data["warnings"] = bosses, real_warnings(data.get("warnings"))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return before, sum(1 for b in bosses if b["tactics"])


def parse_warnings(raw: str) -> list[str]:
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return []
    return real_warnings(data.get("warnings"))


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
                    "before": _say_something(b.get("before")), "tactics": _say_something(b.get("tactics"))})
    if not out:
        raise ValueError("no bosses in the answer")
    return out


def _tactics_count(path: Path) -> int:
    try:
        return sum(1 for b in json.loads(path.read_text(encoding="utf-8"))["bosses"] if b.get("tactics"))
    except (OSError, ValueError, KeyError):
        return 0


def build_guide(zone: str, llm, out_dir: Optional[Path] = None, force: bool = False,
                temperature: float = 0.0) -> Optional[Path]:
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
    bosses, warnings, error = [], [], None
    for attempt in range(BUILD_ATTEMPTS):  # a broken JSON is retried, with a little randomness (0 gives the same)
        raw, _ = llm.chat([{"role": "system", "content": BUILD_SYSTEM},
                           {"role": "user", "content": prompt}], max_tokens=3500, timeout=900,
                          temperature=temperature if attempt == 0 else max(temperature, 0.3))
        try:
            bosses, warnings, error = parse_guide(raw), parse_warnings(raw), None
            break
        except ValueError as exc:
            error = exc
            log.warning("%s: attempt %d, the model's answer is unusable (%s)", zone, attempt + 1, exc)
    if error is not None:
        if not listed:
            raise error
        log.warning("%s: only the wiki's list of bosses", zone)
    bosses = order_bosses(grounded(complete_guide(bosses, listed), text), walkthrough_text(page), wiki_finals(page))
    out_dir = out_dir or _guide_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{_slug(zone)}.json"
    # a broken answer (only the wiki's list is left) never replaces a guide made from a good one; fewer tactics
    # alone is no reason to keep the old file: more tactics than the article holds were made up
    if error is not None and _tactics_count(path) and not force:
        log.warning("%s: the model failed - kept the guide already on disk", zone)
        return path
    path.write_text(json.dumps({"zone": zone, "source": page.get("title", ""), "made": time.strftime("%Y-%m-%d"),
                                "bosses": bosses, "warnings": warnings}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


# --------------------------------------------------------------------------- tactics from the bosses' own pages

BOSS_SECTIONS_WANTED = ("abilit", "strateg", "tactic", "spells")
MAX_BOSS_CHARS = 1800
BOSS_SYSTEM = """Name at most TWO of the most dangerous abilities of this World of Warcraft boss and say in Polish what
each one does, using ONLY the text below (from the Warcraft Wiki).  Format, one per sentence:
<Ability name in English>: <what it does, in Polish, with the numbers from the text>.
Example: Veil of Shadow: zmniejsza leczenie o 75% przez 15 sekund.
No advice, no tactics of your own, nothing that is not in the text.  If the text names no ability, answer: BRAK"""


def boss_text(wiki, name: str) -> tuple[str, str]:
    """(abilities / strategy text, page title) of a boss's own wiki page; ('', '') when there is none.
    The "(Classic)" version first: the plain title is often today's retail boss.  Lore and notes are left out."""
    from .kb.wiki import html_to_sections

    candidates = [f"{name} (Classic)", f"{name} (Forever)", name]
    resolved = wiki.resolve(candidates)
    for cand in candidates:
        title = resolved.get(cand)
        if not title:
            continue
        page = wiki.page(title)
        if not page:
            continue
        parts = [f"{head}:\n{text}" for head, text in html_to_sections(page.get("html", ""))
                 if head and any(k in head.lower().split(">")[-1] for k in BOSS_SECTIONS_WANTED)]
        if parts:
            return "\n\n".join(parts)[:MAX_BOSS_CHARS], title
    return "", ""


def fill_tactics(path: Path, wiki, llm) -> int:
    """Bosses of a guide without tactics get them from their own wiki page (if it has abilities / strategy).
    Tactics this made before (tactics_source) are made again; those from the dungeon's page are kept."""
    data = json.loads(path.read_text(encoding="utf-8"))
    added = 0
    for b in data["bosses"]:
        if b.get("tactics") and not b.get("tactics_source"):
            continue
        b["tactics"] = ""
        b.pop("tactics_source", None)
        text, title = boss_text(wiki, b["name"])
        if not text:
            continue
        raw, _ = llm.chat([{"role": "system", "content": BOSS_SYSTEM},
                           {"role": "user", "content": f"Boss: {b['name']}\n\n{text}"}], max_tokens=160, timeout=300)
        tactic = _say_something(clean_tactic(raw))
        if tactic:
            b["tactics"], b["tactics_source"] = tactic, title
            added += 1
    if added:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return added


ENGLISH = re.compile(r"\b(the|and|from|so|him|them|all|nearby|players|out of)\b", re.I)
POLISH = re.compile(r"[ąćęłńóśźż]|\b(i|na|o|w|z|się|przez|jest|jego)\b", re.I)


def clean_tactic(raw: str) -> str:
    """At most two sentences of the model's answer, without a leftover "BRAK" and without English sentences."""
    t = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S).strip().strip('"').strip()
    t = re.sub(r"\s*\bBRAK\b\.?\s*$", "", t).strip()
    if not t or t.upper().startswith("BRAK"):
        return ""
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", t)
                 if x.strip() and not (ENGLISH.search(x) and not POLISH.search(x))]
    return " ".join(sentences[:2])


# --------------------------------------------------------------------------- in the game

class DungeonGuide:
    def __init__(self, say: Callable[[str], object], guide_dir: Optional[Path] = None,
                 overrides: Optional[Path] = None, runs_path: Optional[Path] = None):
        self.say = say
        self.guide_dir = guide_dir or _guide_dir()
        self.runs_path = runs_path or (self.guide_dir.parent / "dungeon_runs.json")  # the player's real kill orders
        self.kill_order: list[str] = []
        self.overrides = overrides  # None = the repo's wvt/data/dungeon_overrides.json
        self.zone = ""
        self.bosses: list[dict] = []
        self.killed: set[str] = set()
        self.told: set[str] = set()
        self.in_combat = False
        self.warnings: list[str] = []
        self._runs: dict[str, tuple] = {}  # zone -> (killed, told, when left): a run survives a short trip outside
        self.clock = time.time
        self._cache: dict[str, Optional[tuple]] = {}

    # ---- data
    def load(self, zone: str) -> Optional[list]:
        """The bosses of a dungeon (generated guide + the hand-made fixes); its warnings go to ``_cache`` too."""
        if zone not in self._cache:
            self._cache[zone] = None
            for name in _names(zone):
                path = self.guide_dir / f"{_slug(name)}.json"
                if not path.exists():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    bosses = [dict(b, before=_say_something(b.get("before")), tactics=_say_something(b.get("tactics")))
                              for b in data["bosses"]]
                    bosses = learned_order(bosses, self.past_runs(zone))  # hand-made order still wins
                    self._cache[zone] = apply_overrides(zone, bosses, real_warnings(data.get("warnings")),
                                                       path=self.overrides)
                except (OSError, ValueError, KeyError):
                    log.warning("broken dungeon guide %s", path)
                break
        got = self._cache[zone]
        return got[0] if got else None

    def past_runs(self, zone: str) -> list[list[str]]:
        try:
            data = json.loads(self.runs_path.read_text(encoding="utf-8")) if self.runs_path.exists() else {}
        except (OSError, ValueError):
            return []
        for name in _names(zone):
            if _slug(name) in data:
                return [list(r) for r in data[_slug(name)] if isinstance(r, list)]
        return []

    def save_run(self, zone: str, order: list[str]) -> None:
        """Remember the kill order of a run (at least two bosses) for the order of the next runs."""
        if len(order) < 2 or not zone:
            return
        try:
            data = json.loads(self.runs_path.read_text(encoding="utf-8")) if self.runs_path.exists() else {}
        except (OSError, ValueError):
            data = {}
        key = _slug(_names(zone)[-1])
        data[key] = (data.get(key, []) + [list(order)])[-MAX_SAVED_RUNS:]
        try:
            self.runs_path.parent.mkdir(parents=True, exist_ok=True)
            self.runs_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            log.warning("cannot save the dungeon run to %s", self.runs_path)
            return
        self._cache.pop(zone, None)  # the next visit is ordered with this run too
        log.info("dungeon run saved: %s: %s", zone, " > ".join(order))

    def match(self, name: str) -> Optional[dict]:
        key = name.strip().lower()
        if not key:
            return None
        for b in self.bosses:
            if b["name"].lower() == key:
                return b
        return None

    def optional_before(self, boss: dict) -> list[str]:
        """Optional bosses still alive between the last killed boss and ``boss`` in the guide's order."""
        idx = self.bosses.index(boss)
        last = max((i for i, b in enumerate(self.bosses) if b["name"] in self.killed), default=-1)
        return [b["name"] for b in self.bosses[last + 1:idx] if b["optional"] and b["name"] not in self.killed]

    def next_boss(self) -> Optional[dict]:
        for b in self.bosses:
            if b["name"] not in self.killed and not b["optional"]:
                return b
        return None

    # ---- what is said
    def intro(self) -> str:
        opt = [b["name"] for b in self.bosses if b["optional"]]
        n = len(self.bosses) - len(opt)
        if n > BIG_DUNGEON:
            text = f"Jesteś w {self.zone}. Duży dungeon, {plural_bosses(n)}"
        else:
            text = f"Jesteś w {self.zone}. {plural_bosses(n)}"
        if len(opt) == 1:
            text += f" i opcjonalny {opt[0]}"
        elif len(opt) == 2:
            text += f" i opcjonalni {opt[0]} oraz {opt[1]}"
        elif opt:
            text += f" i {len(opt)} opcjonalnych"
        first = self.next_boss()
        if first:
            text += f". Pierwszy: {first['name']}."
            if first["before"]:
                text += " " + first["before"]
        if self.warnings:  # only its first sentence: the intro is heard at the door, not read
            first_warning = re.split(r"(?<=[.!?])\s+", self.warnings[0].strip())[0]
            text = text.rstrip(".") + ". Uwaga: " + first_warning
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
        # only inside the instance: the cave before Wailing Caverns is also called "The Wailing Caverns"
        zone = (st.zone or "") if st.flags & protocol.SFLAG_INSTANCE else ""
        if zone == self.zone:
            return None
        now = self.clock()
        if self.zone:
            self._runs[self.zone] = (self.killed, self.told, now, self.kill_order)  # left: keep the run a while
        self.zone = zone
        bosses = self.load(zone) if zone else None
        self.bosses = list(bosses or [])
        self.warnings = list(self._cache[zone][1]) if bosses and self._cache.get(zone) else []
        run = self._runs.get(zone)
        if run and now - run[2] < INTRO_REPEAT_SECONDS:
            self.killed, self.told, self.kill_order = run[0], run[1], run[3]
            return None  # back through the portal (a death, a flickering entrance): the same run, no new intro
        if run:
            self.save_run(zone, run[3])  # an unfinished run of this dungeon: its order still teaches
            self._runs.pop(zone, None)
            bosses = self.load(zone)
            self.bosses = list(bosses or [])
        self.killed, self.told, self.kill_order = set(), set(), []
        self.started_at = now
        if not self.bosses:
            return None
        text = self.intro()
        self.say(spoken(text))
        log.info("dungeon guide: %s", text)
        return text

    def run_time(self) -> str:
        """" Dungeon zrobiony w 24 minuty." (Polish minutes), '' when the start is unknown."""
        if not getattr(self, "started_at", None):
            return ""
        mins = max(1, round((self.clock() - self.started_at) / 60))
        word = "minutę" if mins == 1 else ("minuty" if 2 <= mins % 10 <= 4 and not 12 <= mins % 100 <= 14 else "minut")
        return f" Dungeon zrobiony w {mins} {word}."

    def next_hint(self) -> str:
        """What /wvt dalej says: the next boss, what is on the way, its tactics (no model, at once)."""
        if not self.bosses:
            return "Nie jesteś w dungeonie, dla którego mam przewodnik."
        nxt = self.next_boss()
        if nxt is None:
            return "Wszyscy bossowie są pokonani."
        text = f"Następny: {nxt['name']}."
        for part in (nxt["before"], nxt["tactics"]):
            if part:
                text += " " + part
        between = self.optional_before(nxt)
        if between:
            text += f" Po drodze opcjonalnie: {', '.join(between[:2])}."
        return text

    def on_tank(self, alert: protocol.TankAlert) -> Optional[str]:
        if alert.kind == protocol.TANK_ASK:
            text = self.next_hint()
            self.say(spoken(text))
            return text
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
            self.kill_order.append(boss["name"])
            nxt = self.next_boss()
            text = f"{boss['name']} pokonany."
            if nxt:
                text += f" Następny: {nxt['name']}." + (f" {nxt['before']}" if nxt["before"] else "")
                between = self.optional_before(nxt)
                if between:
                    text += f" Po drodze opcjonalnie: {', '.join(between[:2])}."
            else:
                text += " To był ostatni boss." + self.run_time()
                self.save_run(self.zone, self.kill_order)
                self.kill_order = []  # saved: a later return to this run must not save it again
        else:
            return None
        self.say(spoken(text))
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
        if self.warnings:
            next_line += "\nOstrzeżenia: " + " ".join(self.warnings)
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
    b.add_argument("--force", action="store_true", help="nadpisz przewodnik nawet wtedy, gdy model zawiódł")
    b.add_argument("--temperature", type=float, default=0.0,
                   help="losowość modelu (0 = zawsze to samo); >0 i kilka uruchomień, gdy wynik jest słaby")
    s = sub.add_parser("show")
    s.add_argument("zone")
    sub.add_parser("clean", help="przepuść gotowe przewodniki przez kontrole (zmyślone taktyki, puste zdania)")
    t = sub.add_parser("tactics", help="uzupełnij brakujące taktyki ze stron bossów na wiki (Abilities / Strategy)")
    t.add_argument("zones", nargs="*")
    args = ap.parse_args(argv)
    if args.cmd == "tactics":
        from .config import Config
        from .kb.net import PoliteClient
        from .kb.wiki import Wiki

        paths = sorted(_guide_dir().glob("*.json"))
        if args.zones:
            wanted = {_slug(n) for z in args.zones for n in _names(z)}
            paths = [p for p in paths if p.stem in wanted]
        wiki, llm = Wiki(PoliteClient()), _build_llm(Config.load())
        try:
            for path in paths:
                print(f"  {path.stem}: +{fill_tactics(path, wiki, llm)} taktyk", flush=True)
        finally:
            llm.stop()
        return 0
    if args.cmd == "clean":
        for path in sorted(_guide_dir().glob("*.json")):
            was, now = clean_guide(path)
            print(f"  {path.stem}: taktyk {was} -> {now}")
        return 0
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
                path = build_guide(zone, llm, force=args.force, temperature=args.temperature)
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
