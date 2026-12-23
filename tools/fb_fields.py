#!/usr/bin/env python3
"""Lista los campos FlatBuffers que lee una funcion del cliente (codigo generado, arm64).

El lector generado por flatc hace siempre lo mismo para cada campo de una tabla `T`:

    ldrsw x8, [T]            ; soffset
    sub   x8, T, x8          ; vtable
    ldrh  w9, [x8]           ; tamano de la vtable
    cmp   w9, #N+1           ; el campo existe?
    ldrh  w8, [x8, #N]       ; N = 4 + 2 * indice del campo
    ldr   x0, [T, x8]        ; escalar: el ancho de la carga da el tipo
  o bien
    add   x8, T, x8          ; desplazamiento a cadena / tabla / vector
    ldr   w9, [x8]
    add   x1, x8, x9

Este script busca ese patron en la salida de `ue4_xrefs.py disasm` y escribe, por cada
lectura, la direccion, el registro que hace de tabla, el indice del campo y el tipo.
Los bucles sobre vectores que el compilador ha reescrito con desplazamientos (`ldur`)
no siguen el patron y hay que leerlos a mano.

    python tools/ue4_xrefs.py --pylib work/tools/pylib libUE4.so disasm 0x397c8c8 > f.txt
    python tools/fb_fields.py f.txt
"""
import re
import sys

INSN = re.compile(r"^\s*(0x[0-9a-f]+)\s+(\S+)\s*(.*?)\s*(?:;.*)?$")
VT = re.compile(r"^w(\d+), \[x(\d+), #(0x[0-9a-f]+|\d+)\]$")
LOADS = {"ldr": None, "ldrb": "uint8/bool", "ldrh": "uint16", "ldrsw": "int32", "ldrsh": "int16",
         "ldrsb": "int8"}


def scan(lines):
    insns = []
    for line in lines:
        m = INSN.match(line)
        if m:
            insns.append((int(m.group(1), 16), m.group(2), m.group(3)))
    out = []
    for i, (pc, op, args) in enumerate(insns):
        m = VT.match(args) if op == "ldrh" else None
        if not m:
            continue
        reg, voff = m.group(1), int(m.group(3), 0)
        if voff < 4 or voff & 1:
            continue
        kind = table = None
        for pc2, op2, args2 in insns[i + 1:i + 8]:
            idx = rf"[wx]{reg}\b"
            m2 = re.match(rf"^([wx])(\d+), \[x(\d+), {idx}(?:, uxtw)?\]$", args2)
            if op2 in LOADS and m2:
                table = "x" + m2.group(3)
                kind = LOADS[op2] or ("int64" if m2.group(1) == "x" else "int32")
                break
            m2 = re.match(rf"^x\d+, x(\d+), {idx}(?:, uxtw)?$", args2)
            if op2 in ("add", "adds") and m2:
                table, kind = "x" + m2.group(1), "offset"
                break
            if re.match(rf"^[wx]{reg}\b", args2) and op2 not in ("cbz", "cbnz", "cmp", "tbz", "tbnz"):
                break                               # el registro se reutiliza para otra cosa
        if kind:
            out.append((pc, table, (voff - 4) // 2, voff, kind))
    return out


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        rows = scan(f.read().splitlines())
    print("pc          tabla  campo  voff  tipo")
    for pc, table, index, voff, kind in rows:
        print(f"{pc:#010x}  {table:<5}  {index:>5}  {voff:#4x}  {kind}")


if __name__ == "__main__":
    main()
