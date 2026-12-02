# Usuwa WoW Voice Translator: zatrzymuje go, kasuje folder aplikacji, addon w WoW i skróty.
# Python i Git zostają (mogą się przydać innym programom) - jak je usunąć, pisze na końcu.
param([string]$Dir = "C:\WoWVoiceTranslator")
$ErrorActionPreference = "Continue"

Write-Host "To usunie: $Dir (ok. 12 GB), addon WoWVoiceTranslator w WoW i skróty na pulpicie / w autostarcie." -ForegroundColor Yellow
$ok = Read-Host "Wpisz TAK, aby usunąć"
if ($ok -ne "TAK") { Write-Host "Anulowano, nic nie zostało usunięte."; exit 0 }

Write-Host "== Zatrzymuję tłumacza"
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' or Name='python.exe' or Name='llama-server.exe'" |
    Where-Object CommandLine -match "WoWVoiceTranslator|-m wvt" |
    Invoke-CimMethod -MethodName Terminate | Out-Null
Start-Sleep -Seconds 2

Write-Host "== Addon w WoW"
$roots = @()
foreach ($key in "HKLM:\SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft",
                 "HKLM:\SOFTWARE\Blizzard Entertainment\World of Warcraft") {
    $p = (Get-ItemProperty $key -ErrorAction SilentlyContinue).InstallPath
    if ($p) { $roots += (Split-Path ($p.TrimEnd("\")) -Parent) }
}
$roots += "C:\Program Files (x86)\World of Warcraft", "C:\Program Files\World of Warcraft"
foreach ($root in ($roots | Select-Object -Unique)) {
    $addon = Join-Path $root "_forever_\Interface\AddOns\WoWVoiceTranslator"
    if (Test-Path $addon) { Remove-Item -Recurse -Force $addon; Write-Host "usunięty: $addon" }
}

Write-Host "== Skróty"
foreach ($folder in [Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Startup")) {
    $lnk = Join-Path $folder "WoW Voice Translator.lnk"
    if (Test-Path $lnk) { Remove-Item -Force $lnk; Write-Host "usunięty: $lnk" }
}

Write-Host "== Folder aplikacji"
if (Test-Path $Dir) {
    Remove-Item -Recurse -Force $Dir
    if (Test-Path $Dir) { Write-Host "Nie wszystko dało się usunąć - zamknij programy z tego folderu i uruchom ponownie." -ForegroundColor Red }
    else { Write-Host "usunięty: $Dir" }
}

Write-Host "Gotowe. Jeśli chcesz usunąć też Pythona i Gita (gdy nic innego ich nie używa):" -ForegroundColor Green
Write-Host "  winget uninstall --id Python.Python.3.12 -e"
Write-Host "  winget uninstall --id Git.Git -e"
