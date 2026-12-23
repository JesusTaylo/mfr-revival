#!/usr/bin/env python3
"""
game_peek.py -- lee memoria del juego en marcha dentro del emulador (adb root).

Sirve para comprobar que ha entendido el cliente (p.ej. cuantos servidores cargo de
getserverlist o cual preselecciono) cuando su log no lo dice.  Solo lee; necesita un
AVD con root (imagen google_apis) y el juego abierto.

Las direcciones son las del libUE4.so propio (la direccion virtual que da el
desensamblado); el script les suma la base donde esta cargado.

    python tools/game_peek.py u64 0x7e5f8f0                 # un valor en una direccion del binario
    python tools/game_peek.py gi 0xfc8 0x120                # volcado de GameInstance+0xfc8, 0x120 bytes
    python tools/game_peek.py servers                       # lista de servidores que cargo el cliente
"""

import argparse
import os
import struct
import subprocess
import sys

PACKAGE = "com.netmarble.marvelfr"
GAME_INSTANCE_GOT = 0x7E5F8F0       # entrada de la GOT que apunta a la variable global UMyGameInstance*
TEXT_SIZE = 0x7372000               # tamano del primer segmento de libUE4.so (para reconocer su mapeo)


def adb(*args, binary=False):
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk")
    out = subprocess.run([os.path.join(sdk, "platform-tools", "adb"), *args], capture_output=True).stdout
    return out if binary else out.decode("utf-8", "replace")


class Game:
    def __init__(self):
        adb("root")
        pids = adb("shell", f"pidof {PACKAGE}").split()
        if not pids:
            sys.exit("el juego no esta abierto")
        self.pid = min(pids, key=int)                       # el proceso principal es el mas antiguo
        self.base = None
        for line in adb("shell", f"cat /proc/{self.pid}/maps").splitlines():
            span = line.split()[0].split("-")
            start, end = int(span[0], 16), int(span[1], 16)
            if "base.apk" in line and end - start == TEXT_SIZE:
                self.base = start
        if self.base is None:
            sys.exit("no encuentro libUE4.so en el mapa de memoria del juego")

    def read(self, addr, size):
        """Bytes en una direccion absoluta del proceso."""
        cmd = f"dd if=/proc/{self.pid}/mem bs=4096 iflag=skip_bytes,count_bytes skip={addr} count={size} 2>/dev/null"
        data = adb("exec-out", cmd, binary=True)
        if len(data) != size:
            raise OSError(f"no se pudo leer {size} bytes en {addr:#x}")
        return data

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def lib(self, vaddr):
        """Direccion absoluta de una direccion virtual de libUE4.so."""
        return self.base + vaddr

    def game_instance(self):
        return self.u64(self.u64(self.lib(GAME_INSTANCE_GOT)))

    def fstring(self, addr):
        """FString en addr: puntero a UTF-16 y numero de caracteres (con el nulo)."""
        data, count = struct.unpack("<Qi", self.read(addr, 12))
        return self.read(data, 2 * (count - 1)).decode("utf-16-le", "replace") if data and 0 < count < 4096 else ""


def dump(data, origin):
    for i in range(0, len(data), 16):
        row = data[i:i + 16]
        words = " ".join(f"{w:08x}" for w in struct.unpack(f"<{len(row) // 4}I", row[:len(row) // 4 * 4]))
        print(f"{origin + i:#07x}  {words}")


def main():
    ap = argparse.ArgumentParser(description="Lee memoria del juego en el emulador")
    ap.add_argument("what", choices=["u64", "gi", "servers"])
    ap.add_argument("args", nargs="*")
    args = ap.parse_args()
    game = Game()
    print(f"pid {game.pid}, libUE4.so en {game.base:#x}")
    if args.what == "u64":
        print(f"{game.u64(game.lib(int(args.args[0], 16))):#x}")
        return
    gi = game.game_instance()
    print(f"GameInstance {gi:#x}")
    if args.what == "gi":
        offset, size = int(args.args[0], 16), int(args.args[1], 16) if len(args.args) > 1 else 0x40
        dump(game.read(gi + offset, size), offset)
        return
    # Lista de servidores (FPSServerListPing en GameInstance+0xfc8): TArray de entradas de 0x68 bytes
    # con puerto en +8, ip (FString) en +0x10, server_id en +0x20 y region en +0x24; +0x110 = servidor preseleccionado (SelectSlot);
    # +0x118 = TArray<int32> de regiones permitidas.
    block = game.read(gi + 0xFC8, 0x130)
    servers, count = struct.unpack_from("<Qi", block, 0)
    regions, region_count = struct.unpack_from("<Qi", block, 0x118)
    print(f"servidores: {count}; preseleccionado (SelectSlot): {struct.unpack_from('<i', block, 0x110)[0]}")
    allowed = struct.unpack(f"<{region_count}i", game.read(regions, 4 * region_count)) if region_count else ()
    print(f"regiones permitidas: {list(allowed)}")
    for i in range(min(count, 32)):
        entry = game.read(servers + 0x68 * i, 0x68)
        server_id, region = struct.unpack_from("<ii", entry, 0x20)
        port = struct.unpack_from("<i", entry, 8)[0]
        print(f"  [{i}] server_id {server_id} region {region} -> {game.fstring(servers + 0x68 * i + 0x10)}:{port}")


if __name__ == "__main__":
    main()
