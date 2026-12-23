#!/usr/bin/env python3
"""
widget_package.py -- escribe desde cero paquetes cocinados de UE 4.25 con varios
objetos: los Widget Blueprints (pantallas) descritos en data/widgets.json y los objetos
de datos sueltos descritos en data/assets.json (ahora ninguno: ver su _about).

El APK no trae los widgets de login, seleccion de personaje, HUD... (venian del
CDN) y los 56 que si trae estan comprimidos con Oodle, asi que no se pueden
copiar ni retocar.  Lo que se hace aqui es construir un Widget Blueprint cocinado
nuevo, sin graficos ni logica propia, cuya clase hereda de la clase nativa que el
cliente espera y cuyo arbol de widgets tiene los elementos que esa clase busca
por nombre.  No contiene nada del juego: solo nombres de clases y propiedades,
que salen del libUE4.so del usuario.

Formato comprobado contra el APK:
  - cabecera, tabla de nombres, imports y exports: los mismos que escribe
    make_table_pak.py (copiados de un DataTable real);
  - cuerpo de una clase de blueprint y de su objeto por defecto: identico al de
    Blueprint/Character/CameraModifier/PSCameraModifier_CameraShake_BP.uexp, que
    esta sin comprimir (92 bytes): propiedades etiquetadas, GUID, super, hijos,
    propiedades, bytecode, mapa de funciones, flags, ClassWithin, config,
    ClassGeneratedBy, interfaces, dos campos fijos, bCooked, objeto por defecto.
Las dependencias de precarga entre exports siguen las reglas del cargador del
motor (clase y plantilla serializadas antes de crear; outer creado antes de
crear; lo referenciado, creado antes de serializar); no hay muestra sin
comprimir con varios exports con la que compararlas.

    python tools/make_table_pak.py          (incluye los widgets de data/widgets.json)
"""

import re
import struct
import uuid

from make_table_pak import PACKAGE_TAG, fstring, name_hashes

RF_PUBLIC, RF_STANDALONE, RF_TRANSACTIONAL, RF_CDO, RF_ARCHETYPE = 0x1, 0x2, 0x8, 0x10, 0x20

# CLASS_Parsed | ReplicationDataIsSetUp | EditInlineNew | CompiledFromBlueprint |
# DefaultToInstanced | HasInstancedReference: lo que hereda un widget de UUserWidget
# mas lo que marca el compilador de blueprints (la muestra del APK: 0x00840810).
WIDGET_CLASS_FLAGS = 0x00A41810


def split_name(name: str):
    """
    "Hero_103" -> ("Hero", 104), como hace el motor con cualquier nombre que acaba en
    _numero (FName: texto + numero+1).  Un objeto guardado con el nombre entero y numero 0
    se carga, pero nadie lo encuentra despues: quien lo busca por texto pide ("Hero", 104).
    """
    m = re.fullmatch(r"(.+)_(0|[1-9][0-9]{0,9})", name)
    if m and int(m.group(2)) < 0x7FFFFFFF:
        return m.group(1), int(m.group(2)) + 1
    return name, 0


class Package:
    """Un paquete cocinado: imports, exports y sus cuerpos (.uasset + .uexp)."""

    def __init__(self, path: str):
        self.path = path                       # /Game/UMG/.../Nombre
        self.imports = []                      # (paquete de la clase, clase, outer, nombre)
        self.exports = []
        self._import_index = {}

    # ------------------------------------------------------------ imports
    def script_package(self, name: str) -> int:
        return self._import(("/Script/CoreUObject", "Package", 0, name))

    def native_class(self, package: str, name: str) -> int:
        return self._import(("/Script/CoreUObject", "Class", self.script_package(package), name))

    def default_object(self, package: str, cls: str) -> int:
        self.native_class(package, cls)
        return self._import((package, cls, self.script_package(package), "Default__" + cls))

    def _import(self, entry) -> int:
        if entry not in self._import_index:
            self.imports.append(entry)
            self._import_index[entry] = -len(self.imports)
        return self._import_index[entry]

    # ------------------------------------------------------------ exports
    def add(self, name, cls, body, template=0, outer=0, sup=0, flags=RF_TRANSACTIONAL, number=0,
            sbs=(), cbs=(), sbc=None, cbc=None) -> int:
        """
        Anade un export y devuelve su indice (1, 2...).  body(fname) -> bytes.
        sbs/cbs/sbc/cbc: dependencias de precarga (indices de import o export).  Por
        defecto: clase y plantilla serializadas antes de crear; outer creado antes de crear.
        """
        if sbc is None:
            sbc = [i for i in (cls, template, sup) if i]
        if cbc is None:
            cbc = [outer] if outer else []
        if not number:
            name, number = split_name(name)
        self.exports.append(dict(name=name, number=number, cls=cls, sup=sup, template=template,
                                 outer=outer, flags=flags, body=body, sbs=list(sbs), cbs=list(cbs),
                                 sbc=list(sbc), cbc=list(cbc)))
        return len(self.exports)

    # ------------------------------------------------------------ salida
    def build(self, guid: bytes = None):
        names = {self.path, "None"}
        for entry in self.imports:
            names |= {entry[0], entry[1], entry[3]}
        for e in self.exports:
            names.add(e["name"])
            e["body"](lambda n, number=0: names.add(n) or bytes(8))       # primera pasada: nombres
        names = sorted(names)
        index = {n: i for i, n in enumerate(names)}

        def fname(n, number=0):
            return struct.pack("<ii", index[n], number)

        bodies = [e["body"](fname) for e in self.exports]
        uexp = b"".join(bodies) + struct.pack("<I", PACKAGE_TAG)

        name_table = b"".join(fstring(n) + name_hashes(n) for n in names)
        import_table = b"".join(fname(a) + fname(b) + struct.pack("<i", outer) + fname(c)
                                for a, b, outer, c in self.imports)
        preload = []
        for e in self.exports:
            e["first"] = len(preload)
            preload += e["sbs"] + e["cbs"] + e["sbc"] + e["cbc"]

        def export_table(total):
            out, offset = b"", total
            for e, body in zip(self.exports, bodies):
                out += b"".join([
                    struct.pack("<iiii", e["cls"], e["sup"], e["template"], e["outer"]),
                    fname(e["name"], e["number"]), struct.pack("<I", e["flags"]),
                    struct.pack("<qq", len(body), offset),
                    struct.pack("<iii", 0, 0, 0), bytes(16), struct.pack("<I", 0),
                    struct.pack("<ii", 1, 0),                              # no siempre cargado, no es asset
                    struct.pack("<iiiii", e["first"], len(e["sbs"]), len(e["cbs"]),
                                len(e["sbc"]), len(e["cbc"])),
                ])
                offset += len(body)
            return out

        def summary(total, name_off, import_off, export_off, depends_off, registry_off, preload_off):
            engine_version = struct.pack("<HHHIi", 0, 0, 0, 0, 0)
            return b"".join([
                struct.pack("<Iiiiii", PACKAGE_TAG, -7, 0, 0, 0, 0),       # sin version (cocinado)
                struct.pack("<i", total), fstring("None"),
                struct.pack("<I", 0x80000000),                             # PKG_FilterEditorOnly
                struct.pack("<ii", len(names), name_off),
                struct.pack("<ii", 0, 0),                                  # textos recopilables
                struct.pack("<ii", len(self.exports), export_off),
                struct.pack("<ii", len(self.imports), import_off),
                struct.pack("<i", depends_off),
                struct.pack("<iiii", 0, 0, 0, 0),                          # soft refs, searchable, thumbnails
                guid or uuid.uuid4().bytes,
                struct.pack("<iii", 1, len(self.exports), len(names)),     # una generacion
                engine_version, engine_version,
                struct.pack("<Ii", 0, 0),                                  # compresion
                struct.pack("<I", 0),
                struct.pack("<i", 0),                                      # paquetes adicionales
                struct.pack("<i", registry_off),
                struct.pack("<q", total + len(uexp) - 4),                  # inicio de bulk data
                struct.pack("<i", 0),                                      # world tile info
                struct.pack("<i", 0),                                      # chunk ids
                struct.pack("<ii", len(preload), preload_off),
            ])

        name_off = len(summary(0, 0, 0, 0, 0, 0, 0))
        import_off = name_off + len(name_table)
        export_off = import_off + len(import_table)
        depends_off = export_off + len(export_table(0))
        registry_off = depends_off + 4 * len(self.exports)
        preload_off = registry_off + 4
        total = preload_off + 4 * len(preload)
        uasset = (summary(total, name_off, import_off, export_off, depends_off, registry_off, preload_off)
                  + name_table + import_table + export_table(total)
                  + struct.pack("<i", 0) * len(self.exports)               # depends map: vacio por export
                  + struct.pack("<i", 0)                                   # asset registry
                  + struct.pack(f"<{len(preload)}i", *preload))
        assert len(uasset) == total
        return uasset, uexp


# ---------------------------------------------------------------- propiedades etiquetadas
def tag(fname, name, kind, payload, extra=b""):
    return fname(name) + fname(kind) + struct.pack("<ii", len(payload), 0) + extra + b"\0" + payload


def object_prop(fname, name, index):
    return tag(fname, name, "ObjectProperty", struct.pack("<i", index))


def object_array_prop(fname, name, indices):
    return tag(fname, name, "ArrayProperty", struct.pack(f"<i{len(indices)}i", len(indices), *indices),
               extra=fname("ObjectProperty"))


def bool_prop(fname, name, value):
    return fname(name) + fname("BoolProperty") + struct.pack("<iiB", 0, 0, 1 if value else 0) + b"\0"


def int_prop(fname, name, value):
    return tag(fname, name, "IntProperty", struct.pack("<i", value))


def float_prop(fname, name, value):
    return tag(fname, name, "FloatProperty", struct.pack("<f", value))


def struct_prop(fname, name, struct_name, payload):
    return tag(fname, name, "StructProperty", payload, extra=fname(struct_name) + bytes(16))


def name_prop(fname, name, value):
    return tag(fname, name, "NameProperty", fname(value))


def struct_array_prop(fname, name, struct_name, items):
    """TArray de structs: cuantos son, una etiqueta del struct con el tamano de todos, y cada uno."""
    data = b"".join(items)
    return tag(fname, name, "ArrayProperty",
               struct.pack("<i", len(items)) + struct_prop(fname, name, struct_name, data),
               extra=fname("StructProperty"))


def soft_class_prop(fname, name, path):
    """TSoftClassPtr "/Game/Ruta/Asset.Asset_C": como en las tablas, FName con la ruta + subruta vacia."""
    return tag(fname, name, "SoftObjectProperty", fname(path) + struct.pack("<i", 0))


def end_object(fname, guid=True):
    """Fin de las propiedades; los objetos normales llevan despues el 'tiene GUID' (no)."""
    return fname("None") + (struct.pack("<i", 0) if guid else b"")


def class_body(fname, props, super_index, within, config, default_object, flags):
    """UClass::Serialize de una clase de blueprint sin funciones, variables ni bytecode."""
    return b"".join([
        props, end_object(fname),
        struct.pack("<i", super_index),
        struct.pack("<i", 0),                  # hijos (UField)
        struct.pack("<i", 0),                  # propiedades (FField)
        struct.pack("<ii", 0, 0),              # bytecode: tamano en memoria y en disco
        struct.pack("<i", 0),                  # mapa de funciones
        struct.pack("<I", flags),
        struct.pack("<i", within), fname(config),
        struct.pack("<i", 0),                  # ClassGeneratedBy
        struct.pack("<i", 0),                  # interfaces
        struct.pack("<i", 0), fname("None"),   # bDeprecatedForceScriptOrder, nombre de relleno
        struct.pack("<i", 1),                  # bCooked
        struct.pack("<i", default_object),
    ])


# ---------------------------------------------------------------- widgets
def linear_color(fname, name, rgba):
    return struct_prop(fname, name, "LinearColor", struct.pack("<4f", *rgba))


def text_prop(fname, name, text):
    """FText con historial base: flags, tipo 0, namespace vacio, clave y cadena origen."""
    key = uuid.uuid5(uuid.NAMESPACE_URL, text).hex.upper()
    return tag(fname, name, "TextProperty",
               struct.pack("<ib", 0, 0) + fstring("") + fstring(key) + fstring(text))


def enum_prop(fname, name, enum, value):
    return tag(fname, name, "EnumProperty", fname(f"{enum}::{value}"), extra=fname(enum))


def slate_brush(fname, resource, size, draw="Image", margin=0.0):
    """Datos de un FSlateBrush (propiedades etiquetadas; lo que falta queda como en la clase):
    el objeto que se pinta, su tamano en pixeles y, con draw "Box" o "Border", el margen que
    no se estira (fraccion del tamano: un numero o [izq, arriba, der, abajo])."""
    out = struct_prop(fname, "ImageSize", "Vector2D", struct.pack("<ff", *size))
    if draw != "Image":
        sides = margin if isinstance(margin, (list, tuple)) else [margin] * 4
        out += struct_prop(fname, "Margin", "Margin",
                           b"".join(float_prop(fname, side, float(value))
                                    for side, value in zip(("Left", "Top", "Right", "Bottom"), sides))
                           + fname("None"))
        out += tag(fname, "DrawAs", "ByteProperty", fname("ESlateBrushDrawType::" + draw),
                   extra=fname("ESlateBrushDrawType"))
    return out + object_prop(fname, "ResourceObject", resource) + fname("None")


def canvas_slot(fname, box, z_order):
    """Datos de un UCanvasPanelSlot: anclas en fracciones del padre (izq, arriba, der, abajo)."""
    def vec(x, y):
        return struct.pack("<ff", x, y)
    left, top, right, bottom = box
    offsets = b"".join(float_prop(fname, side, 0.0) for side in ("Left", "Top", "Right", "Bottom"))
    anchors = (struct_prop(fname, "Minimum", "Vector2D", vec(left, top))
               + struct_prop(fname, "Maximum", "Vector2D", vec(right, bottom)) + fname("None"))
    layout = (struct_prop(fname, "Offsets", "Margin", offsets + fname("None"))
              + struct_prop(fname, "Anchors", "Anchors", anchors)
              + struct_prop(fname, "Alignment", "Vector2D", vec(0, 0)) + fname("None"))
    return struct_prop(fname, "LayoutData", "AnchorData", layout) + int_prop(fname, "ZOrder", z_order)


UMG = "/Script/UMG"
# Clases del juego que son widgets nativos (no blueprints): paquete y clase de UMG de la que heredan.
GAME_WIDGETS = {"PSButton": "Button", "PSTextBlock": "TextBlock", "PSImage": "Image",
                "PSScrollBox": "PSScrollBox"}
# Que clase de slot crea cada contenedor para sus hijos.
SLOTS = {"CanvasPanel": "CanvasPanelSlot", "Button": "ButtonSlot", "Overlay": "OverlaySlot",
         "WidgetSwitcher": "WidgetSwitcherSlot", "GridPanel": "GridSlot", "ScaleBox": "ScaleBoxSlot",
         "VerticalBox": "VerticalBoxSlot", "HorizontalBox": "HorizontalBoxSlot", "Border": "BorderSlot",
         "SizeBox": "SizeBoxSlot"}


def widget_blueprint(path: str, spec: dict):
    """
    Widget Blueprint cocinado: la clase <Nombre>_C hereda de la clase nativa spec["class"] y su
    arbol es spec["root"].  Cada nodo: name (el motor lo enlaza con la propiedad de la clase
    nativa que se llama igual), type (clase de UMG, clase nativa del juego de GAME_WIDGETS o la
    ruta /Game/... de otro Widget Blueprint), children, y opcionalmente box (fracciones del
    padre: izq, arriba, der, abajo; solo dentro de un CanvasPanel), text, size, color,
    visibility y, en un SizeBox, width / height (tamano fijo en unidades de Slate).
    sprite (en un Image o un Button): ruta /Game/... de un PaperSprite del cliente, que se
    pinta en lugar del recuadro liso; sprite_size = [ancho, alto] del sprite en pixeles;
    draw = "Box" lo estira dejando fijo el borde (margin, fraccion del tamano).  El paquete
    solo lleva la referencia: los pixeles siguen en los atlas del APK del usuario.
    spec["defaults"]: valores del objeto por defecto de la clase, {propiedad: valor}; por
    ahora solo rutas "/Game/..." para propiedades TSoftClassPtr.
    spec["events"]: [[widget, delegado, funcion]]: al crear la pantalla, el delegado de ese
    widget (p. ej. OnClicked de un Button) queda enlazado a esa funcion de la clase nativa.
    Es lo que el editor guarda cuando en el grafo se pone un evento de un widget: un
    UComponentDelegateBinding en DynamicBindingObjects de la clase.
    """
    pkg = Package(path)
    obj = path.rsplit("/", 1)[1]
    native_package = spec.get("package", "/Script/Monster")
    object_class = pkg.native_class("/Script/CoreUObject", "Object")
    bp_class = pkg.native_class(UMG, "WidgetBlueprintGeneratedClass")
    bp_default = pkg.default_object(UMG, "WidgetBlueprintGeneratedClass")
    native = pkg.native_class(native_package, spec["class"])
    native_default = pkg.default_object(native_package, spec["class"])
    tree_class, tree_default = pkg.native_class(UMG, "WidgetTree"), pkg.default_object(UMG, "WidgetTree")

    def class_of(kind):
        """(indice de la clase, indice de su objeto por defecto, clase de UMG de la que deriva)."""
        if kind.startswith("/Game/"):
            name = kind.rsplit("/", 1)[1] + "_C"
            package = pkg._import(("/Script/CoreUObject", "Package", 0, kind))
            return (pkg._import((UMG, "WidgetBlueprintGeneratedClass", package, name)),
                    pkg._import((kind, name, package, "Default__" + name)), "UserWidget")
        package = "/Script/Monster" if kind in GAME_WIDGETS else UMG
        return pkg.native_class(package, kind), pkg.default_object(package, kind), GAME_WIDGETS.get(kind, kind)

    # Aplanar el arbol y fijar de antemano los indices de export (se referencian entre si).
    CLASS, CDO, TREE = 1, 2, 3
    nodes = []

    def walk(node_spec, parent):
        node = dict(spec=node_spec, parent=parent, children=[], slot=0)
        nodes.append(node)
        node["children"] = [walk(child, node) for child in node_spec.get("children", [])]
        return node

    root = walk(spec["root"], None)
    following = TREE + 1
    for node in nodes:
        node["index"], following = following, following + 1
        if node["parent"]:
            node["slot"], following = following, following + 1

    events = spec.get("events", [])
    BINDINGS = following if events else 0          # el ultimo export, para no mover los demas
    declared = {node["spec"]["name"] for node in nodes}
    for widget, _, _ in events:
        if widget not in declared:
            raise SystemExit(f"{path}: events: no hay ningun widget llamado {widget}")

    def class_props(fname):
        out = object_prop(fname, "WidgetTree", TREE) + bool_prop(fname, "bClassRequiresNativeTick", True)
        if events:
            out += object_array_prop(fname, "DynamicBindingObjects", [BINDINGS])
        return out

    pkg.add(obj + "_C", bp_class, template=bp_default, sup=native,
            flags=RF_PUBLIC | RF_STANDALONE | RF_TRANSACTIONAL, cbs=[i for i in (TREE, BINDINGS) if i],
            body=lambda fname: class_body(
                fname, class_props(fname), native, object_class, "Engine", CDO, WIDGET_CLASS_FLAGS))
    def default_body(fname):
        out = b""
        for prop, value in spec.get("defaults", {}).items():
            if not (isinstance(value, str) and value.startswith("/Game/")):
                raise SystemExit(f"{path}: defaults.{prop}: solo se admiten rutas /Game/... (TSoftClassPtr)")
            out += soft_class_prop(fname, prop, value)
        return out + end_object(fname, guid=False)

    pkg.add("Default__" + obj + "_C", CLASS, template=native_default,
            flags=RF_PUBLIC | RF_TRANSACTIONAL | RF_CDO | RF_ARCHETYPE,
            sbc=[CLASS, native_default], body=default_body)
    pkg.add("WidgetTree", tree_class, template=tree_default, outer=CLASS, cbs=[root["index"]],
            body=lambda fname: object_prop(fname, "RootWidget", root["index"]) + end_object(fname))

    slot_numbers = {}
    for node in nodes:
        node_spec = node["spec"]
        cls, default, base = class_of(node_spec["type"])
        node["base"] = base
        if node["children"] and base not in SLOTS:
            raise SystemExit(f"{path}: {node_spec['name']} ({node_spec['type']}) no puede tener hijos")
        sprite = 0
        if "sprite" in node_spec:
            if base not in ("Image", "Button") or "sprite_size" not in node_spec:
                raise SystemExit(f"{path}: {node_spec['name']}: sprite vale en Image y Button, y pide sprite_size")
            sprite_package = pkg._import(("/Script/CoreUObject", "Package", 0, node_spec["sprite"]))
            pkg.native_class("/Script/Paper2D", "PaperSprite")
            sprite = pkg._import(("/Script/Paper2D", "PaperSprite", sprite_package,
                                  node_spec["sprite"].rsplit("/", 1)[1]))

        def widget_body(fname, node=node, node_spec=node_spec, base=base, sprite=sprite):
            out = b""
            if sprite:
                brush = slate_brush(fname, sprite, node_spec["sprite_size"], node_spec.get("draw", "Image"),
                                    node_spec.get("margin", 0.0))
                if base == "Image":
                    out += struct_prop(fname, "Brush", "SlateBrush", brush)
                else:
                    out += struct_prop(fname, "WidgetStyle", "ButtonStyle",
                                       b"".join(struct_prop(fname, state, "SlateBrush", brush)
                                                for state in ("Normal", "Hovered", "Pressed")) + fname("None"))
            if node["slot"]:
                out += object_prop(fname, "Slot", node["slot"])
            if node["children"]:
                out += object_array_prop(fname, "Slots", [child["slot"] for child in node["children"]])
            if "text" in node_spec:
                out += text_prop(fname, "Text", node_spec["text"])
            if "size" in node_spec:
                out += struct_prop(fname, "Font", "SlateFontInfo",
                                   int_prop(fname, "Size", node_spec["size"]) + fname("None"))
            if "color" in node_spec:
                if base == "TextBlock":
                    out += struct_prop(fname, "ColorAndOpacity", "SlateColor",
                                       linear_color(fname, "SpecifiedColor", node_spec["color"]) + fname("None"))
                else:
                    out += linear_color(fname, "BackgroundColor" if base == "Button" else "ColorAndOpacity",
                                        node_spec["color"])
            if "visibility" in node_spec:
                out += enum_prop(fname, "Visibility", "ESlateVisibility", node_spec["visibility"])
            for key, prop in (("width", "WidthOverride"), ("height", "HeightOverride")):
                if key in node_spec:
                    if base != "SizeBox":
                        raise SystemExit(f"{path}: {node_spec['name']}: {key} solo vale en un SizeBox")
                    out += float_prop(fname, prop, float(node_spec[key])) + bool_prop(fname, "bOverride_" + prop, True)
            return out + end_object(fname)

        pkg.add(node_spec["name"], cls, template=default, outer=TREE, body=widget_body,
                cbs=[i for i in [node["slot"]] + [child["slot"] for child in node["children"]] + [sprite] if i])
        if node["parent"]:
            parent = node["parent"]
            slot_kind = SLOTS[parent["base"]]
            slot_numbers[slot_kind] = slot_numbers.get(slot_kind, 0) + 1
            z_order = parent["children"].index(node)

            def slot_body(fname, node=node, parent=parent, slot_kind=slot_kind, z_order=z_order):
                layout = b""
                if slot_kind == "CanvasPanelSlot":
                    layout = canvas_slot(fname, node["spec"].get("box", [0, 0, 1, 1]), z_order)
                return (layout + object_prop(fname, "Parent", parent["index"])
                        + object_prop(fname, "Content", node["index"]) + end_object(fname))

            pkg.add(slot_kind, pkg.native_class(UMG, slot_kind), template=pkg.default_object(UMG, slot_kind),
                    outer=parent["index"], number=slot_numbers[slot_kind],
                    cbs=[parent["index"], node["index"]], body=slot_body)

    if events:
        def bindings_body(fname):
            items = [name_prop(fname, "ComponentPropertyName", widget)
                     + name_prop(fname, "DelegatePropertyName", delegate)
                     + name_prop(fname, "FunctionNameToBind", function) + fname("None")
                     for widget, delegate, function in events]
            return (struct_array_prop(fname, "ComponentDelegateBindings", "BlueprintComponentDelegateBinding", items)
                    + end_object(fname))

        engine = "/Script/Engine"
        index = pkg.add("ComponentDelegateBinding", pkg.native_class(engine, "ComponentDelegateBinding"),
                        template=pkg.default_object(engine, "ComponentDelegateBinding"), outer=CLASS,
                        body=bindings_body)
        assert index == BINDINGS
    return pkg.build()


def data_value(fname, name, value):
    """
    Una propiedad de un objeto de datos segun la forma de su valor en data/assets.json:
      true / false                         BoolProperty
      entero / decimal                     IntProperty / FloatProperty
      "/Game/Ruta/Asset.Asset"             TSoftObjectPtr o TSoftClassPtr
      otro texto                           StrProperty
      {"_struct": "SoftObjectPath", "path": "/Game/..."}     un FSoftObjectPath suelto
      {"_struct": "Nombre", campo: valor, ...}               otro struct, campo a campo
    El tipo tiene que ser el de la propiedad nativa (UE4 descarta las etiquetas que no casan).
    SIN PROBAR con el cliente: solo se ha cargado en el juego un objeto sin propiedades.
    """
    if isinstance(value, bool):
        return bool_prop(fname, name, value)
    if isinstance(value, int):
        return int_prop(fname, name, value)
    if isinstance(value, float):
        return float_prop(fname, name, value)
    if isinstance(value, str):
        if value.startswith("/Game/"):
            return soft_class_prop(fname, name, value)
        return tag(fname, name, "StrProperty", fstring(value) if value else struct.pack("<i", 0))
    if isinstance(value, dict) and value.get("_struct") == "SoftObjectPath":
        return struct_prop(fname, name, "SoftObjectPath", fname(value["path"]) + struct.pack("<i", 0))
    if isinstance(value, dict) and "_struct" in value:
        fields = b"".join(data_value(fname, k, v) for k, v in value.items() if not k.startswith("_"))
        return struct_prop(fname, name, value["_struct"], fields + fname("None"))
    raise SystemExit(f"propiedad {name}: valor {value!r} no admitido (ver data_value)")


def data_asset(path: str, spec: dict):
    """
    Un objeto de datos cocinado (un UObject suelto, como un DataAsset): un solo export de la
    clase nativa spec["class"] con sus valores por defecto.  spec["props"]: {propiedad: valor},
    con las formas de valor de data_value.
    """
    pkg = Package(path)
    package = spec.get("package", "/Script/Monster")
    cls, default = pkg.native_class(package, spec["class"]), pkg.default_object(package, spec["class"])

    def body(fname):
        out = b""
        for prop, value in spec.get("props", {}).items():
            if not prop.startswith("_"):
                out += data_value(fname, prop, value)
        return out + end_object(fname)

    pkg.add(path.rsplit("/", 1)[1], cls, template=default, flags=RF_PUBLIC | RF_STANDALONE, body=body)
    return pkg.build()


def _described(name):
    import json
    from pathlib import Path
    source = Path(__file__).resolve().parent.parent / "data" / name
    return {k: v for k, v in json.loads(source.read_text(encoding="utf-8")).items() if not k.startswith("_")}


def asset_files():
    """[(ruta dentro del pak, datos)] de los objetos de datos descritos en data/assets.json."""
    out = []
    for path, spec in _described("assets.json").items():
        uasset, uexp = data_asset(path, spec)
        base = path.replace("/Game/", "", 1).upper()
        out += [(base + ".UASSET", uasset), (base + ".UEXP", uexp)]
    return out


def specs():
    """Las pantallas descritas en data/widgets.json: {ruta del paquete: descripcion}."""
    return _described("widgets.json")


def files():
    """[(ruta dentro del pak, datos)] de todos los widgets generados."""
    out = []
    for path, spec in specs().items():
        uasset, uexp = widget_blueprint(path, spec)
        base = path.replace("/Game/", "", 1).upper()
        out += [(base + ".UASSET", uasset), (base + ".UEXP", uexp)]
    return out
