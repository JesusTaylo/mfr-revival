#!/usr/bin/env python3
"""
ue4_xrefs.py -- referencias de codigo a cadenas en un libUE4.so (AArch64).

Sin dependencias (ni capstone ni Ghidra). Sirve para responder "que cadenas usa
la funcion que imprime ESTE mensaje de log", que es como se reconstruyen las
rutas y los nombres de campo JSON que el cliente espera.

Como funciona:
  - Las cadenas de Unreal en Android son UTF-16LE y viven en .rodata.
  - El codigo las referencia con el par  ADRP xN, pagina ; ADD xM, xN, #off.
  - .eh_frame_hdr trae la tabla de inicios de funcion -> limites de funcion.

Uso (BIN = ruta a tu libUE4.so; el indice se guarda en --cache):
    python ue4_xrefs.py BIN index
    python ue4_xrefs.py BIN find  "CDNConfig"          # cadenas que contienen el texto
    python ue4_xrefs.py BIN func  "FPSCDNConfig::DownloadCDNConfig"   # cadenas de la(s) funcion(es)
    python ue4_xrefs.py BIN func  0x3a1b2c4            # idem, por direccion de codigo
    python ue4_xrefs.py BIN callers 0x3a1b2c4          # quien llama (BL) a esa funcion
    python ue4_xrefs.py BIN disasm  0x3a1b2c4          # desensamblado anotado (requiere capstone)

No incluye ni redistribuye nada del juego: trabaja sobre TU copia del binario.
"""

import argparse
import bisect
import os
import re
import struct
import sys
from array import array


class Elf:
    def __init__(self, path):
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:4] != b"\x7fELF" or d[4] != 2 or struct.unpack_from("<H", d, 18)[0] != 183:
            sys.exit("no es un ELF AArch64 de 64 bits")
        shoff = struct.unpack_from("<Q", d, 40)[0]
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 58)
        raw = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
        names_off = raw[shstrndx][4]
        self.sections = {}
        for s in raw:
            end = d.index(b"\0", names_off + s[0])
            self.sections[d[names_off + s[0]:end].decode()] = (s[3], s[4], s[5])  # va, off, size

    def sec(self, name):
        return self.sections[name]

    def va_to_off(self, va):
        for sva, off, size in self.sections.values():
            if sva and sva <= va < sva + size:
                return off + (va - sva)
        return None

    def function_starts(self):
        va, off, _size = self.sec(".eh_frame_hdr")
        d = self.data
        version, eh_ptr_enc, count_enc, table_enc = d[off:off + 4]
        if version != 1 or eh_ptr_enc != 0x1B or count_enc != 0x03 or table_enc != 0x3B:
            sys.exit(f"codificacion de .eh_frame_hdr no soportada: {d[off:off + 4].hex()}")
        count = struct.unpack_from("<I", d, off + 8)[0]
        table = struct.unpack_from(f"<{count * 2}i", d, off + 12)
        return [va + table[i] for i in range(0, count * 2, 2)]      # ya viene ordenada

    def string_at(self, va, limit=400):
        """Devuelve (texto, 'utf16'|'ascii') o None."""
        off = self.va_to_off(va)
        if off is None:
            return None
        d = self.data
        chars = []
        p = off
        while p + 1 < len(d) and len(chars) < limit:
            c = d[p] | d[p + 1] << 8
            if not (32 <= c < 127 or c in (9, 10, 13)):
                break
            chars.append(chr(c))
            p += 2
        if len(chars) >= 2 and d[p:p + 2] == b"\0\0":
            return "".join(chars), "utf16"
        m = re.compile(rb"[\x20-\x7e]{3,}").match(d, off, off + limit)
        if m and d[m.end():m.end() + 1] == b"\0":
            return m.group().decode(), "ascii"
        return None


def build_index(elf, cache):
    tva, toff, tsize = elf.sec(".text")
    rva, _roff, rsize = elf.sec(".rodata")
    words = array("I")
    words.frombytes(elf.data[toff:toff + (tsize & ~3)])
    if sys.byteorder != "little":
        words.byteswap()
    n = len(words)
    pcs, targets = array("Q"), array("Q")
    for i in [i for i, w in enumerate(words) if w & 0x9F000000 == 0x90000000]:   # ADRP
        w = words[i]
        reg = w & 31
        imm = ((w >> 5) & 0x7FFFF) << 2 | (w >> 29) & 3
        if imm & 0x100000:
            imm -= 0x200000
        page = ((tva + i * 4) & ~0xFFF) + (imm << 12)
        for j in range(i + 1, min(i + 7, n)):
            x = words[j]
            if x & 0xFFC00000 == 0x91000000 and (x >> 5) & 31 == reg:            # ADD xM, xN, #imm
                target = page + ((x >> 10) & 0xFFF)
                if rva <= target < rva + rsize:
                    pcs.append(tva + j * 4)
                    targets.append(target)
                break
            if x & 0x9F00001F == 0x90000000 | reg:                               # reg pisado por otro ADRP
                break
    os.makedirs(cache, exist_ok=True)
    with open(os.path.join(cache, "xrefs.bin"), "wb") as f:
        f.write(struct.pack("<Q", len(pcs)))
        pcs.tofile(f)
        targets.tofile(f)
    print(f"indexadas {len(pcs)} referencias a .rodata")


def load_index(cache):
    path = os.path.join(cache, "xrefs.bin")
    if not os.path.exists(path):
        sys.exit("falta el indice: ejecuta primero el subcomando 'index'")
    with open(path, "rb") as f:
        (count,) = struct.unpack("<Q", f.read(8))
        pcs, targets = array("Q"), array("Q")
        pcs.fromfile(f, count)
        targets.fromfile(f, count)
    return pcs, targets          # ordenado por pc


def find_strings(elf, text):
    """[(va, cadena)] de las cadenas UTF-16 de .rodata que contienen `text`."""
    rva, roff, rsize = elf.sec(".rodata")
    needle = text.encode("utf-16le")
    d, out, pos = elf.data, [], roff
    while True:
        hit = d.find(needle, pos, roff + rsize)
        if hit < 0:
            return out
        start = hit - ((hit - roff) & 1)        # las cadenas UTF-16 van alineadas a 2
        while start - 2 >= roff and 32 <= (d[start - 2] | d[start - 1] << 8) < 127:
            start -= 2
        va = rva + (start - roff)
        s = elf.string_at(va, 600)
        if s and (va, s[0]) not in out:
            out.append((va, s[0]))
        pos = hit + len(needle)


def func_bounds(starts, pc):
    i = bisect.bisect_right(starts, pc) - 1
    return starts[i], (starts[i + 1] if i + 1 < len(starts) else pc + 0x4000)


def dump_function(elf, pcs, targets, starts, pc):
    lo, hi = func_bounds(starts, pc)
    print(f"\n--- funcion {lo:#x}..{hi:#x} ({(hi - lo) // 4} instr) ---")
    for k in range(bisect.bisect_left(pcs, lo), bisect.bisect_left(pcs, hi)):
        s = elf.string_at(targets[k])
        if s:
            print(f"  {pcs[k]:#010x}  {s[1]:5}  {s[0]!r}")


def cmd_func(elf, cache, arg):
    pcs, targets = load_index(cache)
    starts = elf.function_starts()
    if re.fullmatch(r"0x[0-9a-fA-F]+", arg):
        dump_function(elf, pcs, targets, starts, int(arg, 16))
        return
    by_target = {}
    for k, t in enumerate(targets):
        by_target.setdefault(t, []).append(pcs[k])
    seen = set()
    for va, s in find_strings(elf, arg):
        refs = by_target.get(va, [])
        print(f"\n== {s!r} @ {va:#x}  ({len(refs)} refs)")
        for pc in refs:
            lo = func_bounds(starts, pc)[0]
            if lo not in seen:
                seen.add(lo)
                dump_function(elf, pcs, targets, starts, pc)


def cmd_find(elf, cache, text):
    pcs, targets = load_index(cache)
    starts = elf.function_starts()
    by_target = {}
    for k, t in enumerate(targets):
        by_target.setdefault(t, []).append(pcs[k])
    for va, s in find_strings(elf, text):
        funcs = sorted({func_bounds(starts, pc)[0] for pc in by_target.get(va, [])})
        print(f"{va:#010x}  {s[:150]!r}  <- {', '.join(hex(f) for f in funcs) or 'sin refs directas'}")


def cmd_callers(elf, cache, arg):
    target = int(arg, 16)
    starts = elf.function_starts()
    target = func_bounds(starts, target)[0]
    tva, toff, tsize = elf.sec(".text")
    words = array("I")
    words.frombytes(elf.data[toff:toff + (tsize & ~3)])
    out = set()
    for i, w in enumerate(words):
        if w & 0x7C000000 == 0x14000000:                    # B / BL
            imm = w & 0x3FFFFFF
            if imm & 0x2000000:
                imm -= 0x4000000
            pc = tva + i * 4
            if pc + imm * 4 == target:
                out.add((func_bounds(starts, pc)[0], "BL" if w >> 31 else "B"))
    for f, kind in sorted(out):
        print(f"  {f:#x}  ({kind})")
    print(f"{len(out)} funciones llaman a {target:#x}")


def cmd_disasm(elf, cache, arg):
    """Desensambla la funcion que contiene `arg`, anotando cadenas y destinos de BL."""
    try:
        import capstone
    except ImportError:
        sys.exit("'disasm' necesita capstone (pip install capstone, o --pylib DIR)")
    pcs, targets = load_index(cache)
    strings = dict(zip(pcs, targets))
    starts = elf.function_starts()
    lo, hi = func_bounds(starts, int(arg, 16))
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    off = elf.va_to_off(lo)
    print(f"--- funcion {lo:#x}..{hi:#x} ---")
    for ins in md.disasm(elf.data[off:off + (hi - lo)], lo):
        note = ""
        if ins.address in strings:
            s = elf.string_at(strings[ins.address])
            note = f"   ; {s[0]!r}" if s else f"   ; rodata {strings[ins.address]:#x}"
        elif ins.mnemonic in ("bl", "b") and ins.op_str.startswith("#"):
            dest = int(ins.op_str[1:], 16)
            if not lo <= dest < hi:
                note = f"   ; -> func {func_bounds(starts, dest)[0]:#x}"
        print(f"  {ins.address:#010x}  {ins.mnemonic:7} {ins.op_str}{note}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("binary")
    ap.add_argument("command", choices=["index", "find", "func", "callers", "disasm"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--cache", default=os.path.join("work", "xrefs"))
    ap.add_argument("--pylib", help="carpeta extra de paquetes Python (p.ej. donde esta capstone)")
    a = ap.parse_args()
    if a.pylib:
        sys.path.insert(0, a.pylib)
    elf = Elf(a.binary)
    if a.command == "index":
        build_index(elf, a.cache)
    elif not a.arg:
        ap.error("falta el argumento")
    else:
        {"find": cmd_find, "func": cmd_func, "callers": cmd_callers,
         "disasm": cmd_disasm}[a.command](elf, a.cache, a.arg)


if __name__ == "__main__":
    main()
