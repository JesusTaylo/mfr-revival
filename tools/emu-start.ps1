# Starts the Android emulator for client testing and points its DNS at the
# fake servers running on this PC (see server/README.md).
#
#   powershell -File tools\emu-start.ps1            # start + redirect DNS
#   powershell -File tools\emu-start.ps1 -RulesOnly # emulator already running
#
# Needs: Android SDK with the `emulator` package and a google_apis x86_64 AVD
# (runs arm64 apps through ndk_translation and allows `adb root`); use the
# Android 15 one (-Avd mfr35), see notes/emulator-testing.md.
#
# Do not pipe or redirect this script's output (`| ...`, `> file`): the emulator
# inherits that handle and keeps it open, so the caller would wait forever.
param(
    [string]$Avd = "mfr",
    [string]$Gpu = "host",
    # The game refuses to start below OpenGL ES 3.1 ("only supports ES 3.1+").
    # The emulator's own GLES translator stops at ES 3.0 on this host whatever
    # the flags, so the guest is told to run GLES through ANGLE on Vulkan
    # (needs an API 35 image; the API 30 one has no guest ANGLE).
    [string]$Features = "Vulkan,GuestAngle,GLESDynamicVersion",
    [string]$LogDir = (Join-Path $PSScriptRoot "..\work\logs"),
    [switch]$RulesOnly
)
$ErrorActionPreference = "Stop"
$sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "$env:LOCALAPPDATA\Android\Sdk" }
$adb = Join-Path $sdk "platform-tools\adb.exe"
$emu = Join-Path $sdk "emulator\emulator.exe"
New-Item -ItemType Directory -Force $LogDir | Out-Null

if (-not $RulesOnly) {
    $emuArgs = @("-avd", $Avd, "-writable-system", "-no-snapshot", "-no-boot-anim",
                 "-gpu", $Gpu, "-feature", $Features)
    $p = Start-Process -FilePath $emu -ArgumentList $emuArgs -PassThru -WindowStyle Minimized `
        -RedirectStandardOutput (Join-Path $LogDir "emulator.log") `
        -RedirectStandardError (Join-Path $LogDir "emulator.err.log")
    "emulator pid $($p.Id)"
    & $adb wait-for-device
    while ((& $adb shell getprop sys.boot_completed 2>$null) -notmatch "1") { Start-Sleep -Seconds 2 }
    "booted"
}

& $adb root | Out-Null
Start-Sleep -Seconds 3
& $adb wait-for-device

# Every DNS query of the guest goes to the host's port 53 (fake_dns.py).
# IPv6 DNS is rejected so the resolver falls back to IPv4. Not persistent:
# run again after each emulator boot.
$rules = @(
    "iptables -t nat -C OUTPUT -p udp --dport 53 -j DNAT --to-destination 10.0.2.2:53 2>/dev/null || iptables -t nat -A OUTPUT -p udp --dport 53 -j DNAT --to-destination 10.0.2.2:53",
    "iptables -t nat -C OUTPUT -p tcp --dport 53 -j DNAT --to-destination 10.0.2.2:53 2>/dev/null || iptables -t nat -A OUTPUT -p tcp --dport 53 -j DNAT --to-destination 10.0.2.2:53",
    "ip6tables -C OUTPUT -p udp --dport 53 -j REJECT 2>/dev/null || ip6tables -A OUTPUT -p udp --dport 53 -j REJECT",
    "ip6tables -C OUTPUT -p tcp --dport 53 -j REJECT 2>/dev/null || ip6tables -A OUTPUT -p tcp --dport 53 -j REJECT"
)
foreach ($r in $rules) { & $adb shell $r }
"dns rules applied"
"gles: " + (& $adb shell "dumpsys SurfaceFlinger | grep 'GLES:' | cut -c1-160")
"ro.opengles.version: " + (& $adb shell getprop ro.opengles.version) + "  (196609 = ES 3.1, the minimum the game accepts)"
