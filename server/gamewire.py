#!/usr/bin/env python3
"""
gamewire.py -- formato de los paquetes del servidor de juego (TCP, puerto de getserverlist).

Leido del cliente v2.0.3 (envio 0x38d1488, recepcion 0x38d1aec, ver
notes/client-decompile-findings.md, "Game protocol"):

    uint32 BE   longitud = 8 + len(cuerpo)   (todo lo que sigue a este campo)
    uint32 BE   MessageId                    (proto/game_message_ids.tsv)
    bytes       cuerpo: un FlatBuffer (tabla raiz del mensaje)
    uint32 LE   cola: en C2S, contador de envios del cliente (1, 2, 3...)

Sin cifrado ni compresion en esta capa.  Los esquemas FlatBuffers no estan en el cliente
(solo el codigo generado), asi que aqui hay un lector generico -- lista los campos de una
tabla por su posicion en la vtable -- y un constructor pequeno (tablas, subtablas,
cadenas y vectores de tablas).  Los mensajes ya descifrados estan en game_messages.py.

Solo libreria estandar.
"""
import os
import struct

MAX_FRAME = 4 * 1024 * 1024
_IDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "proto",
                         "game_message_ids.tsv")
_names = None


def message_names() -> dict:
    """{id: nombre} de proto/game_message_ids.tsv (vacio si el fichero no esta)."""
    global _names
    if _names is None:
        _names = {}
        try:
            with open(_IDS_FILE, encoding="utf-8") as f:
                next(f)
                for line in f:
                    ident, _hex, name = line.rstrip("\n").split("\t")
                    _names[int(ident)] = name
        except OSError:
            pass
    return _names


def message_name(ident: int) -> str:
    return message_names().get(ident, f"MSG_{ident}?")


def message_id(name: str) -> int:
    for ident, n in message_names().items():
        if n == name:
            return ident
    raise KeyError(name)


# ----------------------------------------------------------------------------- tramas

def pack_frame(ident: int, body: bytes, tail: int = 0) -> bytes:
    return struct.pack(">II", len(body) + 8, ident) + body + struct.pack("<I", tail)


def split_frames(buf: bytearray):
    """Saca de `buf` las tramas completas: [(MessageId, cuerpo, cola)].  Deja el resto."""
    out = []
    while len(buf) >= 12:
        length, ident = struct.unpack_from(">II", buf, 0)
        if length < 8 or length > MAX_FRAME:
            raise ValueError(f"longitud de trama imposible: {length}")
        if len(buf) < length + 4:
            break
        body = bytes(buf[8:length])
        (tail,) = struct.unpack_from("<I", buf, length)
        del buf[:length + 4]
        out.append((ident, body, tail))
    return out


# ----------------------------------------------------------------------------- FlatBuffers

def _string_at(buf: bytes, pos: int):
    if pos < 0 or pos + 4 > len(buf):
        return None
    (n,) = struct.unpack_from("<I", buf, pos)
    end = pos + 4 + n
    if n > 4096 or end >= len(buf) or buf[end] != 0:
        return None
    try:
        text = buf[pos + 4:end].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if all(ch.isprintable() for ch in text) else None


def read_table(buf: bytes, pos: int = None):
    """Campos de una tabla FlatBuffers sin esquema.

    Devuelve [(indice_de_campo, tamano_estimado, valor, posicion)]: `valor` es str si el
    campo es un desplazamiento a una cadena valida, y un entero en otro caso (para un
    desplazamiento a una subtabla o vector, el entero es ese desplazamiento: el destino
    esta en `posicion + valor`, ver table_at / vector_at).  El tamano se estima por el
    hueco hasta el campo siguiente, asi que un campo seguido de relleno puede salir mayor.
    """
    if pos is None:
        (pos,) = struct.unpack_from("<I", buf, 0)
    (soffset,) = struct.unpack_from("<i", buf, pos)
    vtable = pos - soffset
    vsize, tsize = struct.unpack_from("<HH", buf, vtable)
    offsets = struct.unpack_from(f"<{(vsize - 4) // 2}H", buf, vtable + 4)
    present = sorted(o for o in offsets if o)
    fields = []
    for index, off in enumerate(offsets):
        if not off:
            continue
        nxt = min([o for o in present if o > off] + [tsize])
        size = max(1, min(8, nxt - off))
        size = 8 if size >= 8 else 4 if size >= 4 else 2 if size >= 2 else 1
        at = pos + off
        value = int.from_bytes(buf[at:at + size], "little")
        if size >= 4:
            (uoffset,) = struct.unpack_from("<I", buf, at)
            text = _string_at(buf, at + uoffset) if uoffset >= 4 else None   # 0 es un escalar
            if text is not None:
                size, value = 4, text
        fields.append((index, size, value, at))
    return fields


def table_at(buf: bytes, at: int):
    """Campos de la subtabla a la que apunta el desplazamiento guardado en `at`."""
    return read_table(buf, at + struct.unpack_from("<I", buf, at)[0])


def vector_at(buf: bytes, at: int):
    """Posiciones de los elementos (desplazamientos a tablas) del vector apuntado desde `at`."""
    vec = at + struct.unpack_from("<I", buf, at)[0]
    (count,) = struct.unpack_from("<I", buf, vec)
    return [vec + 4 + 4 * i for i in range(count)]


_SCALARS = {"bool": "<B", "u8": "<B", "i8": "<b", "u16": "<H", "i16": "<h",
            "u32": "<I", "i32": "<i", "u64": "<Q", "i64": "<q", "f32": "<f", "f64": "<d"}


def _emit_table(buf: bytearray, fields) -> int:
    """Anade a `buf` una tabla y lo que cuelga de ella; devuelve la posicion de la tabla."""
    buf += bytes(-len(buf) % 4)
    vsize = 4 + 2 * len(fields)
    vpos = len(buf)
    buf += bytes(vsize + (-vsize % 4))
    tpos = len(buf)
    buf += struct.pack("<i", tpos - vpos)
    slots, pending = [], []
    for kind, value in fields:
        if value is None:
            slots.append(0)
            continue
        size = struct.calcsize(_SCALARS[kind]) if kind in _SCALARS else 4
        buf += bytes(-len(buf) % size)
        slots.append(len(buf) - tpos)
        if kind in _SCALARS:
            buf += struct.pack(_SCALARS[kind], value)
        else:
            pending.append((len(buf), kind, value))
            buf += bytes(4)
    buf += bytes(-len(buf) % 4)
    struct.pack_into(f"<HH{len(slots)}H", buf, vpos, vsize, len(buf) - tpos, *slots)
    for slot, kind, value in pending:
        if kind == "str":
            buf += bytes(-len(buf) % 4)
            target = len(buf)
            raw = value.encode("utf-8")
            buf += struct.pack("<I", len(raw)) + raw + b"\0"
        elif kind == "table":
            target = _emit_table(buf, value)
        elif kind == "bytes":                     # vector de uint8
            buf += bytes(-len(buf) % 4)
            target = len(buf)
            buf += struct.pack("<I", len(value)) + bytes(value)
        elif kind == "floats":                    # vector de float32
            buf += bytes(-len(buf) % 4)
            target = len(buf)
            buf += struct.pack(f"<I{len(value)}f", len(value), *value)
        elif kind == "vec":                       # vector de tablas
            buf += bytes(-len(buf) % 4)
            target = len(buf)
            buf += struct.pack("<I", len(value)) + bytes(4 * len(value))
            for i, element in enumerate(value):
                where = target + 4 + 4 * i
                struct.pack_into("<I", buf, where, _emit_table(buf, element) - where)
        else:
            raise ValueError(f"tipo de campo desconocido: {kind}")
        struct.pack_into("<I", buf, slot, target - slot)
    return tpos


def build_table(fields) -> bytes:
    """FlatBuffer cuya tabla raiz es `fields`: [(tipo, valor)] en el orden del esquema.

    tipo: uno de _SCALARS, "str", "table" (valor = otra lista de campos), "vec" (valor =
    lista de listas de campos: vector de tablas), "bytes" (vector de uint8) o "floats" (vector
    de float32).  valor None = campo ausente (el lector vera el valor por defecto)."""
    buf = bytearray(4)
    struct.pack_into("<I", buf, 0, _emit_table(buf, fields))
    return bytes(buf + bytes(-len(buf) % 4))


def describe(ident: int, body: bytes, tail: int = 0) -> str:
    """Texto de una trama para el registro."""
    lines = [f"{message_name(ident)} ({ident}), cuerpo {len(body)} bytes, cola {tail}"]
    try:
        for index, size, value, _at in read_table(body):
            shown = repr(value) if isinstance(value, str) else f"{value} ({value:#x})"
            lines.append(f"    campo {index:<2} [{size}] {shown}")
    except (struct.error, IndexError):
        lines.append("    (el cuerpo no se deja leer como tabla FlatBuffers)")
    return "\n".join(lines)
