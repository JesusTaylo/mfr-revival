# Prints the game's own log lines ("[MONSTER] ...") from the running emulator.
#
#   powershell -File tools\game-log.ps1                # last finished run + current run
#   powershell -File tools\game-log.ps1 -Match Patch   # only lines matching a regex
#
# The shipping client does not write a UE4 log, but it hands its log lines to the
# Netmarble crash-report SDK as breadcrumbs, and that SDK stores them one per file in
#   /data/data/com.netmarble.marvelfr/files/nmscrash/bc_current   (this run)
#   /data/data/com.netmarble.marvelfr/files/nmscrash/bc_last      (previous run)
# The SDK only does so once it has initialised, which needs fake_gmc2.py to answer
# /v2/commonCs/getKey?serviceCode=crashReport. Reading the folder needs `adb root`
# (tools\emu-start.ps1 does it).
param(
    [string]$Match = "",
    [string[]]$Folders = @("bc_last", "bc_current")
)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "$env:LOCALAPPDATA\Android\Sdk" }
$adb = Join-Path $sdk "platform-tools\adb.exe"
$remote = "/data/data/com.netmarble.marvelfr/files/nmscrash"
$local = Join-Path $root "work\logs\bc"

foreach ($folder in $Folders) {
    $dest = Join-Path $local $folder
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    New-Item -ItemType Directory -Force $dest | Out-Null
    cmd /c "`"$adb`" pull $remote/$folder/. `"$dest`" >nul 2>&1"
    $files = Get-ChildItem $dest -File | Sort-Object Name
    "== $folder ($($files.Count) lines)"
    foreach ($f in $files) {
        # Each file is a small FlatBuffer; the message is its longest printable run.
        $text = [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($f.FullName))
        $line = [regex]::Matches($text, '[\x20-\x7E\u00A0-\uFFFC]{4,}') |
            Sort-Object { $_.Value.Length } -Descending | Select-Object -First 1
        if ($line -and ($Match -eq "" -or $line.Value -match $Match)) { $line.Value }
    }
}
