#!/usr/bin/env python3
"""
pak_extract.py -- saca ficheros concretos de los .pak del cliente del usuario
para poder estudiarlos (p.ej. las tablas de muestra). Lo extraido va a
work/extract/ (ignorado por git): son ficheros del juego, no van al repositorio.

Uso:
    python tools/pak_extract.py work/resign/base.apk "GAMEDATA/TABLEDATA/REGION_INFO"
    python tools/pak_extract.py work/resign/base.apk "TABLEDATA/ETC/" "LOCALESSENTIAL/EN/"

Cada patron es un texto que debe aparecer en la ruta (sin distinguir mayusculas).
Soporta datos sin comprimir y Zlib, cifrados o no. Los comprimidos con Oodle se
guardan tal cual con la extension .oodle (hace falta un descompresor aparte).
Necesita la clave (tools/extract_pak_key.py) y pycryptodome.
"""

import argparse
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pak_list                                                     # noqa: E402

ROOT = pak_list.ROOT


def entry_header_size(method, blocks) -> int:
    """Tamano de la copia de la cabecera que precede a los datos de cada entrada."""
    return 8 + 8 + 8 + 4 + 20 + ((4 + 16 * len(blocks)) if method else 0) + 1 + 4


def read_entry(f, entry, key, aes):
    """Devuelve (datos, completo). completo=False si quedo sin descomprimir (Oodle)."""
    _name, usize, csize, offset, method, blocks, encrypted, _bs = entry

    def chunk(start, end):
        length = end - start
        padded = (length + 15) & ~15 if encrypted else length
        f.seek(start)
        data = f.read(padded)
        if encrypted:
            data = aes.new(key, aes.MODE_ECB).decrypt(data)
        return data[:length]

    if method is None:
        start = offset + entry_header_size(method, blocks)
        return chunk(start, start + csize)[:usize], True
    parts = [chunk(offset + a, offset + b) for a, b in blocks]
    if method == "Zlib":
        return b"".join(zlib.decompress(p) for p in parts)[:usize], True
    return b"".join(struct.pack("<I", len(p)) + p for p in parts), False


def main():
    ap = argparse.ArgumentParser(description="Extrae ficheros de los .pak del cliente")
    ap.add_argument("source", type=Path, help="APK del usuario o carpeta con .pak")
    ap.add_argument("patterns", nargs="+", help="texto que debe contener la ruta")
    ap.add_argument("--key-file", type=Path, default=ROOT / "work" / "pak_aes_key.txt")
    ap.add_argument("--pylib", type=Path, default=ROOT / "work" / "tools" / "pylib")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "work" / "extract")
    args = ap.parse_args()

    sys.path.insert(0, str(args.pylib))
    from Crypto.Cipher import AES
    key = bytes.fromhex(args.key_file.read_text().strip())
    patterns = [p.upper() for p in args.patterns]

    count = 0
    for pak, f, size in pak_list.iter_paks(args.source):
        mount, entries = pak_list.read_index(f, size, key, AES)
        prefix = mount.replace("../../../", "")
        for e in entries:
            path = prefix + e[0]
            if not any(p in path.upper() for p in patterns):
                continue
            data, complete = read_entry(f, e, key, AES)
            dest = args.out / (path + ("" if complete else ".oodle"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            count += 1
            print(f"{pak.rsplit('/', 1)[-1]:34s} {e[1]:9d} bytes  {e[4] or 'sin comprimir':13s} "
                  f"{'cifrado' if e[6] else 'claro  '}  {path}{'' if complete else '  (SIN DESCOMPRIMIR)'}")
    print(f"{count} ficheros -> {args.out}")


if __name__ == "__main__":
    main()
