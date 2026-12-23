# (Re)starts the fake servers (game, dns, web80, web443, session) for an emulator test and records their PIDs
# in work\logs\servers.pids so the next run (or -Stop) ends exactly those.
#
#   powershell -File tools\servers-start.ps1          # start / restart
#   powershell -File tools\servers-start.ps1 -Stop    # stop them
#
# Do not pipe or redirect this script's output (`| ...`, `> file`): the servers
# inherit that handle and keep it open, so the caller would wait forever.
#
# -ClientIp is the address the *client* uses to reach this PC: 10.0.2.2 from the
# Android emulator, the PC's LAN address from a real phone.
# Needs work\certs (tools\make-certs.ps1) and work\cdn_xor_key.txt
# (tools\extract_cdn_key.py). Ports 53, 80 and 443 must be free.
param(
    [string]$ClientIp = "10.0.2.2",
    [int]$SessionPort = 9000,
    [int]$GamePort = 9100,
    [int]$Account = 0,      # returning player: announce this account in getserverlist and answer the game login as it
    [string]$Spawn = "",    # where the hero appears, level coordinates "X,Y,Z" ("no" = send no hero); default: fake_game.py's
    [switch]$NoCrashSdk,    # keep the game's crash SDK off: no game log, but a crash always leaves an Android tombstone
    [switch]$Stop
)
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$logs = Join-Path $root "work\logs"
$pidFile = Join-Path $logs "servers.pids"
New-Item -ItemType Directory -Force $logs | Out-Null

if (Test-Path $pidFile) {
    foreach ($line in Get-Content $pidFile) {
        $name, $id = $line -split "="
        $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($proc -and $proc.ProcessName -like "python*") { Stop-Process -Id $id; "stopped $name ($id)" }
    }
    Remove-Item $pidFile
    Start-Sleep -Seconds 1
}
if ($Stop) { return }

$session = @("--session-host", $ClientIp, "--session-port", $SessionPort, "--game-port", $GamePort)
$game = @("server\fake_game.py", "--port", $GamePort, "--inject", "work\logs\game_inject.txt")
if ($Account) { $session += @("--account", $Account); $game += @("--login-reply", $Account) }
if ($Spawn) { $game += @("--spawn=$Spawn") }
if ($NoCrashSdk) { $session += @("--no-crash-sdk") }
$servers = [ordered]@{
    game    = $game
    dns     = @("server\fake_dns.py", "--ip", $ClientIp)
    web80   = @("server\fake_gmc2.py", "--port", "80", "--public-url", "http://$ClientIp") + $session
    web443  = @("server\fake_gmc2.py", "--port", "443", "--public-url", "https://apis.netmarble.com",
                "--tls-cert", "work\certs\server.crt", "--tls-key", "work\certs\server.key") + $session
    session = @("server\fake_session.py", "--port", $SessionPort)
}
foreach ($name in $servers.Keys) {
    $p = Start-Process python -ArgumentList (@("-u") + $servers[$name]) -WorkingDirectory $root `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs "$name.log") `
        -RedirectStandardError (Join-Path $logs "$name.err.log")
    Add-Content $pidFile "$name=$($p.Id)"
    "started $name ($($p.Id)) -> work\logs\$name.log"
}
Start-Sleep -Seconds 2
foreach ($line in Get-Content $pidFile) {
    $name, $id = $line -split "="
    if (-not (Get-Process -Id $id -ErrorAction SilentlyContinue)) {
        "FAILED: $name exited; see work\logs\$name.err.log"
        Get-Content (Join-Path $logs "$name.err.log") -Tail 3
    }
}
