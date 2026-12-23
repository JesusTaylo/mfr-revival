#!/usr/bin/env python3
"""
extract_pak_key.py -- saca de la copia del usuario de libUE4.so la clave AES-256
con la que el cliente cifra el indice de sus .pak, y la guarda en
work/pak_aes_key.txt (ignorado por git; la clave NO va en el repositorio).

Como la encuentra: la clave son 32 bytes seguidos en .rodata. Se prueba cada
posicion de .data y .rodata como clave contra el primer bloque del indice de un
.pak del APK; la correcta deja a la vista el punto de montaje ("../../../...").
El candidato se confirma descifrando el indice entero y comparando su SHA-1 con
el que guarda el pie del .pak, asi que no hay falsos positivos.

Uso:
    python tools/extract_pak_key.py work/apk/lib/arm64-v8a/libUE4.so work/resign/base.apk
    python tools/extract_pak_key.py libUE4.so juego.apk --vaddr 0x1ABCDEF   (sin busqueda)

Tarda alrededor de un minuto. Necesita pycryptodome:
    pip install --target work/tools/pylib pycryptodome
"""

import argparse
import hashlib
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBB_ENTRY = "assets/main.obb.png"
PAK_MAGIC = 0x5A6F12E1
FOOTER_V9 = 222
MOUNT_PREFIX = b"../../../"


def elf_sections(data: bytes) -> dict:
    """{nombre: (direccion_virtual, offset_en_fichero, tamano)} de un ELF64 little-endian."""
    if data[:4] != b"\x7fELF" or data[4] != 2:
        sys.exit("no es un ELF de 64 bits")
    (shoff,) = struct.unpack_from("<Q", data, 0x28)
    entsize, count, strndx = struct.unpack_from("<HHH", data, 0x3A)
    heads = [struct.unpack_from("<IIQQQQ", data, shoff + i * entsize) for i in range(count)]
    names = heads[strndx]
    out = {}
    for name_off, kind, _flags, addr, off, size in heads:
        start = names[4] + name_off
        name = data[start:data.index(b"\0", start)].decode()
        if kind != 8:                               # SHT_NOBITS (.bss) no esta en el fichero
            out[name] = (addr, off, size)
    return out


def sample_index(apk_path: Path):
    """Indice cifrado (entero) y su SHA-1 esperado, del .pak mas pequeno del APK."""
    with zipfile.ZipFile(apk_path) as apk, apk.open(OBB_ENTRY) as raw, zipfile.ZipFile(raw) as obb:
        paks = [i for i in obb.infolist() if i.filename.endswith(".pak")]
        if not paks:
            sys.exit("el OBB del APK no contiene ficheros .pak")
        info = min(paks, key=lambda i: i.file_size)
        with obb.open(info) as f:
            f.seek(info.file_size - FOOTER_V9)
            foot = f.read(FOOTER_V9)
            magic, version, idx_off, idx_size = struct.unpack_from("<IIQQ", foot, 17)
            if magic != PAK_MAGIC or version != 9:
                sys.exit(f"{info.filename}: no es un .pak version 9")
            if not foot[16]:
                sys.exit(f"{info.filename}: su indice no esta cifrado; no hace falta clave")
            f.seek(idx_off)
            return info.filename, f.read(idx_size), foot[41:61]


def main():
    ap = argparse.ArgumentParser(description="Extrae la clave AES de los .pak del cliente")
    ap.add_argument("lib", type=Path, help="libUE4.so del usuario")
    ap.add_argument("apk", type=Path, help="APK del usuario (para comprobar la clave)")
    ap.add_argument("--vaddr", type=lambda s: int(s, 0), help="direccion ya conocida; salta la busqueda")
    ap.add_argument("--pylib", type=Path, default=ROOT / "work" / "tools" / "pylib")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "work" / "pak_aes_key.txt")
    args = ap.parse_args()

    sys.path.insert(0, str(args.pylib))
    try:
        from Crypto.Cipher import AES
    except ImportError:
        sys.exit("falta pycryptodome: pip install --target work/tools/pylib pycryptodome")

    data = args.lib.read_bytes()
    sections = elf_sections(data)
    pak_name, index, index_sha1 = sample_index(args.apk)
    first = index[:16]
    view = memoryview(data)

    def confirmed(pos: int) -> bool:
        plain = AES.new(view[pos:pos + 32], AES.MODE_ECB).decrypt(index)
        return hashlib.sha1(plain).digest() == index_sha1

    found = None
    if args.vaddr is not None:
        for addr, off, size in sections.values():
            if addr <= args.vaddr < addr + size and confirmed(off + args.vaddr - addr):
                found = (off + args.vaddr - addr, args.vaddr)
    else:
        for name in (".data", ".rodata"):
            addr, off, size = sections[name]
            for pos in range(off, min(off + size, len(data)) - 32):
                if AES.new(view[pos:pos + 32], AES.MODE_ECB).decrypt(first)[4:13] == MOUNT_PREFIX \
                        and confirmed(pos):
                    found = (pos, addr + pos - off)
                    break
            if found:
                break
    if not found:
        sys.exit("clave no encontrada (otra version del cliente, o no esta como 32 bytes seguidos)")

    pos, vaddr = found
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(data[pos:pos + 32].hex() + "\n", encoding="ascii")
    print(f"clave AES-256 en la direccion virtual {vaddr:#x}; comprobada contra el indice de "
          f"{pak_name.rsplit('/', 1)[-1]} (SHA-1 correcto)")
    print(f"guardada en {args.out}")


if __name__ == "__main__":
    main()
