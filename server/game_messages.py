#!/usr/bin/env python3
"""
game_messages.py -- mensajes del servidor de juego cuya forma ya se conoce.

Los esquemas FlatBuffers no estan en el cliente; lo que hay aqui sale de leer el codigo
que construye o lee cada mensaje (notes/client-decompile-findings.md, "Game protocol").
De cada campo se sabe la posicion y el tipo; el significado, solo donde se indica.
El cliente real ya pasa el login (pantalla de login generada): MSG_GET_NMSS_TOKEN,
MSG_ACCOUNT_LIST y MSG_LOGIN estan probados con el; tras el login carga el nivel
HeroCreate y pide MSG_SERVER_TIME y MSG_SHOP_RESET_TIME_INFO.  Lo demas sigue sin probar
contra el salvo donde se diga.

Las listas son [(tipo, valor)] para gamewire.build_table; un campo que el cliente no lee
o cuyo valor no se conoce va como None (ausente).
"""
import time

import gamewire

MSG_ACCOUNT_LIST_C2S = 904          # tras el certificado NMSS; cuerpo: dos cadenas
MSG_ACCOUNT_LIST_S2C = 905
MSG_LOGIN_C2S = 1001
MSG_LOGIN_S2C = 1002
MSG_PING_C2S = 1006                 # contestacion del cliente a MSG_PING_S2C; no se responde
MSG_PING_S2C = 1007
MSG_SERVER_TIME_C2S = 1008          # lo primero tras el login; cuerpo: tabla vacia
MSG_SERVER_TIME_S2C = 1009
MSG_CHARACTER_CREATE_C2S = 1016
MSG_CHARACTER_CREATE_S2C = 1017
MSG_CHARACTER_DELETE_C2S = 1018
MSG_CHARACTER_DELETE_S2C = 1019
MSG_CHARACTER_LIST_S2C = 1021       # no se ha encontrado quien envie la peticion (1020)
MSG_CHARACTER_SELECT_C2S = 1022
MSG_CHARACTER_SELECT_S2C = 1023
MSG_MAP_SELECT_C2S = 1030           # lo siguiente que envia el cliente tras elegir personaje
MSG_MAP_SELECT_S2C = 1031
MSG_MAP_ENTER_C2S = 1032
MSG_MAP_ENTER_S2C = 1033
MSG_MAP_LOADING_COMPLETE_C2S = 1036
MSG_MAP_LOADING_COMPLETE_ALL_S2C = 1037
MSG_ENTITY_AWAKE_C2S = 2002         # el cliente lo envia cuando su heroe ha cargado y pisa suelo
MSG_ENTITY_AWAKE_S2C = 2003
MSG_ENTITY_SPAWN_S2C = 2017         # aviso: el servidor lo envia por su cuenta

ENTITY_PC = 1                       # tipo de entidad de un heroe de jugador (0xb tambien lo es)
# Atributos de una entidad (campo 18 de MSG_ENTITY_SPAWN_S2C): {clave: valor}.  Para NUESTRO
# heroe el cliente busca varias claves sin mirar si estan (0x20, 0x24, 0x28, 0x2c, 0x21, 0x22,
# 0xe, 0xf, 0x34...: 0x399d8b8 en adelante) y se cae si falta alguna, asi que van todas.  No
# se sabe aun que es cada una; 1, 0x43, 0x44 y 0x50 tienen trato aparte en el cliente.
PLACEHOLDER_STATS = tuple((key, 1 if key == 1 else 100) for key in range(1, 128))
MSG_SHOP_RESET_TIME_INFO_C2S = 3711  # tambien tras el login; cuerpo: tabla vacia
MSG_SHOP_RESET_TIME_INFO_S2C = 3712
MSG_UPDATE_COMMON_NMLOG_C2S = 8005  # registros de analitica del cliente; no espera respuesta
MSG_REQUEST_ZONE_TIME_DEBUG_C2S = 7004  # el cliente pide la hora de zona; cuerpo: tabla vacia
MSG_REQUEST_ZONE_TIME_DEBUG_S2C = 7005
MSG_GET_NMSS_TOKEN_C2S = 1044       # primer mensaje de la conexion; cuerpo: tabla vacia
MSG_GET_NMSS_TOKEN_S2C = 1045

# MSG_LOGIN_C2S, campo -> tipo (lo arma 0x3902c04 / 0x39038d4)
LOGIN_C2S_TYPES = ["str", "i32", "str", "str", "str", "str", "str", "str", "i64", "str", "str",
                   "bool", "i32", "str", "str", "bool"]


def hero_order(heroes) -> bytes:
    """Orden de los heroes de la cuenta: un uint8 por personaje con su numero de ranura (el
    campo 0 de hero_slot; aqui, su posicion en la lista empezando en 1; el 0 se salta).
    0x395ce28 lo copia a cuenta+0x36b0 y es lo que recorre la pantalla de seleccion para
    llenar sus ranuras (0x42463b0 -> 0x3957e1c): un personaje que no este aqui no aparece,
    aunque venga en las listas."""
    return bytes(range(1, len(heroes) + 1))


def login_account(account_id: int, name: str = "", total_play_time: int = 0, heroes=()):
    """Tabla de cuenta de MSG_LOGIN_S2C (campo raiz 1): 27 campos.

     0 str    (se convierte y no se guarda).  OBLIGATORIA, igual que la 2: el cliente les
              hace strlen sin mirar si estan; sin la 0 el cliente real muere al recibir el
              login (SIGSEGV en la direccion 4)
     1 i64    id de cuenta: lo guarda UUserAccount y lo pasa a la analitica como "%llu"
     2 str    cadena de la cuenta (se guarda junto al id)
     3 i64 / 4 i32   solo se leen si el campo 19 no es 0
     5 i64, 6 i32
     8 tabla  {0: i32, 1: i64}
    11 bytes  orden de los heroes (hero_order); 12 bytes: lo mismo para los que estan en
              borrado (se pintan despues, marcados)
    13 i64, 14 str, 15 i64, 17 bool, 18 i64   datos de alianza (14 = nombre)
    19 i32
    20, 26    desplazamientos que se pasan juntos a una misma funcion
    21 i64    tiempo total de juego (UUserAccount::SetTotalPlayTime)
    22 i32, 23 i64
    24 vector de {0: i32, 1: i32}
    25 vector de {0: u8, 1: i64, 2: i64}
    7, 9, 10, 16: el manejador no los lee.
    """
    fields = [("str", None)] * 27
    fields[0] = ("str", "")
    fields[1] = ("i64", account_id)
    fields[2] = ("str", name)
    fields[11] = ("bytes", hero_order(heroes) or None)
    fields[21] = ("i64", total_play_time)
    return fields


# MSG_CHARACTER_CREATE_C2S (0x38d83f0 / 0x38d8540): 0 = byte que sale de la instancia de
# juego (0 en la creacion automatica), 1 = tipo de heroe.  Sin personajes el cliente pide el
# tipo 180 por su cuenta; desde la ventana de crear heroe (Window_HeroCreate), el elegido.
CHARACTER_CREATE_C2S_TYPES = ["u8", "i32"]
# MSG_CHARACTER_SELECT_C2S (0x38d8f5c / 0x38d9170): 0 = id del personaje, 1 = tipo de heroe,
# 3 = bool (tercer argumento; siempre falso en las llamadas vistas), 2 y 4 = subtablas de
# tres bool con opciones guardadas en el dispositivo.
CHARACTER_SELECT_C2S_TYPES = ["i64", "i32", "table", "bool", "table"]
# MSG_CHARACTER_DELETE_C2S (0x38d86c4): un unico entero de 16 bits que sale de la entrada del
# personaje (+0x30); no es el id de 64 bits.
CHARACTER_DELETE_C2S_TYPES = ["u16"]

FIRST_HERO_TYPE = 180       # tipo que el cliente crea solo cuando la cuenta no tiene personajes


def hero(uid: int, hero_type: int):
    """Tabla de personaje (24 campos): elemento del campo raiz 3 de MSG_LOGIN_S2C, del campo 1
    de MSG_CHARACTER_LIST_S2C y campo 1 de MSG_CHARACTER_CREATE_S2C.  La lee 0x3958610.

     0 i64    id del personaje (clave con la que se selecciona y se borra)
     1 i32    tipo de heroe (clave con la que el cliente busca la entrada)
     2 i32, 3 i64, 4 i32, 5 i32, 6 bool, 7 i32
    10 i64    (al seleccionar, el cliente lo copia como dato del heroe activo)
    12 i64, 13 i64
    15 bool   en borrado
    16 i64    momento del borrado (lo actualiza MSG_CHARACTER_DELETE_S2C)
    17 i64, 18 i64, 19 i32, 20 i32, 21 vector, 22 i64, 23 i32
    8, 9, 11, 14: no se leen.
    """
    fields = [("i64", None)] * 24
    fields[0] = ("i64", uid)
    fields[1] = ("i32", hero_type)
    return fields


def hero_slot(uid: int, hero_type: int, number: int = 1):
    """Elemento del campo raiz 2 de MSG_LOGIN_S2C (0 de CHARACTER_LIST, 0 de CHARACTER_CREATE).
    Lo lee 0x3957ac4: {0: u8 numero de ranura (la clave de la entrada y lo que nombra
    hero_order), 1: i64 id del personaje, 2: i32 tipo de heroe, 3..6: i64}."""
    return [("u8", number), ("i64", uid), ("i32", hero_type)] + [("i64", None)] * 4


def hero_slots(heroes):
    """Las ranuras de una lista de (id, tipo), numeradas desde 1 como en hero_order."""
    return [hero_slot(uid, kind, number) for number, (uid, kind) in enumerate(heroes, 1)]


def login_s2c(account_id: int, name: str = "", server_time_ms: int = None, heroes=()) -> bytes:
    """Cuerpo minimo de MSG_LOGIN_S2C: hora del servidor, cuenta y sus personajes.

    heroes: lista de (id de personaje, tipo de heroe).

    Tabla raiz (9 campos):
     0 i64    hora del servidor en milisegundos (el cliente guarda la diferencia con la suya)
     1 tabla  cuenta (login_account); si falta, el cliente no carga datos de cuenta
     2 vector de hero_slot
     3 vector de hero
     4 tabla  {0: i64, 1: i32, 2: vector, 4: i32}
     5 tabla  {0: bool, 1: i64}: si el bool es cierto, el cliente selecciona sin preguntar el
              personaje del campo 2 cuyo id es el campo 1 (reanudar partida)
     6 tabla, 7 tabla, 8 vector
    """
    if server_time_ms is None:
        server_time_ms = int(time.time() * 1000)
    root = [("i64", server_time_ms), ("table", login_account(account_id, name, heroes=heroes)),
            ("vec", hero_slots(heroes)),
            ("vec", [hero(uid, kind) for uid, kind in heroes]),
            ("table", None), ("table", None), ("table", None), ("table", None), ("vec", None)]
    return gamewire.build_table(root)


def character_list_s2c(heroes=()) -> bytes:
    """MSG_CHARACTER_LIST_S2C (0x3985584): el cliente vacia sus listas y las vuelve a llenar.
    Raiz: 0 vector de hero_slot, 1 vector de hero, 2 tabla (la del campo 4 del login)."""
    return gamewire.build_table([("vec", hero_slots(heroes)),
                                 ("vec", [hero(uid, kind) for uid, kind in heroes]),
                                 ("table", None)])


def character_create_s2c(uid: int, hero_type: int, heroes=None) -> bytes:
    """MSG_CHARACTER_CREATE_S2C (0x39870dc).  Raiz: 0 tabla hero_slot, 1 tabla hero, 2 tabla
    (la del campo 4 del login), 3 y 4 = los campos 11 y 12 de la cuenta: el orden de TODOS
    los heroes tras crear este (heroes: lista de (id, tipo); por defecto solo el nuevo) y el
    de los que estan en borrado.  Con tipo >= 180 el cliente envia MSG_CHARACTER_SELECT_C2S
    sin esperar a nadie; con un tipo menor (heroe elegido en Window_HeroCreate) carga el
    nivel CharacterSelect."""
    heroes = heroes if heroes is not None else [(uid, hero_type)]
    order = hero_order(heroes)
    return gamewire.build_table([("table", hero_slot(uid, hero_type, len(heroes))), ("table", hero(uid, hero_type)),
                                 ("table", None), ("bytes", order), ("bytes", None)])


def character_select_s2c(hero_type: int, value: int = 0, intro: bool = False) -> bytes:
    """MSG_CHARACTER_SELECT_S2C (0x3985ce0).  Raiz: 0 i32 tipo de heroe elegido (pasa a ser
    el activo), 1 i32 que el cliente guarda y devuelve tal cual en MSG_MAP_SELECT_C2S, 3 bool
    (solo cuenta con tipo < 179: dispara un paso mas del cliente, 0x3abc23c).  El campo 2 no
    se lee."""
    return gamewire.build_table([("i32", hero_type), ("i32", value), ("i32", None), ("bool", intro)])


def wire_vector(level_xyz) -> tuple:
    """Un punto o direccion del nivel (ejes de UE4: Z hacia arriba) en los ejes de los mensajes
    (Y hacia arriba): mensaje = (-X, Z, -Y).  Visto con el cliente real: la posicion
    (-65770, -10405, 112) de MSG_ENTITY_SPAWN_S2C dejo al heroe en (65770, -112, -10405) del
    nivel, es decir nivel = (-x, -z, y)."""
    x, y, z = level_xyz
    return (-x or 0.0, z, -y or 0.0)


def map_select_s2c(map_id: int, position=(0.0, 0.0, 0.0)) -> bytes:
    """MSG_MAP_SELECT_S2C (0x3988b20).  Raiz: 0 i32 id del mapa = nombre de la fila de MAP_LIST
    cuyo nivel carga el cliente (0x38792cc -> 0x37efc5c, "LoadLevel"); 1 vector de tres float,
    la posicion de entrada, en los ejes de los mensajes (wire_vector; aqui sin comprobar).
    El vector es OBLIGATORIO: el cliente lo lee sin mirar si esta."""
    return gamewire.build_table([("i32", map_id), ("floats", list(position))])


def map_enter_s2c(zone_id: int, first: int = 0) -> bytes:
    """MSG_MAP_ENTER_S2C (0x3988e98), la respuesta a MSG_MAP_ENTER_C2S que el cliente envia
    al terminar de cargar el nivel.  Todos los campos son opcionales.  Raiz: 0 i32 que solo
    se guarda (cuenta+0x23c0); 1 i32 id de la zona en la que queda el jugador (0x3878580);
    2 i32 que pasa a float; 3 i32 secuencia a reproducir al entrar (fila de SEQUENCE; con 0
    busca la de la zona); 6 bool (con true no hay secuencia); 7, 8, 9, 10, 11, 14 y 15 i32;
    12 vector de tablas {i32, bool}; 13 bool.  Solo damos los dos primeros."""
    return gamewire.build_table([("i32", first), ("i32", zone_id)])


def entity_spawn_s2c(entity_id: int, account: int, hero_id: int, name: str,
                     position=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0), stats=(),
                     spawn_time_ms: int = None) -> bytes:
    """MSG_ENTITY_SPAWN_S2C (0x399c2a4, "CreateEntity") para el heroe de un jugador.  Raiz:
    0 i64 id de la entidad; 1 i64 cuenta del dueno (si es la nuestra, es NUESTRO heroe: el
    cliente lo ata al peon del jugador, 0x36799ac); 2 u8 tipo de entidad; 3 i32 id del heroe
    (fila de HERO_LIST, obligatoria: sin ella el cliente se cae); 4 y 5 vectores de tres
    float, posicion y direccion en los ejes de los mensajes (wire_vector) (obligatorios:
    APSCharacter::InitCharacter 0x34c88e4 los lee sin mirar); 11 vector de tablas (obligatorio, puede ir vacio; 0x399defc); 12 str nombre
    (se lee sin mirar si esta); 16 vector de tablas {i32, i64} (obligatorio, puede ir vacio);
    18 vector de tablas {i32 clave, i32 valor}: los atributos de la entidad; 26 vector de
    tablas (se lee sin mirar: va vacio); 27 i64 hora de zona a la que aparece (personaje+0x548):
    el estado Spawn del cliente (0x358ad88) espera a esa hora para seguir y con 0 no sigue
    nunca, asi que va la hora actual.  El resto (6..10, 13, 14, 15, 17, 19..25, 28...,
    todos opcionales) no se envia todavia."""
    if spawn_time_ms is None:
        spawn_time_ms = int(time.time() * 1000)
    fields = [("i64", entity_id), ("i64", account), ("u8", ENTITY_PC), ("i32", hero_id),
              ("floats", list(position)), ("floats", list(direction))]
    fields += [("i32", None)] * 5                           # 6..10
    fields += [("vec", []), ("str", name), ("i32", None), ("u8", None), ("i16", None),
               ("vec", []), ("vec", None), ("vec", [[("i32", k), ("i32", v)] for k, v in stats])]
    fields += [("i32", None)] * 7 + [("vec", []), ("i64", spawn_time_ms)]   # 19..25, 26 y 27
    return gamewire.build_table(fields)


def entity_awake_s2c(entity_id: int) -> bytes:
    """MSG_ENTITY_AWAKE_S2C (0x399a3d8), la respuesta a MSG_ENTITY_AWAKE_C2S.  Raiz: 0 i64 id
    de la entidad que despierta.  El cliente la busca (0x3677448), llama a OnAwakeEntity de su
    actor (0x367a418; ranura 0xb48) y marca entidad+0x101.  Para NUESTRO heroe, OnAwakeEntity
    (0x34f8560) es lo que envia MSG_MAP_LOADING_COMPLETE_C2S."""
    return gamewire.build_table([("i64", entity_id)])


def zone_time_s2c(now_ms: int = None) -> bytes:
    """MSG_REQUEST_ZONE_TIME_DEBUG_S2C (0x397936c), la respuesta a
    MSG_REQUEST_ZONE_TIME_DEBUG_C2S.  Raiz: 0 i64 hora de la zona en ms (0x3add260).  El
    cliente la pide al entrar al mapa y la vuelve a pedir mientras la respuesta difiera en
    0,1 s o mas de lo que ya tenia; hasta la primera respuesta no tiene hora de zona y el
    estado Spawn de su heroe no avanza (0x3add74c).  Visto con el cliente real."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return gamewire.build_table([("i64", now_ms)])


def map_loading_complete_all_s2c(now_ms: int = None, everyone: bool = True) -> bytes:
    """MSG_MAP_LOADING_COMPLETE_ALL_S2C (0x39ee588), lo que sigue a
    MSG_MAP_LOADING_COMPLETE_C2S.  Raiz: 0 bool (con true el cliente cierra el widget de carga,
    id 0x80, sin mirar el tipo de mapa), 1 i64 que pasa al mando del jugador (ranura 0x5b8) o,
    si no lo hay, al estado de zona (ranura 0xa0, lo guarda en +0x78): por el uso, la hora del
    servidor a la que empieza la partida.  Va la hora actual (sin verificar)."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return gamewire.build_table([("bool", everyone), ("i64", now_ms)])


def character_delete_s2c(uid: int, delete_time: int) -> bytes:
    """MSG_CHARACTER_DELETE_S2C (0x3987ac8).  Raiz: 1 i64 id del personaje, 2 i64 que se guarda
    como momento del borrado (el personaje queda marcado "en borrado", no desaparece), 3 y 4
    como en CHARACTER_CREATE.  El campo 0 no se lee."""
    return gamewire.build_table([("i64", None), ("i64", uid), ("i64", delete_time),
                                 ("vec", None), ("vec", None)])


def nmss_token_s2c(token: str = "mfr-revival") -> bytes:
    """MSG_GET_NMSS_TOKEN_S2C (0x397c424).  Raiz: 0 cadena, que el cliente pasa a 0x39029f8
    (el paso que arma el login).  El cliente espera esta respuesta 5 s y, si no llega, corta
    con ERR_ResponseTimeOut (visto con el cliente real).  El valor es nuestro."""
    return gamewire.build_table([("str", token)])


def account_list_s2c(account_ids=()) -> bytes:
    """MSG_ACCOUNT_LIST_S2C (0x397b724).  Raiz: 0 vector de cuentas del jugador en este
    servidor; el cliente lo lee sin comprobar que exista, asi que va siempre (vacio si no hay).
    De cada cuenta, 1 es su id (int64).  Sin cuentas el cliente sigue con el login como
    cuenta 0 (jugador nuevo); con una, con el login como esa cuenta (0x421eb08); con dos o
    mas abre un selector (UPSSquadSelectPopup, 0x421e278) que lee mas campos: sin probar."""
    return gamewire.build_table([("vec", [[("i64", None), ("i64", a)] for a in account_ids])])


def ping_s2c(now_ms: int = None) -> bytes:
    """MSG_PING_S2C (lector 0x397a04c): raiz {0: int64 hora del servidor en ms, 1: int32}.

    El ping lo inicia el SERVIDOR: el cliente pone la hora (0x3adc958), guarda el campo 1
    en transporte+0x70 y contesta con MSG_PING_C2S (tabla vacia), que no hay que responder.
    Hace falta enviarlo cada pocos segundos: el cliente corta con ERR_ResponseTimeOut si
    pasa conectado unos 10-15 s sin recibir nada (recepcion 0x38d1aec: transporte+0x2d8 es
    la ultima actividad, +0x310 / +0x314 los limites en ms).  Probado con el cliente real.
    """
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return gamewire.build_table([("i64", now_ms)])


DAY_MS = 86_400_000


def server_time_s2c(now_ms: int = None) -> bytes:
    """MSG_SERVER_TIME_S2C (0x3979828 -> 0x3adcadc).  Raiz: 0 i64, 1 i64, 2 i32, 3 tabla
    {0 cadena, 1 i64}.  La tabla 3 y su cadena son OBLIGATORIAS (se leen sin comprobar).
    El campo 1 se guarda como un instante y, sumandole un dia, como otro: aqui va el
    comienzo del dia UTC.  El 0 es la hora del servidor; el significado del 2 y de la tabla
    no se conoce (van a cero / vacios).  Sin esta respuesta el cliente corta a los 15 s con
    ERR_ResponseTimeOut y vuelve al titulo."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return gamewire.build_table([("i64", now_ms), ("i64", now_ms - now_ms % DAY_MS), ("i32", 0),
                                 ("table", [("str", ""), ("i64", 0)])])


def shop_reset_time_info_s2c(now_ms: int = None) -> bytes:
    """MSG_SHOP_RESET_TIME_INFO_S2C (0x3a1366c).  Raiz: tres i64.  Por el nombre, los
    proximos reinicios de la tienda; van el proximo dia, semana y mes (sin verificar)."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    day = now_ms - now_ms % DAY_MS + DAY_MS
    return gamewire.build_table([("i64", day), ("i64", day + 6 * DAY_MS), ("i64", day + 29 * DAY_MS)])
