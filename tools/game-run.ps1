# Restarts the game in the running emulator, waits, takes a screenshot and prints
# a summary of what the client asked the fake servers for during this run.
#
#   powershell -File tools\game-run.ps1 -Shot run1 -Wait 90
#
# Servers and emulator must already be up (tools\servers-start.ps1, tools\emu-start.ps1).
param(
    [string]$Shot = "screen",
    [int]$Wait = 90,
    [switch]$ClearData   # wipe the game's saved state first (forgets cached patch info, player id)
)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$logs = Join-Path $root "work\logs"
$sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "$env:LOCALAPPDATA\Android\Sdk" }
$adb = Join-Path $sdk "platform-tools\adb.exe"
$pkg = "com.netmarble.marvelfr"

function Get-Count($name) {
    $f = Join-Path $logs "$name.log"
    if (Test-Path $f) { (Get-Content $f).Count } else { 0 }
}
$before = @{}
foreach ($n in "web80", "web443", "game", "session") { $before[$n] = Get-Count $n }

& $adb shell "am force-stop $pkg"
if ($ClearData) { & $adb shell "pm clear $pkg" | Out-Null; & $adb shell "pm grant $pkg android.permission.POST_NOTIFICATIONS" 2>$null | Out-Null }
& $adb shell "monkey -p $pkg -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1"
Start-Sleep -Seconds $Wait
& $adb shell "screencap -p /sdcard/mfr-shot.png"
$png = Join-Path $logs "$Shot.png"
cmd /c "`"$adb`" pull /sdcard/mfr-shot.png `"$png`" >nul 2>&1"
"screenshot: $png"
"game process: " + (& $adb shell "pidof $pkg")

foreach ($n in "web80", "web443") {
    "== $n (new requests; NMSS and log uploads hidden)"
    Get-Content (Join-Path $logs "$n.log") | Select-Object -Skip $before[$n] |
        Where-Object { $_ -match '^===== \d' } |
        ForEach-Object { ($_ -replace '^===== \S+\s+', '') -replace '\s+=====.*$', '' } |
        Where-Object { $_ -notmatch 'nmssgt\.ssv|^POST /\s|secureLogUrl' } |
        ForEach-Object { if ($_.Length -gt 150) { $_.Substring(0, 150) + "..." } else { $_ } } |
        Group-Object | ForEach-Object { "{0,3}x {1}" -f $_.Count, $_.Name }
}
foreach ($n in "game", "session") {
    "== $n (new lines)"
    Get-Content (Join-Path $logs "$n.log") | Select-Object -Skip $before[$n] | Select-Object -First 40
}
