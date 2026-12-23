# `server/` — Fake backend for the client's boot sequence

Small servers that stand in for what the client talks to while it boots, built from the
decompiled client (see [`notes/client-decompile-findings.md`](../notes/client-decompile-findings.md)).
Python 3 standard library only — no dependencies.

| File | What it fakes | Status against the real client (v2.0.3) |
|------|---------------|------------------------------------------|
| `fake_gmc2.py` | Game CDN: `Config_AOS.bin`, `ZoneConfig_AOS.bin` (XOR-encoded JSON) | **Accepted** |
| | Netmarble gateway: GMC2 constants, terms of service, sign-in (`accessToken`) | **Accepted** — `createSession` and `signIn` succeed |
| | Netmarble gateway: crash-report SDK constants (`/v2/commonCs/getKey`; `--no-crash-sdk` withholds them, so a crash leaves an Android tombstone instead) | **Accepted** — the SDK initialises and stores the client's log lines |
| | Netmarble gateway: `sessionGroup` | Not requested yet |
| | Game API server: `getserverlist`, `findaccountdeleteinfo` | **Accepted** |
| | NMSS rule files (`/nmss/.../nmssgt.ssv`, `.ssd`), served from `--nmss-dir` (default `work/nmss`, not in the repository) | **Accepted** — needed for the login certificate |
| | Patch files: `dlcontent.manifestlist`, `PatchVersion.txt`, `android_astc.manifestlist` | **Accepted** — the client reports the patch complete |
| `fake_game.py` | Game server placeholder: listens on TCP + UDP 9100, splits what arrives into frames and logs each message's name and fields. Answers nothing unless started with `--login-reply <account id>`: then it replies to the NMSS token request, the account list, the login, server time and shop reset times, pings the client every 4 s, and answers character create / select, map select (`--map <id>`, a `MAP_LIST` row; default 1) and map enter, then spawns the player's hero with `MSG_ENTITY_SPAWN_S2C` (`--spawn=X,Y,Z` in level coordinates, default the prologue level's `PlayerStart`; `--spawn no` sends none) and answers the hero's awake, the end of the map load and the zone-time requests. `--inject FILE` sends whatever is written to that file to the connected client, to try a message by hand | **Accepted** — the client logs in, creates and selects a hero, loads the map's level and shows the hero standing in it, third-person camera and all; he does not walk yet |
| `gamewire.py` | Game-server wire format: frames (length, `MessageId`, FlatBuffer body, trailer), a schema-less FlatBuffer reader and a small builder (tables, strings, vectors of tables); names from `proto/game_message_ids.tsv` | **Works** with the real client |
| `game_messages.py` | The messages whose shape is known: NMSS token, account list, `MSG_LOGIN_C2S` field types, a minimal `MSG_LOGIN_S2C`, server time, shop reset times, ping, the character create / select / delete / list messages, map select / enter, `MSG_ENTITY_SPAWN_S2C`, the awake reply, `MSG_MAP_LOADING_COMPLETE_ALL_S2C` and the zone time | Session start, character create / select, map select / enter, the hero spawn and the end of the map entry **accepted** by the real client; delete and list read from the client only |
| `fake_session.py` | Netmarble TCP session server (`proto/session.proto`): SignIn, Ping, properties | Not contacted yet |
| `fake_dns.py` | DNS: answers `*.netmarble.com/.net` with the PC's address, forwards the rest | Works |
| `pbwire.py` | Minimal protobuf wire codec used by the session server | — |
| `test_local.py` | End-to-end self-check of the servers, playing the client's part | Passes |

With these, the real client boots to its title screen, loads the config, creates its Netmarble
session, signs in, gets a server list and passes its patch check using the content it ships
with. With the APK alone it then crashes loading its data tables, which are not in it; with
the generated tables and stand-in screens (`tools/make_table_pak.py`) it goes on: title,
login, hero creation and selection, the prologue level, and the player's hero standing in
it. The full run is written up in
[`notes/emulator-testing.md`](../notes/emulator-testing.md) and, message by message, in
[`notes/client-decompile-findings.md`](../notes/client-decompile-findings.md).

## Run it

```
python server/test_local.py                 # self-check, no game needed

python tools/extract_cdn_key.py <path to your libUE4.so>     # once: work/cdn_xor_key.txt
python tools/extract_patch_manifests.py <path to your APK>   # once: work/obb_update
powershell -File tools\make-certs.ps1                        # once: work/certs
powershell -File tools\servers-start.ps1                     # DNS 53, HTTP 80, HTTPS 443, TCP 9000, 9100
```

or by hand:

```
python server/fake_dns.py --ip <address the client reaches this PC at>
python server/fake_gmc2.py --port 80  --public-url http://<that address> --session-host <that address>
python server/fake_gmc2.py --port 443 --public-url https://apis.netmarble.com --session-host <that address> \
                           --tls-cert work/certs/server.crt --tls-key work/certs/server.key
python server/fake_session.py --port 9000
python server/fake_game.py --port 9100 --login-reply 4242      (without --login-reply it only logs)
```

`fake_gmc2.py` logs **every** request. Known routes get a real answer; anything else gets a
404, so the log shows exactly what else the client asks for.

## How the client reaches it

- The client's host names are fixed: `projects2.gcdn.netmarble.com` (CDN, HTTP),
  `apis.netmarble.com` and `mobileapi.netmarble.com` (SDK gateway, HTTPS), plus log and NMSS
  hosts. Redirect them with DNS (`fake_dns.py`); the game binary is not modified.
- HTTPS: the app's `network_security_config.xml` trusts **user** CAs and the SDK pins nothing,
  so installing the test CA (`tools\make-certs.ps1 -Install`) is enough.
- `Config_AOS.bin` / `ZoneConfig_AOS.bin` must be XOR-encoded with the 110-byte key from the
  client (`--cdn-key-file`, default `work/cdn_xor_key.txt`). Without the key file the server
  sends plain JSON and the client shows "Failed to download configuration file".
- The game API server URL is whatever the CDN config says (`Detail.APIServerUrl_<region>`);
  the fake config points it at `{public-url}/api/region<n>` and the client uses region 0.
- The patch files are served from `--patch-dir` (default `work/obb_update`): the client's own
  `android_astc.manifestlist` and `PatchVersion.txt`, taken from the user's APK by
  `tools/extract_patch_manifests.py`, so the server announces exactly what the client already
  has. Without that folder the server sends a minimal filler list instead.
- The session socket is plain TCP because the fake GMC2 returns `tcpSecureEnabled=false`.

## What is still missing

- **The downloaded game content — the current blocker, and not a server problem.** The APK
  ships most of the art (maps, 11 heroes, cutscenes, sound, UI textures) but two things came
  only from Netmarble's CDN, which is gone:
  - *Data tables* — only 4 of the 245 the client registers are in the APK. They are stock
    UE4 `DataTable` assets and the client binary still holds every row definition (244
    tables, 2,669 columns — `tools/ue4_structs.py`), so `tools/make_table_pak.py` generates
    them (empty, plus the rows in `data/tables.json`) into a pak the client mounts by
    itself. That is enough to pass the table load and reach the title level. The contents
    cannot be recovered and must be re-authored.
  - *UI blueprints* — the APK has 56 widget blueprints, all for the download/title stage;
    the client knows 537 widget IDs. Login, server list, character select and the HUD are
    missing. Stand-ins are generated (`tools/widget_package.py`, described in
    `data/widgets.json`): the base UI layer, the title with its touch-to-start, hero
    creation, hero selection and the message box, plain boxes and text, all accepted by
    the client. The in-game HUD and everything after it are still to do. The real ones only
    exist in the patch paks of a fully patched install
    (`.../files/UE4Game/Monster/Monster/Update/Install/` from a device backup).
  Details in [`notes/client-decompile-findings.md`](../notes/client-decompile-findings.md),
  "Patch stage", "Data tables", "Generated tables" and "Generated widgets".
- **Game API server** beyond `getserverlist` and `findaccountdeleteinfo` (member login,
  account info, …) — not requested yet, not served.
- **Game server.** A custom TCP message protocol, not UE4 replication. Known: the frame
  format, that bodies are FlatBuffers, all 1,032 message ids
  (`proto/game_message_ids.tsv`, from `tools/ue4_message_ids.py`) and the start of a
  session, which the real client completes against `fake_game.py --login-reply`: NMSS
  token → account list → `MSG_LOGIN` → server time and shop reset times, with the server
  pinging every few seconds (the client drops the connection after about 15 s of silence).
  Character create / select, map select / enter, the hero spawn, awake, the end of the
  map load and the zone time follow and work against the real client too. Known from the
  code only: character delete / list. Next: movement (the client sends
  `MSG_MOVE_VELOCITY_C2S` / `MSG_MOVE_STOP_C2S`, the hero stays put), then everything
  else — combat, missions, inventory, other players: almost every message is still unread.
- **NMSS.** The login needs NMSS's two rule files; they are Netmarble's and are not
  shipped here. Put them in `work/nmss/` (see `notes/client-decompile-findings.md`, "NMSS
  rule files"); without them the request gets a 404 and the login hangs.
- **Side requests** answered with 404 and not blocking so far: log uploads, push
  registration, attribution, notices, forum, product list, promotion.
- All values in the fake config and constants are placeholders.
