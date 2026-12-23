#!/usr/bin/env python3
"""
extract_cdn_key.py -- saca de TU libUE4.so la clave XOR de los ficheros de
configuracion del CDN (Config_AOS.bin / ZoneConfig_AOS.bin).

El cliente no lee esos ficheros como JSON directo: antes hace
    contenido[i] ^= clave[i % 110]
(funcion 0x395ebf4 en v2.0.3, llamada desde FPSCDNConfig::OnDownloadCDNConfigFile
y desde el equivalente de ZoneConfig). La clave son 110 caracteres ASCII que la
funcion copia desde .rodata.

La clave no se guarda en el repositorio: cada quien la extrae de su propio APK.

    python tools/extract_cdn_key.py work/apk/lib/arm64-v8a/libUE4.so
    -> work/cdn_xor_key.txt   (lo lee server/fake_gmc2.py --cdn-key-file)

Sin dependencias. La direccion es la de la version 2.0.3 (227389); para otra
version hay que volver a localizar la funcion (tools/ue4_xrefs.py func
"FPSCDNConfig::OnDownloadCDNConfigFile() success.") y pasar --vaddr.
"""
import argparse
import struct
import sys
from pathlib import Path

KEY_VADDR_2_0_3 = 0x1E63D00
KEY_LEN = 110
PT_LOAD = 1


def read_vaddr(path: Path, vaddr: int, size: int) -> bytes:
    with open(path, "rb") as f:
        eh = f.read(64)
        if eh[:4] != b"\x7fELF" or eh[4] != 2:
            raise SystemExit(f"{path}: no es un ELF de 64 bits")
        (phoff,) = struct.unpack_from("<Q", eh, 32)
        phentsize, phnum = struct.unpack_from("<HH", eh, 54)
        f.seek(phoff)
        ph = f.read(phentsize * phnum)
        for i in range(phnum):
            p_type, _flags, p_off, p_vaddr, _paddr, p_filesz = struct.unpack_from(
                "<IIQQQQ", ph, i * phentsize)
            if p_type == PT_LOAD and p_vaddr <= vaddr and vaddr + size <= p_vaddr + p_filesz:
                f.seek(p_off + vaddr - p_vaddr)
                return f.read(size)
    raise SystemExit(f"la direccion {vaddr:#x} no cae en ningun segmento del fichero")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("libue4", type=Path)
    ap.add_argument("-o", "--out", type=Path,
                    default=Path(__file__).resolve().parent.parent / "work" / "cdn_xor_key.txt")
    ap.add_argument("--vaddr", type=lambda s: int(s, 0), default=KEY_VADDR_2_0_3)
    args = ap.parse_args()

    key = read_vaddr(args.libue4, args.vaddr, KEY_LEN)
    if not all(0x21 <= b < 0x7F for b in key):
        sys.exit("lo leido no parece la clave (se esperan 110 caracteres ASCII imprimibles); "
                 "si no es la version 2.0.3, localiza la direccion y pasa --vaddr")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(key)
    print(f"clave de {len(key)} bytes guardada en {args.out}")


if __name__ == "__main__":
    main()
