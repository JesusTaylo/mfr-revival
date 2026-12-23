#!/usr/bin/env python3
"""
make_table_pak.py -- genera tablas de datos VACIAS para el cliente y las mete en
un .pak que el cliente monta al arrancar.

El APK no trae las tablas del juego (venian del CDN). Son DataTable normales de
UE4 cuyas filas son estructuras de /Script/Monster, y el cliente las busca por
nombre en /Game/GameData/tabledata/<NOMBRE>. Este script crea, para cada tabla,
un paquete cocinado (.uasset + .uexp) con cero filas y la estructura de fila
correcta, mas /Game/GameData/tabledata/Etc/TableManager (tambien sin filas).
No contiene ningun dato del juego: solo nombres de tablas y de estructuras, que
salen del libUE4.so del usuario (tools/ue4_structs.py).

El formato del paquete esta copiado de una tabla vacia real del APK
(GameData/ZoneSpecific/Zone_<id>_DlgLoc) y el del .pak, de los .pak del APK
(version 9, indice cifrado con la clave de tools/extract_pak_key.py).

Uso:
    python tools/ue4_structs.py work/apk/lib/arm64-v8a/libUE4.so
    python tools/make_table_pak.py
    adb push work/gen/pakchunk550-Android_ASTC.pak \
        /sdcard/Android/data/com.netmarble.marvelfr/files/UE4Game/Monster/Monster/Update/Install/

El cliente monta Update/Install/pakchunk550-Android_ASTC.pak del dispositivo en
cada arranque si existe (funcion 0x5b117e8).
"""

import argparse
import hashlib
import json
import struct
import sys
import uuid
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_TAG = 0x9E2A83C1
PAK_MAGIC = 0x5A6F12E1
TABLE_DIR = "/Game/GameData/tabledata"
MANAGER = ("Etc/TableManager", "PSIncremetalDataTableMetaTable")
ALREADY_IN_APK = {"REGION_INFO"}          # el APK trae la tabla real: no se pisa

# ---------------------------------------------------------------- hashes de nombres
_CRC_OLD = []
for _i in range(256):
    _c = _i << 24
    for _ in range(8):
        _c = ((_c << 1) ^ 0x04C11DB7 if _c & 0x80000000 else _c << 1) & 0xFFFFFFFF
    _CRC_OLD.append(_c)


def name_hashes(name: str) -> bytes:
    """Los dos uint16 que siguen a cada nombre (el cliente los lee y los ignora)."""
    h = 0
    for ch in name.upper().encode("latin-1"):                # FCrc::Strihash_DEPRECATED
        h = ((h >> 8) & 0x00FFFFFF) ^ _CRC_OLD[(h ^ ch) & 0xFF]
    wide = b"".join(bytes((c, 0, 0, 0)) for c in name.encode("latin-1"))
    return struct.pack("<HH", h & 0xFFFF, zlib.crc32(wide) & 0xFFFF)     # FCrc::StrCrc32


# ---------------------------------------------------------------- paquete DataTable
def fstring(s: str) -> bytes:
    raw = s.encode("latin-1") + b"\0"
    return struct.pack("<i", len(raw)) + raw


SIMPLE = {                                   # tipo de columna -> (propiedad UE4, formato)
    "int32": ("IntProperty", "<i"), "int64": ("Int64Property", "<q"),
    "uint64": ("UInt64Property", "<Q"), "uint32": ("UInt32Property", "<I"),
    "int8": ("Int8Property", "<b"), "uint16": ("UInt16Property", "<H"),
    "float": ("FloatProperty", "<f"),
}


def cell(column: dict, value):
    """
    Una celda como propiedad etiquetada de UE4. Devuelve (nombres que usa, funcion que la
    serializa dado fname()). column es la descripcion del campo de reflection.json.
    """
    kind, name = column["type"], column["name"]

    def tagged(prop_type, payload, fname, extra=b""):
        return (fname(name) + fname(prop_type) + struct.pack("<ii", len(payload), 0)
                + extra + b"\0" + payload)

    if kind in SIMPLE:
        prop_type, fmt = SIMPLE[kind]
        return {name, prop_type}, lambda fname: tagged(prop_type, struct.pack(fmt, value), fname)
    if kind == "FString":
        payload = fstring(value) if value else struct.pack("<i", 0)
        return {name, "StrProperty"}, lambda fname: tagged("StrProperty", payload, fname)
    if kind == "FName":
        return {name, "NameProperty", value}, lambda fname: tagged("NameProperty", fname(value), fname)
    if kind == "bool":                                    # el valor va en la etiqueta
        return {name, "BoolProperty"}, lambda fname: (
            fname(name) + fname("BoolProperty") + struct.pack("<iiB", 0, 0, 1 if value else 0) + b"\0")
    if kind == "enum":
        enum = column["ref"]
        full = f"{enum}::{value}"
        return {name, "EnumProperty", enum, full}, lambda fname: tagged(
            "EnumProperty", fname(full), fname, extra=fname(enum))
    if kind == "struct" and column.get("ref") == "SoftObjectPath":
        # "/Game/Ruta/Asset.Asset": FName con la ruta + subruta vacia (igual que las filas
        # de APP_INCLUDE_TABLE del APK: 12 bytes tras nombre de estructura y GUID a cero)
        return {name, "StructProperty", "SoftObjectPath", value}, lambda fname: tagged(
            "StructProperty", fname(value) + struct.pack("<i", 0), fname,
            extra=fname("SoftObjectPath") + bytes(16))
    if kind == "SoftClass":
        # TSoftClassPtr: misma ruta "/Game/Ruta/Asset.Asset_C"; se etiqueta como SoftObjectProperty
        return {name, "SoftObjectProperty", value}, lambda fname: tagged(
            "SoftObjectProperty", fname(value) + struct.pack("<i", 0), fname)
    if kind == "TArray" and column["inner"][0]["type"] in SIMPLE:
        # TArray de numeros: tipo del elemento en la etiqueta, y despues cuantos son y sus valores
        prop_type, fmt = SIMPLE[column["inner"][0]["type"]]
        payload = struct.pack("<i", len(value)) + b"".join(struct.pack(fmt, v) for v in value)
        return {name, "ArrayProperty", prop_type}, lambda fname: tagged(
            "ArrayProperty", payload, fname, extra=fname(prop_type))
    raise ValueError(f"columna {name}: tipo {kind} todavia no soportado")


def datatable_package(package: str, row_struct: str, struct_package="/Script/Monster",
                      guid: bytes = None, source: int = 0, rows=(), columns=None):
    """
    Devuelve (uasset, uexp) de un DataTable cocinado.
    package: ruta completa, p.ej. /Game/GameData/tabledata/ITEM (el objeto se llama ITEM).
    rows: lista de (nombre de fila, {columna: valor}); columns: {nombre: campo de reflexion}.
    Las columnas que no se dan quedan con el valor por defecto de la estructura.
    """
    obj = package.rsplit("/", 1)[1]
    names = {package, "/Script/CoreUObject", "/Script/Engine", struct_package, "Class",
             "DataTable", "Default__DataTable", row_struct, "None", "ObjectProperty",
             "Package", "RowStruct", "ScriptStruct", obj}
    encoded_rows = []
    for row_name, values in rows:
        cells = []
        for col, value in values.items():
            if col not in columns:
                raise ValueError(f"{obj}: la estructura {row_struct} no tiene la columna {col}")
            used, encode = cell(columns[col], value)
            names |= used
            cells.append(encode)
        names.add(str(row_name))
        encoded_rows.append((str(row_name), cells))
    names = sorted(names)
    idx = {n: i for i, n in enumerate(names)}

    def fname(n):
        return struct.pack("<ii", idx[n], 0)

    # --- .uexp: propiedades del objeto, filas (nombre + propiedades + None) y marca final
    uexp = (fname("RowStruct") + fname("ObjectProperty") + struct.pack("<iiB", 4, 0, 0)
            + struct.pack("<i", -5)                       # import 5: la estructura de fila
            + fname("None") + struct.pack("<i", 0)        # sin GUID de objeto
            + struct.pack("<i", len(encoded_rows))
            + b"".join(fname(row_name) + b"".join(enc(fname) for enc in cells) + fname("None")
                       for row_name, cells in encoded_rows)
            + struct.pack("<I", PACKAGE_TAG))

    name_table = b"".join(fstring(n) + name_hashes(n) for n in names)
    imports = [                                           # paquete de clase, clase, outer, nombre
        ("/Script/CoreUObject", "Class", -3, "DataTable"),                 # -1
        ("/Script/Engine", "DataTable", -3, "Default__DataTable"),         # -2
        ("/Script/CoreUObject", "Package", 0, "/Script/Engine"),           # -3
        ("/Script/CoreUObject", "Package", 0, struct_package),             # -4
        ("/Script/CoreUObject", "ScriptStruct", -4, row_struct),           # -5
    ]
    import_table = b"".join(fname(a) + fname(b) + struct.pack("<i", outer) + fname(c)
                            for a, b, outer, c in imports)

    def summary(total, name_off, import_off, export_off, depends_off, registry_off, preload_off):
        engine_version = struct.pack("<HHHIi", 0, 0, 0, 0, 0)
        return b"".join([
            struct.pack("<Iiiiii", PACKAGE_TAG, -7, 0, 0, 0, 0),       # sin version (cocinado)
            struct.pack("<i", total), fstring("None"),
            struct.pack("<I", 0x80000000),                             # PKG_FilterEditorOnly
            struct.pack("<ii", len(names), name_off),
            struct.pack("<ii", 0, 0),                                  # textos recopilables
            struct.pack("<ii", 1, export_off),
            struct.pack("<ii", len(imports), import_off),
            struct.pack("<i", depends_off),
            struct.pack("<iiii", 0, 0, 0, 0),                          # soft refs, searchable, thumbnails
            guid or uuid.uuid4().bytes,
            struct.pack("<iii", 1, 1, len(names)),                     # una generacion
            engine_version, engine_version,
            struct.pack("<Ii", 0, 0),                                  # compresion
            struct.pack("<I", source),
            struct.pack("<i", 0),                                      # paquetes adicionales
            struct.pack("<i", registry_off),
            struct.pack("<q", total + len(uexp) - 4),                  # inicio de bulk data
            struct.pack("<i", 0),                                      # world tile info
            struct.pack("<i", 0),                                      # chunk ids
            struct.pack("<ii", 3, preload_off),
        ])

    def export(total):
        return b"".join([
            struct.pack("<iiii", -1, 0, -2, 0),                        # clase, super, plantilla, outer
            fname(obj), struct.pack("<I", 0x0B),                       # Public|Standalone|Transactional
            struct.pack("<qq", len(uexp) - 4, total),
            struct.pack("<iii", 0, 0, 0), bytes(16), struct.pack("<I", 0),
            struct.pack("<ii", 1, 1),                                  # no siempre cargado, es asset
            struct.pack("<iiiii", 0, 1, 0, 2, 0),                      # dependencias de precarga
        ])

    name_off = len(summary(0, 0, 0, 0, 0, 0, 0))
    import_off = name_off + len(name_table)
    export_off = import_off + len(import_table)
    depends_off = export_off + len(export(0))
    registry_off = depends_off + 4
    preload_off = registry_off + 4
    total = preload_off + 12
    uasset = (summary(total, name_off, import_off, export_off, depends_off, registry_off, preload_off)
              + name_table + import_table + export(total)
              + struct.pack("<i", 0)                                   # depends map del export
              + struct.pack("<i", 0)                                   # asset registry
              + struct.pack("<iii", -5, -1, -2))                       # precarga: struct, clase, plantilla
    assert len(uasset) == total
    return uasset, uexp


# ---------------------------------------------------------------- .pak version 9
def build_pak(mount: str, files, key: bytes, aes) -> bytes:
    """files: lista de (ruta relativa al punto de montaje, datos). Sin compresion."""
    def entry(offset, data):
        return (struct.pack("<qqqI", offset, len(data), len(data), 0)
                + hashlib.sha1(data).digest() + struct.pack("<BI", 0, 0))

    body, index = b"", fstring(mount) + struct.pack("<i", len(files))
    for path, data in files:
        index += fstring(path) + entry(len(body), data)
        body += entry(0, data) + data
    used = len(index)
    while len(index) % 16:                                # relleno como el de UnrealPak
        index += index[len(index) % used:len(index) % used + 1]
    footer = (bytes(16) + b"\x01" + struct.pack("<IIqq", PAK_MAGIC, 9, len(body), len(index))
              + hashlib.sha1(index).digest() + b"\x00" + bytes(5 * 32))
    return body + aes.new(key, aes.MODE_ECB).encrypt(index) + footer


def table_names(reflection: Path, extra):
    """
    Tablas = valores de EPSTableType (menos MAX) + nombres extra que tengan estructura.
    Devuelve (nombres, nombres sin estructura, {estructura: {columna: campo}}).
    """
    data = json.loads(reflection.read_text(encoding="utf-8"))
    structs = {s["name"]: {p["name"]: p for p in s["props"]}
               for s in data["structs"] if s["package"] == "/Script/Monster"}
    enum = next(e for e in data["enums"] if e["name"] == "EPSTableType")
    names = [label.split("::")[-1] for label, _v in enum["values"]]
    names = [n for n in names if n != "MAX"] + [n for n in extra if n not in names]
    missing = [n for n in names if n not in structs]
    return [n for n in names if n in structs], missing, structs


def main():
    ap = argparse.ArgumentParser(description="Genera tablas vacias y su .pak")
    ap.add_argument("--reflection", type=Path, default=ROOT / "work" / "reflection" / "reflection.json")
    ap.add_argument("--names-file", type=Path, default=ROOT / "work" / "table_names.txt",
                    help="lista opcional de nombres extra (uno por linea)")
    ap.add_argument("--rows", type=Path, default=ROOT / "data" / "tables.json",
                    help="filas escritas por nosotros: {TABLA: {nombre de fila: {COLUMNA: valor}}}")
    ap.add_argument("--skip", nargs="*", default=sorted(ALREADY_IN_APK))
    ap.add_argument("--no-manager", action="store_true", help="no incluir Etc/TableManager")
    ap.add_argument("--no-widgets", action="store_true",
                    help="no incluir los widgets generados por widget_package.py")
    ap.add_argument("--key-file", type=Path, default=ROOT / "work" / "pak_aes_key.txt")
    ap.add_argument("--pylib", type=Path, default=ROOT / "work" / "tools" / "pylib")
    ap.add_argument("-o", "--out", type=Path,
                    default=ROOT / "work" / "gen" / "pakchunk550-Android_ASTC.pak")
    args = ap.parse_args()

    sys.path.insert(0, str(args.pylib))
    from Crypto.Cipher import AES
    key = bytes.fromhex(args.key_file.read_text().strip())

    extra = []
    if args.names_file.is_file():
        extra = [l.strip() for l in args.names_file.read_text(encoding="utf-8").splitlines()
                 if l.strip() and l.strip().upper() == l.strip() and l.strip()[0].isalpha()]
    names, missing, structs = table_names(args.reflection, extra)
    tables = [(n, n) for n in names if n not in args.skip]
    if not args.no_manager:
        tables.append(MANAGER)

    authored = {}
    if args.rows.is_file():
        authored = {k: v for k, v in json.loads(args.rows.read_text(encoding="utf-8")).items()
                    if not k.startswith("_")}
        known = {rel for rel, _s in tables}
        for rel, content in authored.items():             # tablas extra: dicen su estructura
            if rel not in known:
                if content.get("_struct") not in structs:
                    sys.exit(f"{args.rows}: {rel} no es una tabla conocida; indica su "
                             f"estructura de fila con \"_struct\"")
                tables.append((rel, content["_struct"]))

    files, row_count = [], 0
    for rel, row_struct in tables:
        rows = [(name, {c: v for c, v in values.items() if not c.startswith("_")})
                for name, values in authored.get(rel, {}).items() if not name.startswith("_")]
        row_count += len(rows)
        uasset, uexp = datatable_package(f"{TABLE_DIR}/{rel}", row_struct, rows=rows,
                                         columns=structs[row_struct])
        base = f"GAMEDATA/TABLEDATA/{rel}".upper()
        files += [(base + ".UASSET", uasset), (base + ".UEXP", uexp)]

    widgets, assets = [], []
    if not args.no_widgets:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import widget_package                             # widgets generados (capa base de la interfaz)
        widgets = widget_package.files()
        assets = widget_package.asset_files()             # objetos de datos sueltos (data/assets.json)
        files += widgets + assets

    pak = build_pak("../../../MONSTER/CONTENT/", files, key, AES)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(pak)
    print(f"{len(tables)} tablas, {row_count} filas propias en {len(authored)} de ellas, "
          f"{len(widgets) // 2} widgets, {len(assets) // 2} objetos de datos "
          f"({len(files)} ficheros, {len(pak)} bytes) -> {args.out}")
    if missing:
        print("sin estructura de fila (no generadas):", ", ".join(missing))


if __name__ == "__main__":
    main()
