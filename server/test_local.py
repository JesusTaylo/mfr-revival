#!/usr/bin/env python3
"""
test_local.py -- prueba de extremo a extremo SIN el juego.

Levanta fake_gmc2 + fake_session en puertos libres y hace de cliente siguiendo
el mismo orden que el SDK de Netmarble:
    GMC2 constants -> sign-in (accessToken) -> sessionGroup -> TCP SignIn/Ping/Property

Solo demuestra que nuestros dos servidores son coherentes entre si y con
proto/session.proto. NO demuestra que el cliente real los acepte.

Uso:  python test_local.py
"""

import json
import socket
import struct
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import fake_gmc2
import fake_session
import game_messages
import gamewire
import pbwire as pb


def http_json(url, headers, method="GET"):
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def http_bytes(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.read()


def http_status(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def send_packet(sock, msg_type, sequence, payload):
    frame = (pb.f_str(1, "session") + pb.f_varint(2, msg_type)
             + pb.f_varint(3, sequence) + pb.f_bytes(4, payload))
    sock.sendall(struct.pack(">I", len(frame)) + frame)


def recv_packet(sock):
    def exact(n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            assert chunk, "el servidor cerro la conexion"
            buf += chunk
        return buf
    (length,) = struct.unpack(">I", exact(4))
    pkt = pb.parse(exact(length))
    return (pb.first_str(pkt, 1), pb.first(pkt, 2, 0), pb.first(pkt, 3, 0), pb.first(pkt, 4, b""))


def main():
    # Vectores conocidos del formato de cable (documentacion oficial de protobuf).
    assert pb.enc_varint(300) == bytes.fromhex("ac02")
    assert pb.f_varint(1, 150) == bytes.fromhex("089601")
    assert pb.f_str(2, "testing") == bytes.fromhex("120774657374696e67")
    assert pb.parse(bytes.fromhex("089601120774657374696e67")) == {1: [150], 2: [b"testing"]}
    assert pb.dec_varint(pb.enc_varint(-1), 0)[0] == (1 << 64) - 1

    session_srv = fake_session.SessionServer(("127.0.0.1", 0), fake_session.SessionHandler)
    http_srv = ThreadingHTTPServer(("127.0.0.1", 0), fake_gmc2.Handler)
    http_port, session_port = http_srv.server_address[1], session_srv.server_address[1]
    base = f"http://127.0.0.1:{http_port}"
    fake_gmc2.CONFIG.update(public_url=base, session_host="127.0.0.1", session_port=session_port)
    for srv in (session_srv, http_srv):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    pid, device_key = "0123456789ABCDEF0123456789ABCDEF", "FEDCBA9876543210FEDCBA9876543210"

    # 0) CDN del juego (FPSCDNConfig). Ruta vista en el cliente real; el cuerpo va
    #    cifrado con XOR de clave repetida (aqui una clave de prueba, no la real).
    key = b"clave-de-prueba"
    assert fake_gmc2.xor_cdn(b"abc", b"") == b"abc"
    assert fake_gmc2.xor_cdn(b"\x00\x00\x00\x00", b"\x01\x02\x03") == b"\x01\x02\x03\x01"
    fake_gmc2.CONFIG["cdn_key"] = key

    def cdn_json(path):
        raw = http_bytes(f"{base}{path}")
        assert not raw.startswith(b"{"), "el Config*.bin debe ir cifrado"
        return json.loads(fake_gmc2.xor_cdn(raw, key))

    r = cdn_json("/projects2/ConfigFiles/STORE/2.0.3/Config_AOS.bin")
    api_url = r["APISeverList"][0]["Detail"]["APIServerUrl_1"]
    assert api_url.startswith(base)
    assert r["TCPConnectionTimoutConfig"]["CONNECTION_TIMEOUT"] > 0
    r = cdn_json("/projects2/ConfigFiles/STORE/ZoneConfig_AOS.bin")
    assert r["MaintenanceOn"] is False and "ClientMinVersion" in r

    # 1) GMC2 (GMC2Network.getConstants)
    r = http_json(f"{base}/gmc2/v4/constants/netmarbles/versions/4.7"
                  "?localeCode=ko_kr&timezone=America%2FMexico_City&checksum=null",
                  {"Accept": "application/json", "GameCode": "marvelfr"})
    constants = r["resultData"]["constants"]
    assert r["errorCode"] == 0 and constants["tcpSecureEnabled"] == "false"
    assert all(k in constants for k in fake_gmc2.REQUIRED_URL_KEYS)

    # 1b) terminos de servicio (uiview.tos.terms.TermsNetworkImpl): lista vacia
    r = http_json(f"{constants['termsUrl']}/game/marvelfr/terms?country=US&locale=EN_US", {})
    assert r["resultCode"] == 0 and r["resultData"]["terms"] == []
    r = http_json(f"{constants['agreementUrl']}/agreement/multiple?playerId={pid}&gameCode=marvelfr", {})
    assert r["resultCode"] == 0 and r["resultData"]["agreementList"] == []

    # 2) sign-in (core.SessionNetwork.signIn)
    r = http_json(f"{base}/mobileauth/v2/players/{pid}/deviceKeys/{device_key}/accessToken"
                  "?nmDeviceKey=abc&countryCode=US&adId=",
                  {"Accept": "application/json", "GameCode": "marvelfr"})
    token = r["resultData"]["accessToken"]
    assert r["errorCode"] == 0 and token and "gameRegion" in r["resultData"]["player"]

    # 2b) API server del juego (FPSServerListPing): JSON en claro, sin XOR
    r = http_json(f"{api_url}/api_server/getserverlist?pid={pid}", {})
    assert r["code"] == 0 and r["account"] == []
    assert {s["region"] for s in r["dashboard"]} == set(fake_gmc2.REGIONS)
    assert all(isinstance(s["port"], int) and s["ip"] for s in r["dashboard"])
    r = http_json(f"{base}/api/account/api_server/findaccountdeleteinfo?pid={pid}", {})
    assert r["code"] == 0 and r["is_delete"] is False and r["now"] > 0

    # 2c) parches (FNEPatchService): lista de manifiestos vacia y version en texto
    manifests = f"{base}/projects2/Manifests/2.0.3_09ad5/STORE/AOS"
    r = http_json(f"{manifests}/dlcontent.manifestlist", {})
    assert r["version"] and r["files"] == []
    #     sin --patch-dir: relleno con los dos campos que el cliente lee sin comprobar
    fake_gmc2.CONFIG["patch_dir"] = None
    r = http_json(f"{manifests}/android_astc.manifestlist", {})
    assert r["ClientVersion"] == "2.0.3_09ad5" and r["BuildUrl"].endswith("/STORE/AOS")
    assert r["files"] == [] and isinstance(r["PatchVersion"], int)
    assert int(http_bytes(f"{manifests}/PatchVersion.txt")) >= 0
    assert http_status(f"{manifests}/Monster_pakchunk0R_200.manifest") == 404
    #     con --patch-dir: los ficheros del APK tal cual, byte a byte
    with tempfile.TemporaryDirectory() as tmp:
        files = {"android_astc.manifestlist": b'{"ClientVersion":"T","BuildUrl":"T/X","files":[]}',
                 "PatchVersion.txt": b"42", "a.manifest": bytes(range(256))}
        for name, data in files.items():
            (Path(tmp) / name).write_bytes(data)
        fake_gmc2.CONFIG["patch_dir"] = Path(tmp)
        for name, data in files.items():
            assert http_bytes(f"{manifests}/{name}") == data
        assert http_json(f"{manifests}/dlcontent.manifestlist", {})["files"] == []
        assert http_status(f"{manifests}/no-existe.manifest") == 404
        assert http_status(f"{manifests}/..") == 404
    fake_gmc2.CONFIG["patch_dir"] = None

    # 2d) constantes del SDK de informes de fallos ("result" debe ir al final)
    raw = http_bytes(f"{base}/v2/commonCs/getKey?localeCode=ko_kr&serviceCode=crashReport&zone=real")
    r = json.loads(raw)
    assert r["resCode"] == 0 and {"key": "API", "value": "1"} in r["result"]
    assert raw.endswith(b'"result":[{"key":"API","value":"1"}]}')
    assert http_status(f"{base}/v2/commonCs/getKey?serviceCode=otro") == 404

    # 3) sessionGroup (core.TCPSessionNetwork.sessionGroup)
    r = http_json(f"{base}/session/v2/sessionGroup?tls=false",
                  {"Accept": "application/json", "PlayerID": pid,
                   "AccessToken": token, "GameCode": "marvelfr"})
    ip, port = r["resultData"]["ip"], r["resultData"]["port"]
    assert (ip, port) == ("127.0.0.1", session_port)

    # ruta desconocida -> 404 (y queda registrada)
    try:
        http_json(f"{base}/projects2/algo", {})
        raise AssertionError("se esperaba 404")
    except urllib.error.HTTPError as e:
        assert e.code == 404

    # 4) sesion TCP (TCPSessionManager)
    with socket.create_connection((ip, port), timeout=5) as s:
        info = (pb.f_str(1, "marvelfr") + pb.f_str(2, pid) + pb.f_str(4, "1001")
                + pb.f_str(10, device_key))
        send_packet(s, 100, 1, pb.f_bytes(1, info) + pb.f_str(2, token))
        service, msg_type, seq, payload = recv_packet(s)
        res = pb.parse(payload)
        assert (service, msg_type, seq) == ("session", 101, 1)
        assert pb.first(res, 1, 0) == 0                       # errorCode SUCCESS
        echoed = pb.parse(pb.first(res, 3))
        assert pb.first_str(echoed, 2) == pid and pb.first_str(echoed, 4) == "1001"
        assert len(pb.first_str(echoed, 5)) == 32             # sid asignado

        send_packet(s, 200, 2, b"")
        assert recv_packet(s)[1:3] == (201, 2)

        prop = pb.f_str(1, "zone") + pb.f_str(2, "titan") + pb.f_varint(7, 1)
        send_packet(s, 400, 3, pb.f_bytes(1, prop))
        _, msg_type, seq, payload = recv_packet(s)
        assert (msg_type, seq) == (401, 3) and pb.first(pb.parse(payload), 3) == 1

        send_packet(s, 600, 4, b"")
        _, msg_type, seq, payload = recv_packet(s)
        assert (msg_type, seq) == (601, 4) and pb.parse(payload)[4] == [prop]

        send_packet(s, 500, 5, pb.f_bytes(1, pb.f_str(1, "zone")))
        _, msg_type, seq, payload = recv_packet(s)
        assert (msg_type, seq) == (501, 5) and pb.first(pb.parse(payload), 3) == 1

    http_srv.shutdown()
    session_srv.shutdown()

    # --- 5. Transporte del servidor de juego (gamewire): MSG_LOGIN_C2S como lo arma el cliente
    login = [("str", "certificate"), ("i32", 3), ("str", "a"), ("str", "b"), ("str", "c"),
             ("str", "d"), ("str", "e"), ("str", "f"), ("i64", 1234567890123), ("str", "g"),
             ("str", "h"), ("bool", True), ("i32", 7), ("str", "i"), ("str", "j"), ("bool", None)]
    body = gamewire.build_table(login)
    frame = gamewire.pack_frame(1001, body, tail=1)
    assert frame[:8] == struct.pack(">II", len(body) + 8, 1001) and frame[-4:] == b"\x01\0\0\0"
    stream = bytearray(frame + gamewire.pack_frame(1006, gamewire.build_table([]), tail=2) + frame[:5])
    frames = gamewire.split_frames(stream)
    assert [(f[0], f[2]) for f in frames] == [(1001, 1), (1006, 2)] and bytes(stream) == frame[:5]
    fields = {index: value for index, _size, value, _at in gamewire.read_table(frames[0][1])}
    assert fields == {i: v for i, (_k, v) in enumerate(login) if v is not None}, fields
    assert [k for k, _v in login] == game_messages.LOGIN_C2S_TYPES
    if gamewire.message_names():
        assert gamewire.message_name(1001) == "MSG_LOGIN_C2S"
        assert gamewire.message_id("MSG_LOGIN_S2C") == game_messages.MSG_LOGIN_S2C

    # MSG_LOGIN_S2C: raiz {hora, cuenta, listas vacias}; cuenta {1: id, 2: nombre, 21: tiempo}
    reply = game_messages.login_s2c(987654321012, "tester", server_time_ms=1_700_000_000_000)
    root = {index: (value, at) for index, _size, value, at in gamewire.read_table(reply)}
    assert root[0][0] == 1_700_000_000_000 and sorted(root) == [0, 1, 2, 3]
    account = {index: value for index, _size, value, _at in gamewire.table_at(reply, root[1][1])}
    assert account == {0: "", 1: 987654321012, 2: "tester", 21: 0}, account
    assert gamewire.vector_at(reply, root[2][1]) == [] == gamewire.vector_at(reply, root[3][1])
    nested = gamewire.build_table([("vec", [[("i32", 5), ("i32", 6)], [("u8", 1), ("i64", 2 ** 40)]])])
    first, second = gamewire.vector_at(nested, gamewire.read_table(nested)[0][3])
    assert [f[2] for f in gamewire.table_at(nested, first)] == [5, 6]
    assert [f[2] for f in gamewire.table_at(nested, second)] == [1, 2 ** 40]
    print("  gamewire: tramas, MSG_LOGIN_C2S y MSG_LOGIN_S2C correctos")

    # --- 6. Personajes: crear -> elegir, y la lista dentro del login
    def table(buf, at=None):
        fields = gamewire.read_table(buf) if at is None else gamewire.table_at(buf, at)
        return {index: (value, where) for index, _size, value, where in fields}

    gm = game_messages
    create = gamewire.build_table([("u8", 0), ("i32", gm.FIRST_HERO_TYPE)])
    assert {i: v for i, (v, _w) in table(create).items()} == {0: 0, 1: gm.FIRST_HERO_TYPE}
    created = gm.character_create_s2c(77001, gm.FIRST_HERO_TYPE)
    root = table(created)
    assert sorted(root) == [0, 1, 3]                        # 2 y 4 ausentes

    def numbers(buf, where, fmt):                           # vector de escalares apuntado desde `where`
        vec = where + struct.unpack_from("<I", buf, where)[0]
        (count,) = struct.unpack_from("<I", buf, vec)
        return list(struct.unpack_from(f"<{count}{fmt}", buf, vec + 4))

    assert numbers(created, root[3][1], "B") == [1]         # orden de heroes: numeros de ranura
    two = gm.character_create_s2c(77002, 3, heroes=[(77001, 5), (77002, 3)])
    assert numbers(two, table(two)[3][1], "B") == [1, 2]
    assert table(two, table(two)[0][1])[0][0] == 2          # el nuevo ocupa la ranura 2
    travel = gm.map_select_s2c(1, (10.0, -20.0, 30.5))
    root = table(travel)
    assert root[0][0] == 1 and numbers(travel, root[1][1], "f") == [10.0, -20.0, 30.5]
    spawn = gm.entity_spawn_s2c(77001, 4242, 103, "Hero", (1.0, 2.0, 3.0), stats=[(1, 5)])
    root = table(spawn)
    assert (root[0][0], root[1][0], root[2][0], root[3][0]) == (77001, 4242, gm.ENTITY_PC, 103)
    assert numbers(spawn, root[4][1], "f") == [1.0, 2.0, 3.0] and {11, 12, 16, 26, 27} <= set(root)
    timed = gm.entity_spawn_s2c(77001, 4242, 103, "Hero", spawn_time_ms=1_700_000_000_123)
    assert table(timed)[27][0] == 1_700_000_000_123
    assert table(gm.zone_time_s2c(1_700_000_000_456))[0][0] == 1_700_000_000_456
    assert gm.wire_vector((-65770.0, -10405.0, 112.0)) == (65770.0, 112.0, 10405.0)
    assert [str(v) for v in gm.wire_vector((0.0, 0.0, 0.0))] == ["0.0", "0.0", "0.0"]
    root = table(gm.entity_awake_s2c(77001))
    assert sorted(root) == [0] and root[0][0] == 77001
    root = table(gm.map_loading_complete_all_s2c(1_700_000_000_000))
    assert (root[0][0], root[1][0]) == (1, 1_700_000_000_000)
    root = table(gm.map_enter_s2c(7))
    assert sorted(root) == [0, 1] and (root[0][0], root[1][0]) == (0, 7)
    root = table(created)
    slot, entry = table(created, root[0][1]), table(created, root[1][1])
    assert (slot[1][0], slot[2][0]) == (77001, gm.FIRST_HERO_TYPE) == (entry[0][0], entry[1][0])
    flags = [("bool", True), ("bool", False), ("bool", True)]
    select = gamewire.build_table([("i64", 77001), ("i32", gm.FIRST_HERO_TYPE), ("table", flags),
                                   ("bool", False), ("table", flags)])
    root = table(select)
    assert [root[i][0] for i in (0, 1, 3)] == [77001, gm.FIRST_HERO_TYPE, 0]
    assert [v for v, _w in table(select, root[2][1]).values()] == [1, 0, 1]
    selected = {i: v for i, (v, _w) in table(gm.character_select_s2c(gm.FIRST_HERO_TYPE, 9)).items()}
    assert selected == {0: gm.FIRST_HERO_TYPE, 1: 9, 3: 0}
    deleted = {i: v for i, (v, _w) in table(gm.character_delete_s2c(77001, 1_700_000_600_000)).items()}
    assert deleted == {1: 77001, 2: 1_700_000_600_000}
    heroes = [(77001, gm.FIRST_HERO_TYPE), (77002, 3)]
    for body, slots_at, heroes_at in ((gm.login_s2c(77, "tester", heroes=heroes), 2, 3),
                                      (gm.character_list_s2c(heroes), 0, 1)):
        root = table(body)
        slots = [table(body, at) for at in gamewire.vector_at(body, root[slots_at][1])]
        entries = [table(body, at) for at in gamewire.vector_at(body, root[heroes_at][1])]
        assert [(s[1][0], s[2][0]) for s in slots] == heroes == [(e[0][0], e[1][0]) for e in entries]
    if gamewire.message_names():
        for name in ("CREATE_C2S", "CREATE_S2C", "DELETE_C2S", "DELETE_S2C", "LIST_S2C",
                     "SELECT_C2S", "SELECT_S2C"):
            assert gamewire.message_id("MSG_CHARACTER_" + name) == getattr(gm, "MSG_CHARACTER_" + name)
        assert gamewire.message_name(gm.MSG_MAP_SELECT_C2S) == "MSG_MAP_SELECT_C2S"
    print("  personajes: crear, elegir, borrar y listar correctos")

    print("\nOK: CDN config -> GMC2 -> sign-in -> sessionGroup -> TCP SignIn/Ping/Set/Get/Delete"
          " -> tramas del servidor de juego")


if __name__ == "__main__":
    main()
