# Creates a private test CA and a server certificate for the Netmarble host
# names, so the fake gateway can answer HTTPS (the SDK calls
# https://apis.netmarble.com and friends). Output goes to work\certs (git-ignored).
#
#   powershell -File tools\make-certs.ps1            # create (keeps existing files)
#   powershell -File tools\make-certs.ps1 -Install   # ...and add the CA to the running emulator
#
# The game's network_security_config trusts *user* CAs, so no system partition
# change is needed: with `adb root` the CA is copied into the user CA store.
# On a real phone install work\certs\ca.crt from Settings > Security instead.
param(
    [string]$OutDir = (Join-Path $PSScriptRoot "..\work\certs"),
    [string]$OpenSsl = "C:\Program Files\Git\mingw64\bin\openssl.exe",
    [switch]$Install
)
# openssl writes its progress to stderr; with "Stop", Windows PowerShell 5.1
# would turn that into a terminating error, so exit codes are checked instead.
$ErrorActionPreference = "Continue"
if (-not (Test-Path $OpenSsl)) { $OpenSsl = "openssl" }
function Invoke-OpenSsl {
    $out = & $OpenSsl @args 2>&1
    if ($LASTEXITCODE -ne 0) { $out | ForEach-Object { "$_" }; throw "openssl $($args[0]) failed ($LASTEXITCODE)" }
    $out | Where-Object { $_ -is [string] }
}
New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$ca = Join-Path $OutDir "ca.crt"; $caKey = Join-Path $OutDir "ca.key"
$crt = Join-Path $OutDir "server.crt"; $key = Join-Path $OutDir "server.key"

if (-not (Test-Path $ca)) {
    Invoke-OpenSsl req -x509 -newkey rsa:2048 -nodes -days 3650 -sha256 `
        -subj "/O=MFR Revival local test/CN=MFR Revival Test CA" `
        -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" `
        -keyout $caKey -out $ca
}
if (-not (Test-Path $crt)) {
    # A wildcard only covers one label, so each sub-zone the client uses is listed.
    $names = @("netmarble.com", "*.netmarble.com", "*.gcdn.netmarble.com", "*.mfr.netmarble.com",
               "netmarble.net", "*.netmarble.net", "*.galaxymx.com", "*.seed9.com")
    $ext = Join-Path $OutDir "server.ext"
    $san = "subjectAltName=" + (($names | ForEach-Object { "DNS:$_" }) -join ",")
    @("basicConstraints=CA:FALSE", "keyUsage=digitalSignature,keyEncipherment",
      "extendedKeyUsage=serverAuth", $san) | Set-Content $ext -Encoding ascii
    $csr = Join-Path $OutDir "server.csr"
    Invoke-OpenSsl req -newkey rsa:2048 -nodes -subj "/CN=apis.netmarble.com" -keyout $key -out $csr
    Invoke-OpenSsl x509 -req -in $csr -CA $ca -CAkey $caKey -CAcreateserial -days 397 -sha256 `
        -extfile $ext -out $crt
}
Invoke-OpenSsl verify -CAfile $ca $crt

if ($Install) {
    $sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "$env:LOCALAPPDATA\Android\Sdk" }
    $adb = Join-Path $sdk "platform-tools\adb.exe"
    $hash = "$(Invoke-OpenSsl x509 -subject_hash_old -noout -in $ca)".Trim()
    $dst = "/data/misc/user/0/cacerts-added/$hash.0"
    & $adb root | Out-Null; Start-Sleep -Seconds 2; & $adb wait-for-device
    & $adb push $ca "/data/local/tmp/$hash.0" | Out-Null
    & $adb shell "mkdir -p /data/misc/user/0/cacerts-added && cp /data/local/tmp/$hash.0 $dst && chown system:system /data/misc/user/0/cacerts-added $dst && chmod 755 /data/misc/user/0/cacerts-added && chmod 644 $dst && restorecon -R /data/misc/user/0/cacerts-added; ls -lZ $dst"
}
