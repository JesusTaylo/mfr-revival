# MFR Revival — Marvel Future Revolution server research

An open, honest attempt to study whether **Marvel Future Revolution** (Netmarble, shut down
2023) could ever run again via a fan-made private server. This repo holds the **research,
dev blogs, and any code** produced along the way.

> **Status:** research, **not playable**. Against the local fake servers in this repo the real
> v2.0.3 client boots, logs in, creates and selects a hero, loads the prologue level and shows
> the hero standing in it. He does not walk yet and there is no HUD, combat or quests. This may
> never fully work — but the process is documented so the next person has a head start.

## What we know so far

The game is built on **Unreal Engine 4.25**, and the Android client binary is unpacked and
keeps its reflection data — which makes reverse engineering far more tractable than a fully
custom MMO. Networking splits into two layers:

1. **Platform (HTTPS/REST + a TCP session socket):** CDN config, Netmarble SDK sign-in, patch
   check and the *server list* (backends now dead). All of it is stubbed locally
   ([`server/`](server/)).
2. **Gameplay:** not UE4 replication, as the first dev blogs assumed, but Netmarble's own TCP
   protocol: framed messages with FlatBuffers bodies, 1,032 message ids
   ([`proto/game_message_ids.tsv`](proto/game_message_ids.tsv)). About 30 of them are
   understood and answered so far.

Two things came only from Netmarble's CDN and are gone: the **data tables** and most **UI
blueprints**. The client still holds every table's definition, so the tools here generate
stand-in tables and screens that the client accepts ([`data/`](data/), `tools/make_table_pak.py`);
their real contents have to be re-authored.

Full write-up: [`notes/client-decompile-findings.md`](notes/client-decompile-findings.md) (what
the client does, message by message), [`notes/emulator-testing.md`](notes/emulator-testing.md)
(how to reproduce the run), [`server/README.md`](server/README.md), and the earlier
[`devlog/`](devlog/) and [`notes/technical-findings.md`](notes/technical-findings.md) (kept as
written; corrections to them are listed at the end of the decompile findings).

## Roadmap (milestones, not promises)

- [x] Trace the login → server-list flow and stand up a **fake platform server**
- [x] Get the client past its patch check and table load (generated tables)
- [x] Game protocol transport; login, hero create / select, map select / enter
- [x] Spawn the player's hero: visible in the prologue level, third-person camera
- [ ] Make the hero walk; HUD and on-screen controls
- [ ] Reverse the rest of the game protocol (combat, missions, inventory, other players...)
- [ ] Re-author table contents — or find a **fully patched install** from when the game was
      live (`.../files/UE4Game/Monster/Monster/Update/Install/`), the #1 accelerator
- [ ] Find pre-shutdown **packet captures** (help wanted!)

## Legal

Reverse engineering for interoperability / preservation. **No copyrighted game files** (APK,
`.so`, assets, paks) are hosted here — only original research, notes, and code. Bring your own
legally obtained client.

## Follow / contribute

Dev blogs are posted in [`devlog/`](devlog/). Corrections, ideas, and especially an old
**patched install** or **packet captures** are very welcome — open an issue (please do not
attach game files).
