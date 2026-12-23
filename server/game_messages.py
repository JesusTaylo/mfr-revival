#!/usr/bin/env python3
"""
game_messages.py -- mensajes del servidor de juego cuya forma ya se conoce.

Los esquemas FlatBuffers no estan en el cliente; lo que hay aqui sale de leer el codigo
que construye o lee cada mensaje (notes/client-decompile-findings.md, "Game protocol").
De cada campo se sabe la posicion y el tipo; el significado, solo donde se indica.
NADA de esto se ha probado contra el cliente real: todavia no llega a conectar.

Las listas son [(tipo, valor)] para gamewire.build_table; un campo que el cliente no lee
o cuyo valor no se conoce va como None (ausente).
"""
import time

import gamewire

MSG_LOGIN_C2S = 1001
MSG_LOGIN_S2C = 1002

# MSG_LOGIN_C2S, campo -> tipo (lo arma 0x3902c04 / 0x39038d4)
LOGIN_C2S_TYPES = ["str", "i32", "str", "str", "str", "str", "str", "str", "i64", "str", "str",
                   "bool", "i32", "str", "str", "bool"]


def login_account(account_id: int, name: str = "", total_play_time: int = 0):
    """Tabla de cuenta de MSG_LOGIN_S2C (campo raiz 1): 27 campos.

     0 str    (se convierte y no se guarda)
     1 i64    id de cuenta: lo guarda UUserAccount y lo pasa a la analitica como "%llu"
     2 str    cadena de la cuenta (se guarda junto al id)
     3 i64 / 4 i32   solo se leen si el campo 19 no es 0
     5 i64, 6 i32
     8 tabla  {0: i32, 1: i64}
    11, 12    desplazamientos (vectores) que se pasan juntos a una misma funcion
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
    fields[1] = ("i64", account_id)
    fields[2] = ("str", name)
    fields[21] = ("i64", total_play_time)
    return fields


def login_s2c(account_id: int, name: str = "", server_time_ms: int = None) -> bytes:
    """Cuerpo minimo de MSG_LOGIN_S2C: hora del servidor y una cuenta sin personajes.

    Tabla raiz (9 campos):
     0 i64    hora del servidor en milisegundos (el cliente guarda la diferencia con la suya)
     1 tabla  cuenta (login_account); si falta, el cliente no carga datos de cuenta
     2 vector de {0: bool, 1: i64, 2: i32, 3: i64, 4: i64, 5: i64, 6: i64}
     3 vector de personajes (24 campos; 0: i64, 1: i32 ...)
     4 tabla  {0: i64, 1: i32, 2: vector, 4: i32}
     5 tabla  {0: bool, 1: i64}: si el bool es cierto, reanuda con el elemento del campo 2
              cuyo campo 1 coincide
     6 tabla, 7 tabla, 8 vector
    """
    if server_time_ms is None:
        server_time_ms = int(time.time() * 1000)
    root = [("i64", server_time_ms), ("table", login_account(account_id, name)),
            ("vec", []), ("vec", []), ("table", None), ("table", None), ("table", None),
            ("table", None), ("vec", None)]
    return gamewire.build_table(root)
