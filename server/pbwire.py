"""
pbwire.py -- codec minimo del formato de cable de protobuf (solo libreria estandar).

Suficiente para hablar proto/session.proto sin instalar protoc ni dependencias:
varint, campos length-delimited, y recorrido de campos conservando los bytes
originales (para reenviar submensajes sin tener que conocer todos sus campos).
"""

VARINT, FIXED64, LEN, FIXED32 = 0, 1, 2, 5


def enc_varint(n: int) -> bytes:
    if n < 0:                      # int32/int64 negativos van como 64 bits
        n += 1 << 64
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def dec_varint(buf: bytes, pos: int):
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("varint truncado")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint demasiado largo")


def f_varint(num: int, val: int) -> bytes:
    """Campo varint. Omite el valor por defecto (0), como hace proto3."""
    return enc_varint(num << 3 | VARINT) + enc_varint(val) if val else b""


def f_bytes(num: int, data: bytes, keep_empty: bool = False) -> bytes:
    if not data and not keep_empty:
        return b""
    return enc_varint(num << 3 | LEN) + enc_varint(len(data)) + data


def f_str(num: int, s: str) -> bytes:
    return f_bytes(num, s.encode("utf-8"))


def iter_fields(buf: bytes):
    """Genera (numero, wiretype, valor, bytes_crudos_del_campo)."""
    pos = 0
    while pos < len(buf):
        start = pos
        key, pos = dec_varint(buf, pos)
        num, wt = key >> 3, key & 7
        if wt == VARINT:
            val, pos = dec_varint(buf, pos)
        elif wt == LEN:
            ln, pos = dec_varint(buf, pos)
            if pos + ln > len(buf):
                raise ValueError("campo length-delimited truncado")
            val = buf[pos:pos + ln]
            pos += ln
        elif wt == FIXED64:
            val = buf[pos:pos + 8]
            pos += 8
        elif wt == FIXED32:
            val = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"wiretype no soportado: {wt}")
        if pos > len(buf):
            raise ValueError("campo truncado")
        yield num, wt, val, buf[start:pos]


def parse(buf: bytes) -> dict:
    """{numero_de_campo: [valores...]} -- los repetidos quedan en la lista."""
    out = {}
    for num, _wt, val, _raw in iter_fields(buf):
        out.setdefault(num, []).append(val)
    return out


def first(msg: dict, num: int, default=None):
    vals = msg.get(num)
    return vals[-1] if vals else default      # en escalares gana el ultimo


def first_str(msg: dict, num: int, default: str = "") -> str:
    v = first(msg, num)
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else default
