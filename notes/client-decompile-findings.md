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
   then `GET {account}/api_server/findaccountdeleteinfo?pid=`.
8. **`MoveToLoginScene`** → `OpenLevel(<SYSTEM_MAPLIST row "Title">)` →
   `LoadLevelCompleted: mainTitle`. **The client currently stops here with a black screen**:
   `APSHUD::BeginPlay() error ---> MainLayerUI is NULL` — the widget blueprints of the login
   UI are not in the APK either (see "Generated tables: what the client did with them").
9. Not reached yet, order unknown: member login, the Netmarble TCP session (`sessionGroup`),
   and the **game server** (custom TCP protocol).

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

**Where it stops now: the UI blueprints.** After `LoadLevelCompleted: mainTitle` the screen
stays black. `APSHUD::BeginPlay` (0x3bd878c) asks for widget 300 (`Class_UILayer`) through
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
the C++ widget class).

**Emulator note.** The pause caused by Google's `SignInHubActivity` runs
`nmss.app.NmssSa.nmssNativePause` on the main thread; under ARM translation it can take
more than 5 s, and Android then shows "isn't responding", which keeps the focus away from
the game. `ro.hw_timeout_multiplier` avoids it (see `emulator-testing.md`).

### Game protocol: transport, message table, login

Read statically; the client cannot be driven this far yet (no login UI), so none of this
has been exercised against it.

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

**Finding a message's code.** Senders load the id as a constant before the send helper
(0x38d4c30: `id, builder`) — search for `mov wN, #<id>`. Receivers: 0x393bce4 registers one
handler object per reply, `Register(S2C id, C2S id)` (0x394d0f8); the object's vtable slot
3 is the function that reads the FlatBuffer. For `MSG_LOGIN_S2C` that is 0x397c8c8 (vtable
0x74c1730), decoded below. `tools/fb_fields.py` lists the fields a reader function
accesses (table register, field index, type) from its disassembly.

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

The eleven strings come from the login-info singleton, the Netmarble SDK wrapper
(0x3966880) and the platform layer (0x470716c builds a `%s|%s|%s` device description);
which string is which is not mapped yet — the first real connection will show it, since
`server/fake_game.py` now prints every frame's fields.

**`MSG_LOGIN_S2C`** — read by 0x397c8c8 into the `UUserAccount` singleton (pointer at
0x7ec3f90). Positions and types are certain; meanings only where stated.

Root table, 9 fields:

| Field | Type | What the client does with it |
|-------|------|------------------------------|
| 0 | int64 | **server time in milliseconds** — 0x3adc958 stores it and the difference with the local clock |
| 1 | table | the **account** (below). Without it the client clears its account data and skips most of the handler |
| 2 | vector of tables `{0 bool, 1 int64, 2 int32, 3 int64, 4 int64, 5 int64, 6 int64}` | each to 0x3957ac4 (list at account+0x558) |
| 3 | vector of tables, 24 fields | each to 0x3958424 → 0x3958610: the 0x230-byte entries of the list at account+0x538, looked up by field 1 (int32); fields `0 int64, 1 int32, 2 int32, 3 int64, 4 int32, 5 int32, 6 bool, 7 int32, 10 int64, 12 int64, 13 int64, 15 bool, 16 int64, 17 int64, 18 int64, 19 int32, 20 int32, 21 vector, 22 int64, 23 int32` — by shape, the account's heroes |
| 4 | table `{0 int64, 1 int32, 2 vector, 4 int32}` | 0x3958ea4 |
| 5 | table `{0 bool, 1 int64}` | field 0 → flag at account+0x2394. If set and vector 2 is not empty, the client takes the element of vector 2 whose field 1 equals this field 1 and calls 0x38d8f5c(id, that element's field 2, 0), then clears the flag — a "resume where you were" path |
| 6 | table `{0 offset}` | 0x372fe9c (only with an account) |
| 7 | table `{0 int64, 1–4 int32, 6 int64, 7 int64}` | 0x395d298 → 0x395cf78 |
| 8 | vector of tables `{0 int32, 1 int64, 2 int32, 3 offset, 5 int64, 6 int64}` | each to 0x376afb0 |

Account table (root field 1), 27 fields; 7, 9, 10 and 16 are not read by the handler:

| Field | Type | What the client does with it |
|-------|------|------------------------------|
| 0 | string | converted and dropped |
| 1 | int64 | **account id** — account+0x108; also formatted as `%llu` and handed to the analytics/crash layer as the user id |
| 2 | string | stored next to the id (account+0x110) |
| 3, 4 | int64, int32 | account+0x1d0 / +0x1d8, read only when field 19 ≠ 0 |
| 5, 6 | int64, int32 | account+0x3690 / +0x3698 |
| 8 | table `{0 int32, 1 int64}` | 0x395b844 |
| 11, 12 | offsets | passed together to 0x395ce28 |
| 13, 14, 15, 17, 18 | int64, string, int64, bool, int64 | the account's **alliance** block (14 is its name; the parser knows `ALLIANCE_NEWBIE_MAIN_NAME`) |
| 19 | int32 | account+0x2390 |
| 20, 26 | offsets | passed together to 0x372f6d8 |
| 21 | int64 | **total play time** (`UUserAccount::SetTotalPlayTime %llu`) |
| 22, 23 | int32, int64 | 0x3856568 |
| 24 | vector of tables `{0 int32, 1 int32}` | each to 0x3858cac |
| 25 | vector of tables `{0 uint8, 1 int64, 2 int64}` | each to 0x37327ec |

`server/game_messages.py` builds a minimal reply from this (time, account id and name,
empty lists) and `fake_game.py --login-reply <account id>` sends it. Whether the client
accepts it, and what it sends next (most likely `MSG_CHARACTER_LIST_C2S` or straight to
hero creation), is untested.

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
    including everything from the login screen on. Not solvable by generating data. Ways
    forward, best first: (1) the patch paks of a fully patched install
    (`.../files/UE4Game/Monster/Monster/Update/Install/`, from someone's device or emulator
    backup) — this also brings the real tables; (2) re-author the widgets in a UE 4.25
    project that declares the same C++ widget classes (names and properties are in the
    reflection dump) and cook them — a large job per screen; (3) patch the client to skip
    the UI — only useful for protocol work, not for playing.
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
- The game protocol: framing and the full `MessageId` table are known (see "Game
  protocol"), and so are the shapes of `MSG_LOGIN_C2S` and `MSG_LOGIN_S2C` — field
  positions and types, with most meanings still open (which login string is which; what
  the hero entry's 24 fields are). Next in line: the character create / list / select
  messages (1016–1023) and `MSG_SYNC_ZONE_INFO`. This is the bulk of the remaining work,
  and it can only be tested once the client has a UI.
- NMSS (`libnmsssa.so`): it keeps requesting `nmssgt.ssv` and gets a 404; with a re-signed APK
  and redirected traffic it has not interfered up to the table load. Later stages unknown.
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
python tools/make_table_pak.py                                    # -> work/gen/pakchunk550-Android_ASTC.pak
python tools/ue4_message_ids.py work/apk/lib/arm64-v8a/libUE4.so -o proto/game_message_ids.tsv
python tools/ue4_xrefs.py --pylib work/tools/pylib work/apk/lib/arm64-v8a/libUE4.so disasm 0x397c8c8 > work/dis/login_s2c.txt
python tools/fb_fields.py work/dis/login_s2c.txt                  # FlatBuffer fields a reader touches
```
`make_table_pak.py` needs `work/reflection/reflection.json` (from `ue4_structs.py`),
`work/table_names.txt`, `work/pak_aes_key.txt` (from `extract_pak_key.py`) and takes its
rows from `data/tables.json`.
`disasm` needs capstone (`pip install --target work/tools/pylib capstone`).
UTF-16 strings dump: `work/strings/libUE4.utf16.txt`. `work/` is git-ignored — no game files
or decompiled sources belong in the repo.
