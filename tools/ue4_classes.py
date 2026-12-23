#!/usr/bin/env python3
"""
ue4_classes.py -- vuelca las clases (UClass) reflejadas en el libUE4.so del
usuario con sus propiedades y los nombres de sus funciones de blueprint.

Sirve para saber que espera cada pantalla del cliente: un widget nativo declara
como propiedades los elementos (paneles, botones, textos) que su Widget
Blueprint debe tener, y el motor los enlaza por nombre.

Uso:
    python tools/ue4_classes.py work/apk/lib/arm64-v8a/libUE4.so
    python tools/ue4_classes.py <libUE4.so> --show PSUILayer PSMainTitleWidget

Salida: work/reflection/classes.json (ignorado por git).

Formato (UE 4.25, UE4CodeGen_Private::FClassParams):
    ClassNoRegisterFunc, ClassConfigNameUTF8, CppClassInfo, DependencySingletonFuncArray,
    FunctionLinkArray, PropertyArray, ImplementedInterfaceArray, NumDependencySingletons(i32),
    NumFunctions(i32), NumProperties(i32), NumImplementedInterfaces(i32), ClassFlags(u32)
El nombre de la clase se saca de la funcion ClassNoRegisterFunc, que pasa a
GetPrivateStaticClass el paquete y el nombre como cadenas UTF-16.

Limitaciones: los bloques se localizan por su forma, asi que alguna clase falta o
sale repetida.  La clase padre se lee del argumento InSuperClassFn que la funcion
StaticClass pasa a GetPrivateStaticClass.  Las propiedades de tipo contenedor
llevan delante sus tipos internos.
"""

import argparse
import json
from pathlib import Path

import ue4_structs as U

ROOT = Path(__file__).resolve().parent.parent
CONFIG_NAMES = {"Engine", "Game", "Input", "Editor", "GameUserSettings"}


def wide_string(elf, addr):
    """Cadena UTF-16 de .rodata si parece un identificador o una ruta /Script/..."""
    off = elf.off(addr)
    if off is None or not elf.is_str(addr):
        return None
    raw, end = elf.data[off:off + 160], 0
    while end < len(raw) - 1 and raw[end:end + 2] != b"\0\0":
        end += 2
    if end < 4:
        return None
    try:
        text = raw[:end].decode("utf-16-le")
    except UnicodeDecodeError:
        return None
    return text if text.isascii() and all(c.isalnum() or c in "_/" for c in text) else None


def main():
    ap = argparse.ArgumentParser(description="Vuelca las clases de UE4 del libUE4.so")
    ap.add_argument("lib", type=Path)
    ap.add_argument("--show", nargs="*", default=[], help="imprimir estas clases")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "work" / "reflection" / "classes.json")
    args = ap.parse_args()
    elf = U.Elf(args.lib)

    names = {}

    def class_name(func):
        """(paquete, nombre) que una funcion StaticClass / _NoRegister pasa a GetPrivateStaticClass."""
        if func not in names:
            found = [w for w in (wide_string(elf, t) for t in elf.adr_targets(func, 48)) if w]
            package = [n for n in found if n.startswith("/Script/")]
            plain = [n for n in found if not n.startswith("/") and n not in CONFIG_NAMES]
            names[func] = (package[0] if package else None, plain[-1] if plain else None)
        return names[func]

    def follow(func):
        """Salta los trampolines (una sola instruccion B) hasta la funcion real."""
        for _ in range(4):
            ins = elf.u32(func)
            if ins >> 26 != 0b000101:
                break
            delta = ins & 0x3FFFFFF
            func += (delta - (1 << 26) if delta >> 25 else delta) * 4
        return func

    def super_func(func):
        """Funcion StaticClass de la clase padre: el argumento de GetPrivateStaticClass
        que se guarda en [sp, #0x20] (InSuperClassFn)."""
        regs = {}
        for pc in range(func, func + 4 * 64, 4):
            ins = elf.u32(pc)
            if ins & 0x9F000000 == 0x90000000:                        # adrp
                imm = ((ins >> 5) & 0x7FFFF) << 2 | (ins >> 29) & 3
                imm -= (1 << 21) if imm >> 20 else 0
                regs[ins & 31] = (pc & ~0xFFF) + (imm << 12)
            elif ins & 0xFFC00000 == 0x91000000:                      # add xd, xn, #imm
                src = regs.get((ins >> 5) & 31)
                if src is not None:
                    regs[ins & 31] = src + ((ins >> 10) & 0xFFF)
                else:
                    regs.pop(ins & 31, None)
            elif ins & 0xFFC003E0 == 0xA90003E0 and (ins >> 15) & 0x7F == 4:   # stp xa, xb, [sp, #0x20]
                return regs.get(ins & 31)
            elif ins & 0xFFC003E0 == 0xF90003E0 and (ins >> 10) & 0xFFF == 4:  # str xa, [sp, #0x20]
                return regs.get(ins & 31)
            elif ins >> 26 == 0b100101:                               # bl: ya no hay mas argumentos
                break
        return None

    def super_name(func):
        parent = super_func(follow(func))
        if parent is None or not elf.is_code(parent):
            return None
        return class_name(follow(parent))[1]

    params = {}                                                       # FClassParams -> (paquete, nombre)
    for base, add in elf.rel.items():
        if not elf.is_code(add):
            continue
        deps, funcs, props, interfaces = (elf.i32(base + o) for o in (0x38, 0x3C, 0x40, 0x44))
        if not (1 <= deps < 40 and 0 <= funcs < 3000 and 0 <= props < 3000 and 0 <= interfaces < 40):
            continue
        if base + 0x18 not in elf.rel or base + 0x10 not in elf.rel:
            continue
        if (props and base + 0x28 not in elf.rel) or (funcs and base + 0x20 not in elf.rel):
            continue
        package, name = class_name(follow(add))                    # puede ser un trampolin
        if name:
            params[base] = (package, name)

    out = []
    for base, (package, name) in sorted(params.items(), key=lambda kv: kv[1][1]):
        deps, funcs, props = (elf.i32(base + o) for o in (0x38, 0x3C, 0x40))
        func_array, prop_array = (elf.ptr(base + o) for o in (0x20, 0x28))
        fields = []
        for i in range(props):
            addr = elf.ptr(prop_array + 8 * i)
            kind = elf.u32(addr + 0x18) & 0x1F
            field = {"name": elf.cstr(elf.ptr(addr)), "type": U.GEN_TYPES.get(kind, f"?{kind:#x}"),
                     "flags": elf.ptr(addr + 0x10)}
            if kind != 0x0C:                                          # los bool no llevan offset
                field["offset"] = elf.i32(addr + 0x24)
                func = elf.ptr(addr + 0x28) if kind in U.WITH_FUNC else 0
                if func and elf.is_code(func):
                    ref = class_name(follow(func))[1]
                    if ref:
                        field["ref"] = ref
            fields.append(field)
        out.append({
            "name": name, "package": package, "super": super_name(elf.ptr(base)),
            "params": f"{base:#x}", "flags": elf.u32(base + 0x48),
            "funcs": [elf.cstr(elf.ptr(func_array + 16 * i + 8)) for i in range(funcs)],
            "props": fields[::-1],                                    # orden de declaracion
        })

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    packages = {}
    for c in out:
        packages[c["package"]] = packages.get(c["package"], 0) + 1
    print(f"{len(out)} clases ({packages.get('/Script/Monster', 0)} de /Script/Monster) -> {args.out}")
    for wanted in args.show:
        for c in (c for c in out if c["name"] == wanted):
            print(f"\nclass {c['name']} : {c['super']}   // {c['package']}, flags {c['flags']:#x}")
            for f in c["props"]:
                where = "  bit" if "offset" not in f else f"{f['offset']:#5x}"
                print(f"    {where}  {f['type']:10s} {f.get('ref', ''):24s} {f['name']}")
            for fn in c["funcs"]:
                print(f"    funcion {fn}")


if __name__ == "__main__":
    main()
