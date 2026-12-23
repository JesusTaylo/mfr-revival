# `server/` — Fake backend for the client's boot sequence

Small servers that stand in for what the client talks to while it boots, built from the
decompiled client (see [`notes/client-decompile-findings.md`](../notes/client-decompile-findings.md)).
Python 3 standard library only — no dependencies.

| File | What it fakes | Status against the real client (v2.0.3) |
|------|---------------|------------------------------------------|
| `fake_gmc2.py` | Game CDN: `Config_AOS.bin`, `ZoneConfig_AOS.bin` (XOR-encoded JSON) | **Accepted** |
| | Netmarble gateway: GMC2 constants, terms of service, sign-in (`accessToken`) | **Accepted** — `createSession` and `signIn` succeed |
| | Netmarble gateway: crash-report SDK constants (`/v2/commonCs/getKey`) | **Accepted** — the SDK initialises and stores the client's log lines |
| | Netmarble gateway: `sessionGroup` | Not requested yet |
| | Game API server: `getserverlist`, `findaccountdeleteinfo` | **Accepted** |
| | Patch files: `dlcontent.manifestlist`, `PatchVersion.txt`, `android_astc.manifestlist` | **Accepted** — the client reports the patch complete |
| `fake_game.py` | Game server placeholder: listens on TCP + UDP 9100, splits what arrives into frames and logs each message's name and fields. Answers nothing unless started with `--login-reply <account id>`, which replies to the login | Not contacted yet |
| `gamewire.py` | Game-server wire format: frames (length, `MessageId`, FlatBuffer body, trailer), a schema-less FlatBuffer reader and a small builder (tables, strings, vectors of tables); names from `proto/game_message_ids.tsv` | Read from the client, not exercised against it |
| `game_messages.py` | The messages whose shape is known: `MSG_LOGIN_C2S` field types, a minimal `MSG_LOGIN_S2C` | Read from the client, not exercised against it |
| `fake_session.py` | Netmarble TCP session server (`proto/session.proto`): SignIn, Ping, properties | Not contacted yet |
| `fake_dns.py` | DNS: answers `*.netmarble.com/.net` with the PC's address, forwards the rest | Works |
| `pbwire.py` | Minimal protobuf wire codec used by the session server | — |
| `test_local.py` | End-to-end self-check of the servers, playing the client's part | Passes |

With these, the real client boots to its title screen, loads the config, creates its Netmarble
session, signs in, gets a server list and passes its patch check using the content it ships
with. With the APK alone it then crashes loading its data tables, which are not in it; with
the generated tables (`tools/make_table_pak.py`) it goes on to the title level and **stops
on a black screen**, because the login UI is not in the APK either — no server answer can
fix that (see "What is still missing"). The full run is written up in
[`notes/emulator-testing.md`](../notes/emulator-testing.md).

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
python server/fake_game.py --port 9100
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
    missing, so the title level shows nothing. These cannot be generated from definitions.
    Going further needs the patch paks of a fully patched install
    (`.../files/UE4Game/Monster/Monster/Update/Install/` from a device backup), or the
    widgets re-authored in a UE 4.25 project.
  Details in [`notes/client-decompile-findings.md`](../notes/client-decompile-findings.md),
  "Patch stage", "Data tables" and "Generated tables".
- **Game API server** beyond `getserverlist` and `findaccountdeleteinfo` (member login,
  account info, …) — not requested yet, not served.
- **Game server.** A custom TCP message protocol, not UE4 replication. Known: the frame
  format, that bodies are FlatBuffers, all 1,032 message ids
  (`proto/game_message_ids.tsv`, from `tools/ue4_message_ids.py`) and the field positions
  and types of `MSG_LOGIN_C2S` and `MSG_LOGIN_S2C` — the player's login is this pair, not
  an HTTP call. Unknown: what most of those fields mean, and every other message
  (character create / list / select come next). `fake_game.py` listens, logs, and can send
  an untested minimal login reply.
- **Side requests** answered with 404 and not blocking so far: NMSS (`nmssgt.ssv`), log
  uploads, push registration, attribution, notices, forum, product list, promotion.
- All values in the fake config and constants are placeholders.
