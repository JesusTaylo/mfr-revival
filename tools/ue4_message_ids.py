#!/usr/bin/env python3
"""Saca la tabla MessageId (numero -> nombre) del protocolo de juego de libUE4.so.

El cliente lleva una funcion `MessageId -> nombre` (v2.0.3: 0x39520bc) que es un `switch`
gigante: cada caso son tres instrucciones (`adrp x0` / `add x0` / `ret`) que devuelven la
cadena ASCII del nombre.  El `switch` usa tablas de saltos en .rodata; aqui se recorren
esas tablas y se lee la cadena de cada caso.  Las direcciones por defecto son las de la
v2.0.3 (versionCode 227389, arm64-v8a); con otra version hay que volver a localizarlas
(la funcion es la unica que referencia las cadenas `MSG_*_C2S` / `MSG_*_S2C`).

    python tools/ue4_message_ids.py work/apk/lib/arm64-v8a/libUE4.so -o work/message_ids.tsv
"""
import argparse
import struct
import sys

# switch de la v2.0.3:  (primer id, numero de ids, va de la tabla, bytes por entrada, va base)
TABLES_203 = [
    (0, 0x2711, 0x1E5EC50, 2, 0x39520F8),
    (0x2EE0, 5, 0x1E63A72, 1, 0x395212C),
]
# casos sueltos comparados uno a uno:  id -> va del bloque
SINGLES_203 = {0x2AF8: 0x3952168, 0x2F45: 0x39521B0, 0x2F46: 0x3952150}


class Elf:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:4] != b"\x7fELF" or d[4] != 2:
            sys.exit("no es un ELF de 64 bits")
        phoff, = struct.unpack_from("<Q", d, 0x20)
        phentsize, phnum = struct.unpack_from("<HH", d, 0x36)
        self.loads = []
        for i in range(phnum):
            p_type, _flags, off, va, _pa, filesz, _memsz, _align = struct.unpack_from(
                "<IIQQQQQQ", d, phoff + i * phentsize)
            if p_type == 1:
                self.loads.append((va, off, filesz))

    def off(self, va):
        for seg_va, seg_off, size in self.loads:
            if seg_va <= va < seg_va + size:
                return seg_off + (va - seg_va)
        raise ValueError(f"direccion fuera del fichero: {va:#x}")

    def u32(self, va):
        return struct.unpack_from("<I", self.data, self.off(va))[0]

    def cstr(self, va):
        o = self.off(va)
        return self.data[o:self.data.index(b"\0", o)].decode("ascii", "replace")


def case_string(elf, va):
    """Cadena que devuelve el bloque `adrp x0, pagina` / `add x0, x0, #imm` en `va`."""
    adrp, add = elf.u32(va), elf.u32(va + 4)
    if adrp & 0x9F00001F != 0x90000000 or add & 0xFFC003FF != 0x91000000:
        return None
    imm = ((adrp >> 5) & 0x7FFFF) << 2 | (adrp >> 29) & 3
    if imm & 0x100000:
        imm -= 0x200000
    return elf.cstr((va & ~0xFFF) + (imm << 12) + ((add >> 10) & 0xFFF))


def message_ids(elf, tables=TABLES_203, singles=SINGLES_203):
    out = {}
    for first, count, table, width, base in tables:
        raw = elf.data[elf.off(table):elf.off(table) + count * width]
        entries = struct.unpack(f"<{count}{'H' if width == 2 else 'B'}", raw)
        for i, entry in enumerate(entries):
            name = case_string(elf, base + entry * 4)
            if name:
                out[first + i] = name
    for ident, va in singles.items():
        name = case_string(elf, va)
        if name:
            out[ident] = name
    # el caso por defecto de la primera tabla devuelve "None": no es un mensaje
    return {i: n for i, n in out.items() if n.startswith("MSG_")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("binary")
    ap.add_argument("-o", "--output", help="fichero .tsv (por defecto, la salida estandar)")
    args = ap.parse_args()
    ids = message_ids(Elf(args.binary))
    lines = ["id\thex\tname"] + [f"{i}\t{i:#06x}\t{ids[i]}" for i in sorted(ids)]
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        c2s = sum(1 for n in ids.values() if n.endswith("_C2S"))
        s2c = sum(1 for n in ids.values() if n.endswith("_S2C"))
        print(f"{len(ids)} mensajes ({c2s} C2S, {s2c} S2C, {len(ids) - c2s - s2c} otros) -> {args.output}")
    else:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
