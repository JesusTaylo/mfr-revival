# Client decompile findings — v2.0.3 (2026-12-22)

Read directly from the decompiled client (`classes.dex` via jadx 1.5.7, and UTF-16 strings in
`libUE4.so`). Everything under **Confirmed** is in the code; everything under **Open** is not.
This supersedes the guesses in `server/notes-protocol.md` and corrects three claims in the
dev blogs (see the last section).

## Boot order

Observed with the real client on an emulator (see [`emulator-testing.md`](emulator-testing.md)):

1. **Game CDN config + zone config** (UE4 side, `FPSCDNConfig`) — plain HTTP to the CDN,
   body XOR-obfuscated.
2. **Netmarble SDK** (Java side): GMC2 constants (`Session.createSession`) → terms of service
   → sign-in (`Session.signIn`).
3. **Game API server** over HTTP (UE4 side): `{APIServerUrl}/api_server/getserverlist?pid=`
   (`FPSServerListPing::GenerateServerListFromHTTP`).
4. **Patch stage** (`FNEPatchService`, three CDN downloads): `dlcontent.manifestlist` →
   `PatchVersion.txt` → `android_astc.manifestlist`. The client then mounts the 88 pak files
   it ships with and reports the patch complete.
5. **Table load** (`UPSCDNTitleWidget::ShowDLC_UI` → `InitTable`). With the APK alone the
   client dies here: `/Game/GameData/tabledata/Etc/TableManager` is in none of its pak files
   (see "Patch stage" below). With generated tables (`tools/make_table_pak.py`) it goes on:
6. **Shader precompile + loading screen** (`StartPSOPrecompile`, `InitPSOLoading`) — needs
   one `LOADING_TEXT` and one `LOADING_PAGE` row.
7. **Channel check** (`OnIsConnectedChannelBefore`; Google's `SignInHubActivity` flashes),
   then `GET {account}/api_server/findaccountdeleteinfo?pid=`. A guest sees the APK's own
   dialog "SELECT AN ACCOUNT TO LINK" (`UPSConnetChannelDialog`); closing it continues as
   guest.
8. **`MoveToLoginScene`** → `OpenLevel(<SYSTEM_MAPLIST row "Title">)` →
   `LoadLevelCompleted: mainTitle`. `APSHUD::BeginPlay` creates the base UI layer (widget
   `Class_UILayer`) and opens the login screen (`Full_Login`, `UPSMainTitleWidget`). Neither
   blueprint is in the APK; generated ones are accepted (see "Generated widgets").
9. **Title screen**: its tick (0x421b720) waits for the loading screen and the server
   ping, then `CheckNetwork` (0x421a77c) and `GenerateServerList`. A server from
   `getserverlist` is kept only if the `SERVER_INFO` table has a row with the same
   `SERVER_ID` and `SERVERZONE_TYPE` "real"; the preselected one comes from the reply's
   `account[]` entry.
10. **Login** — a tap on `Btn_Login` (0x421946c → `OnClicked_Login` 0x421bb94) connects to
    the game server (`FTcpClient Connect`) and runs: `MSG_GET_NMSS_TOKEN` → NMSS
    certificate → `MSG_ACCOUNT_LIST` → `MSG_LOGIN` (see "Game protocol"). All of it works
    against `fake_game.py --login-reply`.
11. **`LoadLevel: /Game/ENVIRONMENT/MAPS/UILEVEL/HEROCREATE`** (the level is in the APK) →
    `MSG_SERVER_TIME`, `MSG_SHOP_RESET_TIME_INFO`, analytics. The level opens the
    hero-create window (a generated stand-in, see "Generated widgets"): a list of heroes,
    the chosen hero's name and difficulty, and an ADD HERO button.
12. **Create a hero** — ADD HERO asks for confirmation (`Dlg_MessageBox`, also generated);
    OK sends `MSG_CHARACTER_CREATE_C2S(1, hero id)` and, on the reply, the client loads
    **`/Game/ENVIRONMENT/MAPS/UILEVEL/CHARACTERSELECT`** and opens the hero-select screen
    (generated), with the new hero in its slot and its name on the right.
13. **START** sends `MSG_CHARACTER_SELECT_C2S`; on the reply the client asks for its map
    (`MSG_MAP_SELECT_C2S`) and, answered with map 1, logs `[PSOTravel] LoadLevel:
    /Game/ENVIRONMENT/MAPS/MAP_NEWYORK/MAP_IMPACT_EPIC_0_MO/MAP_IMPACT_EPIC_0_MO` and
    `LoadLevelCompleted: Map_IMPACT_Epic_0_MO` — the prologue level, which the APK carries.
14. With the level loaded it sends `MSG_MAP_ENTER_C2S`, takes our `MSG_MAP_ENTER_S2C` and
    sends `MSG_REQUEST_ZONE_TIME_DEBUG_C2S` (7004) and `MSG_CONFLICT_ZONE_INFO_NOTIFY_C2S`
    (6018).
15. The server spawns the player's hero (`MSG_ENTITY_SPAWN_S2C`) at the level's
    `PlayerStart`. The client loads the hero's meshes, puts him on the floor, and reports
    `MSG_ENTITY_AWAKE_C2S`; our reply makes it send `MSG_MAP_LOADING_COMPLETE_C2S`, answered
    with `MSG_MAP_LOADING_COMPLETE_ALL_S2C`. With the zone time answered (7005) the hero's
    spawn state ends and he becomes visible: **the hero stands in the street, seen by the
    game's third-person camera, which turns with a drag.** There is no HUD and the hero does
    not walk yet (see "After the spawn").

## Confirmed — UE4 side (`libUE4.so`)

Unreal on Android stores its strings as **UTF-16**. An ASCII `strings` pass misses nearly all
of the game's own text; a UTF-16 pass yields ~41k unique strings.

- The **patch** CDN base URL is hardcoded: **`http://projects2.gcdn.netmarble.com/projects2`**
  (HTTP, port 80). The config-file base (`CDNAddress`) is a separate property — see below.
- Related names: `Extras/CDNConfig.bin`, `Update/PatchVersion.txt`, `PatchVersion.txt`,
  `%s/Manifests/%s_%s/%s/%s/`, `FPSCDNConfig::DownloadCDNConfig ---> address: %s`,
  `FPSCDNConfig::DownloadZoneConfigFile ---> address: %s`.
- The CDN config and zone config are XOR-decoded and then parsed as **JSON**
  (`LoadCDNConfigFromJsonString`, `LoadZoneConfigFromJsonString`); the CDN config has a region
  table used by
  `FPSCDNConfig::SelectAPIServer`.
- The binary contains `Failed to download manifest file`. The on-screen text "Failed to
  download configuration file. Please check your network connection." is not in the binary as
  a literal (it comes from the paks). It is shown when `Config_AOS.bin` cannot be fetched **or
  cannot be decoded/parsed** — a plain-JSON answer with HTTP 200 produces it.
- Dev leftovers: `http://175.207.11.221:8080` and `{0} : http://175.207.11.221:8080/{1}/{2}`.
- **Gameplay is a custom TCP message protocol**, not UE4 replication: `[TCP] Network Result :
  Error(%s) Socket Error(%s)`, `[TCP] Retry Send(%d)`, `SendPacketTask`,
  `FPSPacketReceiver<MessageId::MSG_SKILL_LIST_S2C>`. The full `MessageId` table (1,032
  messages), the frame format and the body encoding (FlatBuffers) are in "Game protocol"
  below.

### CDN config stage in detail (`FPSCDNConfig`, added after disassembly)

Found with `tools/ue4_xrefs.py` (string cross-references + capstone disassembly).

**URLs** (HTTP `GET`, headers `User-Agent: X-UnrealEngine-Agent`,
`Content-Type: application/json`, `Accept-Encoding: deflate, gzip`):

```
{CDNAddress}/ConfigFiles/{CDNType}/{version}/Config_AOS.bin
{CDNAddress}/ConfigFiles/{CDNType}/ZoneConfig_AOS.bin
```

**Real values, captured from the client:**

```
GET http://projects2.gcdn.netmarble.com/projects2/ConfigFiles/STORE/2.0.3/Config_AOS.bin
GET http://projects2.gcdn.netmarble.com/projects2/ConfigFiles/STORE/ZoneConfig_AOS.bin
```

so `CDNAddress` = `http://projects2.gcdn.netmarble.com/projects2`, `CDNType` = `STORE`,
`{version}` = the app version `2.0.3`.

- `CDNAddress`, `CDNType` are **UPROPERTYs of `UMyGameInstance`** (offsets `0x950`, `0x930`;
  neighbours: `BuildRevision` `0x920`, `ProvisioningType` `0x940`, `bUseInhouseCDN`,
  `bSkipDownloadPatch`, `NightlyServerIP` `0x980`). `AOS` is a literal.
- The hardcoded `http://projects2.gcdn.netmarble.com/projects2` (or the in-house
  `http://175.207.11.221:8080` when `bUseInhouseCDN` is set) is the base for the **patch**
  URLs: `%s/Manifests/%s_%s/%s/%s/` and `%s/CDN/%s/%s/`. Part of that path is the first five
  characters of an MD5 of `marvelfr_<x>` (`[PatchSystem] md5Hash`).

**Encoding: repeating-key XOR, then JSON.** `OnDownloadCDNConfigFile` (`0x395e908`) requires
HTTP 200, copies the body and passes it to `0x395ebf4`, which does
`body[i] ^= key[i % 110]` and converts the result to a string; only then does
`LoadCDNConfigFromJsonString` (`0x395ed14`) parse it. The zone-config handler (`0x3962f88`)
calls the same routine. The key is 110 printable ASCII characters copied from `.rodata`
(`0x1e63d00` in v2.0.3); `tools/extract_cdn_key.py` reads it from your own `libUE4.so` into
`work/cdn_xor_key.txt` — it is not stored in this repo. *(An earlier revision of this note
said the body was plain JSON; that was wrong, and is why the client rejected the first fake
config.)* A local `Extras/CDNConfig.bin` path exists too, but the "use CDN" check is hardwired
to true in this build.

**`Config_AOS.bin` fields** (name → JSON type, from the getter each one is read with):

| Type | Fields |
|------|--------|
| string | `AndroidMarketURL`, `IOSMarketURL`, `APIServerType`; per API-server entry: `Type`, `NetmarbleSZone`, `AccountAPIURL` |
| bool | `UseSingular`, `SkipMemberLogin`, `UseAccessRevision`, `UseAccessBuildRevision`, `UseCountryCheck`, `UseIDFA`, `UseFakeAD` (per entry) |
| bool, optional | `UseOnDemendPatch`, `ImpactAllSkipYn`, `UsePartPatch`, `ShowNetworkErrorToast`, `UseMergediOSChunk`, `UseLowMaterial`, `LogPSO` (inferred) |
| number | `SingularDelay`; `USE_STATE`, `DETECT_DURATION_SEC`, `USE_BANISHMENT`, `USE_ADJUST_RTT`, `CHECK_ACCUMULATE_TIME`, `CHECK_SPEED_RATIO`, `CHECK_DETECT_COUNT`, `CHECK_CLEAR_RTT`, `CONNECTION_TIMEOUT`, `RESPONSE_TIMEOUT` |
| array | `UseLanguage`, `AccessRevision`, `AccessBuildRevision`, `APISeverList` (sic) |
| object | `InfiniteLoopDetectConfig`, `SpeedHackDetectConfig`, `TCPConnectionTimoutConfig` (sic), `Detail`, `PatchInBuild` |
| unresolved | `HighCDNSize`, `Revision`, `RecommendRegion`, `Region`, `ExecCmds` |

`FPSCDNConfig::SearchAPIServer` looks up the key **`APIServerUrl_<region>`** — the per-region
game API server URL. `NetmarbleSZone` is the zone the game hands to the Netmarble SDK, which
is why `nmconfiguration.xml` says `dev` but production used another gateway.

**`ZoneConfig_AOS.bin` fields:** `MaintenanceOn` (bool), `MaintenanceRegion` (array),
`ClientMinVersion`, `ClientRecommendedVersion` (string), `IsRecommendServerTab`,
`IsRecommendServerPing`. The title screen then runs `CheckBuildVersion` (success /
recommended update / forced update) and `CheckMaintenance`.

**Status:** the reconstruction served by `server/fake_gmc2.py` (`cdn_config()`,
`zone_config()`) **is accepted by the real client** — it goes on to the zone config, the SDK
and the API server at the URL given in `Detail.APIServerUrl_<region>`. That proves the nesting
is good enough to parse and select an API server; it does not prove every field is read from
where we put it, and all values are still placeholders.

### Game API server

After the SDK sign-in the client calls, over plain HTTP with the same UE4 headers:

```
GET {APIServerUrl}/api_server/getserverlist?pid={playerID}
```

Any failure shows "Unstable network. Cannot connect. Restarting the game.". The body is
plain JSON (no XOR). Fields read by `FPSServerListPing::ResponseGetServerListHTTP`
(0x38cbddc), names and types confirmed, meanings mostly inferred from the names:

| Where | Field | Type |
|-------|-------|------|
| root | `code` | int, 0 = ok |
| root | `is_white_user`, `server_random_recommend`, `server_random_list`, `server_recommend_disable` | bool, optional |
| root | `is_predownload` | int |
| `dashboard[]` | `ip` | string |
| `dashboard[]` | `port`, `server_id`, `region`, `badge`, `saturation_badge`, `restriction_badge`, `is_ios_inspect`, `is_aos_inspect`, `possible_white_list_user`, `category`, `category_order`, `region_order`, `server_order`, `waiting_users`, `max_waiting_users` | int |
| `account[]` | `name`, `entity_id`, `character_info` | string |
| `account[]` | `server_id`, `prev_server_id`, `squad_level` | int |
| `account[]` | `last_play_time`, `create_time`, `delete_expire_time` | number |
| `account[]` | `is_delete`, `is_impact` | bool |

The real client accepts `fake_gmc2.py`'s answer (one server per region, empty `account`).
With six `APIServerUrl_<n>` keys in the CDN config it used **`APIServerUrl_0`**. Other
endpoints on the same base, from the binary's format strings:

```
%s/api_server/getaccountinfo?pid=%s&search_pids=%s
%s/api_server/checkwhitelistuser?pid=%s&language_code=%s
%s/api_server/countrycodevalidate?pid=%s&nation=%s&address=%s&language_code=%s
%s/api_server/findaccountdeleteinfo?pid=%s
%s/api_server/deleteaccount?pid=%s&access_token=%s
%s/api_server/canceldeleteaccount?pid=%s&access_token=%s
%s/api_server/loginemployeenumber?employee_number=%s&device_id=%s&pid=%s&platform=%d
```

### Patch stage (`FNEPatchService`) and the content the APK ships

**What is inside the APK.** `assets/main.obb.png` is an uncompressed ZIP (the UE4 OBB):

| Path inside the OBB | Contents |
|---------------------|----------|
| `Monster/Content/Paks/` | 9 pak files, mounted by the engine at start-up |
| `Monster/Content/Update/Install/` | 88 pak files — the "in-build patch" |
| `Monster/Content/Update/android_astc.manifestlist` | the list the client compares against the server's |
| `Monster/Content/Update/Monster_pakchunk<N>R_200.manifest` | 88 UE4 BuildPatchServices manifests (binary, zlib) |
| `Monster/Content/Update/PatchVersion.txt` | `227389` (the APK's versionCode) |
| `Monster/Content/Movies/` | intro videos |

97 pak files, 1523 MB. All are pak version 9 with an **encrypted index** (AES-256 ECB, key
GUID all zeros). The key is 32 consecutive bytes in the client's `.rodata` (virtual address
0x1e55740 in this build); `tools/extract_pak_key.py` finds it in the user's own `libUE4.so`
and writes it to `work/pak_aes_key.txt` — it is not in this repo. `tools/pak_list.py` then
decrypts and lists the indexes (it checks each index's SHA-1 against the pak footer).
`tools/extract_patch_manifests.py` copies the manifest files (not the paks) out of the user's
APK into `work/obb_update/`.

**What the 97 paks contain** — 115,838 files, 4,067 MB uncompressed, almost all under
`Monster/Content/`:

| Folder | Size | What is there |
|--------|------|---------------|
| `Environment` | 1,594 MB | 1,130 `.umap` files in 15 map groups (`MAP_DARKDOMAIN`, `MAP_MIDGARDIA`, `MAP_XANDEARTH`, `MAP_EVENT`, `MAP_NEWYORK`, `MAP_SAVAGE`, `MAP_AIMBASE`, `MAP_HYDRAMERICA`, `MAP_THERAFT`, `MAP_NEWSTARKCITY`, `MAP_HEADQUARTER`, `MAP_LIMBO`, `MAP_SCARLETWITCH`, `COOP_MISSION`, `UILEVEL`; the index stores paths in upper case) plus their assets |
| `Cutscene` | 1,355 MB | quest, tutorial, raid, HQ, gacha and character-creation sequences |
| `Character` | 476 MB | 11 playable heroes (`PC/`: Magik, Doctor Strange, Scarlet Witch, Star-Lord, Black Widow, Captain America, Captain Marvel, Iron Man, Storm, Spider-Man, Wolverine), NPCs, mobs, bosses |
| `FX`, `Sound`, `UMG`, `Movies`, `Blueprint`, `Common` | 523 MB | effects, audio, UI, videos |
| `GameData` | 61 MB | see below |

File data is mostly unencrypted (70 files are); 98,082 files are Oodle-compressed, 130 Zlib,
the rest stored.

**The data tables are what is missing.** `GameData` holds only:

- `tabledata/REGION_INFO`, `tabledata/Etc/APP_INCLUDE_TABLE` (small, `Paks/pakchunk1`);
- `tabledata/DynamicDataTable/{COSTUME_COMBINE,SKILL_DIRECTION,SKILL_HITEVENT}.datatable`
  (55 MB, `Update/Install/pakchunk1259`);
- `ZoneSpecific/` — 1,260 per-zone files (`Zone_<id>`, `Zone_<id>_DlgLoc`);
- `LocalEssential/<lang>/LocText.bin` — the few texts needed before patching.

The client's table registration function (0x462a128) names **245** tables (`ITEM`, `SKILL`,
`MOB_LIST`, `NPC_LIST`, `HERO_LIST`, `MAP_LIST`, `SYSTEM_DATA`, `SQUAD_BATTLE`, …). Four of
them are in the APK (the ones listed above); `TableManager` itself is not, nor is
`GameData/Localization/<lang>/LocText.bin` (the full texts). The chunk numbering fits: the
shipped set has `pakchunk1003`–`1008`, `1010`, … but no `pakchunk1001`/`1002`, and
`Paks/pakchunk1` (table data) and `Paks/pakchunk2` (UI) are the two smallest stubs of their
kind — the table and UI chunks look like the ones that were always fetched from the CDN.
That last point is an inference from the numbering, not something read from the code.

**Requests**, all to `{CDNAddress}/Manifests/{version}_{5 hex}/{CDNType}/{platform}/`
(observed: `/projects2/Manifests/2.0.3_09ad5/STORE/AOS/`):

1. `dlcontent.manifestlist` — parser 0x6b0fd54:
   `{"version": "<non-empty string>", "files": [{"name", "hash", "remotefile": strings, "size": number}]}`.
   An empty `files` list is accepted. A 404 shows "Failed to download. Start again? (52)".
2. `PatchVersion.txt` — a decimal integer as text. The client stores it in
   `Monster/Update/PatchVersion.txt` on the device.
3. `android_astc.manifestlist` — a **different** format, parser 0x6afd3dc. The copy shipped
   in the APK shows the real shape:

   ```json
   { "ClientVersion": "R_200", "BuildUrl": "R_200/Android_ASTC",
     "PatchVersion": 0, "FullPatched": false,
     "files": [ { "filename": "Monster_pakchunk0R_200.manifest",
                  "uniqueFilename": "Monster_pakchunk0R_200.manifest",
                  "length": 385, "URL": "Monster_pakchunk0R_200.manifest",
                  "hash": "<SHA-1, 40 hex>", "hash256": "<SHA-256, 64 hex>" } ] }
   ```

   The parser also reads optional `MergedManifestlist` (bool) and optional objects
   `localize`, `shader`, `partpatch`. `ClientVersion` and `BuildUrl` are read **without a
   null check**: a response lacking them kills the client with SIGSEGV at 0x6afd680.

`fake_gmc2.py` serves the APK's own `android_astc.manifestlist` and `PatchVersion.txt`
(`--patch-dir`, default `work/obb_update`), i.e. it announces exactly what the client already
has. Observed result, from the client's own log and an `strace` of the process:

- states `5` (Download_PatchVersion) → `4` (StartPatch) → `6` → `13`
  (`DownloadStart_ChunkFiles Download_Skip`) → `14` → `15` (`Complete(1)`); nothing is
  downloaded and nothing is written under `Monster/Update/Install` on the device;
- between the manifest list and the end, the client reads the footer and the index of **all
  88** `Update/Install` paks inside the APK — it mounts them;
- it then logs `ShowDLC_UI() false`, `ShowDLC_UI InitTable`, and loads
  `/Game/GameData/tabledata/Etc/TableManager.TableManager` (0x37bd428 → 0x3aad8a4 →
  0x3ae66dc). The load returns null and the next instruction dereferences it:
  `SIGSEGV, fault addr 0xc`, backtrace `0x3ae6790 ← 0x3aad95c ← 0x37bd520 ← 0x420de30`;
- from mounting to the crash the client reads **no file data from any of the 97 paks**.

So `TableManager` is in none of the pak files the APK ships (the decrypted file lists
confirm it): the game's data tables were delivered by download, not in the APK. Two hints
about where they came from (not proven):
the shipped list says `"FullPatched": false`, and the binary names paks that are not in the
APK — `pakchunk500` / `pakchunk501` (`FNEPatchService`, chosen by an enum) and
`Update/Install/pakchunk550-Android_ASTC.pak`, which the pak-discovery code special-cases and
the engine looks for on the device at every start. The live CDN's `android_astc.manifestlist`
presumably listed more manifests than the shipped one.

Other pieces seen in this code, not exercised yet: `Config_AOS.bin` may carry an optional
object `PatchInBuild` with `Error[]` of `{Code, Process}` (passed to 0x6aedb60, which loads
the shipped manifest list and an optional `PAD.json`: `Packs[]` of `Name, Type, Files,
MaxSize, Comment`); `mergedchunkmanifest.manifestlist`, `mergedchunk.manifest`; staging
folders `Update/Staging/{MergedChunk,LocalChunk,Temp}`; chunk names
`%s/%02d/%016llX_%s.chunk` under `Chunks`/`ChunksV2`–`V4`; config switches `UsePartPatch`,
`UseOnDemendPatch`.

### Data tables: file format and row definitions

What the missing tables are, read from the client and from the few table files the APK has.

**They are ordinary UE4 `DataTable` assets.**

- `TableManager` is loaded by 0x3ae66dc with the class returned by 0x64f9994, which is
  `GetPrivateStaticClass("/Script/Engine", "DataTable", …)`.
- `GameData/ZoneSpecific/Zone_10010301_DlgLoc.uasset` (stored uncompressed in the APK) is a
  plain cooked, unversioned package: name table (`DataTable`, `RowStruct`, `ObjectProperty`,
  `ScriptStruct`, `/Script/Monster`, `DlgLocationTableRow`, …), 4 imports, 1 export. Its
  `.uexp` is 49 bytes: the tagged property `RowStruct` (ObjectProperty → import), `None`, an
  `int32 0`, the row count (`0`), and the package tag `C1 83 2A 9E`. This is a complete,
  real example of an **empty table**.
- `GameData/tabledata/Etc/APP_INCLUDE_TABLE.uexp` (434 bytes, also uncompressed) has the same
  header and then **5 rows**, each one = row name (`FName`) + UE4 *tagged properties* ending
  in `None`. Every row carries one `StructProperty` of 12 bytes whose layout matches an
  `FSoftObjectPath` (asset `FName` + empty sub-path string). The names themselves are in the
  `.uasset`, which is Oodle-compressed and was not read.
- `REGION_INFO` (16 KB + 223 KB, compressing to 3.8 KB) is also Oodle-compressed; not read.

**Every row definition is in `libUE4.so`.** Rows are `USTRUCT`s of `/Script/Monster`, and the
engine needs their reflection data to (de)serialize them, so the binary carries each field's
name, type and offset. `tools/ue4_structs.py` dumps it (`FStructParams` / `FEnumParams` in
`.data.rel.ro`, pointers resolved through the `R_AARCH64_RELATIVE` relocations):

- 1,984 structs and 1,347 enums in the binary; 466 structs belong to `/Script/Monster`;
- row base structs: `PSTableRowStuffInt32` (205 tables), `PSTableRowStuffInt64` (22),
  `PSTableRowStuffString` (3), plain `TableRowBase` (24);
- **244 of the 245 registered table names have a struct of exactly the same name** (the
  245th string in that function is a GUID, not a table) — 2,669 columns in total: 1,960
  `int32`, 328 `FString`, 90 enums, 78 `int64`, 69 `bool`, 46 arrays, 40 structs, …;
- `EPSTableType` has 232 values + `MAX` (`MAP_LIST`=0, `SEQUENCE`, `FUNCTION_LIST`, …,
  `SQUAD_BATTLE_TEAM_WORK`=231). 0x3ae71f8 maps a type to its row struct by that name.

Examples: `SYSTEM_DATA` = `{FString Data_Type, FString Data_Value}`; `REGION_INFO` =
`{FString SERVERZONE_TYPE, int32 BASE_REGION, FString COUNTRY_CODE, FString CITY_CODE,
int32 REGION}`; `HERO_LIST` has 24 columns (`ID`, `CHARACTER_NAME`, `Hero_Type`,
`Defaultcostume`, `Start_Mission`, `RESOURCE_NAME`, …); `MAP_LIST` 44 (`ZONE_ID`, `MAP_ID`,
`MAP_LEVEL_UMAP`, `ZONE_DATA`, `BGM_DEFAULT`, …). Zone files use `ZoneTable` (spawn points,
trigger points, territory tables) and `DlgLocationTableRow` / `NPCLocationTableRow`.

**How the client loads them** (table manager singleton at 0x7ec4518, created in 0x3aad8a4):

- `TableManager` is a table of `PSIncremetalDataTableMetaTable` rows —
  `{EPSTableType Type, FString Name, FPSIncremetalDataLoadType LoadType (Incremetal |
  PerLanguage), TArray<FString> ExtraStringList}` (0x3b2dfe0 checks the row struct and walks
  the rows; visitor 0x3b2e8d0). It is **not** the list of all tables: it only marks the ones
  loaded differently. For `Incremetal` rows the client creates an empty table of that type
  in memory (0x3ae6f38) to be filled from `GameData/tabledata/DynamicDataTable/<NAME>.datatable`
  — the three such files in the APK are `COSTUME_COMBINE`, `SKILL_DIRECTION`,
  `SKILL_HITEVENT`; `PerLanguage` goes with the `SPLIT_TABLE_FROM_LANGUAGE` path below.
- Every other table is loaded by name (0x3aae1b8 → 0x3aae3dc) from
  `/Game/GameData/tabledata/<NAME>.<NAME>`, or
  `/Game/GameData/tabledata/SPLIT_TABLE_FROM_LANGUAGE/<lang>/<NAME>_<lang>.<NAME>_<lang>`.
- The same function has a second branch (0x3aae6ac) that builds the table from
  `<ProjectContentDir>ImportAssetSource/tabledata/<NAME>.csv` (or `<lang>/<NAME>_<lang>.csv`).
  It is taken when the byte at +0x108 of the singleton is set; the only writes found for it
  (0x3aad918, 0x3aad950) clear it, so in this build the CSV branch looks unreachable
  without patching the binary.

**What this means for rebuilding.** The *structure* of every table is recoverable, and the
file format is the stock UE4 one with a real empty and a real populated sample to copy from,
so table files the client accepts can be generated: `TableManager` (three `Incremetal` rows
at most) plus one `DataTable` per name, initially with zero rows. The *contents* (items,
skills, missions, mob stats, …) are not in the client: apart from the three dynamic tables,
`REGION_INFO` and the 1,260 zone files, every value has to be re-authored from what the
client does with it.

### Generated tables: what the client did with them

`tools/make_table_pak.py` writes one cooked `DataTable` per table name (247 packages: the
231 `EPSTableType` names bar `REGION_INFO`, the extra registered names that have a row
struct, `Etc/TableManager`, and the tables authored in `data/tables.json`) and packs them
into a pak the engine mounts by itself. Checks: a generated copy of
`Zone_10010301_DlgLoc` is byte-identical to the real one; the pak reads back with
`tools/pak_list.py`; the real client loads it.

- **Package layout** (cooked, unversioned): summary → name table (each name with its two
  16-bit hashes: case-insensitive `Strihash` and `StrCrc32`, low words) → 5 imports
  (`DataTable`, `Default__DataTable`, `/Script/Engine`, `/Script/Monster`, the row struct) →
  1 export → empty depends map and asset registry → 3 preload dependencies. The `.uexp` is
  the tagged `RowStruct` property, `None`, `int32 0`, `int32 NumRows`, then per row an FName
  and its tagged properties ending in `None`, and the package tag. Property types written
  so far: integers, float, `FString`, `FName`, bool, enum, `FSoftObjectPath`.
- **Pak**: format v9, mount point `../../../MONSTER/CONTENT/`, upper-case paths, no
  compression, index AES-256-ECB-encrypted with the key from `tools/extract_pak_key.py`.
  The engine's pak discovery (0x5b117e8) mounts
  `<ProjectDir>/Update/Install/pakchunk550-Android_ASTC.pak` at start if it exists — on the
  device `/sdcard/Android/data/com.netmarble.marvelfr/files/UE4Game/Monster/Monster/Update/Install/`.
  No patch-manifest entry is needed.
- **Zero rows is enough for `InitTable`.** Rows were needed, one stage at a time, for:

| Stage | Symptom without it | Rows (see `data/tables.json`) |
|-------|--------------------|-------------------------------|
| `InitPSOLoading` (0x420ebf0), `UpdatePSOLoadingImage` (0x420ef44) | SIGSEGV at 0x420ef8c, log `InitPSOLoading. TextNum:0, PageNum:0` | one `LOADING_TEXT` row with `GROUP_ID` 101, one `LOADING_PAGE` row with a `LOADING_VALUE` of 2+ characters (image `/Game/UMG/Textures/PS_Textures/Loading_Image/<value>`; a missing image is only logged) |
| `MoveToLoginScene` (0x42107e4 → 0x4205024) | `OpenLevel()` with an empty name, the client loops back to `CDNTitle` | `Etc/COMMON_RESOURCE_TABLE_LIST` → `COMMON_RESOURCE` → `SYSTEM_MAPLIST`, row `Title` → `/Game/Environment/Maps/UILevel/TitleMap/MainTitle` |

- **Named resources.** `GetCommonResource(name)` (0x37be354 → 0x37be508) loads
  `/Game/GameData/tabledata/Etc/COMMON_RESOURCE_TABLE_LIST` (rows `NORMAL_TYPE`, `SOUND_TYPE`,
  `ICON_TYPE` = `EPSCommonResourceType`; each a soft path to a table of `COMMON_RESOURCE`
  rows), looks the name up as a row and loads the asset its `OBJECT_PATH` points to.
  `GetSystemMap(index)` (0x37bf25c) reads the resource `SYSTEM_MAPLIST`; row names are the
  `ESystemMapIndex` value names (`Title` = 6, `MainCDN` = 8, `CharacterSelect` = 1,
  `HeroCreate` = 9, …). The UI levels themselves are in the APK
  (`Environment/Maps/UILevel/`).
- **`findaccountdeleteinfo`** (`UPSCDNTitleWidget::ResponseCheckAccountDelete`, 0x421099c;
  URL `{APIServerUrl of "account"}/api_server/findaccountdeleteinfo?pid=`): JSON with `code`
  (0 = ok), `is_delete` (optional bool), `delete_expire_time`, `now` (numbers). A 404 shows
  "Unstable network. Cannot connect. Restarting the game."

**Where it stopped: the UI blueprints.** (Superseded for the base layer by "Generated
widgets" below.) After `LoadLevelCompleted: mainTitle` the screen stays black.
`APSHUD::BeginPlay` (0x3bd878c) asks for widget 300 (`Class_UILayer`) through
0x3bc021c: the named resource `WidgetTable` (0x37beec8) is a `DataTable` of `PSWidgetTable`
rows (`WidgetID`, `Usage`, `WidgetClass` soft class, `WidgetName`, …) keyed by the
`EPSWidgetID` value name — 537 widget IDs (`Full_Login` = 13, `Full_CharacterSelect` = 14,
`Window_ServerList` = 408, `Full_MainHUD` = 10, …). The table can be generated like the
others, but the blueprints it has to point to are missing: the APK holds **56** widget
blueprints in total, all for the download/title stage (`UMG/UMGBlueprint/OutGame/TitleMap/`
20 files — CDN download, channel popup, PID window, server-check dialog —, 24 QTE widgets,
a message box and a few shared buttons). Login, server list, character select, hero
creation and the HUD came from the CDN. Unlike table rows, a UMG blueprint cannot be
written from the row definitions: it is authored content (layout, animations, bindings to
the C++ widget class) — but a functional stand-in can be generated, see below.

### Generated widgets

The missing screens can be written from scratch, without Unreal Editor: a cooked Widget
Blueprint is a class export that derives from the native widget class, its default object,
a `WidgetTree` and the widgets in it; the engine binds each widget to the native class's
property of the same name. `tools/widget_package.py` writes such packages and
`make_table_pak.py` puts them in the same pak as the tables.

- **What a screen needs** is in the binary: `tools/ue4_classes.py` dumps every reflected
  class (4,020; 1,977 in `/Script/Monster`) with its properties and blueprint-callable
  functions. `UPSUILayer` (the class `APSHUD::BeginPlay` casts widget 300 to, size 0x2f8)
  declares four `UCanvasPanel`: `Panel_Headup3D`, `Panel_GameContents`,
  `Panel_OverlayGameContents`, `Panel_GameSystem`.
- **Format check.** All 56 widget blueprints of the APK are Oodle-compressed, so none could
  be read. The class layout was checked against a blueprint class that is stored
  uncompressed, `Blueprint/Character/CameraModifier/PSCameraModifier_CameraShake_BP.uexp`
  (92 bytes: class body 80, default object 8, package tag): tagged properties, GUID flag,
  super, children, properties, bytecode sizes, function map, class flags, `ClassWithin`,
  config name, `ClassGeneratedBy`, interfaces, two fixed fields, `bCooked`, default object.
  No uncompressed package with several exports was found, so the preload dependencies
  follow the loader's rules (class and template serialized before create, outer created
  before create, referenced objects created before serialize) rather than a sample.
- **`WidgetTable`** is the named resource `WidgetTable` (a `COMMON_RESOURCE` row), a
  `DataTable` of `PSWidgetTable` rows named after the `EPSWidgetID` value. 0x3bc021c takes
  the class only from a row whose `Usage` is `WidgetClass` (2) and whose `WidgetClass`
  (soft class, tagged as `SoftObjectProperty`) loads to a `UUserWidget` subclass.
- **Result on the emulator (run `ui1`).** With `/Game/UMG/UMGBlueprint/Revival/UILayer`
  (class `UILayer_C` : `PSUILayer`, a root canvas and the four panels filling the screen)
  and the `Class_UILayer` row, the `MainLayerUI is NULL` error is gone, the process keeps
  running and logcat shows no fatal error. The screen is still black: the layer is an empty
  container, and nothing has been put in it yet.
- **Screens are data.** `data/widgets.json` describes each generated screen (native parent
  class, widget tree, per node: name, type, box, text…) and `make_table_pak.py` writes
  them into the pak; a `WidgetTable` row (`Usage` `Window` for a screen) points the
  `EPSWidgetID` at the generated class. `ue4_classes.py --show <Class>` lists what a native
  class binds by name, inherited properties included.
- **Login screen (`Full_Login`, id 13) — works.** The login HUD opens it in `BeginPlay`.
  `UPSMainTitleWidget::NativeConstruct` binds click handlers and writes the version and
  account texts without null checks, so the stand-in carries every widget the class
  declares: `Btn_Login`, `ServerButton`, `UserBtn`, `OptionBTn`, `RestoreBtn`,
  `ReplayButton` (`UButton`); `ResetButton`, `ChangeBuildTypeButton` (`UPSButton`);
  `VersionText`, `Txt_ServerName` (`UTextBlock`); `TextBlock_ID` (`UPSTextBlock`);
  `LocalServerAddress` (`UEditableText`); `AccountSwitcher` (`UWidgetSwitcher`);
  `GridChangeBuildType` (`UGridPanel`); `ServerRoot`, `PIDPanel`, `TouchRoot`,
  `ButtonsRoot` (panels); `LoginWaitingPopup`, `ImpactStageReplay`, and `TitleMovie` (the
  blueprint the APK already has). On the emulator it shows the chosen server's name and a
  tap logs in. Two UMG details: a `TextBlock` drawn over a button swallows the tap unless
  its visibility is `HitTestInvisible`; `Btn_Login` fills the screen.
- **What the login button does** (0x421946c): with no server selected (selection widget
  +0x388 == -1) it opens the server list, `OnClicked_ServerList` → view 408
  (`UPSServerListWindow`, no stand-in yet). Otherwise, if the SDK reports a linked channel
  (0x3965510) or the guest flag (game instance +0x381d) is set, `RequestSkuList` +
  `OnClicked_Login`; else it opens view 19, the guest-warning popup, and returns silently
  when that view does not exist.
- **HUD internals used while debugging**: HUD at game instance +0xca0; its views map at
  +0x310 (0x18-byte entries, count at +0x318), window stack at +0x3b0 (count +0x3b8); a
  widget's id at +0x248; `UPSUIWindow::Hide` is 0x4283e3c. `tools/game_peek.py` reads such
  values from the running game (rooted AVD).
- **Who opens the hero screens**: the level script actors. `APSLevelScriptActor_HeroCreate::
  BeginPlay` (0x3883170) → `OpenView(15 = Window_HeroCreate)`; `APSLevelScriptActor_HeroSelect::
  BeginPlay` (0x3884470) → `OpenView(14 = Full_CharacterSelect)`. `OpenView(id, bool)` is HUD
  vtable +0x738 (0x3bdce44); the HUD of these levels is `PSOutGameHUD` (vtable 0x74ef240;
  login `PSLoginGameHUD` 0x74f0a40, in game `PSInGameHUD` 0x74eea50).
- **Hero create** (`Revival/HeroCreate`, class `UPSHeroCreateWindow`, vtable 0x7658c28,
  `NativeConstruct` 0x423e754). What the code needs:
  - `BTN_Start`, `BTN_info`, `HeroScrollPanel` always; once `HERO_LIST` has a row for the
    selected hero also `Text_CharacterName`, `IconFailOver`, `COS7` (gets `HERO_DESC_<id>`)
    and `Rating_BigStar` (`UPSItemStarWidget::SetData` 0x3eb0fcc shows the first *Difficulty*
    children of its `Root`). None of them is null-checked.
  - `HeroCreateButtonClass` (a soft class in the class defaults) is only **resolved among
    loaded objects** (0x423fcd4 → `FSoftObjectPath::ResolveObject`), never loaded: the
    window's own tree must reference the button blueprint, or the list stays empty. The
    stand-in carries a collapsed instance for that.
  - The list always has **9** buttons (a global, 0x7e6e3ec); `GetOrderList` fills them from
    `HERO_LIST` by `ORDER` (`list[ORDER-1] = ID`); a missing one logs "HeroID Order Invalid!
    hero id : 0" and stays empty.
  - Selecting a hero makes the level actor read `Defaultcostume[0..3]` of its `HERO_LIST`
    row **without checking the length** (0x3883e90; an empty array is a null-pointer crash)
    and look up `SEQUENCE_ID` in table 1 (`SEQUENCE`; missing → "SqeuenceData is null",
    harmless). The 3D hero and the icons need assets we do not reference yet.
  - `BTN_Start` (0x423eba0), hero not owned → message box 1 with `GAME_START_LOCAL_031` /
    `_030`; its OK → `MSG_CHARACTER_CREATE_C2S`. If view 1 does not exist the click is
    dropped silently.
- **Message box** (`Revival/MessageBox`, `UPSMessageBoxDialog`, `Dlg_MessageBox` = 1; the
  HUD gets or creates it in 0x3ba5eb8 and caches it at HUD+0x470). The native class does
  **not** bind its buttons — `OnOkButtonPress` / `OnCancelButtonPress` are called from the
  original blueprint's graph (the count-down and multi-line boxes do bind natively, 0x417f54c
  and 0x4182150). The stand-in therefore carries a `UComponentDelegateBinding`
  (`DynamicBindingObjects` of the generated class; `"events"` in `data/widgets.json`):
  `BTN_Ok.OnClickDelegate` → `OnOkButtonPress`, `BTN_Exit.OnClickDelegate` and
  `CancelButton.OnClicked` → `OnCancelButtonPress`. Without it OK does nothing.
- **Hero select** (`Revival/HeroSelect`, `UPSHeroSelect3DWidget`, vtable 0x7659da0,
  `NativeConstruct` 0x4241850): uses `TopMostBar` (`UPSCommonTopMostBar`), `TouchWidget`
  (`UPSWorldMapTouchWidget`), `BTN_SelectMascot` and `BTN_Start` without null checks; binds
  `Btn_ChangeHeroOrder`, `Btn_HeroOrderComplate`, `Btn_Delete` when present; one
  `HeroSlotNewWidgetClass` per slot goes into `Scroll_Hero`. With stand-ins for all of them
  (`Revival/TopMostBar`, `TouchArea`, `HeroSlot`) the screen opens and lists its slots.
  What fills the slots, and what the screen needs from the hero's resource object, is
  under "Hero ids, hero resources and entering the map". With that in place the hero
  appears and START works.
- **Idle logout, by design**: while view 14 or 15 is open, 60 s without input
  (`FPSLogOutManager` tick 0x3ab6168, limit at 0x7e6e310 = 60000 ms) sends `MSG_LOGOUT_C2S`
  (1003) and returns to the title; any tap resets the timer.
- **The stand-ins use the client's own UI art.** The APK carries the UI atlases
  (`UMG/Textures/PS_Textures`: `Common_UI/MainUI_High_Atlas` and others, each a
  `PaperSpriteAtlas`) and one `PaperSprite` asset per image — 565 of them, e.g.
  `Common_UI/HighQual/Common_BTN01_Sprite` (seen loaded in the running game: class
  `/Script/Paper2D.PaperSprite`; its 440-byte `.uexp` is not compressed and has the sprite's
  position in the atlas at byte 49 and its size at byte 106, two floats each). A sprite
  works directly as the `ResourceObject` of an `FSlateBrush`, so a node in
  `data/widgets.json` can name one (`sprite`, `sprite_size`, and `draw: Box` + `margin` to
  stretch it keeping the border): `widget_package.py` writes an import of the sprite and a
  tagged `Brush` (Image) or `WidgetStyle` (Button; normal, hovered and pressed alike). Only
  the reference is in our pak. In use: `ICON_SLOT_01` (hero slots, 120×120), `ICON_STAR01`
  (difficulty stars), `ICON_PLUS01` / `ICON_LOCK01`, `Common_BTN03` (small buttons, 32×32
  stretched), `Common_POPUP03` (message box, 256×128 stretched) and `BG_EXIT`. The big
  buttons already were the APK's `Common_Btn01` blueprint. Not in the APK: hero portraits
  and loading images.
- **Not generated yet**: server list `UPSServerListWindow` (view 408), the guest-warning
  popup (view 19), nickname and hero-delete dialogs (17, 18).

**Emulator note.** The pause caused by Google's `SignInHubActivity` runs
`nmss.app.NmssSa.nmssNativePause` on the main thread; under ARM translation it can take
more than 5 s, and Android then shows "isn't responding", which keeps the focus away from
the game. `ro.hw_timeout_multiplier` avoids it (see `emulator-testing.md`).

### Game protocol: transport, message table, login

Read statically first; the start of a session (token, account list, login, server time,
shop reset times, ping) has since been exercised against the real client, which says so
where it applies. The rest is static only.

**Transport** (`FTcpClient` / `FPSTcpMessageTransport`; connect 0x38d69f8, send 0x38d1488,
receive 0x38d1aec, constructor 0x38d0794). Plain TCP to the host and port of the chosen
server (`LoginServer Connecting..... %s:%d`, 0x421dc78 — called from the login UI). Both
directions use the same frame, with no encryption or compression at this layer:

| Bytes | Field |
|-------|-------|
| 4, big-endian | length = 8 + body size (everything after this field) |
| 4, big-endian | `MessageId` |
| body | a FlatBuffer — the message's root table |
| 4, little-endian | trailer; client→server it is the connection's send counter (1, 2, 3 …) |

Evidence: the sender byte-swaps length and id by hand (0x48648ec) and writes them through
an archive with byte swapping off; the receiving archive has `ArForceByteSwapping` on; the
receiver waits for 9+ bytes, then for `length + 4`, and takes `length − 8` bytes at offset 8
as the body (what it does with the server's 4 trailing bytes was not traced). A failed
send is retried up to 3 times (`[TCP] Retry Send(%d)`).

**Bodies are FlatBuffers** (builder calls: `CreateString` 0x36368e8, `AddOffset` 0x3636798,
`AddElement<int64>` 0x363629c, `EndTable` 0x36360a4, `Finish` 0x364cd58). Only the
generated code is in the binary — no schema text, no field names — so a message layout is
recovered as *field index → type*, and the meaning of each field from what the client
does with it.

**`MessageId` table.** The id → name function (0x39520bc, a jump-table `switch`) gives all
of it: **1,032 messages** — 419 `_C2S`, 602 `_S2C`, 11 others (`MSG_ECHO_REQ`/`RES`, …).
`tools/ue4_message_ids.py` extracts it; the result is `proto/game_message_ids.tsv`.
The ones around the start of a session:

| Id | Name | Id | Name |
|----|------|----|------|
| 1001 / 1002 | `MSG_LOGIN_C2S` / `_S2C` | 1020 / 1021 | `MSG_CHARACTER_LIST_C2S` / `_S2C` |
| 913 / 914 | `MSG_LOGIN_WAIT_INFO_C2S` / `_S2C` | 1016 / 1017 | `MSG_CHARACTER_CREATE_C2S` / `_S2C` |
| 918 / 919, 920 | `MSG_LOGIN_REDIRECT_*`, `MSG_LOGIN_RECONNECT_S2C` | 1022 / 1023 | `MSG_CHARACTER_SELECT_C2S` / `_S2C` |
| 904 / 905 | `MSG_ACCOUNT_LIST_C2S` / `_S2C` | 921 / 922 | `MSG_SYNC_ZONE_INFO_C2S` / `_S2C` |
| 1006 / 1007 | `MSG_PING_C2S` / `_S2C` | 8002 / 8003 | `MSG_CHECK_CDN_VERSION_C2S` / `_S2C` |
| 1008 / 1009 | `MSG_SERVER_TIME_C2S` / `_S2C` | 10000 | `MSG_RESULT_S2C` |

**Session start, as the real client does it** (emulator, `fake_game.py --login-reply`):

| # | Client → server | Server → client | Notes |
|---|-----------------|-----------------|-------|
| 1 | `MSG_GET_NMSS_TOKEN_C2S` (1044), empty table | `MSG_GET_NMSS_TOKEN_S2C` (1045): `{0 string token}` | the client hands the token to NMSS (`FTcpClient::TryCertificate` 0x39029f8 → Java `GetNmssCertValue` → `nmssNativeGetCertValue`); the result comes back through `nativeOnGetCertValue` and the login goes on. Any token works, **but NMSS must have its rule files** (see "NMSS" under "Netmarble SDK — observed") |
| 2 | `MSG_ACCOUNT_LIST_C2S` (904): `{0 player id, 1 access token}` | `MSG_ACCOUNT_LIST_S2C` (905, reader 0x397b724): `{0 vector of {1 int64 account id}}` | 0 accounts → login as account 0; 1 → login with it; 2 or more → `ResponseAccountList` (0x421e278, the squad-select popup; untested) |
| 3 | `MSG_LOGIN_C2S` (1001) | `MSG_LOGIN_S2C` (1002) | below. The client then loads the `HeroCreate` level |
| 4 | `MSG_SERVER_TIME_C2S` (1008), empty; sent again a minute later | `MSG_SERVER_TIME_S2C` (1009, reader 0x3979828 → 0x3adcadc): `{0 int64, 1 int64, 2 int32, 3 table {0 string, 1 int64}}` | 0 = server time in ms; 1 is stored, and stored again plus one day (sent: today's midnight); table 3 and its string are read without a presence check |
| 5 | `MSG_SHOP_RESET_TIME_INFO_C2S` (3711), empty | `MSG_SHOP_RESET_TIME_INFO_S2C` (3712, reader 0x3a1366c): three int64 | sent: next day / week / month boundaries |
| 6 | `MSG_UPDATE_COMMON_NMLOG_C2S` (8005) ×2–3, 720-byte analytics | — | no reply exists |
| 7 | `MSG_PING_C2S` (1006), empty | **`MSG_PING_S2C` (1007, reader 0x397a04c): `{0 int64 server time ms, 1 int32}`** | **the server starts the ping**; the client stores the time (0x3adc958), keeps field 1 at transport+0x70 and answers with 1006, which needs no reply (answering it with 1007 makes an endless loop) |

**Idle timeout.** The receive function (0x38d1aec) raises `ERR_ResponseTimeOut` (code 13)
when the socket is connected, has nothing to read and the last activity (transport+0x2d8,
set on receive and on send) is older than the limit at transport+0x310 / +0x314 (ms). The
client then disconnects and returns to the title (`ReturnToTitleLevel`, logout type 16);
it was seen logging in again by itself afterwards (not traced). Measured: about 15 s. So a server must send `MSG_PING_S2C` every
few seconds; `fake_game.py` does it every 4 s of silence and the session stays up.

**Finding a message's code.** Senders load the id as a constant before the send helper
(0x38d4c30: `id, builder`) — search for `mov wN, #<id>`. Receivers: 0x393bce4 registers one
handler object per reply, `Register(S2C id, C2S id)` (0x394d0f8); the object's vtable slot
3 is the function that reads the FlatBuffer. For `MSG_LOGIN_S2C` that is 0x397c8c8 (vtable
0x74c1730), decoded below. `tools/ue4_msg_handlers.py` walks that registration function
and prints, for every reply, its request and the address of the reader (304 pairs; two
call sites it cannot decode are reported). Handlers of messages the server sends on its
own (`MSG_PING_S2C`, `MSG_ENTITY_SPAWN_S2C`, …) are registered inline in the same function
— the handler's vtable goes into the object, then `mov w11, #<id>` — and `--notifies FILE`
lists them: 203 ids with the address of each reader. `tools/fb_fields.py` lists the fields a reader
function accesses (table register, field index, type) from its disassembly.

**`MSG_LOGIN_C2S`** — built at 0x3902c04 (`Login(int64, bool)`, called from the login UI at
0x421eb08, which shows `WAIT_SERVER_RESPONSE_TEXT`), table created by 0x39038d4:

| Field | Type | Value |
|-------|------|-------|
| 0 | string | |
| 1 | int32 | constant 3 |
| 2 – 7 | string ×6 | |
| 8 | int64 | first argument of `Login` |
| 9, 10 | string ×2 | |
| 11 | bool | second argument of `Login` |
| 12 | int32 | a game-instance member (+0xf90) |
| 13, 14 | string ×2 | |
| 15 | bool | false |

As sent by the real client (992 bytes): 0 player id, 1 = 3, 2 country (`US`), 3 empty,
4 Android id, 5 device (`Google|sdk_gphone64_x86_64|ranchu`), 6 access token, 7 client
version (`2.0.3`), 8 the account id from the account list, 9 and 10 empty, 12 the build
number (227389), 13 a JSON string, 14 the NMSS token the server sent in step 1.

**`MSG_LOGIN_S2C`** — read by 0x397c8c8 into the `UUserAccount` singleton (pointer at
0x7ec3f90). Positions and types are certain; meanings only where stated.

Root table, 9 fields:

| Field | Type | What the client does with it |
|-------|------|------------------------------|
| 0 | int64 | **server time in milliseconds** — 0x3adc958 stores it and the difference with the local clock |
| 1 | table | the **account** (below). Without it the client clears its account data and skips most of the handler |
| 2 | vector of tables `{0 uint8, 1 int64, 2 int32, 3 int64, 4 int64, 5 int64, 6 int64}` | each to 0x3957ac4 (list at account+0x558): one **hero slot** per character — 0 is the **slot number** (1, 2, …; the key the select screen looks slots up by, 0x3957e1c), 1 the **character id**, 2 its **hero id** |
| 3 | vector of tables, 24 fields | the account's **characters**, each to 0x3958424 → 0x3958610 (0x230-byte entries of the list at account+0x538, looked up by hero type). 0 int64 = **character id**, 1 int32 = **hero type**, 15 bool = being deleted, 16 int64 = deletion time; the rest by type only: `2 int32, 3 int64, 4 int32, 5 int32, 6 bool, 7 int32, 10 int64, 12 int64, 13 int64, 17 int64, 18 int64, 19 int32, 20 int32, 21 vector, 22 int64, 23 int32` |
| 4 | table `{0 int64, 1 int32, 2 vector, 4 int32}` | 0x3958ea4 |
| 5 | table `{0 bool, 1 int64}` | field 0 → flag at account+0x2394. If set and vector 2 is not empty, the client takes the element of vector 2 whose field 1 equals this field 1 and calls 0x38d8f5c(id, that element's field 2, 0), then clears the flag — a "resume where you were" path |
| 6 | table `{0 offset}` | 0x372fe9c (only with an account) |
| 7 | table `{0 int64, 1–4 int32, 6 int64, 7 int64}` | 0x395d298 → 0x395cf78 |
| 8 | vector of tables `{0 int32, 1 int64, 2 int32, 3 offset, 5 int64, 6 int64}` | each to 0x376afb0 |

Account table (root field 1), 27 fields; 7, 9, 10 and 16 are not read by the handler:

| Field | Type | What the client does with it |
|-------|------|------------------------------|
| 0 | string | converted and dropped. **Mandatory**, like field 2: the reader calls `strlen` on both without a presence check (0x397ca2c) and the client dies with SIGSEGV at address 4 when one is absent |
| 1 | int64 | **account id** — account+0x108; also formatted as `%llu` and handed to the analytics/crash layer as the user id |
| 2 | string | stored next to the id (account+0x110) |
| 3, 4 | int64, int32 | account+0x1d0 / +0x1d8, read only when field 19 ≠ 0 |
| 5, 6 | int64, int32 | account+0x3690 / +0x3698: the **current character** (id and hero type); when 0 the client falls back to its first character |
| 8 | table `{0 int32, 1 int64}` | 0x395b844 |
| 11, 12 | vectors of uint8 | 0x395ce28: 11 = the **slot numbers in display order** (account+0x36b0), 12 = the slot numbers of heroes **being deleted** (account+0x36c0); zeros are skipped. Without 11 the select screen shows every slot empty |
| 13, 14, 15, 17, 18 | int64, string, int64, bool, int64 | the account's **alliance** block (14 is its name; the parser knows `ALLIANCE_NEWBIE_MAIN_NAME`) |
| 19 | int32 | account+0x2390 |
| 20, 26 | offsets | passed together to 0x372f6d8 |
| 21 | int64 | **total play time** (`UUserAccount::SetTotalPlayTime %llu`) |
| 22, 23 | int32, int64 | 0x3856568 |
| 24 | vector of tables `{0 int32, 1 int32}` | each to 0x3858cac |
| 25 | vector of tables `{0 uint8, 1 int64, 2 int64}` | each to 0x37327ec |

`server/game_messages.py` builds a minimal reply from this (time, account id and name,
the character lists) and `fake_game.py --login-reply <account id>` sends it. The real
client accepts it: `UUserAccount::SetTotalPlayTime 0`, then it loads the `HeroCreate` level.

**Characters (1016 – 1023).** The character list is not requested: no code sends
`MSG_CHARACTER_LIST_C2S` (1020); the characters arrive inside the login reply (root
fields 2 and 3). The handler of `MSG_CHARACTER_LIST_S2C` (0x3985584) exists and refills
the same lists: root `{0 vector as login root 2, 1 vector as login root 3, 2 table as
login root 4}`.

| Message | Built / read by | Fields |
|---------|-----------------|--------|
| `MSG_CHARACTER_CREATE_C2S` | `(uint8, int32)` at 0x38d83f0, table 0x38d8540 | 0 uint8 (a game-instance member; 0 in the automatic call), 1 int32 **hero id** (`HERO_LIST.ID` = 100 + `EHeroType`) |
| `MSG_CHARACTER_CREATE_S2C` | 0x39870dc | 0 table = one element of login root 2, 1 table = one character (login root 3), 2 table = login root 4, 3 and 4 = account fields 11 and 12 again (the order lists, which must now include the new slot) |
| `MSG_CHARACTER_SELECT_C2S` | `(int64, int32, bool)` at 0x38d8f5c, table 0x38d9170 | 0 int64 **character id**, 1 int32 **hero type**, 3 bool (false in every call seen), 2 and 4 = tables of three bools read from settings saved on the device |
| `MSG_CHARACTER_SELECT_S2C` | 0x3985ce0 | 0 int32 **hero type** that becomes the active one, 1 int32 kept at account+0x24a0 and sent back as the argument of `MSG_MAP_SELECT_C2S`, 3 bool (triggers an extra client step, 0x3abc23c, only for hero types below 179); 2 is not read |
| `MSG_CHARACTER_DELETE_C2S` | `(uint16)` at 0x38d86c4 | 0 uint16 taken from the character entry (+0x30) — not the 64-bit id |
| `MSG_CHARACTER_DELETE_S2C` | 0x3987ac8 | 1 int64 **character id**, 2 int64 stored as its deletion time (the entry is flagged "being deleted", not removed), 3 and 4 as in the create reply; 0 is not read |

The flow these functions implement:

1. After login (0x4219178 → 0x37c88c4), an account **without characters** loads the
   `HeroCreate` level, whose window sends `MSG_CHARACTER_CREATE_C2S(1, hero type)` once the
   player confirms (seen on the emulator: fields `1`, `103` for the third hero). The automatic
   `MSG_CHARACTER_CREATE_C2S(0, 180)` in that function is for an existing slot whose hero
   type is 0, not for an empty account. **With characters** the client opens SELECT HERO
   with the slots filled and none selected; tapping a slot and START sends
   `MSG_CHARACTER_SELECT_C2S`. (Earlier runs showed that message a few seconds after
   `MSG_LOGIN_S2C` with no tap of ours: those were mouse clicks in the emulator window,
   which reach the game as touches — see `emulator-testing.md`.)
2. On `MSG_CHARACTER_CREATE_S2C`: a hero type ≥ 180 is selected at once
   (`MSG_CHARACTER_SELECT_C2S(id, type, false)`); a lower one — a hero picked in
   `Window_HeroCreate` — goes through a further client step (0x3abc35c, not read) that
   ends, on the emulator, in loading the `CharacterSelect` level and one
   `MSG_IAP_RM_VERIFY_C2S` (3755).
3. On `MSG_CHARACTER_SELECT_S2C` the client records the play start time
   (`UUserAccount::SetPlayStartTimeAsNow`), restores the per-hero auto-battle setting
   (`AUTO_BATTLE_STATE_<account id><hero type>`) and sends, in this order:
   `MSG_SHOP_LIST_C2S` (3700), `MSG_TRAINING_INFO_C2S` (3450), **`MSG_MAP_SELECT_C2S`
   (1030)** with field 1 of the reply, `MSG_CITYWAR_INFO_C2S` (4900),
   `MSG_ALLIANCE_CITYWAR_INFO_C2S` (4950), `MSG_BUDDY_REQUEST_LIST_C2S` (3404) and, with
   an alliance, `MSG_ALLIANCE_SKILL_INFO_C2S` (3966). In one state (an object at
   account+0x2398 whose state byte is 0x50 – 0x56) only `MSG_MAP_SELECT_C2S` is sent.
   Entering the world is therefore `MSG_MAP_SELECT` → `MSG_MAP_ENTER` (1030 – 1033),
   below.

`fake_game.py --login-reply` answers create, select, map select and map enter with these
shapes (all four seen working on the emulator) and keeps the created characters in
memory, so a second login lists them.

### Hero ids, hero resources and entering the map

- **Hero ids are 100 + `EHeroType`.** `EHeroType`: CaptainAmerica 1, CaptainMarvel 2,
  SpiderMan 3, BlackWidow 4, IronMan 5, DrStrange 6, StarLord 7, Storm 8, Magik 9,
  ScarletWitch 10, Wolverine 11; 80 – 86 are the prologue ("Impact") versions, hence the
  client's first-hero id 180. Both hero screens ask for the hero's resources as
  `Hero_Type + 100` (0x42407e4, 0x424aef8), so our `HERO_LIST` rows are 101 – 108.
- **Hero resource object.** 0x35cec8c(manager 0x35ce08c, id, load) returns a cached
  `UPSCharCommonResource`. The id picks the table (0x35ceac4: below 1 000 000 →
  `HERO_LIST`; others → `MOB_LIST`, `NPC_LIST`, `TRIGGER`, table 0x94), the row is the one
  **named after the id**, and its `AUTOGEN_ResourcePath` (a soft object path) is loaded
  with `TryLoad`. For a hero the object is a `UPSHeroBasicResourceAsset` (camera, anim
  blueprints, skeletons, portraits, `HeroBGM`, `LobbyBGM`, …). The create window only logs
  `OnChange_HeroBGM PCAsset isn't valid <type>` when it is missing; the **select screen
  dereferences it without a check** (0x424af20 reads `LobbyBGM`, crash at address 0x378).
  The originals are in the APK (`/Game/Character/_UASSET/PC_<HERO>`, see "Spawning the
  player") and our rows point at them. Before they turned up, an empty stand-in written by
  `tools/widget_package.py` (`data_asset`; `data/assets.json`, now empty) was enough for the
  screen, though not to show the hero.
- **Names ending in `_<number>`.** The engine stores such a name as text + number
  (`Hero_103` = "Hero", 104), and whoever looks an object up by text asks for that pair.
  A package that writes the whole name with number 0 loads, but its object is never
  found (the resource above stayed null until this was fixed). `widget_package.split_name`
  splits export names the way the cooker does.
- **Hero select slots** (0x4245910 → 0x42463b0): for each byte of the account's order
  list, 0x3957e1c finds the hero slot with that number, 0x39581c8 the character with the
  slot's id, and 0x424705c fills the slot widget (state 2, hero id, …). The screen then
  sends `MSG_CHARACTER_BATTLE_POINT_C2S` (1028, the character id; not answered) and
  selects the account's current hero.
- **`MSG_MAP_SELECT_S2C`** (0x3988b20): 0 int32 **map id**, 1 vector of three floats, the
  entry position — **mandatory**, read without a check. 0x38792cc → 0x37efc5c looks up the
  `MAP_LIST` row named after the id and opens the level in `AUTOGEN_MAP_RESOURCE`
  ("LoadLevel: %d", "[PSOTravel] LoadLevel: %s"). Our `MAP_LIST` has one row, `1`, pointing
  at the prologue level; `fake_game.py --map` chooses the id.
- **`MSG_MAP_ENTER_S2C`** (0x3988e98), the reply to the `MSG_MAP_ENTER_C2S` the client
  sends once the level is loaded. Every field is optional: 0 int32 (stored at
  account+0x23c0), 1 int32 **zone id** the player ends up in (0x3878580), 2 int32 turned
  into a float, 3 int32 **sequence** to play on entry (a `SEQUENCE` row; with 0 the zone's
  own), 6 bool (no sequence), 7 – 11, 14, 15 int32, 12 vector of `{int32, bool}`, 13 bool.
  We send 0 and 1 only. The handler ends by sending 6018.

### Spawning the player

- **`MSG_ENTITY_SPAWN_S2C`** (2017, "CreateEntity", reader 0x399af74 → 0x399c2a4) creates
  an entity; sent after `MSG_MAP_ENTER_S2C` for the player's own hero. Fields:

  | # | type | meaning |
  |---|------|---------|
  | 0 | int64 | entity id |
  | 1 | int64 | owner account id; equal to ours → this is **our** hero (kept in the globals at 0x7e5fa10 / 0x7ec0628) |
  | 2 | uint8 | entity type: 1 and 11 = player hero, 6 and 8 other kinds |
  | 3 | int32 | hero id → `HERO_LIST` row. **Mandatory** for a hero (null row dereferenced at 0x399cac8) |
  | 4, 5 | 3 floats each | position, direction. **Mandatory** (read unchecked in `APSCharacter::InitCharacter`, 0x34c88e4) |
  | 6 – 10 | int32, int32, int64, int32, int64 | optional |
  | 11 | vector of tables | **mandatory**, may be empty (null dereference at 0x399defc) |
  | 12 | string | name; read without a presence check |
  | 13, 14, 15 | int32, uint8, int16 | optional |
  | 16 | vector of `{int32, int64}` | **mandatory**, may be empty |
  | 17 | vector of int32 | costume colour ids (`COSTUME_THEME` rows: `ITEM_TYPE` → part, `RESOURCE_ID` → item) on top of the hero's default costume |
  | 18 | vector of `{int32 key, int32 value}` | attributes. For our own hero keys 0x20, 0x24, 0x28, 0x2c, 0x21, 0x22, 0xe, 0xf, 0x34 … are looked up **without a check** (crash at 0x399d8f0 when one is missing); 1, 0x43, 0x44, 0x50 get special handling |
  | 19 – 25 | int64, int32, –, int32, int32, int32, string | optional |
  | 26 | vector of tables | read without a size check: send it empty |
  | 27 | int64 | spawn time, zone clock in ms (pawn +0x548). Optional to the reader, but the hero stays hidden without it (see "After the spawn") |
  | 31, 32 | int32, vector of `{int32, int32}` | optional |

  `game_messages.entity_spawn_s2c` sends 0 – 5, 12, 18 (keys 1 – 127 with placeholder values;
  what each key means is open), 11, 16, 26 empty and 27 = now. Entity record: +0x4 / +0xc weak
  pointers to the actor, +0x20 id, +0x28 hero id, +0x40 name, +0x103 type.
- **Binding to the level.** The game mode of the level has already spawned the player
  pawn (`LocalPCCharacter_BP_C` : `PSLocalPlayerCharacter` : `PSPlayerCharacter` :
  `PSCharacter`, possessed by `PSPlayerCtrl_BP_C`, HUD `PSInGameHUD_BP_C`). For our own
  entity 0x36799ac takes `GetPlayerPawn(world, 0)`, casts it to the `PSEntityLinkActor`
  interface and calls `InitCharacter` on it: the pawn moves to the position in the message
  and its mesh component (`UPSHeroCostumeSkeletalMeshComponent`, `InitHero` 0x3654428) starts
  loading the hero. Seen on the emulator: entity id 4242001, hero 103, bound to the pawn.
- **How the hero gets a body** (`UPSHeroCostumeSkeletalMeshComponent`, the pawn's mesh):
  1. `InitHero` (0x3654428) takes the hero id and loads the hero resource (above); state
     byte at +0xde1 goes 1 → 2.
  2. A costume is **four items, one per part**. The entity gets them from
     `HERO_LIST.Defaultcostume` (four `ITEM` ids, 0x399cad8 → 0x3679dc0) and from spawn field
     17 on top. For each id the component looks up the `ITEM` row (0x3654a54; table 4):
     `ITEM_TYPE` 1001 – 1004 = part 1 – 4 (0x3b03b5c), and the row's `AUTOGEN_ICON_PATH` is the
     **costume resource**, a `UPSHeroCostumeResourceAsset`, cached by
     `ITEM_VALUE % 100000000` (0x36561b0 → 0x35cf070). An id with no row stops the load
     there — that is where an all-zero `Defaultcostume` left the pawn without a mesh.
  3. The costume resource names the meshes: `LobbyParts` / `LOD2Parts`
     (`PSLodPartsAsset2`: `Parts1` – `Parts4`, each a `Main` and `Sub` soft path); 0x35a532c
     picks `LobbyParts` for the local player and `LOD2Parts` for the rest, and 0x3656774
     copies the path into the component's `BasicPartList[part - 1]`.
  4. Skeleton and animation blueprint come from the hero resource (virtual +0x268, kinds
     2 and 3: `InGameSkeleton` / `LobbySkeleton`, `InGame_ANIMBP` / `Lobby_ANIMBP`), the
     animation list from its `Anim_Info` (`_LoadSkeleton` 0x365968c, `_LoadCostumeMeshAll`
     0x365a478); the parts are then merged into one skeletal mesh.
- **The APK has the real resources.** `CHARACTER/_UASSET/` holds 67 of them: the hero
  resource of each hero (`PC_SPIDERMAN`, `PC_IRONMAN`, …; twelve heroes) and their costume
  resources (`PC_SPIDERMAN_001_00`, `_005_20`, `_012_20`, …; 34), next to the meshes,
  skeletons and animations under `CHARACTER/PC/<HERO>/`. So nothing of this has to be
  rebuilt: our `HERO_LIST` rows point `AUTOGEN_ResourcePath` at `PC_<HERO>` and
  `Defaultcostume` at four `ITEM` rows of ours (ids 100 × hero id + part) whose
  `AUTOGEN_ICON_PATH` is `PC_<HERO>_001_00`.
- **Other notifications of this phase**, readers known, not sent yet:
  `MSG_MAP_STATUS_PLAY_START_S2C` (1035, 0x3a90b60: only sets a flag),
  `MSG_CHARACTER_DATA_END_S2C` (1050, 0x3986518: no fields).

### After the spawn: floor, awake, loading complete, zone time

- **Vectors in messages are Y-up.** The level is UE4 (Z up); a message vector is
  `(-X, Z, -Y)` of the level position, and back `level = (-x, -z, y)`. Seen: a spawn sent
  with (-65770, -10405, 112) put the pawn at level (65770, -112, -10405), under a fiery sky
  far from the map. `game_messages.wire_vector` converts; `fake_game.py --spawn` takes
  level coordinates.
- **Where to spawn.** The prologue level has a single `PlayerStart` (`PlayerStart_1`) at
  level (-65770, -10405, 112), a street; that is `fake_game.py`'s default now. The world
  has 56 streaming levels (`ULevelStreaming` state byte +0xb8, 6 = loaded and visible).
- **The hero needs a floor.** `APSCharacter::SetupAfterAssetLoad` (0x34d807c; the local
  player's override 0x34f8e14, pawn vtable slot 0xa08) runs once the mesh has loaded and no
  streaming level is busy, and then **traces 200 units down** (virtual 0xab8). With nothing
  under the pawn it sets movement mode "none" and returns; it is retried, and never passes
  at the origin, where there is no ground — the reason the first spawn tests (position
  0,0,0) went no further. With a floor it sets the done flag (pawn +0x8b0), sets up the
  footstep component, and if the entity is ours (+0x4f0) and not awake yet (entity record
  +0x101) sends **`MSG_ENTITY_AWAKE_C2S`** (2002; 0x38d9b74), then 7004.
- **Footstep tables — a crash without them.** `UPSFootStepEffectComponent` (0x3663d30)
  takes the `MAP_LIST` row of the current map and calls `FindRow` on its `SurfaceMapTable`
  (+0xb8) **without a null check**: SIGSEGV at 0x36641c0 (fault address 0x28) about five
  seconds after the spawn. The component's tables are assets the APK does not carry; the
  paths are in the client's name pool: `/Game/GameData/tabledata/Etc/ZoneFootStepSoundMap`
  (row struct `PSTableRowLevelSurfMap`), `.../Etc/SurfaceFootstepEffectTable`
  (`PSTableRowSurfTypeEffect`), `.../FootSound/SurfMapDataTable` (`PSTableRowSurfMapData`).
  `data/tables.json` now generates the three, empty; that is enough (which path feeds which
  property is inferred from names and row structs). Also referenced and missing, harmless
  so far: `Etc/DynamicFogTable`, `Etc/ZONE_SHADER_EFFECT`.
- **Awake.** `MSG_ENTITY_AWAKE_S2C` (2003, reader 0x399a3d8; the reply paired with 2002):
  field 0 int64 entity id. The client sets the entity's server state to 7 (Idle), marks it
  awake and calls the actor's `OnAwakeEntity` (vtable slot 0xb48; local player 0x34f8560),
  which makes the zone state send **`MSG_MAP_LOADING_COMPLETE_C2S`** (1036; 0x38e9acc).
- **Loading complete.** `MSG_MAP_LOADING_COMPLETE_ALL_S2C` (1037, reader 0x39ee588): 0 bool
  (true closes the loading widget whatever the map type), 1 int64 (handed to the player
  controller, virtual 0x5b0 / 0x5b8; we send the server time). The pair 1036 → 1037 is the
  end of the map entry.
- **Zone time.** `MSG_REQUEST_ZONE_TIME_DEBUG_C2S` (7004; sender 0x38d7660) is a real
  request despite the name, answered by `MSG_REQUEST_ZONE_TIME_DEBUG_S2C` (7005, reader
  0x397936c): 0 int64 server time in ms. 0x3add260 turns it into an offset to the local
  clock (singleton at 0x7ec4d30: +0x40 time, +0x60 valid) and asks again while the offset
  moves by 0.15 s or more (twice at most), so each request needs a prompt answer. Until
  the first answer the client has **no zone time** (0x3add74c) and everything timed by it
  waits — first of all the hero's Spawn state (below).
- **A request is not repeated while its reply is pending.** The send helper (0x38d4c30)
  looks up the reply id paired with the request (0x394f8c0) and drops the request if that
  reply is already awaited (list of ids at manager +0x290); otherwise it sends and adds the
  id (0x394f714). Requests we never answer therefore go out once only. Awaited and never
  sent by us at this point: 3405, 3451, 3701, 3756, 4951, 6014.
- **Server-side state** of a character (pawn +0x8a4, `EPSServerState`; setter 0x34cc04c):
  Ready 0, Awake 1, Spawn 2, Dying 3, Death 4, Fall 5, Transit 6, Idle 7, Sprint 8,
  Attack 10, Sequence 11, ZoneMove_Internal 14, ZoneMove_External 15. Besides the awake
  reply, `MSG_ENTITY_STATE_CHANGE_S2C` (2019, notification, reader 0x399efe0, logs "Server
  FSMState %d.") sets it: 0 int64 entity id, 1 int32 state, more fields unread.
- **Why a spawned hero is invisible, and what shows it.** `HideActor(hidden, reason)`
  (virtual 0xc50 → 0x34f3e24) keeps a bit mask of reasons at (pawn +0x4b8) +0x64; the actor
  is hidden while any bit is set. `InitCharacter` always hides with **reason 4**
  (0x34c8960). The client-side Spawn state (`PSSpawnState`, vtable 0x747efa8: Begin
  0x358ad20, Tick 0x358ad88, End 0x358b1d0) clears it in End. Its Tick needs a valid zone
  time and waits until the zone time passes **spawn time + delay** (pawn +0x548, from spawn
  field 27, plus virtual 0xcd0), runs the spawn action (0x358ae94) and, after a second
  timer, finishes (virtual 0xbd8). With field 27 absent the spawn time is 0 and the first
  timer never fires.
- **Scale 0 = no hero.** `SetupAfterAssetLoad` sets the root component's world scale to
  the pawn's virtual 0xa50 (0x351b788): **`HERO_LIST.Scale` × 0.0001** (1.0 when the pawn
  has no row). Our rows had no `Scale`, so the whole actor was scaled to zero: nothing to
  see, and the camera's spring arm (`MySpringArmComponent`, 750 long, 0x359fa14) collapsed
  onto the pawn, giving a first-person-looking view from the hero's centre. The rows now
  carry `Scale` 10000 (and `MOVE_TYPE` `GroundType`).
- **Where it stands (seen on the emulator).** Spider-Man (hero 103) stands on the street at
  the `PlayerStart`, in third person, playing his idle animation; the camera turns with a
  drag. A direction key makes the client send `MSG_MOVE_VELOCITY_C2S` (2057) and
  `MSG_MOVE_STOP_C2S` (2063) — the hero's position in message axes, a unit direction and a
  speed of 100, the placeholder value of our attributes — but the pawn does **not** move:
  its movement mode stays "none" (`CharacterMovement` +0x168 = 0) although
  `SetupAfterAssetLoad` sets walking. Open: what resets it (the client's state machine sits
  in a state with vtable 0x7479a28), whether a move needs an answer, the HUD (none shown),
  and the flat, untextured look of the hero and the low-detail level textures.

## Confirmed — Netmarble SDK (Java, SDK 4.7.2.2)

**Static config** (`res/xml/nmconfiguration.xml`): `gameCode=marvelfr`, `zone=dev`,
`market=googleplay`, `useLog=true`, `httpTimeOutSec=15`. The zone can be overridden at
runtime by the game (`Configuration.setZone`), so the effective zone is not known yet.

**Gateway host** (`PlatformDetails`) is hardcoded per zone and is *not* delivered by GMC2:
`real` → `https://apis.netmarble.com`, `dev` → `https://dev-apis.netmarble.com`,
`alpha` → `https://alpha-apis.netmarble.com`.

**TLS**: `network_security_config.xml` trusts **user-installed CAs** and permits cleartext.
No certificate pinning exists in the SDK's Java networking code. HTTPS interception of the
SDK therefore needs only a user CA — no root. (NMSS anti-tamper is a separate question.)

**1. GMC2 constants** (`GMC2Network.getConstants`)

```
GET {gateway}/gmc2/v4/constants/{serviceCode}/versions/{version}
        ?localeCode=ko_kr&timezone={tz id}&checksum={saved checksum}
Headers: Accept: application/json, GameCode: marvelfr
```
`serviceCode` = `netmarbles`; `version` = SDK major.minor = `4.7`.

```json
{"errorCode": 0, "errorMessage": "...", "resultData": {
   "constants": {"authUrl": "...", "...": "..."},
   "checksum": "...", "geolocation": "US", "clientIp": "...", "geoIp": {"isoCity": "..."}}}
```
`errorCode 10002` = "unchanged, use the saved copy". Empty `resultData` is an error.
`constants` is a flat string map, cached in SharedPreferences. Keys the SDK reads include
`authUrl`, `latencyUrl`, `pushUrl`, `useLogger`, `loggerUrl`, and **`tcpSecureEnabled`**.
The legacy checker requires: attributionUrl, applicationSignUrl, authUrl, consultUrl,
couponUrl, gameInfoUrl, loginUrl, logUrl, marblePopUrl, noticeUrl, pushUrl, reviewInfoUrl,
reviewUrl, webviewUrl, cafeUrl, latencyUrl, columbusPushUrl, eventCalendarUrl.

**2. Sign-in** (`core.SessionNetwork.signIn`) — this is where `GameToken` comes from.

```
GET {gateway}/mobileauth/v2/players/{playerID}/deviceKeys/{deviceKey}/accessToken
        ?nmDeviceKey={androidId}&countryCode=..&adId=..
Headers: Accept, Content-Type: application/json, GameCode
```
`playerID` and `deviceKey` are generated **by the client** (random UUID, uppercase, no dashes)
and stored locally. Response: `resultData.accessToken` (stored as the GameToken),
`resultData.player.{gameRegion, joinedCountryCode}`, optional `resultData.cipherKeyList[]`
of `{cipherType, secretKey, aesInitVec}`. `errorCode 403` shows `errorCause` and kills the
app. Token refresh is `PUT` on the same path with an `AccessToken` header.

**3. Session host lookup** (`core.TCPSessionNetwork.sessionGroup`)

```
GET {gateway}/session/v2/sessionGroup?tls={true|false}
Headers: Accept, PlayerID, AccessToken, GameCode
→ {"errorCode": 0, "resultData": {"ip": "...", "port": 1234}}
```
`/sessions?gameCode=%s&tls=true` (quoted in dev blog #3) is a legacy class the session
manager no longer calls.

**4. TCP session** (`NetmarbleSocket`, `TCPSessionManager`)

- Raw TCP socket. TLS unless the GMC2 constant `tcpSecureEnabled` is `"false"`.
- Framing: **4-byte big-endian length + serialized `BasePacket`**. No WebSocket.
- On connect the client sends `SIGN_IN_REQ` (100) with `serviceCode="session"`. It requires
  `SIGN_IN_RES` (101) with the same `sequence` and `errorCode 0`; `session.sid` becomes the
  session ID. Then periodic `PING_REQ` (200). `proto/session.proto` matches the code.
- Packets with any other `serviceCode` are routed to plug-in channels on the same socket.

## Open

- **The downloaded content — the current blocker.** Two parts of it are missing from the
  APK, and Netmarble's CDN is gone:
  - *Data tables*: `TableManager` and 241 of the 245 registered tables. Solved as far as
    loading goes — generated tables are accepted and take the client to the title level
    (see "Generated tables"). The values still have to be re-authored table by table.
  - *UI blueprints*: all but 56 of the widgets behind the 537 `EPSWidgetID` values,
    including everything from the login screen on. Ways forward: (1) the patch paks of a
    fully patched install (`.../files/UE4Game/Monster/Monster/Update/Install/`, from
    someone's device or emulator backup) — this also brings the real tables and the real
    look; (2) generate stand-in widgets (`tools/widget_package.py`): the base layer works
    and so does the login screen (see "Generated widgets"); each screen is its own job — its
    named children, their widget types, and a layout of ours. Hero creation works and
    hero select opens; next is filling it and entering the world; (3) patch the client to skip the UI — only useful
    for protocol work, not for playing.
  The art (maps, heroes, cutscenes, sound) and the UI *textures* largely are in the APK.
  The two Oodle-compressed samples (`REGION_INFO`, `APP_INCLUDE_TABLE.uasset`) are still
  unread — useful as a cross-check of populated rows, not required.
- The game **API server**: the complete list of `api_server/*` calls is `getserverlist`,
  `findaccountdeleteinfo` (both served), `getaccountinfo?pid=&search_pids=`,
  `checkwhitelistuser?pid=&language_code=`, `countrycodevalidate?pid=&nation=&address=&language_code=`,
  `deleteaccount` / `canceldeleteaccount?pid=&access_token=`, and
  `loginemployeenumber?employee_number=&device_id=&pid=&platform=` (the developer
  "member login", `UPSMemberLoginWindow::ResponseLogin`). The player's own login is not an
  HTTP call: it is `MSG_LOGIN_C2S` on the game socket.
- The game protocol: framing, the full `MessageId` table and the start of a session up
  to the `HeroCreate` level are known and work against the real client (see "Game
  protocol"). Character create (1016/1017) and the automatic select of a returning
  player (1022/1023) work against the real client, and so do map select and map enter
  (1030–1033): the client loads the prologue level. Delete and list are known statically
  only. The hero spawn and the end of the map entry (2017, 2002/2003, 1036/1037,
  7004/7005) work too: the hero is visible in the level (see "After the spawn"). Next in
  line: making him walk (2057 / 2063 and what keeps his movement mode at "none"), the HUD,
  `MSG_SYNC_ZONE_INFO`, `MSG_SYNCHRONIZATION` / `_END` (923–925; the end message starts the
  client's logout watchdog, 0x3aba268). Most field meanings are still open.
- NMSS (`libnmsssa.so`): needs its two rule files to produce the login certificate (see
  "NMSS" below); with them, a re-signed APK and redirected traffic it has not interfered.
- Real values for the CDN config fields (everything served is a placeholder).

Settled since the first revision: `CDNAddress`/`CDNType`/`{version}` (above); the runtime
Netmarble zone is **real** — the SDK talks to `https://apis.netmarble.com` (plus
`mobileapi.netmarble.com` for the crash-report key).

## Netmarble SDK — observed against the real client

- `Session.createSession()` succeeds with the fake GMC2 answer (`errorCode` 0 + `constants`).
- The game then calls `TermsOfService.show()`. That module reads the constants `termsUrl` and
  `agreementUrl` and uses **`resultCode` / `resultMessage`** (not `errorCode`):
  `GET {termsUrl}/game/{gameCode}/terms?country=&locale=` → `resultData.terms[]`;
  `GET|POST {agreementUrl}/agreement/multiple` → `resultData.agreementList[]` of
  `{type, agreementFlag: "Y"|"N"}`. An empty `terms` list means "nothing to accept" and the
  game moves on. With `termsUrl` missing, the game retries `show()` in a tight loop.
- `Session.signIn()` succeeds with the fake `accessToken` answer; the token is then sent as
  the `AccessToken` header (e.g. `POST /push/v4/devices`).
- The SDK looks up many more URL constants (`secureLogUrl`, `forumApiUrl`, `marbleProductUrl`,
  `profilesUrl`, …); `fake_gmc2.py` points them all at itself so their requests show up in the
  log. None has blocked the boot so far.
- **Crash-report SDK = the client's log.** The shipping build writes no UE4 log, but the game
  passes its log lines (`[MONSTER] UPSCDNTitleWidget::PatchStart()`, …) to
  `CrashReporter.leaveBreadcrumb`. The SDK (`net.netmarble.crash.impl.t`) only stores them
  once initialised, which needs
  `GET https://mobileapi.netmarble.com/v2/commonCs/getKey?serviceCode=crashReport&localeCode=..&zone=..&checksum=..`
  to return `{"resCode": 0, ..., "result": [{"key": "API", "value": "1"}]}` (`resCode` 1 =
  error, 2 = unchanged; `result` must be the last key — the SDK cuts its checksum from the
  text after it). Breadcrumbs then land one per file in
  `/data/data/com.netmarble.marvelfr/files/nmscrash/bc_current/` (`bc_last/` after a restart);
  `tools\game-log.ps1` prints them.

### NMSS rule files and the login certificate

At start and again at login NMSS downloads, over plain HTTP, from
`nmss.gcdn.netmarble.com/nmss/2022/android/global/marvelfr/509100011001_20220117/`:
`nmssgt.ssv` (16 bytes) and, once that succeeds, `nmssgt.ssd` (8,008 bytes, magic `NMSS`).
With 404s the login hangs: `nmssNativeGetCertValue` (called on the Android main thread for
`MSG_GET_NMSS_TOKEN_S2C`) blocks on a futex forever and Android shows "isn't responding".
With the two files the certificate callback arrives and the login continues.

Netmarble's NMSS CDN still serves both files. They are Netmarble's, so they are not in this
repository: fetch them yourself into `work/nmss/` (git-ignored) and `fake_gmc2.py` serves
whatever is in that folder (`--nmss-dir`, default `work/nmss`) for any `/nmss/.../<file>`
path. NMSS also posts "Security" log bodies to the web server; they need no answer.

## Corrections to earlier write-ups

- **Dev blog #1/#2, "gameplay rides UE4 replication + Oodle":** the client has a separate
  `[TCP]` layer with `MessageId::MSG_*` packets. The stock NetDriver/Oodle strings are just
  the engine being linked in.
- **Dev blog #2, "no `EncryptionAck` / encryption strings":** they are present (UTF-16).
  They are stock engine strings, so this neither proves nor disproves game-packet encryption;
  the "not encrypted" conclusion is unverified.
- **`server/notes-protocol.md`, "the gcdn host is not a hardcoded string":** it is, in UTF-16.
- **This note, first revision, "`Config_AOS.bin` is plain JSON":** wrong — it is XOR-encoded
  (see the CDN config stage).

## Reproduce

```
work/tools/jadx/bin/jadx -d work/jadx-out --show-bad-code work/apk/classes.dex

python tools/ue4_xrefs.py work/apk/lib/arm64-v8a/libUE4.so index
python tools/ue4_xrefs.py work/apk/lib/arm64-v8a/libUE4.so find  "CDNConfig"
python tools/ue4_xrefs.py work/apk/lib/arm64-v8a/libUE4.so func  "FPSCDNConfig::DownloadCDNConfig"
python tools/ue4_xrefs.py work/apk/lib/arm64-v8a/libUE4.so disasm 0x395e1d0 --pylib work/tools/pylib

python tools/ue4_structs.py work/apk/lib/arm64-v8a/libUE4.so      # -> work/reflection/
python tools/pak_extract.py work/resign/base.apk "TABLEDATA/ETC/" "ZONE_10010301_DLGLOC"
python tools/ue4_classes.py work/apk/lib/arm64-v8a/libUE4.so --show PSUILayer   # -> work/reflection/classes.json
python tools/make_table_pak.py                                    # tables + generated widgets -> work/gen/pakchunk550-Android_ASTC.pak
python tools/ue4_message_ids.py work/apk/lib/arm64-v8a/libUE4.so -o proto/game_message_ids.tsv
python tools/ue4_xrefs.py --pylib work/tools/pylib work/apk/lib/arm64-v8a/libUE4.so disasm 0x397c8c8 > work/dis/login_s2c.txt
python tools/fb_fields.py work/dis/login_s2c.txt                  # FlatBuffer fields a reader touches
python tools/ue4_msg_handlers.py work/apk/lib/arm64-v8a/libUE4.so -o work/message_handlers.tsv
python tools/game_peek.py servers                                # running game (rooted AVD): the server list it built
```
`make_table_pak.py` needs `work/reflection/reflection.json` (from `ue4_structs.py`),
`work/table_names.txt`, `work/pak_aes_key.txt` (from `extract_pak_key.py`) and takes its
rows from `data/tables.json`.
`disasm` needs capstone (`pip install --target work/tools/pylib capstone`).
UTF-16 strings dump: `work/strings/libUE4.utf16.txt`. `work/` is git-ignored — no game files
or decompiled sources belong in the repo.
