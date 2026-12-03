# Instalacja WoW Voice Translator na drugim komputerze (np. laptop), od zera:
# Python 3.12 i Git (winget), kod z GitHuba, modele i addon (scripts\setup.ps1), ustawienia pod laptop, skrót na pulpicie.
#
#   powershell -ExecutionPolicy Bypass -File instaluj.ps1              # tłumaczenie na karcie NVIDIA (szybko)
#   powershell -ExecutionPolicy Bypass -File instaluj.ps1 -Mode cpu    # wszystko na procesorze (wolniej, karta dla gry)
#
# Skrypt można uruchomić ponownie: pobierze tylko to, czego brakuje, i jeszcze raz ustawi profil.
param(
    [ValidateSet("gpu", "cpu")]
    [string]$Mode = "gpu",
    [string]$Dir = "C:\WoWVoiceTranslator",
    [string]$Repo = "https://github.com/gronkil/wow-voice-translator.git",
    [string]$Branch = "tank-assistant",
    [int]$Threads = 0,
    [int]$Volume = 25
)
$ErrorActionPreference = "Stop"

function Step($text) { Write-Host "== $text" -ForegroundColor Cyan }
function RefreshPath {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

if (-not (Have "winget")) {
    throw "Brak winget (Instalator aplikacji). Zaktualizuj 'App Installer' w Microsoft Store i uruchom skrypt ponownie."
}

Step "Python 3.12"
$py312 = $false
if (Have "py") {
    try { py -3.12 --version | Out-Null; $py312 = ($LASTEXITCODE -eq 0) } catch { $py312 = $false }
}
if (-not $py312) {
    winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
    RefreshPath
    py -3.12 --version
    if ($LASTEXITCODE -ne 0) { throw "Python 3.12 nie odpowiada. Zamknij PowerShell, otwórz go ponownie i uruchom skrypt jeszcze raz." }
}

Step "Git"
if (-not (Have "git")) {
    winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements
    RefreshPath
    if (-not (Have "git")) { throw "Git nie odpowiada. Zamknij PowerShell, otwórz go ponownie i uruchom skrypt jeszcze raz." }
}

Step "Kod aplikacji ($Branch) -> $Dir"
if (Test-Path (Join-Path $Dir ".git")) {
    git -C $Dir fetch origin $Branch
    git -C $Dir checkout $Branch
    git -C $Dir pull --ff-only origin $Branch
} else {
    git clone -b $Branch $Repo $Dir
}
if ($LASTEXITCODE -ne 0) { throw "Pobranie kodu nie powiodło się." }

Step "Modele i addon (ok. 8 GB przy pierwszym razie, można przerwać i wznowić)"
& powershell -ExecutionPolicy Bypass -File (Join-Path $Dir "scripts\setup.ps1")
if ($LASTEXITCODE -ne 0) { throw "scripts\setup.ps1 zakończył się błędem - uruchom ten skrypt ponownie (pobieranie wznawia się)." }

Step "Głos asystenta tanka (Piper, ok. 63 MB)"
$py = Join-Path $Dir ".venv\Scripts\python.exe"
# --no-deps: inaczej piper-tts wciąga zwykły onnxruntime i psuje onnxruntime-gpu
& $py -m pip install --no-deps piper-tts
$tts = Join-Path $Dir "models\tts"
New-Item -ItemType Directory -Force $tts | Out-Null
foreach ($ext in "onnx", "onnx.json") {
    $file = Join-Path $tts "pl_PL-gosia-medium.$ext"
    if (-not (Test-Path $file)) {
        Invoke-WebRequest -UseBasicParsing -OutFile $file `
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/pl/pl_PL/gosia/medium/pl_PL-gosia-medium.$ext"
    }
}

Step "Przewodniki po dungeonach"
$guidesSrc = Join-Path $PSScriptRoot "przewodniki"
if (Test-Path $guidesSrc) {
    $guidesDst = Join-Path $Dir "data\kb\dungeon_guides"
    New-Item -ItemType Directory -Force $guidesDst | Out-Null
    Copy-Item (Join-Path $guidesSrc "*.json") $guidesDst -Force
    Write-Host ("skopiowane: " + (Get-ChildItem $guidesDst -Filter *.json).Count + " przewodnikow")
} else {
    Write-Host "brak folderu 'przewodniki' obok skryptu - przewodnik po dungeonach bedzie milczal"
}

Step "Ustawienia pod ten komputer (tryb: $Mode)"
if ($Threads -le 0) { $Threads = [int](Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum }
$settings = Join-Path $env:TEMP "wvtsettings.py"
@'
import json, sys
from pathlib import Path
path, mode, threads, volume = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
llm = cfg.setdefault("llm", {})
llm.update({"context": 6144, "parallel": 3})  # one cache slot per translation direction + one for the rest
if mode == "gpu":
    llm.update({"gpu_layers": 999, "extra_args": []})
else:
    llm.update({"gpu_layers": 0, "extra_args": ["-t", str(threads), "--device", "none"]})
cfg.setdefault("stt", {})["device"] = "cpu"  # the card stays for the game (and the translator in gpu mode)
cfg.setdefault("tank", {})["volume"] = volume
path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
print("config.json:", path, "| llm:", llm["gpu_layers"], llm["extra_args"], "| stt: cpu | glos:", volume)
'@ | Set-Content -Encoding UTF8 $settings
& $py $settings (Join-Path $Dir "config.json") $Mode $Threads $Volume
Remove-Item $settings -ErrorAction SilentlyContinue

Step "Skrót na pulpicie"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop "WoW Voice Translator.lnk"))
$lnk.TargetPath = Join-Path $Dir "scripts\run.bat"
$lnk.WorkingDirectory = $Dir
$lnk.WindowStyle = 7
$lnk.Save()

Step "Gotowe"
Write-Host "1. Uruchom 'WoW Voice Translator' z pulpitu (ikona pojawi się przy zegarze, modele ładują się 1-2 minuty)."
Write-Host "2. W WoW: tryb okna 'Windowed (Fullscreen)', AddOns -> WoW Voice Translator włączony, potem /reload i /wvt test."
if ($Mode -eq "gpu") {
    Write-Host "3. Tłumaczenie idzie na karcie: ogranicz FPS w WoW (np. do 60) i nie ustawiaj grafiki na maksimum."
    Write-Host "   Jeśli tłumaczenie się zacina albo trwa kilkanaście sekund: uruchom ten skrypt z -Mode cpu."
}
Write-Host "Diagnostyka: $py -m wvt.cli check"
