#!/usr/bin/env python3
"""
ue4_structs.py -- vuelca la informacion de reflexion de UE4 que lleva dentro el
libUE4.so del usuario: todas las estructuras (UScriptStruct) con sus campos
(nombre, tipo, offset) y todos los enumerados con sus valores.

Sirve para saber que columnas tiene cada tabla de datos del juego: las filas de
las tablas son estructuras de /Script/Monster y el motor necesita su descripcion
para (de)serializarlas, asi que esta en el binario aunque falten las tablas.

Uso:
    python tools/ue4_structs.py work/apk/lib/arm64-v8a/libUE4.so
    python tools/ue4_structs.py <libUE4.so> --package /Script/Monster --match TableRow

Salida (en work/reflection/, ignorado por git):
    structs.txt   legible
    reflection.json   lo mismo, para otras herramientas

Formato (UE 4.25, UE4CodeGen_Private, build sin metadatos de editor):
    FStructParams : OuterFunc, SuperFunc, StructOpsFunc, NameUTF8, SizeOf, AlignOf,
                    PropertyArray, NumProperties(i32), ObjectFlags(u32), StructFlags(u32)
    FEnumParams   : OuterFunc, DisplayNameFunc, NameUTF8, CppTypeUTF8, Enumerators,
                    NumEnumerators(i32), ObjectFlags(u32), EnumFlags(u32), ...
    propiedad     : NameUTF8, RepNotifyFuncUTF8, PropertyFlags(u64), Flags(u32),
                    ObjectFlags(u32), ArrayDim(i32), Offset(i32), [funcion segun tipo]
Los punteros de esos bloques estan a cero en el fichero: su valor real es el
addend de las reubicaciones R_AARCH64_RELATIVE de .rela.dyn.
"""

import argparse
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R_AARCH64_RELATIVE = 1027
OBJECT_FLAGS = 0x45            # RF_Public | RF_Transient | RF_MarkAsNative

GEN_TYPES = {
    0x00: "uint8", 0x01: "int8", 0x02: "int16", 0x03: "int32", 0x04: "int64",
    0x05: "uint16", 0x06: "uint32", 0x07: "uint64", 0x08: "int", 0x09: "uint",
    0x0A: "float", 0x0B: "double", 0x0C: "bool", 0x0D: "SoftClass", 0x0E: "WeakObject",
    0x0F: "LazyObject", 0x10: "SoftObject", 0x11: "Class", 0x12: "Object",
    0x13: "Interface", 0x14: "FName", 0x15: "FString", 0x16: "TArray", 0x17: "TMap",
    0x18: "TSet", 0x19: "struct", 0x1A: "Delegate", 0x1B: "MulticastDelegate",
    0x1C: "SparseMulticastDelegate", 0x1D: "FText", 0x1E: "enum", 0x1F: "FieldPath",
}
# Tipos cuyo bloque lleva un puntero a funcion tras el offset (+0x28).
WITH_FUNC = {0x00, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x19, 0x1A, 0x1B, 0x1C, 0x1E}


class Elf:
    def __init__(self, path: Path):
        self.data = path.read_bytes()
        d = self.data
        shoff, = struct.unpack_from("<Q", d, 0x28)
        entsize, count, strndx = struct.unpack_from("<HHH", d, 0x3A)
        heads = [struct.unpack_from("<IIQQQQ", d, shoff + i * entsize) for i in range(count)]
        names_off = heads[strndx][4]
        self.sections = {}
        self.ranges = []
        for name_off, kind, flags, addr, off, size in heads:
            s = names_off + name_off
            self.sections[d[s:d.index(b"\0", s)].decode()] = (addr, off, size, flags)
            if addr and kind != 8:                                    # SHT_NOBITS (.bss) no tiene datos
                self.ranges.append((addr, addr + size, off))
        self.ranges.sort()
        self.code = [(a, a + s) for a, _o, s, f in self.sections.values() if a and f & 4]
        self.rodata = self.sections[".rodata"][0], sum(self.sections[".rodata"][::2])
        self.rel = {}
        addr, off, size, _ = self.sections[".rela.dyn"]
        for r_off, r_info, r_add in struct.iter_unpack("<QQq", d[off:off + size]):
            if r_info & 0xFFFFFFFF == R_AARCH64_RELATIVE:
                self.rel[r_off] = r_add

    def off(self, vaddr):
        for start, end, file_off in self.ranges:
            if start <= vaddr < end:
                return file_off + vaddr - start
        return None

    def ptr(self, vaddr):
        if vaddr in self.rel:
            return self.rel[vaddr]
        o = self.off(vaddr)
        return struct.unpack_from("<Q", self.data, o)[0] if o is not None else 0

    def u32(self, vaddr):
        o = self.off(vaddr)
        return struct.unpack_from("<I", self.data, o)[0] if o is not None else 0

    def i32(self, vaddr):
        return struct.unpack("<i", struct.pack("<I", self.u32(vaddr)))[0]

    def i64(self, vaddr):
        o = self.off(vaddr)
        return struct.unpack_from("<q", self.data, o)[0]

    def is_code(self, v):
        return any(a <= v < b for a, b in self.code)

    def is_str(self, v):
        return self.rodata[0] <= v < self.rodata[1]

    def cstr(self, vaddr):
        o = self.off(vaddr)
        if o is None:
            return None
        end = self.data.find(b"\0", o, o + 400)
        if end < 0:
            return None
        try:
            return self.data[o:end].decode("utf-8")
        except UnicodeDecodeError:
            return None

    def adr_targets(self, func, count=40):
        """Direcciones que la funcion calcula con ADRP+ADD en sus primeras instrucciones."""
        o = self.off(func)
        if o is None:
            return []
        regs, out = {}, []
        for i in range(count):
            insn, = struct.unpack_from("<I", self.data, o + 4 * i)
            pc = func + 4 * i
            if insn & 0x9F000000 == 0x90000000:                       # ADRP
                imm = ((insn >> 5) & 0x7FFFF) << 2 | (insn >> 29) & 3
                if imm & 0x100000:
                    imm -= 0x200000
                regs[insn & 31] = (pc & ~0xFFF) + (imm << 12)
            elif insn & 0xFF800000 == 0x91000000:                     # ADD Xd, Xn, #imm
                rn = (insn >> 5) & 31
                if rn in regs:
                    imm = (insn >> 10) & 0xFFF
                    if insn >> 22 & 1:
                        imm <<= 12
                    out.append(regs[rn] + imm)
                    regs[insn & 31] = regs[rn] + imm
            elif insn == 0xD65F03C0 and out:                          # RET tras haber calculado algo
                break
        return out


def ident(s):
    return bool(s) and len(s) < 200 and all(c.isalnum() or c in "_:/." for c in s)


def scan(elf: Elf):
    """Localiza los bloques FStructParams / FEnumParams por su forma."""
    structs, enums = {}, {}
    for r, add in elf.rel.items():
        if not elf.is_str(add):
            continue
        base = r - 0x18                                               # FStructParams.NameUTF8
        if (base in elf.rel and elf.is_code(elf.rel[base]) and elf.u32(base + 0x3C) == OBJECT_FLAGS
                and 0 <= elf.i32(base + 0x38) < 4000 and elf.ptr(base + 0x20) < 0x100000
                and elf.ptr(base + 0x28) in (1, 2, 4, 8, 16, 32, 64)
                and (elf.i32(base + 0x38) == 0 or base + 0x30 in elf.rel)):
            name = elf.cstr(add)
            if ident(name):
                structs[base] = name
        base = r - 0x10                                               # FEnumParams.NameUTF8
        if (base in elf.rel and elf.is_code(elf.rel[base]) and elf.u32(base + 0x2C) == OBJECT_FLAGS
                and elf.is_str(elf.ptr(base + 0x18)) and 0 <= elf.i32(base + 0x28) < 20000
                and base + 0x20 in elf.rel and elf.off(elf.rel[base + 0x20]) is not None):
            name = elf.cstr(add)
            if ident(name):
                enums[base] = name
    return structs, enums


def main():
    ap = argparse.ArgumentParser(description="Vuelca estructuras y enumerados de UE4 del libUE4.so")
    ap.add_argument("lib", type=Path)
    ap.add_argument("--package", help="solo este paquete, p.ej. /Script/Monster")
    ap.add_argument("--match", help="solo nombres que contengan este texto (sin distinguir mayusculas)")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "work" / "reflection")
    args = ap.parse_args()

    elf = Elf(args.lib)
    structs, enums = scan(elf)
    params = {**{b: ("struct", n) for b, n in structs.items()}, **{b: ("enum", n) for b, n in enums.items()}}

    func_cache = {}

    def resolve(func):
        """Funcion Z_Construct_... -> nombre de lo que construye (estructura, enumerado o paquete)."""
        if not func:
            return None
        if func not in func_cache:
            found = None
            for target in elf.adr_targets(func):
                if target in params:
                    found = params[target][1]
                    break
                first = elf.ptr(target)                               # FPackageParams.NameUTF8
                if elf.is_str(first):
                    s = elf.cstr(first)
                    if s and s.startswith("/Script/"):
                        found = s
                        break
            func_cache[func] = found
        return func_cache[func]

    def prop(addr):
        gen = elf.u32(addr + 0x18)
        kind = gen & 0x1F
        p = {
            "name": elf.cstr(elf.ptr(addr)),
            "type": GEN_TYPES.get(kind, f"?{kind:#x}"),
            "flags": elf.ptr(addr + 0x10),
            "dim": elf.i32(addr + 0x20),
        }
        if kind == 0x0C:                                              # bool: ElementSize, SizeOfOuter, SetBit
            p["native_bool"] = bool(gen & 0x20)
            p["offset"] = None
        else:
            p["offset"] = elf.i32(addr + 0x24)
            if kind in WITH_FUNC:
                func = elf.ptr(addr + 0x28)
                ref = resolve(func) if elf.is_code(func) else None
                if ref:
                    p["ref"] = ref
                elif func:
                    p["ref_func"] = f"{func:#x}"
        return p

    out_structs = []
    for base, name in sorted(structs.items(), key=lambda kv: kv[1]):
        package = resolve(elf.ptr(base))
        if args.package and package != args.package:
            continue
        if args.match and args.match.lower() not in name.lower():
            continue
        array, count = elf.ptr(base + 0x30), elf.i32(base + 0x38)
        # La lista va en orden inverso al de declaracion, y tras cada contenedor vienen
        # sus tipos internos (TArray/TSet/enum: 1; TMap: clave y valor).
        pending = [elf.ptr(array + 8 * i) for i in range(count)][::-1] if array else []

        def take():
            p = prop(pending.pop())
            inner = {"TArray": 1, "TSet": 1, "enum": 1, "TMap": 2}.get(p["type"], 0)
            if inner:
                p["inner"] = [take() for _ in range(min(inner, len(pending)))]
            return p

        props = []
        while pending:
            props.append(take())
        props.reverse()                                               # orden de declaracion
        out_structs.append({
            "name": name, "package": package, "super": resolve(elf.ptr(base + 0x08)),
            "size": elf.ptr(base + 0x20), "align": elf.ptr(base + 0x28),
            "params": f"{base:#x}", "props": props,
        })

    out_enums = []
    for base, name in sorted(enums.items(), key=lambda kv: kv[1]):
        package = resolve(elf.ptr(base))
        if args.package and package != args.package:
            continue
        if args.match and args.match.lower() not in name.lower():
            continue
        array, count = elf.ptr(base + 0x20), elf.i32(base + 0x28)
        values = [(elf.cstr(elf.ptr(array + 16 * i)), elf.i64(array + 16 * i + 8)) for i in range(count)]
        out_enums.append({"name": name, "package": package, "params": f"{base:#x}", "values": values})

    def type_text(p):
        t = p["type"]
        if "ref" in p:
            t = f"{t} {p['ref']}"
        elif "ref_func" in p:
            t = f"{t} @{p['ref_func']}"
        if p.get("inner"):
            inner = ", ".join(type_text(i) for i in p["inner"])
            t = f"{t} : {inner}" if p["type"] == "enum" else f"{t}<{inner}>"
        return t + (f"[{p['dim']}]" if p["dim"] != 1 else "")

    lines = []
    for s in out_structs:
        sup = f" : {s['super']}" if s["super"] else ""
        lines.append(f"struct {s['name']}{sup}   // {s['package']}, {s['size']} bytes")
        for p in s["props"]:
            where = "  bit" if p["offset"] is None else f"{p['offset']:#5x}"
            lines.append(f"    {where}  {type_text(p):40s} {p['name']}")
        lines.append("")
    for e in out_enums:
        lines.append(f"enum {e['name']}   // {e['package']}, {len(e['values'])} valores")
        lines += [f"    {value:6d}  {label}" for label, value in e["values"]]
        lines.append("")

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "structs.txt").write_text("\n".join(lines), encoding="utf-8")
    (args.out / "reflection.json").write_text(
        json.dumps({"structs": out_structs, "enums": out_enums}, indent=1), encoding="utf-8")
    fields = sum(len(s["props"]) for s in out_structs)
    print(f"{len(out_structs)} estructuras ({fields} campos), {len(out_enums)} enumerados -> {args.out}")


if __name__ == "__main__":
    main()
