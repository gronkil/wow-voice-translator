# Asystent tanka: stan prac i przekazanie

Gałąź: `tank-assistant` (fork `gronkil/wow-voice-translator`, bazą jest `matheowis/wow-voice-translator`).
Data stanu: 2026-12-02.

## Prompt dla kolejnej sesji (wklej to Claude)

> Pracujesz w repo `gronkil/wow-voice-translator`, gałąź `tank-assistant`. Przeczytaj najpierw
> `docs/TANK_ASSISTANT.md` (ten plik) i zrób następny krok z sekcji „Następne kroki”, zaczynając od pierwszego
> niezrobionego. Pracujesz zdalnie: nie masz WoW, GPU, mikrofonu ani głośników, więc wszystko, czego nie da się
> sprawdzić testem, zostaw jako „do sprawdzenia w grze” i wypisz to na końcu. Testy: `python -m pytest -q tests`
> (część testów Windows się pomija; testy Lua idą przez `lupa`). Nie wyłączaj ani nie osłabiaj testów. Commituj
> na `tank-assistant` małymi krokami, z opisem, co sprawdziłeś testem, a czego nie. Nie pushuj do `main`
> i nie otwieraj PR do `matheowis`. Pisz po polsku. Na koniec dopisz w tym pliku, co zrobiłeś i co zostało.

## Cel

Asystent tanka i lidera grupy po polsku, głosem, w WoW Forever, oparty na addonie **Tank Commander**
(`gronkil/tank-commander`, prywatne, autor gronkil) i tej aplikacji:

- w walce krótkie alerty: kto ma aggro, healer pod atakiem, ktoś przebija aggro;
- przewodnik po dungeonie: ilu bossów, kto następny, co po drodze, taktyka przed pullem;
- „co dalej?” pod klawiszem asystentki (F12);
- później: zasady lootu w grupie, podpowiedzi skilli (tylko podświetlenie, nigdy automatyczne naciskanie).

## Twarde zasady (nie łamać)

- **Nic nie automatyzuje gry.** Aplikacja tylko słucha i mówi. Żadnego naciskania skilli, targetowania, rotacji,
  akcji w walce. Polecenia w czacie (np. `/wvt inv`) wykonuje wyłącznie gracz Enterem. To też ochrona przed banem.
- **Wartości „secret” (Midnight API)** nigdy nie są porównywane ani sumowane. Tank Commander API i tak ich nie
  zwraca (nil = nie wiadomo); addon WVT przepuszcza wartości tylko przez `Plain()`.
- **Bez nicków** w alertach, tylko klasy: „Straciłeś aggro: łowca i szaman!”.
- **Nic na GPU** z aplikacji: gra potrzebuje całej karty (RTX 3080 10 GB). LLM: `-ngl 0 --device none`,
  STT: `stt.device = "cpu"` (Parakeet), głos: Piper na CPU.
- W instancjach gra **nie podaje pozycji ani podstref** (zmierzone w Stockade: 0 pakietów `pos` przez 3 minuty,
  podstrefa = nazwa instancji). Przewodnik idzie więc po bossach, nie po mapie.

## Co jest zrobione (wszystko z testami)

### Most addon → aplikacja (`TYPE_TANK = 12`)
- `wvt/protocol.py`, `addon/WoWVoiceTranslator/Protocol.lua`: pakiet `TankAlert(kind, class_id, flags, name)`,
  nazwa do 48 bajtów. Rodzaje: `TANK_LOST=1`, `TANK_WARN=2`, `TANK_HEALER=3`, `TANK_TARGET=4` (poza walką
  zaznaczony elitarny mob), `TANK_BOSS_DOWN=5` (boss pokonany).
- `addon/WoWVoiceTranslator/Core.lua`:
  - przy `PLAYER_LOGIN` rejestruje się w `TankCommanderAPI.RegisterCallback("WoWVoiceTranslator", fn)`;
    `ALERT_CHANGED` (HEALER/LOST/WARN) staje się pakietem z klasą i imieniem z `TankCommanderAPI.GetUnitAlert`;
  - `PLAYER_TARGET_CHANGED` poza walką dla elite/rare/worldboss wysyła `TANK_TARGET` (raz na 30 s na moba);
  - `ENCOUNTER_END` (success = 1) albo śmierć zaznaczonego wcześniej elitarnego celu (`UNIT_HEALTH`) wysyła
    `TANK_BOSS_DOWN`;
  - pakiety tanka mają pierwszeństwo w drugiej siatce (`AssistantExtra`), działają przy `/wvt asystent on`;
  - `/wvt tanktest`: sztuczne alerty tą samą drogą (dwa LOST: łowca + szaman, po 4 s HEALER).
  - `/wvt asystent tank`: tryb „tylko tank” (zapamiętany w SavedVariables): przez ekran idą tylko stan gry
    i pakiety tanka, bez czatu, questów, pozycji, toreb i lootu (mniej migania siatki). `/wvt asystent pelny` wraca.
  Tank Commander **nie wysyła alertów z `/tc demo`** (celowo, „demo => brak” w jego `Api.lua`).
- `wvt/signal_reader.py`: `TYPE_TANK` w `ASSISTANT_GRID_TYPES`.

### Alerty głosem (`wvt/tank.py`)
- `sentence(alerts)`: jedno zdanie na grupę alertów; wygrywa najpilniejszy (HEALER > LOST > WARN), klasy po razie,
  przy >3 klasach „Straciłeś aggro na kilku!”.
- `TankAssistant`: okno 0,5 s na zbieranie alertów, cooldowny (HEALER 3 s, LOST 2,5 s, WARN 4 s), pilniejszy alert
  przerywa mniej pilny; `say_info()` dla spokojnych zdań (przewodnik, odpowiedzi asystentki), nigdy nie wchodzi
  na alert.
- `PiperSpeaker`: Piper (`models/tts/pl_PL-gosia-medium.onnx`, ~63 MB z `rhasspy/piper-voices`), CPU, ok. 0,07 s
  na zdanie po rozgrzaniu, głośność 0..100 jako krzywa (`gain_for`), odtwarzanie `sounddevice`.
  `SapiSpeaker` (głos Windows, PowerShell + System.Speech) jako zapas.
- `piper-tts` instalować **z `--no-deps`**, inaczej nadpisuje `onnxruntime-gpu` zwykłym `onnxruntime`
  (raz to zepsuło środowisko; naprawa: `pip install --force-reinstall --no-deps onnxruntime-gpu==1.31.1`).

### Przewodnik po dungeonie (`wvt/dungeon_guide.py`)
- Budowa raz na dungeon: `python -m wvt.dungeon_guide build "Deadmines" "Stormwind Stockade"` (albo `--all`).
  Źródło: strony wiki z bazy wiedzy (`data/kb/raw/wiki`, budowa `python -m wvt.kb.build --no-translate`,
  wymaga `python scripts/download.py --embed-model`). Lista bossów **z wiki, nie z modelu**: `wiki_bosses()` czyta
  tabelę „Encounters” (pierwsza kolumna, „(Rare)” = opcjonalny) albo listę bossów („The instigators”);
  `complete_guide()` dopisuje bossów pominiętych przez model. Model (własny llama-server, kontekst 8192, port
  39288) pisze tylko „before” i „tactics” po polsku. Wynik: `data/kb/dungeon_guides/<slug>.json`.
- W grze (`DungeonGuide`): wejście do instancji → „Jesteś w X. N bossów, w tym opcjonalne: … Pierwszy: …”;
  `TANK_TARGET` bossa poza walką → jego taktyka (raz); `TANK_BOSS_DOWN` → „X pokonany. Następny: Y. <before>”.
  W walce milczy. Nazwa strefy „The Deadmines” pasuje też do pliku „deadmines”.
- Asystentka (`wvt/assistant.py`): pytania typu „co dalej?”, „gdzie boss”, „utknąłem”, „drzwi” w dungeonie idą do
  `DungeonGuide.answer()` (przewodnik + kto pokonany + następny boss); status dungeonu jest w `_context()`.
  Bez klucza ElevenLabs asystentka mówi głosem gosi (`local_say`).

### Konfiguracja (`wvt/config.py`, sekcja `tank`)
`enabled`, `engine` (`piper`/`sapi`), `piper_model`, `length_scale`, `voice` (SAPI), `rate`, `volume` (domyślnie
40), `min_gap_s`, `dungeon_guide`. Lokalny `config.json` użytkownika (gitignored): `llm.gpu_layers = 0`,
`llm.extra_args = ["-t","16","--device","none"]`, `llm.context = 2048`, `llm.parallel = 1`, `stt.device = "cpu"`,
klawisz asystentki `f12`.

### Testy
`tests/test_tank.py`, `tests/test_dungeon_guide.py`, nowe testy w `tests/test_addon_lua.py` (parytet enkodera
Lua/Python, `/wvt tanktest`, callback Tank Commander, cel/śmierć bossa). Stan: 416 passed, 1 skipped.

## Sprawdzone w grze / na komputerze użytkownika
- `/wvt tanktest` → gosia mówi „Straciłeś aggro: łowca i szaman!” i „Healer pod atakiem!” (potwierdzone uchem).
- Wybór głosu: gosia (Piper) lepsza od Pauliny/Adama (SAPI) i darkmana; była za głośna → volume 40.
- Pozycja w instancji: brak (Stockade). Podstrefy na zewnątrz działają.

## Niesprawdzone w grze
- Prawdziwe alerty Tank Commander w walce z grupą (tylko `/wvt tanktest`).
- `TANK_TARGET` / `TANK_BOSS_DOWN` w prawdziwym dungeonie (czy Forever ma `ENCOUNTER_END`, czy klasyfikacja
  bossów to `elite`).
- Przewodnik na żywo (komunikat po wejściu, taktyka po zaznaczeniu, „co dalej?” pod F12).
- Jakość i czas rozpoznawania mowy na CPU (Parakeet) w grze.

## Znane słabe strony
- Kolejność bossów w Stockade nie jest kolejnością trasy (wiki daje listę bez kolejności; Bazil Thredd to finał).
- Model gubi szczegóły: w Deadmines wypadła informacja, że drzwi do doków otwiera **Defias Gunpowder**.
- Część bossów nie ma taktyki, bo wiki o nich milczy.
- Asystentka mówi teraz głosem gosi także spontaniczne komentarze (strefy, loot): może być za dużo gadania.
- Przewodniki są tylko dla Deadmines i Stockade; `data/` jest w `.gitignore`, więc pliki nie są w repo.

## Następne kroki
Kroki 1–5 z pierwszej listy są zrobione (poprawki przewodników, kolejność, mniej gadania asystentki, ostrzeżenia,
reguły lootu). Stan na 2026-12-03:
1. **Do sprawdzenia w grze** (zdalnie się nie da): reguły lootu (log `loot rules: member/need`), `/wvt glos`,
   `/wvt dalej`, „co dalej?” pod F12, taktyka po zaznaczeniu bossa, przypomnienie o `/tc healer`, `/wvt tank`.
2. **Tank Commander (repo `gronkil/tank-commander`, osobne zasady w jego `CLAUDE.md`):** PR #85 (świecenie obrony:
   Shield Wall / Last Stand przy niskim HP, Shield Block od 2 mobów, Righteous Fury bez aury; 1.13.0) i PR #86
   (`TankCommanderAPI.HealerCount()`, API VERSION 4) czekają na scalenie przez właściciela. W WoW zainstalowana jest
   testowa wersja z obu (lokalna gałąź `local/test-85-86`, niewypchnięta). Zakazy produktu: bez rotacji, rzucania,
   targetowania – tylko podświetlenie sytuacyjne.
3. **Pomysły na później:** przewodniki dla dungeonów bez taktyk można uzupełniać ręcznie w
   `wvt/data/dungeon_overrides.json` (tylko fakty z wiki); kolejność bossów w Stockade nadal umowna.

## Dziennik
- 2026-12-03: przewodnik uczy się kolejności bossów z prawdziwych runów (`data/kb/dungeon_runs.json`, ostatnie 10 na dungeon, zapis po ostatnim bossie albo gdy zaczyna się nowy run tego dungeonu); `learned_order` przed ręcznymi poprawkami, które wygrywają. Tłumaczenie: 3 sloty cache (id_slot wg kierunku), nazwy i kontekst za przykładami – mowa PL->EN 3,6–3,9 s -> 2,3–2,8 s w pomiarze, w grze 1,9–3,6 s od puszczenia klawisza.
- 2026-12-03: przypomnienie o healerze podaje jedyną postać klasy leczącej w grupie (kapłan/druid/szaman/paladyn; przy dwóch i więcej – bez zgadywania); `/wvt healer [imię]` oznacza ją w Tank Commanderze przez jego `/tc healer`, ale nigdy nie odznacza (gdy HealerCount > 0 – nic). Stockade: kolejność z dwóch prawdziwych runów (overrides).
- 2026-12-03: analiza logów z 2026-12-02: 174 alerty w 26 min (6/min) i po pierwszej poprawce 98 w 26 min (3,5/min), głównie LOST. Symulacja na tych danych → LOST co 15 s, WARN co 30 s, ta sama klasa co 45 s (ok. 1,8/min, górne oszacowanie) + potwierdzenie w addonie 2 s zamiast 1 s. Progi w config: `tank.lost_every_s`, `warn_every_s`, `healer_every_s`, `same_class_s`.
- 2026-12-03: `/wvt tank` (stan: Tank Commander podłączony, wersja API, ilu healerów zna, liczniki alertów); przypomnienie o `/tc healer` (TANK_NO_HEALER, wymaga Tank Commander z PR #86).
- 2026-12-03: drugi run Stockade w grupie: przewodnik i „Dungeon zrobiony w 28 minut” działają, zabicia bossów wykrywane. Nadal ok. 4 alerty/min, często pary „X przebija” + „Straciłeś: X” – WARN o klasie, o której był alert w ostatnich 10 s, jest pomijany. Gosia czytała „[22]” – nawiasy i poziomy questów usuwane z mowy (`spoken`).
- 2026-12-02 noc: kontrola zmyślonych taktyk (`grounded`): taktyka zostaje tylko, gdy wiki opisuje bossa w zdaniu, nie tylko wymienia go na liście; puste zdania („nie ma specyficznych taktyk”) wycinane. `python -m wvt.dungeon_guide clean` czyści gotowe przewodniki bez modelu: 53 → 23 taktyki (Stratholme 25 → 0: wiki ma tam tylko listę nazw).
- 2026-12-02 noc: po ostatnim bossie „Dungeon zrobiony w N minut”. Razorfen Downs: wiki ma taktykę tylko dla Tuten'kasha – wcześniejsze „6/6 taktyk” model zmyślił; reguła „nie nadpisuj, gdy mniej taktyk” usunięta (nagradzała zmyślanie), stary plik zostaje tylko, gdy model zawiódł. `build --temperature` do ponownych prób.
- 2026-12-02 noc, pierwszy prawdziwy run w grupie (Stockade): alerty działały, ale co 3–5 s „Straciłeś aggro: paladyn!”. Cooldowny: HEALER 4 s, LOST 6 s, WARN 8 s, to samo zdanie raz na 15 s. Głośność użytkownika 25. Przewodnik: „Hamhock pokonany. Następny: Targorr the Dread.” działa.
- 2026-12-02 noc: przewodnik powtarzał zapowiedź przed Wailing Caverns (jaskinia przed portalem też nazywa się „The Wailing Caverns”, strefa migała). Teraz flaga `SFLAG_INSTANCE` (IsInInstance) w pakiecie stanu – przewodnik działa tylko w instancji; powrót w ciągu 10 min zachowuje postęp i nie powtarza zapowiedzi. Puste ostrzeżenia modelu („nie podano…”) są odrzucane. BRD ma w wiki ~50 bossów z ikoną Boss (arena, Siedmiu, Dark Keeperzy) – nieliniowy, liczba jest prawdziwa, ale mało przydatna.
- 2026-12-02 noc: „Straciłeś aggro” solo (log: `[1:?/0]` = LOST bez nikogo z grupy) – LOST/WARN tylko w grupie i gdy wiadomo, kto z grupy ma moba. Kod tanka w Core.lua w bloku `do … end` (tabela `TK`), bo główny chunk przekroczył 200 zmiennych lokalnych.
- 2026-12-02 noc: reguły lootu (`wvt/loot_rules.py`): addon wysyła klasy grupy (`TANK_MEMBER`) i linie Need (`TANK_NEED`, wzorzec z `LOOT_ROLL_NEED`); gosia mówi liderowi, gdy klasa nie może używać przedmiotu albo przedmiot wyraźnie bardziej pasuje innej klasie. Działa też w trybie tank (rzuty na loot są tam przepuszczane).
- 2026-12-02 noc: przewodniki: kolejność bossów z sekcji „Guide” wiki, finałowy boss na końcu, ostrzeżenia (`warnings`, pierwsze mówione po wejściu), ręczne poprawki `wvt/data/dungeon_overrides.json`, gdy model zawiedzie – sama lista bossów z wiki.
- 2026-12-02 wieczór: nadal „Straciłeś aggro” przy zbieraniu mobów – przez pierwsze 3 s walki (PLAYER_REGEN_DISABLED) LOST/WARN czekają; HEALER od razu. Okno aplikacji 0,3 s. W logu `tank:` widać, kogo dotyczył alert (kind:imię/klasa).
- 2026-12-02 wieczór: fałszywe „Straciłeś aggro” przy pullu (Tank Commander eskaluje od razu) – addon czeka, aż alert się utrzyma (LOST/WARN 1 s, HEALER 0,4 s) i pyta GetUnitAlert ponownie.
- 2026-12-02 wieczór: asystentka głosem tylko odpowiada na pytania (komentarze tekstem), tryb `/wvt asystent tank`.
- 2026-12-02: alerty Tank Commander → gosia, przewodnik po bossach, „co dalej?”, wszystko na CPU (ta sesja).
