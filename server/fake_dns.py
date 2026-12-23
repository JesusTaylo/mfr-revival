#!/usr/bin/env python3
"""
fake_dns.py  --  MFR Revival · DNS de redireccion + registro

Servidor DNS minimo (UDP) para apuntar el cliente a nuestros servidores falsos SIN
tocar el archivo hosts del dispositivo ni necesitar root:

  - Registra TODOS los nombres que pregunta el dispositivo (asi se descubre a que
    hosts llama el juego, incluidos los que no estan en el binario).
  - A los dominios de --redirect les responde con --ip (registro A).
  - El resto lo reenvia tal cual a un DNS real (--upstream).

Con el emulador de Android:
    python fake_dns.py --ip 10.0.2.2            # 10.0.2.2 = el PC visto desde el emulador
    emulator -avd <nombre> -dns-server 127.0.0.1

Requisitos: solo Python 3 (libreria estandar).
"""

import argparse
import socket
import struct
import threading
from datetime import datetime, timezone

DEFAULT_REDIRECT = ["netmarble.com", "netmarble.net", "galaxymx.com", "seed9.com"]
TYPE_A, TYPE_AAAA = 1, 28
TYPE_NAMES = {1: "A", 28: "AAAA", 5: "CNAME", 65: "HTTPS", 12: "PTR", 33: "SRV", 16: "TXT"}


def log(msg: str):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_question(packet: bytes):
    """Devuelve (nombre, tipo, fin_de_la_pregunta) de la primera pregunta."""
    pos, labels = 12, []
    while True:
        length = packet[pos]
        pos += 1
        if length == 0:
            break
        if length & 0xC0:
            raise ValueError("compresion en la pregunta")
        labels.append(packet[pos:pos + length].decode("ascii", "replace"))
        pos += length
    qtype, _qclass = struct.unpack_from(">HH", packet, pos)
    return ".".join(labels).lower(), qtype, pos + 4


def build_answer(query: bytes, question_end: int, ip: str = None) -> bytes:
    """Respuesta NOERROR con un registro A (o vacia si ip es None)."""
    flags = 0x8180                                  # respuesta, RD, RA, NOERROR
    header = query[:2] + struct.pack(">HHHHH", flags, 1, 1 if ip else 0, 0, 0)
    body = query[12:question_end]
    if ip:
        body += b"\xc0\x0c" + struct.pack(">HHIH", TYPE_A, 1, 30, 4) + socket.inet_aton(ip)
    return header + body


def matches(name: str, suffixes) -> bool:
    return any(name == s or name.endswith("." + s) for s in suffixes)


def handle(sock, data, addr, args):
    try:
        name, qtype, end = parse_question(data)
    except (ValueError, IndexError, struct.error):
        return
    tname = TYPE_NAMES.get(qtype, str(qtype))
    if matches(name, args.redirect):
        if qtype == TYPE_A:
            log(f"{name} {tname} -> {args.ip}  (REDIRIGIDO)")
            sock.sendto(build_answer(data, end, args.ip), addr)
        else:
            log(f"{name} {tname} -> vacio  (redirigido, sin registro)")
            sock.sendto(build_answer(data, end), addr)
        return
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as up:
            up.settimeout(4)
            up.sendto(data, (args.upstream, 53))
            reply, _ = up.recvfrom(4096)
        log(f"{name} {tname} -> reenviado")
        sock.sendto(reply, addr)
    except OSError as e:
        log(f"{name} {tname} -> fallo al reenviar ({e})")


def main():
    ap = argparse.ArgumentParser(description="DNS de redireccion para MFR revival")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=53)
    ap.add_argument("--ip", default="10.0.2.2", help="IP con la que se responde a los dominios redirigidos")
    ap.add_argument("--redirect", nargs="*", default=DEFAULT_REDIRECT,
                    help="sufijos de dominio a redirigir")
    ap.add_argument("--upstream", default="8.8.8.8", help="DNS real para el resto")
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.host, args.port))
    log(f"[fake_dns] udp://{args.host}:{args.port}  {args.redirect} -> {args.ip}; resto -> {args.upstream}")
    while True:
        try:
            data, addr = sock.recvfrom(4096)
        except ConnectionResetError:        # Windows: ICMP port-unreachable de un cliente que se fue
            continue
        threading.Thread(target=handle, args=(sock, data, addr, args), daemon=True).start()


if __name__ == "__main__":
    main()
