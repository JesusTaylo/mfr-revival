#!/usr/bin/env python3
"""
fake_game.py -- servidor de juego PROVISIONAL: solo escucha y registra.

getserverlist anuncia al cliente una IP y un puerto por servidor. De lo que el
cliente habla ahi se conoce el transporte y la tabla de mensajes (gamewire.py),
pero no las respuestas, asi que este programa no contesta nada: acepta la
conexion TCP (y datagramas UDP en el mismo puerto, por si el "ping" de la lista
de servidores va por UDP), parte lo recibido en tramas y registra de cada una el
nombre del mensaje y sus campos. Lo que no encaje como trama sale en hexadecimal.

    python fake_game.py --port 9100
    python fake_game.py --port 9100 --login-reply 1001     (contesta al login; sin probar)

Solo libreria estandar.
"""
import argparse
import socket
import socketserver
import threading
from datetime import datetime

import game_messages
import gamewire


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
    def handle(self):
        peer = "%s:%d" % self.client_address
        log(f"TCP conectado {peer}")
        total = 0
        pending, framed = bytearray(), True
        self.request.settimeout(120)
        try:
            while data := self.request.recv(65536):
                total += len(data)
                if framed:
                    pending += data
                    try:
                        for ident, body, tail in gamewire.split_frames(pending):
                            log(f"TCP {peer} -> {gamewire.describe(ident, body, tail)}\n{hexdump(body)}")
                            if self.server.login_reply and ident == game_messages.MSG_LOGIN_C2S:
                                answer = game_messages.login_s2c(self.server.login_reply, "MFR Revival")
                                self.request.sendall(gamewire.pack_frame(game_messages.MSG_LOGIN_S2C, answer))
                                log(f"TCP {peer} <- MSG_LOGIN_S2C ({len(answer)} bytes, cuenta "
                                    f"{self.server.login_reply}) -- respuesta de prueba, sin verificar")
                        continue
                    except ValueError as exc:       # no es el formato esperado: volcar tal cual
                        log(f"TCP {peer} {exc}; se registra en bruto desde aqui")
                        framed, data = False, bytes(pending)
                log(f"TCP {peer} -> {len(data)} bytes\n{hexdump(data)}")
        except (socket.timeout, ConnectionError) as exc:
            log(f"TCP {peer} {type(exc).__name__}")
        log(f"TCP desconectado {peer} (recibidos {total} bytes)")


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
                    help="contestar a MSG_LOGIN_C2S con un MSG_LOGIN_S2C minimo para esa cuenta "
                         "(forma leida del cliente, sin probar); por defecto no se contesta nada")
    args = ap.parse_args()
    threading.Thread(target=udp_loop, args=(args.host, args.port), daemon=True).start()
    mode = f"contesta al login como cuenta {args.login_reply}" if args.login_reply else "no responde, solo registra"
    log(f"[fake_game] escuchando en tcp+udp://{args.host}:{args.port} ({mode})")
    server = TcpServer((args.host, args.port), TcpHandler)
    server.login_reply = args.login_reply
    server.serve_forever()


if __name__ == "__main__":
    main()
