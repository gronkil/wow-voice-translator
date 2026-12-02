# Natychmiast zamyka WoW Voice Translator (aplikację, model tłumaczący, rozpoznawanie mowy).
# Gra i inne programy działają dalej. Ponowne uruchomienie: skrót "WoW Voice Translator" na pulpicie.
$procs = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' or Name='python.exe' or Name='llama-server.exe'" |
    Where-Object CommandLine -match "WoWVoiceTranslator|-m wvt"
$n = @($procs).Count
$procs | Invoke-CimMethod -MethodName Terminate | Out-Null
Write-Host "Tlumacz zatrzymany (zamkniete procesy: $n)."
