#!/usr/bin/env python3
"""Saca de libUE4.so que funcion lee cada respuesta del servidor de juego.

El cliente registra, en una sola funcion (v2.0.3: 0x393bce4..0x394d0f8), un objeto
manejador por cada pareja peticion/respuesta:

    adrp x8, pagina ; add x8, x8, #off     ; vtable del manejador
    str  x8, [x0]
    mov  w1, #<id S2C>
    mov  w2, #<id C2S>
    bl   Register                          ; v2.0.3: 0x394d0f8

La entrada 3 de esa vtable es la funcion que recibe el FlatBuffer de la respuesta (lo que
hay que leer con `ue4_xrefs.py disasm` + `fb_fields.py` para conocer el mensaje).  Aqui se
recorre la funcion de registro y se resuelve esa entrada con las reubicaciones del ELF.
Los avisos que el servidor envia por su cuenta (MSG_ENTITY_SPAWN_S2C, MSG_PING_S2C...) se
registran en la misma funcion pero en linea, sin llamar a Register: el codigo guarda la
vtable del manejador y despues busca el id en un mapa (`mov w11, #<id S2C>`).  Con
--notifies salen tambien, en un fichero aparte.  Las direcciones por defecto son las de la
v2.0.3 (versionCode 227389, arm64-v8a).

    python tools/ue4_msg_handlers.py work/apk/lib/arm64-v8a/libUE4.so -o work/message_handlers.tsv \
        --notifies work/notify_handlers.tsv
"""
import argparse
import struct
import sys

from ue4_message_ids import Elf, message_ids

REGISTRY_203 = (0x393BCE4, 0x394D0F8)      # funcion de registro: inicio, fin
REGISTER_203 = 0x394D0F8                   # Register(tabla, id S2C, id C2S, manejador)
RECEIVE_SLOT = 3                           # entrada de la vtable que lee la respuesta


def relative_relocs(elf):
    """{direccion: valor} de las reubicaciones R_AARCH64_RELATIVE de .rela.dyn."""
    d = elf.data
    shoff, = struct.unpack_from("<Q", d, 0x28)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3A)
    secs = [struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize) for i in range(shnum)]
    strtab = secs[shstrndx][4]
    out = {}
    for name, _type, _flags, _addr, off, size, *_rest in secs:
        if d[strtab + name:d.index(b"\0", strtab + name)] != b".rela.dyn":
            continue
        for pos in range(off, off + size, 24):
            where, info, addend = struct.unpack_from("<QQq", d, pos)
            if info & 0xFFFFFFFF == 0x403:
                out[where] = addend
    return out


def handlers(elf, registry=REGISTRY_203, register=REGISTER_203):
    """[(id S2C, id C2S, vtable, funcion que lee la respuesta)]."""
    start, end = registry
    relocs = relative_relocs(elf)
    out = []
    for pc in range(start, end, 4):
        w = elf.u32(pc)
        if w >> 26 != 0x25:                                    # BL
            continue
        imm = w & 0x3FFFFFF
        if imm & 0x2000000:
            imm -= 0x4000000
        if pc + imm * 4 != register:
            continue
        s2c = c2s = page = vtable = None
        for back in range(pc - 4, max(start, pc - 60), -4):
            x = elf.u32(back)
            if x & 0xFFE0001F == 0x52800001 and s2c is None:   # mov w1, #imm
                s2c = (x >> 5) & 0xFFFF
            elif x & 0xFFE0001F == 0x52800002 and c2s is None:  # mov w2, #imm
                c2s = (x >> 5) & 0xFFFF
            elif x & 0xFFC003FF == 0x91000108 and vtable is None:   # add x8, x8, #imm
                vtable = (x >> 10) & 0xFFF
            elif x & 0x9F00001F == 0x90000008 and vtable is not None and page is None:  # adrp x8
                rel = ((x >> 5) & 0x7FFFF) << 2 | (x >> 29) & 3
                if rel & 0x100000:
                    rel -= 0x200000
                page = (back & ~0xFFF) + (rel << 12)
                break
        if None in (s2c, c2s, page):
            print(f"aviso: registro sin descifrar en {pc:#x}", file=sys.stderr)
            continue
        table = page + vtable
        out.append((s2c, c2s, table, relocs.get(table + 8 * RECEIVE_SLOT)))
    return out


def notifies(elf, registry=REGISTRY_203):
    """[(id S2C, vtable, funcion que lee el aviso)] de los manejadores registrados en linea."""
    start, end = registry
    relocs = relative_relocs(elf)
    out = {}
    for pc in range(start, end, 4):
        w = elf.u32(pc)
        if w & 0xFFE0001F != 0x5280000B:                       # mov w11, #imm: el id que se busca
            continue
        page = vtable = None
        for back in range(pc - 4, max(start, pc - 84), -4):
            x = elf.u32(back)
            if x & 0xFFC003FF == 0x91000108 and vtable is None:     # add x8, x8, #imm
                vtable = (x >> 10) & 0xFFF
            elif x & 0x9F00001F == 0x90000008 and vtable is not None:   # adrp x8
                rel = ((x >> 5) & 0x7FFFF) << 2 | (x >> 29) & 3
                if rel & 0x100000:
                    rel -= 0x200000
                page = (back & ~0xFFF) + (rel << 12)
                break
        if page is not None:
            out[(w >> 5) & 0xFFFF] = (page + vtable, relocs.get(page + vtable + 8 * RECEIVE_SLOT))
    return [(ident, table, func) for ident, (table, func) in sorted(out.items())]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("binary")
    ap.add_argument("-o", "--output", help="fichero .tsv (por defecto, la salida estandar)")
    ap.add_argument("--notifies", metavar="TSV",
                    help="escribe ademas aqui los avisos (mensajes que el servidor envia por su cuenta)")
    args = ap.parse_args()
    elf = Elf(args.binary)
    names = message_ids(elf)
    rows = sorted(handlers(elf))
    lines = ["s2c_id\ts2c_name\tc2s_id\tc2s_name\tvtable\treceive"]
    for s2c, c2s, table, func in rows:
        lines.append(f"{s2c}\t{names.get(s2c, '?')}\t{c2s}\t{names.get(c2s, '?')}\t{table:#x}\t"
                     + (f"{func:#x}" if func else "?"))
    if args.notifies:
        found = notifies(elf)
        with open(args.notifies, "w", encoding="utf-8", newline="\n") as f:
            f.write("s2c_id\ts2c_name\tvtable\treceive\n")
            for ident, table, func in found:
                f.write(f"{ident}\t{names.get(ident, '?')}\t{table:#x}\t"
                        + (f"{func:#x}" if func else "?") + "\n")
        print(f"{len(found)} avisos -> {args.notifies}")
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        print(f"{len(rows)} parejas peticion/respuesta -> {args.output}")
    else:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
