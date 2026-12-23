#!/usr/bin/env python3
"""
fake_session.py  --  MFR Revival · Milestone 2

Servidor de SESION falso de la plataforma Netmarble (proto/session.proto).

Todo lo de aqui sale del cliente descompilado (v2.0.3), no son suposiciones:
  - Transporte: socket TCP crudo (NetmarbleSocket). Cada trama es
        [4 bytes longitud, big-endian][BasePacket serializado]
    TLS solo si la constante GMC2 "tcpSecureEnabled" no es "false"
    (fake_gmc2.py la devuelve en "false", asi que aqui va TCP plano).
  - El cliente envia SIGN_IN_REQ (100) nada mas conectar, con
    serviceCode = "session". Espera SIGN_IN_RES (101) con la MISMA sequence,
    errorCode 0 y un SessionInfo cuyo `sid` usa como ID de sesion.
  - Luego PING_REQ (200) periodico -> PING_RES (201).
  - Propiedades: SET 400->401, DELETE 500->501, GET 600->601.
  Ver notes/client-decompile-findings.md.

Uso:
    python fake_session.py                 # escucha en 0.0.0.0:9000
    python fake_session.py --port 9000

Requisitos: solo Python 3 (libreria estandar).
"""

import argparse
import socketserver
import struct
import uuid
from datetime import datetime, timezone

import pbwire as pb

SERVICE_SESSION = "session"

SIGN_IN_REQ, SIGN_IN_RES = 100, 101
PING_REQ, PING_RES = 200, 201
SET_PROPERTY_REQ, SET_PROPERTY_RES = 400, 401
DELETE_PROPERTY_REQ, DELETE_PROPERTY_RES = 500, 501
GET_PROPERTY_REQ, GET_PROPERTY_RES = 600, 601

MSG_NAMES = {
    100: "SIGN_IN_REQ", 101: "SIGN_IN_RES", 200: "PING_REQ", 201: "PING_RES",
    302: "CLOSE_SESSION_NTF", 310: "START_MAINTENANCE_NTF", 311: "END_MAINTENANCE_NTF",
    400: "SET_PROPERTY_REQ", 401: "SET_PROPERTY_RES",
    500: "DELETE_PROPERTY_REQ", 501: "DELETE_PROPERTY_RES",
    600: "GET_PROPERTY_REQ", 601: "GET_PROPERTY_RES",
}

MAX_FRAME = 1 << 20     # 1 MiB: una trama mayor es basura o no es este protocolo

# SessionInfo: nombres de campo para el log
SESSION_INFO_FIELDS = {1: "gameCode", 2: "pid", 3: "cid", 4: "wid", 5: "sid",
                       6: "serverAddr", 7: "clientAddr", 10: "deviceKey"}


def log(msg: str):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def base_packet(msg_type: int, sequence: int, payload: bytes) -> bytes:
    return (pb.f_str(1, SERVICE_SESSION) + pb.f_varint(2, msg_type)
            + pb.f_varint(3, sequence) + pb.f_bytes(4, payload))


def describe_session_info(raw: bytes) -> str:
    msg = pb.parse(raw)
    parts = [f"{name}={pb.first_str(msg, num)!r}"
             for num, name in SESSION_INFO_FIELDS.items() if num in msg]
    return ", ".join(parts) or "(vacio)"


def property_key(raw_property: bytes) -> str:
    return pb.first_str(pb.parse(raw_property), 1)


class SessionHandler(socketserver.BaseRequestHandler):

    def setup(self):
        self.peer = f"{self.client_address[0]}:{self.client_address[1]}"
        self.properties = {}        # key -> SessionProperty crudo
        self.sid = ""
        log(f"{self.peer} conectado")

    def finish(self):
        log(f"{self.peer} desconectado")

    # ---- framing: [u32 big-endian][BasePacket] ----
    def _read_exact(self, n: int):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.request.recv(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    def _send(self, msg_type: int, sequence: int, payload: bytes):
        frame = base_packet(msg_type, sequence, payload)
        self.request.sendall(struct.pack(">I", len(frame)) + frame)
        log(f"{self.peer} -> {MSG_NAMES.get(msg_type, msg_type)} seq={sequence} ({len(frame)} B)")

    def handle(self):
        while True:
            header = self._read_exact(4)
            if header is None:
                return
            (length,) = struct.unpack(">I", header)
            if length == 0 or length > MAX_FRAME:
                # Si esto salta con el cliente real, lo que llega no es el framing
                # esperado (p.ej. un ClientHello de TLS empieza por 16 03 01 ..).
                rest = self.request.recv(256)
                log(f"{self.peer} longitud de trama invalida {length} "
                    f"(cabecera={header.hex()} siguientes={rest.hex()}) -- cierro")
                return
            body = self._read_exact(length)
            if body is None:
                return
            try:
                self._dispatch(body)
            except ValueError as e:
                log(f"{self.peer} trama no decodificable ({e}): {body[:256].hex()}")
                return

    def _dispatch(self, body: bytes):
        pkt = pb.parse(body)
        service = pb.first_str(pkt, 1)
        msg_type = pb.first(pkt, 2, 0)
        sequence = pb.first(pkt, 3, 0)
        payload = pb.first(pkt, 4, b"")
        log(f"{self.peer} <- {MSG_NAMES.get(msg_type, msg_type)} service={service!r} "
            f"seq={sequence} payload={len(payload)} B")

        if service != SERVICE_SESSION:
            # Otros serviceCode son canales de terceros multiplexados por el mismo
            # socket (TCPSessionManager.parseTCPSession). Aun no sabemos cuales usa
            # el juego: se registran en crudo para averiguarlo.
            log(f"{self.peer}    serviceCode desconocido, payload(hex)={payload[:256].hex()}")
            return

        if msg_type == SIGN_IN_REQ:
            self._sign_in(sequence, pb.parse(payload))
        elif msg_type == PING_REQ:
            self._send(PING_RES, sequence, b"")
        elif msg_type == SET_PROPERTY_REQ:
            props = pb.parse(payload).get(1, [])
            for raw in props:
                self.properties[property_key(raw)] = raw
            log(f"{self.peer}    set {[property_key(p) for p in props]}")
            self._send(SET_PROPERTY_RES, sequence, pb.f_varint(3, len(props)))
        elif msg_type == DELETE_PROPERTY_REQ:
            props = pb.parse(payload).get(1, [])
            removed = sum(self.properties.pop(property_key(p), None) is not None for p in props)
            self._send(DELETE_PROPERTY_RES, sequence, pb.f_varint(3, removed))
        elif msg_type == GET_PROPERTY_REQ:
            res = b"".join(pb.f_bytes(4, raw, keep_empty=True) for raw in self.properties.values())
            self._send(GET_PROPERTY_RES, sequence, res)
        else:
            log(f"{self.peer}    msgType sin manejar, payload(hex)={payload[:256].hex()}")

    def _sign_in(self, sequence: int, req: dict):
        client_session = pb.first(req, 1, b"")
        game_token = pb.first_str(req, 2)
        log(f"{self.peer}    SignInReq session: {describe_session_info(client_session)}")
        log(f"{self.peer}    SignInReq gameToken: {game_token!r}")

        # Devolvemos el mismo SessionInfo del cliente, fijando sid/serverAddr/clientAddr.
        self.sid = uuid.uuid4().hex.upper()
        host, port = self.request.getsockname()[:2]
        session = b"".join(raw for num, _wt, _val, raw in pb.iter_fields(client_session)
                           if num not in (5, 6, 7))
        session += (pb.f_str(5, self.sid) + pb.f_str(6, f"{host}:{port}")
                    + pb.f_str(7, self.client_address[0]))

        # SignInRes{ error_code=0 (omitido), session=3 }
        self._send(SIGN_IN_RES, sequence, pb.f_bytes(3, session, keep_empty=True))
        log(f"{self.peer}    sesion iniciada sid={self.sid}")


class SessionServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser(description="Fake Netmarble session server for MFR revival")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9000)
    args = ap.parse_args()

    log(f"[fake_session] escuchando en tcp://{args.host}:{args.port} (TCP plano, sin TLS)")
    with SessionServer((args.host, args.port), SessionHandler) as srv:
        srv.serve_forever()


if __name__ == "__main__":
    main()
