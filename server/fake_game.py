#!/usr/bin/env python3
"""
fake_game.py -- servidor de juego PROVISIONAL: registra y, si se le pide, contesta al login.

getserverlist anuncia al cliente una IP y un puerto por servidor. Este programa acepta
ahi la conexion TCP (y datagramas UDP en el mismo puerto), parte lo recibido en tramas
(gamewire.py) y registra de cada una el nombre del mensaje y sus campos. Lo que no encaje
como trama sale en hexadecimal.

    python fake_game.py --port 9100                         (solo registra)
    python fake_game.py --port 9100 --login-reply 4242      (contesta como la cuenta 4242)

Con --login-reply contesta al inicio de sesion -- token NMSS, lista de cuentas, login,
hora del servidor y reinicios de la tienda -- y envia MSG_PING_S2C cada pocos segundos
de silencio (sin el, el cliente corta a los ~15 s).  El cliente real v2.0.3 lo acepta y
se queda conectado en el nivel HeroCreate.  Tambien contesta a crear / elegir personaje,
elegir mapa y entrar en el, hace aparecer al heroe (--spawn) y contesta a su "awake", al
fin de carga del mapa y a la hora de zona: el cliente real llega a mostrar al heroe en el
nivel.  Borrar personaje y la lista estan leidos del cliente y sin probar contra el.

Para probar un mensaje sin reiniciar nada, --inject FICHERO: lo que se escriba en ese
fichero se envia al cliente conectado (una linea por mensaje, `<id o nombre> [cuerpo en
hexadecimal]`; sin cuerpo va una tabla vacia) y el fichero se borra.  Por ejemplo:

    python -c "import game_messages as gm; print('MSG_ENTITY_AWAKE_S2C', gm.entity_awake_s2c(4242001).hex())" > inject.txt

Solo libreria estandar.
"""
import argparse
import os
import socket
import socketserver
import threading
import time
from datetime import datetime

import game_messages
import gamewire


HEARTBEAT_S = 4          # cada cuanto se envia MSG_PING_S2C a un cliente callado (--login-reply)
IDLE_S = 120             # sin recibir nada en este tiempo se cierra la conexion
# El unico PlayerStart del nivel del mapa 1 (Map_IMPACT_Epic_0_MO), leido del cliente en marcha.
MAP_1_START = "-65770,-10405,112"


def log(msg: str):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def hexdump(data: bytes, limit: int = 512) -> str:
    lines = []
    for off in range(0, min(len(data), limit), 16):
        chunk = data[off:off + 16]
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"    {off:04x}  {chunk.hex(' '):<47}  {text}")
    if len(data) > limit:
        lines.append(f"    ... ({len(data) - limit} bytes mas)")
    return "\n".join(lines)


class TcpHandler(socketserver.BaseRequestHandler):
    def answer(self, peer: str, ident: int, body: bytes):
        """Respuestas de prueba (--login-reply): token NMSS, cuentas, login y personajes."""
        gm, account = game_messages, self.server.login_reply
        heroes = self.server.heroes                  # [(id de personaje, tipo de heroe)], en memoria
        fields = {index: value for index, _size, value, _at in gamewire.read_table(body)}
        extra = []                                   # avisos que siguen a la respuesta
        if ident == gm.MSG_GET_NMSS_TOKEN_C2S:
            reply, what = gm.MSG_GET_NMSS_TOKEN_S2C, "token de relleno"
            answer = gm.nmss_token_s2c()
        elif ident == gm.MSG_ACCOUNT_LIST_C2S:
            reply, what = gm.MSG_ACCOUNT_LIST_S2C, f"una cuenta: {account}"
            answer = gm.account_list_s2c([account])
        elif ident == gm.MSG_SERVER_TIME_C2S:
            reply, what = gm.MSG_SERVER_TIME_S2C, "hora del servidor"
            answer = gm.server_time_s2c()
        elif ident == gm.MSG_SHOP_RESET_TIME_INFO_C2S:
            reply, what = gm.MSG_SHOP_RESET_TIME_INFO_S2C, "reinicios de la tienda"
            answer = gm.shop_reset_time_info_s2c()
        elif ident == gm.MSG_LOGIN_C2S:
            reply, what = gm.MSG_LOGIN_S2C, f"cuenta {account}, {len(heroes)} personajes"
            answer = gm.login_s2c(account, "MFR Revival", heroes=heroes)
        elif ident == gm.MSG_CHARACTER_CREATE_C2S:
            kind = fields.get(1) or 0
            uid = account * 1000 + len(heroes) + 1
            heroes.append((uid, kind))
            reply, what = gm.MSG_CHARACTER_CREATE_S2C, f"personaje {uid}, tipo {kind}"
            answer = gm.character_create_s2c(uid, kind, heroes)
        elif ident == gm.MSG_CHARACTER_SELECT_C2S:
            kind = fields.get(1) or 0
            self.server.playing = (fields.get(0) or 0, kind)        # el heroe con el que se entra
            reply, what = gm.MSG_CHARACTER_SELECT_S2C, f"tipo {kind}"
            answer = gm.character_select_s2c(kind)
        elif ident == gm.MSG_MAP_SELECT_C2S:
            reply, what = gm.MSG_MAP_SELECT_S2C, f"mapa {self.server.map_id}"
            answer = gm.map_select_s2c(self.server.map_id,
                                       gm.wire_vector(self.server.spawn or (0.0, 0.0, 0.0)))
        elif ident == gm.MSG_MAP_ENTER_C2S:
            reply, what = gm.MSG_MAP_ENTER_S2C, f"zona {self.server.map_id}"
            answer = gm.map_enter_s2c(self.server.map_id)
            uid, kind = self.server.playing
            if self.server.spawn and kind:                          # y detras, nuestro heroe
                extra.append((gm.MSG_ENTITY_SPAWN_S2C, f"heroe {kind} en {self.server.spawn}",
                              gm.entity_spawn_s2c(uid, account, kind, "MFR Revival",
                                                  position=gm.wire_vector(self.server.spawn),
                                                  direction=gm.wire_vector((1.0, 0.0, 0.0)),
                                                  stats=gm.PLACEHOLDER_STATS)))
        elif ident == gm.MSG_REQUEST_ZONE_TIME_DEBUG_C2S:
            reply, what = gm.MSG_REQUEST_ZONE_TIME_DEBUG_S2C, "hora de zona"
            answer = gm.zone_time_s2c()
        elif ident == gm.MSG_ENTITY_AWAKE_C2S:                      # el heroe ya esta cargado
            uid = self.server.playing[0]
            reply, what = gm.MSG_ENTITY_AWAKE_S2C, f"entidad {uid}"
            answer = gm.entity_awake_s2c(uid)
        elif ident == gm.MSG_MAP_LOADING_COMPLETE_C2S:
            reply, what = gm.MSG_MAP_LOADING_COMPLETE_ALL_S2C, "todos listos"
            answer = gm.map_loading_complete_all_s2c()
        else:
            return
        for reply, what, answer in [(reply, what, answer)] + extra:
            self.request.sendall(gamewire.pack_frame(reply, answer))
            log(f"TCP {peer} <- {gamewire.message_name(reply)} ({len(answer)} bytes, {what}) "
                f"-- respuesta de prueba")

    def inject(self, peer: str):
        """--inject: envia los mensajes escritos a mano en el fichero y lo borra."""
        path = self.server.inject
        if not path or not os.path.exists(path):
            return
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
        os.remove(path)
        for line in lines:
            parts = line.split()
            if not parts or parts[0].startswith("#"):
                continue
            try:
                ident = int(parts[0]) if parts[0].isdigit() else gamewire.message_id(parts[0])
                body = bytes.fromhex("".join(parts[1:])) if parts[1:] else gamewire.build_table([])
            except (KeyError, ValueError) as exc:
                log(f"--inject: linea no valida {line!r} ({exc})")
                continue
            self.request.sendall(gamewire.pack_frame(ident, body))
            log(f"TCP {peer} <- {gamewire.message_name(ident)} ({len(body)} bytes) -- enviado a mano")

    def handle(self):
        peer = "%s:%d" % self.client_address
        log(f"TCP conectado {peer}")
        total = pongs = 0
        pending, framed = bytearray(), True
        self.request.settimeout(HEARTBEAT_S)
        last = time.monotonic()
        try:
            while True:
                self.inject(peer)
                try:
                    data = self.request.recv(65536)
                except socket.timeout:
                    if time.monotonic() - last > IDLE_S:
                        raise
                    if self.server.login_reply and framed:          # el ping lo inicia el servidor
                        self.request.sendall(gamewire.pack_frame(game_messages.MSG_PING_S2C,
                                                                 game_messages.ping_s2c()))
                    continue
                if not data:
                    break
                last = time.monotonic()
                total += len(data)
                if framed:
                    pending += data
                    try:
                        for ident, body, tail in gamewire.split_frames(pending):
                            if ident == game_messages.MSG_PING_C2S:      # eco del latido: sin volcado
                                pongs += 1
                                continue
                            log(f"TCP {peer} -> {gamewire.describe(ident, body, tail)}\n{hexdump(body)}")
                            if self.server.login_reply:
                                self.answer(peer, ident, body)
                        continue
                    except ValueError as exc:       # no es el formato esperado: volcar tal cual
                        log(f"TCP {peer} {exc}; se registra en bruto desde aqui")
                        framed, data = False, bytes(pending)
                log(f"TCP {peer} -> {len(data)} bytes\n{hexdump(data)}")
        except (socket.timeout, ConnectionError) as exc:
            log(f"TCP {peer} {type(exc).__name__}")
        log(f"TCP desconectado {peer} (recibidos {total} bytes, {pongs} contestaciones al ping)")


class TcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def udp_loop(host: str, port: int):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    while True:
        data, addr = sock.recvfrom(65536)
        log(f"UDP {addr[0]}:{addr[1]} -> {len(data)} bytes\n{hexdump(data)}")


def main():
    ap = argparse.ArgumentParser(description="Servidor de juego provisional (solo registra)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9100)
    ap.add_argument("--login-reply", type=int, default=0, metavar="ID_DE_CUENTA",
                    help="contestar como esa cuenta a MSG_LOGIN_C2S, a crear / elegir personaje y "
                         "a la peticion de mapa (login y crear, probados con el cliente real); "
                         "por defecto no se contesta nada")
    ap.add_argument("--map", type=int, default=1, metavar="ID_DE_MAPA",
                    help="mapa al que se manda al jugador en MSG_MAP_SELECT_S2C: el nombre de una "
                         "fila de MAP_LIST (data/tables.json); por defecto 1")
    ap.add_argument("--spawn", default=MAP_1_START, metavar="X,Y,Z",
                    help="donde aparece el heroe, en coordenadas del nivel (las de UE4; el "
                         "servidor las pasa a los ejes de los mensajes): la posicion de "
                         "MSG_MAP_SELECT_S2C y la del MSG_ENTITY_SPAWN_S2C que sigue a "
                         "MSG_MAP_ENTER_S2C.  Tiene que haber "
                         "suelo debajo: sin el, el cliente no termina de preparar al heroe.  Por "
                         f"defecto {MAP_1_START}, el PlayerStart del nivel del mapa 1; "
                         "'no' = no enviar el heroe.  Con negativos: --spawn=X,Y,Z")
    ap.add_argument("--inject", metavar="FICHERO",
                    help="enviar al cliente conectado los mensajes que se escriban en ese fichero "
                         "(`<id o nombre> [cuerpo en hex]` por linea); se mira cada pocos segundos "
                         "y se borra una vez enviado")
    args = ap.parse_args()
    threading.Thread(target=udp_loop, args=(args.host, args.port), daemon=True).start()
    mode = f"contesta a login y personajes como cuenta {args.login_reply}" if args.login_reply else "no responde, solo registra"
    log(f"[fake_game] escuchando en tcp+udp://{args.host}:{args.port} ({mode})")
    server = TcpServer((args.host, args.port), TcpHandler)
    server.login_reply = args.login_reply
    server.heroes = []
    server.map_id = args.map
    server.spawn = None if args.spawn == "no" else tuple(float(v) for v in args.spawn.split(","))
    server.playing = (0, 0)
    server.inject = args.inject
    server.serve_forever()


if __name__ == "__main__":
    main()
