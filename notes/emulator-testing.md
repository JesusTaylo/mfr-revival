# Running the real client against the fake servers (Android emulator, Windows)

First end-to-end run: 2026-12-22, client v2.0.3 (227389), Android Emulator 37.3.10,
Windows 11, Intel UHD graphics. The client boots, renders its title screen, accepts the fake
CDN config, completes the Netmarble SDK session + sign-in, gets its server list, finishes the
patch check against the content it ships with, and then crashes loading its data tables,
which are not in the APK (see row 14).

Nothing here needs a modified game binary. The only change to the APK is a re-sign (see step 3).

## What the client did, in order (observed)

| # | Request | Answered by | Result |
|---|---------|-------------|--------|
| 1 | `GET http://nmss.gcdn.netmarble.com/nmss/2022/android/global/marvelfr/509100011001_20220117/nmssgt.ssv` (repeats) | 404 | NMSS keeps retrying; did not block the boot |
| 2 | `POST /` to `netmarbleslog.netmarble.com` (HTTP and HTTPS) and `gamelog.netmarble.net` (HTTP) — gzip log uploads, repeated | 404 | the SDK queues them for retry; not blocking |
| 3 | `GET http://projects2.gcdn.netmarble.com/projects2/ConfigFiles/STORE/2.0.3/Config_AOS.bin` | `fake_gmc2.py` | accepted once XOR-encoded |
| 4 | `GET .../projects2/ConfigFiles/STORE/ZoneConfig_AOS.bin` | `fake_gmc2.py` | accepted |
| 5 | `GET https://apis.netmarble.com/gmc2/v4/constants/netmarbles/versions/4.7?localeCode=ko_kr&timezone=..&checksum=..` | `fake_gmc2.py` | `Session.createSession()` → Success |
| 6 | `GET https://mobileapi.netmarble.com/v2/commonCs/getKey?serviceCode=crashReport&...` | `fake_gmc2.py` | "CrashReport SDK Initialize Success!" — from here on the client's own log lines are stored on the device (`tools\game-log.ps1`) |
| 7 | `GET {termsUrl}/game/marvelfr/terms?country=US&locale=EN_US` | `fake_gmc2.py` | empty list → `TermsOfServiceListener.onReceived` |
| 8 | `GET https://apis.netmarble.com/mobileauth/v2/players/{pid}/deviceKeys/{key}/accessToken?nmDeviceKey=..&countryCode=US&adId=..` | `fake_gmc2.py` | `Session.signIn()` callback, token used afterwards |
| 9 | `POST /push/v4/devices`, `GET {attributionUrl}/ver1/launch`, `POST {secureLogUrl}/`, `GET {forumApiUrl}/api/game/marvelfr/information/exist`, `POST {webviewUrl}/mobileNotice/marvelfr/getNoticeCount`, `POST {marbleProductUrl}/product/product_list_select` | 404 | side features, not blocking |
| 10 | `GET http://<host>/api/region0/api_server/getserverlist?pid={pid}` (UE4 HTTP, `User-Agent: X-UnrealEngine-Agent`) | `fake_gmc2.py` | accepted (`_EndCheckPing() Success`); a 404 here shows "Unstable network. Cannot connect. Restarting the game." |
| 11 | `GET .../projects2/Manifests/2.0.3_09ad5/STORE/AOS/dlcontent.manifestlist` | `fake_gmc2.py` (empty list) | accepted; a 404 shows "Failed to download. Start again? (52)" |
| 12 | `GET .../Manifests/2.0.3_09ad5/STORE/AOS/PatchVersion.txt` | `fake_gmc2.py` (the APK's own copy, `227389`) | accepted, saved to `Monster/Update/PatchVersion.txt` |
| 13 | `GET .../Manifests/2.0.3_09ad5/STORE/AOS/android_astc.manifestlist` | `fake_gmc2.py` (the APK's own copy) | accepted; the client mounts its 88 shipped paks, downloads nothing, logs `Complete(1)` |
| 14 | — (no request) | — | `ShowDLC_UI InitTable`. With the APK alone: **SIGSEGV**, `/Game/GameData/tabledata/Etc/TableManager` is in none of its paks. With the generated table pak on the device (step 5): passes |
| 15 | — (no request) | generated tables | shader precompile and loading screen (`InitPSOLoading. TextNum:1, PageNum:1`); Google's `SignInHubActivity` flashes |
| 16 | `GET http://<host>/api/account/api_server/findaccountdeleteinfo?pid={pid}` | `fake_gmc2.py` | accepted; a 404 shows "Unstable network. Cannot connect. Restarting the game." |
| 17 | — (no request) | generated tables | `OpenLevel(/Game/Environment/Maps/UILevel/TitleMap/MainTitle)` → `LoadLevelCompleted: mainTitle`, then **a black screen**: `APSHUD::BeginPlay() error ---> MainLayerUI is NULL` — the login UI's widget blueprints are not in the APK |

So the real boot order is: CDN config → zone config → Netmarble SDK (GMC2, terms, sign-in) →
game API server → patch check → table load → account-delete check → title level. Neither
the TCP session server nor the game server (port 9100, `fake_game.py`) has been contacted.
Without the table pak, rows 13–14 take about 10–20 seconds and end in the crash; in some
runs the game was relaunched after it and died the same way.

The client's own log for rows 10–14 without the table pak (`tools\game-log.ps1`), shortened:

```
FPSServerListPing::_EndCheckPing() Success ServerListPing
[MONSTER] UPSCDNTitleWidget::PatchStart()
LocalRootPath: ../../../Monster/Update, Language: en, DwnFT:0, shader:vulkan
[MONSTER] UPSCDNTitleWidget::OnPatchStart() IsUseUnrealPatchSystem false
FNEPatchService : DownloadPatchVersion : http://projects2.gcdn.netmarble.com/projects2/Manifests/2.0.3_09ad5/STORE/AOS/PatchVersion.txt
UPSCDNTitleWidget : NE_OnPatchChangeState : 13
UPSCDNTitleWidget : DownloadStart_ChunkFiles Download_Skip end
UPSCDNTitleWidget : NE_OnPatchChangeState : 15
UPSCDNTitleWidget : NE_OnPatchChangeState...Complete(1)
[MONSTER] UPSCDNTitleWidget::ShowDLC_UI() false
UPSCDNTitleWidget::ShowDLC_UI InitTable
CRASH
```

Two earlier variants of row 13, for the record: with a made-up `{"version","files"}` body
the client dies inside the manifest-list parser (SIGSEGV, fault addr 0x0, `ClientVersion` /
`BuildUrl` missing); with those two fields and an empty `files` list it gets as far as row 14
and dies the same way as now.

And with the table pak, from row 14 on (`tools\game-log.ps1 -Folders bc_current`; without
`-Folders` the previous run's lines are mixed in):

```
UPSCDNTitleWidget::ShowDLC_UI InitTable
InitPSOLoading. TextNum:1, PageNum:1
OpenLevel(/Game/Environment/Maps/UILevel/TitleMap/MainTitle)
 APSHUD::BeginPlay() error ---> MainLayerUI is NULL
LoadLevelCompleted: mainTitle
FPSServerListPing::_EndCheckPing() Success ServerListPing
```

Things that turned out not to be obstacles: NMSS with a re-signed APK and redirected traffic
(no reaction so far, apart from the slow pause described in step 5), certificate pinning
(none — a user CA is enough), ARM-only native code (the x86_64 image translates arm64).

## Setup

Paths below are relative to the repo root; everything generated lands in `work/`, which is
git-ignored. Needs Python 3, the Android SDK (`platform-tools`, `emulator`, `build-tools`),
a JDK for `keytool`, and OpenSSL (Git for Windows ships one).

### 1. Emulator: Android 15 image, GLES through ANGLE

The game refuses to start below **OpenGL ES 3.1** ("This device only supports OpenGL ES 2/3
which is not supported, only supports ES 3.1+"). On this host the emulator's own GLES
translator never went above ES 3.0: the API 30 image gives ES 2.0 by default and ES 3.0 with
`-feature GLESDynamicVersion`; adding `-feature -PlayStoreImage`, `-gpu swangle` or the
"OpenGL ES API level" preference changed nothing, and the API 35 image with the same flags
also reports 3.0. What works is the **API 35** image with the guest's GLES running on ANGLE
over Vulkan (the API 30 image has no guest ANGLE):

```
sdkmanager "emulator" "system-images;android-35;google_apis;x86_64"
avdmanager create avd -n mfr35 -k "system-images;android-35;google_apis;x86_64" -d pixel_4
```

In `~/.android/avd/mfr35.avd/config.ini`: `hw.ramSize=6144`, `disk.dataPartition.size=24G`
(the install alone is 1.6 GB, and the patch data will need more), `hw.gpu.enabled=yes`,
`hw.gpu.mode=host`.

```
powershell -File tools\emu-start.ps1 -Avd mfr35
```

That starts the emulator with `-feature Vulkan,GuestAngle,GLESDynamicVersion` and reports
`ro.opengles.version` (must be `196609`). Use a `google_apis` image, not `google_apis_playstore`:
`adb root` is needed for the DNS redirect and the CA.

### 2. Redirect DNS and trust the test CA

`tools\emu-start.ps1` also adds iptables rules inside the guest that send every DNS query to
the host's port 53 (`fake_dns.py`), and rejects IPv6 DNS so the resolver falls back. The
emulator's `-dns-server` option was not enough: the guest kept resolving over IPv6. The rules
are lost on reboot; `tools\emu-start.ps1 -RulesOnly` re-applies them.

```
powershell -File tools\make-certs.ps1 -Install
```

creates `work\certs\` (a private CA plus a certificate for `*.netmarble.com`,
`*.gcdn.netmarble.com`, `*.netmarble.net`, …) and copies the CA into the guest's **user** CA
store (`/data/misc/user/0/cacerts-added/`). The app's `network_security_config.xml` trusts
user CAs and the SDK pins nothing, so the system store is left alone.

### 3. Install the game (re-signed, with one empty split)

The apkmirror APK is a bundletool "fused" APK. Installed as-is it crashes in
`GameActivity.onCreate`: Play Core's asset-pack code does `Arrays.binarySearch` on
`PackageInfo.splitNames`, which is `null` for an app with no splits. Installing it together
with any split fixes that; a split must be signed with the same key as the base, so both are
re-signed with a throwaway key. The steps, in outline (adjust paths to your SDK):

```
keytool -genkeypair -keystore work\resign\mfr-test.jks -alias mfr -keyalg RSA -keysize 2048 ^
        -validity 3650 -storepass mfrtest -keypass mfrtest -dname "CN=mfr local test"
```

`work\resign\split\AndroidManifest.xml`:

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
          package="com.netmarble.marvelfr" split="config.mfrlocal"
          android:versionCode="227389">
    <application android:hasCode="false" />
</manifest>
```

```
aapt2 link --manifest work\resign\split\AndroidManifest.xml -I <sdk>\platforms\android-35\android.jar ^
      -o work\resign\split_config.mfrlocal.apk
copy <the apk> work\resign\base.apk
apksigner sign --ks work\resign\mfr-test.jks --ks-pass pass:mfrtest work\resign\base.apk
apksigner sign --ks work\resign\mfr-test.jks --ks-pass pass:mfrtest work\resign\split_config.mfrlocal.apk
adb install-multiple -g work\resign\base.apk work\resign\split_config.mfrlocal.apk
```

### 4. Start the fake servers and the game

```
python tools\extract_cdn_key.py work\apk\lib\arm64-v8a\libUE4.so    (once: work\cdn_xor_key.txt)
python tools\extract_patch_manifests.py work\resign\base.apk        (once: work\obb_update)
powershell -File tools\servers-start.ps1 -Account 4242              (ports 53, 80, 443, 9000, 9100)
powershell -File tools\game-run.ps1 -Shot run1 -Wait 90             (restart the game, summarise)
powershell -File tools\game-log.ps1                                 (the client's own log)
```

`game-run.ps1` restarts the game, waits, saves a screenshot to `work\logs\<Shot>.png` and
lists the requests the client made during that run (`-ClearData` wipes the game's saved
state first). Do not pipe or redirect `emu-start.ps1` or `servers-start.ps1` (`| ...`,
`> file`): the processes they start inherit the handle and the caller never returns.

`-Account <id>` makes the fake servers act for a returning player: `getserverlist`
announces that account (the title screen preselects its server) and the game server
answers the login as it. Without it the game server only logs. `-Spawn "X,Y,Z"` (level
coordinates; `-Spawn no` for none) moves the point where the hero appears — the default is
the prologue level's `PlayerStart`, and a point with no floor under it leaves the hero
unfinished. While the servers run, a line written to `work\logs\game_inject.txt` is sent to
the connected client as a message (`fake_game.py --inject`, see its docstring).

**To log in** the client also needs the two NMSS rule files in `work\nmss\`
(`nmssgt.ssv`, `nmssgt.ssd`; see "NMSS rule files" in `client-decompile-findings.md`) —
without them the login hangs and Android reports the app as not responding. Then: wait
for the title screen (about two minutes after launch), close the "SELECT AN ACCOUNT TO
LINK" dialog with its X, and tap anywhere: `adb shell input tap 900 840`.

Logs: `work\logs\web80.log` (CDN + game API server), `web443.log` (Netmarble gateway),
`dns.log`, `session.log`, `game.log`. `adb logcat` shows the SDK side in detail (tags
`NetmarbleS API`, `NetmarbleS-Http-*`) and native crashes (`Fatal signal`, with a backtrace
of `libUE4.so` addresses that `tools\ue4_xrefs.py disasm` accepts as they are).

The UE4 side writes no log of its own in this shipping build, but it hands its log lines to
the Netmarble crash-report SDK as breadcrumbs. Once `fake_gmc2.py` answers that SDK's
constants request (row 6) they are stored one per file in
`/data/data/com.netmarble.marvelfr/files/nmscrash/bc_current/` (`bc_last/` after a restart);
`tools\game-log.ps1` pulls and prints them.

### 5. Generated data tables, and the "isn't responding" dialog

The tables the client loads after the patch check are generated from its own row
definitions and pushed to the folder the engine scans at start:

```
python tools\ue4_structs.py work\apk\lib\arm64-v8a\libUE4.so        (once: work\reflection)
python tools\extract_pak_key.py work\apk\lib\arm64-v8a\libUE4.so    (once: work\pak_aes_key.txt)
python tools\make_table_pak.py                                      (work\gen\pakchunk550-Android_ASTC.pak)
adb shell mkdir -p /sdcard/Android/data/com.netmarble.marvelfr/files/UE4Game/Monster/Monster/Update/Install
adb push work\gen\pakchunk550-Android_ASTC.pak /sdcard/Android/data/com.netmarble.marvelfr/files/UE4Game/Monster/Monster/Update/Install/
adb shell chown u0_a209:ext_data_rw /sdcard/Android/data/com.netmarble.marvelfr/files/UE4Game/Monster/Monster/Update/Install/pakchunk550-Android_ASTC.pak
```

(`u0_a209` is the game's user on this image: `adb shell dumpsys package com.netmarble.marvelfr | findstr userId`.)
Rows of our own go in `data\tables.json`; rerun `make_table_pak.py` and push again.

When Google's sign-in activity flashes over the game, NMSS's pause handler
(`nmssNativePause`) blocks the main thread; under ARM translation that sometimes exceeds
Android's 5-second limit and a "Revolution isn't responding" dialog takes the focus (the
game keeps running behind it). Stretching the limits avoids it — once per emulator boot,
before starting the game (it restarts Android's UI, about a minute):

```
adb shell setprop ro.hw_timeout_multiplier 12
adb shell "stop; sleep 2; start"
```

To see which files the client touches, `strace` works on the emulator (`adb root`):
`strace -f -e trace=openat,faccessat,newfstatat,pread64 -p <pid>`. Attach only for the
window of interest — under `strace` the client boots several times slower. Reads of the
content inside the APK show up as `pread64` on `base.apk`; the offsets map to pak files
through the two nested ZIP directories (APK → `assets/main.obb.png` → pak).

## Notes

- **Stuck BACK key.** If dialogs close by themselves, the login screen disappears (black
  screen) or the game logs in without a tap, check `adb shell dumpsys input | grep
  "KeyState (pressed)"`. The AVD's virtual keyboard can keep `KEY_BACK` held down (logcat
  shows `keyCode=BACK` with a huge `repeatCount`); the game treats every repeat as a back
  press. Release it with `adb shell "sendevent /dev/input/event13 1 158 0; sendevent
  /dev/input/event13 0 0 0"` (the `qwerty2` device; find its number with `getevent -pl`).
- `adb root` works on this image; `tools\game_peek.py` uses it to read the running game's
  memory (e.g. the server list it built).
- **Finding a crash.** `/data/tombstones/tombstone_NN` (needs `adb root`) has, under "Guest
  thread information", the arm64 backtrace with `libUE4.so` offsets — the faulting
  instruction and its callers, ready for `tools/ue4_xrefs.py disasm`. When the game's own
  crash SDK catches the signal first (logcat: `CrashReporter-NDK: sendCrashInfo`, then
  "exited due to signal 7") there is no tombstone, the process can linger with two pids and
  the `ndk_crashes/*.dmp` it writes are empty. Start the servers with
  `tools\servers-start.ps1 -Account 4242 -NoCrashSdk`: the SDK then gets no key, stays off,
  and Android writes the tombstone every time — at the price of the client log, which that
  SDK collects (`game-log.ps1` shows nothing for such a run).
- **Back at the title after a minute.** The hero create / select screens log out after 60 s
  without a tap (by design, see the findings); tap the title again to log back in.
- With an account that already has a hero (`fake_game.py` keeps them in memory until it is
  restarted) the client opens SELECT HERO instead of hero creation: tap the hero's slot
  (160,265), then START (1857,938). Restart the servers to see hero creation again.
- **Stuck on Android's splash (the app icon on white) for minutes**: the game process is
  alive but never opened its window. Force-stop it and launch again. After three bad
  launches in a row (this, or a crash in the render thread before the title) a cold restart
  of the emulator (`adb emu kill`, then `tools\emu-start.ps1`) cleared it.
- **Do not click in the emulator window during a scripted run.** Mouse clicks there are real
  touches (`adb shell getevent -lt` shows them on the touchscreen device; `adb shell input
  tap` does not appear there) and the game takes them: a second TOUCH TO START while the
  login was in flight hung it at `FTcpClient TryCertificate`, and taps on the hero screens
  created and selected a different hero than the script's.
- From process start to the first CDN request takes about 20 seconds (arm64 code runs
  through the image's binary translator).
- Without `termsUrl` in the GMC2 constants the game calls `TermsOfService.show()` in a tight
  loop (over 5,000 calls in about 80 seconds) and sits on "Checking for new missions from
  Omega Flight".
- A real arm64 phone should work the same way without root: point its Wi-Fi DNS at the PC,
  install `work\certs\ca.crt` as a user certificate, start the servers with
  `-ClientIp <PC LAN address>`. Not tried yet.
