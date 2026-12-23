#!/usr/bin/env python3
"""
pak_list.py -- lista los ficheros que hay dentro de los .pak del cliente.

Los .pak de MFR 2.0.3 son formato UE4 version 9 con el INDICE cifrado (AES-256
ECB); el cliente lleva la clave dentro de libUE4.so (tools/extract_pak_key.py la
saca de la copia del usuario a work/pak_aes_key.txt). Este script solo lee los
indices: nombres, tamanos y en que .pak esta cada fichero. No extrae contenido.

Entrada: el APK del usuario (los .pak estan en assets/main.obb.png, un ZIP sin
comprimir) o una carpeta con ficheros .pak (p.ej. una copia de Update/Install).

Uso:
    python tools/pak_list.py work/resign/base.apk
    python tools/pak_list.py D:/copia/Update/Install -o work/pak_listing_full.tsv

Salida: un TSV (pak, ruta, tamano, tamano_comprimido) y un resumen por pantalla.
Necesita pycryptodome:  pip install --target work/tools/pylib pycryptodome
"""

import argparse
import hashlib
import io
import struct
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBB_ENTRY = "assets/main.obb.png"
PAK_MAGIC = 0x5A6F12E1
FOOTER_V9 = 222      # guid 16, cifrado 1, magic 4, version 4, offset 8, tamano 8,
                     # sha1 20, frozen 1, metodos de compresion 5 x 32


def read_fstring(buf: io.BytesIO) -> str:
    (n,) = struct.unpack("<i", buf.read(4))
    if n == 0:
        return ""
    if n < 0:                                   # UTF-16
        return buf.read(-n * 2).decode("utf-16-le").rstrip("\0")
    return buf.read(n).decode("utf-8", "replace").rstrip("\0")


def read_index(f, size: int, key: bytes, aes):
    """
    Devuelve (punto_de_montaje, entradas). Cada entrada es la tupla
    (ruta, tamano, tamano_comprimido, offset, compresion, bloques, cifrado, tamano_bloque):
    compresion es None o el nombre del metodo ("Zlib", "Oodle"); bloques, la lista de
    (inicio, fin) de cada bloque comprimido, relativos al offset de la entrada.
    """
    f.seek(size - FOOTER_V9)
    foot = f.read(FOOTER_V9)
    methods = [foot[62 + k * 32:94 + k * 32].split(b"\0")[0].decode() for k in range(5)]
    encrypted = foot[16]
    magic, version, idx_off, idx_size = struct.unpack_from("<IIQQ", foot, 17)
    idx_hash, frozen = foot[41:61], foot[61]
    if magic != PAK_MAGIC:
        raise ValueError("no es un .pak version 9 (magic no encontrado)")
    if version != 9 or frozen:
        raise ValueError(f"formato no soportado: version {version}, frozen {frozen}")
    f.seek(idx_off)
    raw = f.read(idx_size)
    if encrypted:
        raw = aes.new(key, aes.MODE_ECB).decrypt(raw)
    if hashlib.sha1(raw).digest() != idx_hash:
        raise ValueError("el SHA-1 del indice no coincide (clave equivocada?)")
    buf = io.BytesIO(raw)
    mount = read_fstring(buf)
    (count,) = struct.unpack("<i", buf.read(4))
    entries = []
    for _ in range(count):
        name = read_fstring(buf)
        offset, csize, usize, method = struct.unpack("<qqqI", buf.read(28))
        buf.read(20)                                        # SHA-1 del fichero
        blocks = []
        if method != 0:
            (n,) = struct.unpack("<i", buf.read(4))
            blocks = [struct.unpack("<qq", buf.read(16)) for _ in range(n)]
        flags, block_size = struct.unpack("<BI", buf.read(5))
        entries.append((name, usize, csize, offset, methods[method - 1] if method else None,
                        blocks, bool(flags & 1), block_size))
    return mount, entries


def iter_paks(source: Path):
    """Genera (nombre, fichero_abierto, tamano) de cada .pak del APK o de la carpeta."""
    if source.is_dir():
        for p in sorted(source.rglob("*.pak")):
            with open(p, "rb") as f:
                yield p.relative_to(source).as_posix(), f, p.stat().st_size
        return
    with zipfile.ZipFile(source) as apk:
        info = apk.getinfo(OBB_ENTRY)
        if info.compress_type != zipfile.ZIP_STORED:
            sys.exit(f"{OBB_ENTRY} esta comprimido; extraelo y pasa la carpeta")
        with apk.open(info) as raw, zipfile.ZipFile(raw) as obb:
            for i in sorted(obb.infolist(), key=lambda i: i.filename):
                if i.filename.endswith(".pak"):
                    with obb.open(i) as f:
                        yield i.filename.split("Content/", 1)[-1], f, i.file_size


def main():
    ap = argparse.ArgumentParser(description="Lista el contenido de los .pak del cliente")
    ap.add_argument("source", type=Path, help="APK del usuario o carpeta con .pak")
    ap.add_argument("--key-file", type=Path, default=ROOT / "work" / "pak_aes_key.txt",
                    help="clave AES en hexadecimal (tools/extract_pak_key.py)")
    ap.add_argument("--pylib", type=Path, default=ROOT / "work" / "tools" / "pylib")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "work" / "pak_listing.tsv")
    args = ap.parse_args()

    sys.path.insert(0, str(args.pylib))
    try:
        from Crypto.Cipher import AES
    except ImportError:
        sys.exit("falta pycryptodome: pip install --target work/tools/pylib pycryptodome")
    if not args.key_file.is_file():
        sys.exit(f"no existe {args.key_file}; ejecuta tools/extract_pak_key.py")
    key = bytes.fromhex(args.key_file.read_text().strip())

    rows, per_pak, failed = [], {}, []
    for name, f, size in iter_paks(args.source):
        try:
            mount, entries = read_index(f, size, key, AES)
        except (ValueError, struct.error) as e:
            failed.append((name, str(e)))
            continue
        per_pak[name] = (mount, len(entries), sum(e[1] for e in entries))
        prefix = mount.replace("../../../", "")
        rows += [(name, prefix + e[0], e[1], e[2]) for e in entries]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as out:
        out.write("pak\tpath\tsize\tcompressed\n")
        for r in rows:
            out.write("\t".join(map(str, r)) + "\n")

    print(f"{len(per_pak)} paks leidos, {len(failed)} con error, {len(rows)} ficheros "
          f"({sum(r[2] for r in rows) / 2**20:.0f} MB sin comprimir) -> {args.out}")
    for name, err in failed:
        print(f"  ERROR {name}: {err}")
    ext = Counter(Path(r[1]).suffix.lower() or "(sin ext)" for r in rows)
    print("por extension:", ", ".join(f"{e} {n}" for e, n in ext.most_common(12)))


if __name__ == "__main__":
    main()
