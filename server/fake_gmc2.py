#!/usr/bin/env python3
"""
fake_gmc2.py  --  MFR Revival · Milestone 1 (revisado tras descompilar el cliente)

Gateway FALSO de la plataforma Netmarble + registrador de peticiones para
Marvel Future Revolution. Nacio como "fake GMC2"; ahora cubre las tres llamadas
REST que el SDK de Netmarble hace al gateway antes de abrir la sesion TCP.

Rutas y formatos leidos del cliente descompilado (v2.0.3, SDK 4.7.2.2) -- ver
notes/client-decompile-findings.md:

  GET .../ConfigFiles/{CDNType}/{version}/Config_AOS.bin     (CDN del juego, HTTP)
  GET .../ConfigFiles/{CDNType}/ZoneConfig_AOS.bin
      -> JSON cifrado con XOR de clave repetida (110 bytes, --cdn-key-file).
         Es lo PRIMERO que pide el cliente; sin esto no arranca.
         Visto en el cliente real: /projects2/ConfigFiles/STORE/2.0.3/Config_AOS.bin

  GET /gmc2/v4/constants/{serviceCode}/versions/{version}
        ?localeCode=..&timezone=..&checksum=..          cabecera GameCode
      -> {"errorCode":0,"errorMessage":..,"resultData":{"constants":{..}, ..}}

  GET /mobileauth/v2/players/{playerID}/deviceKeys/{deviceKey}/accessToken
        ?nmDeviceKey=..&countryCode=..&adId=..          cabecera GameCode
      -> {"errorCode":0,"resultData":{"accessToken":..,"player":{..},"cipherKeyList":[]}}
  PUT (misma ruta)  = refresco del token                cabecera AccessToken

  GET /session/v2/sessionGroup?tls=true|false
        cabeceras PlayerID, AccessToken, GameCode
      -> {"errorCode":0,"resultData":{"ip":..,"port":..}}   (a donde abrir el TCP)

  GET {termsUrl}/game/{gameCode}/terms        GET|POST {agreementUrl}/agreement/multiple
      -> terminos de servicio (lista vacia = nada que aceptar)

  GET /v2/commonCs/getKey?serviceCode=crashReport     (mobileapi.netmarble.com)
      -> constantes del SDK de informes de fallos; con ellas guarda el registro
         interno del juego (tools/game-log.ps1)

  GET {APIServerUrl}/api_server/getserverlist?pid=..  (API server del juego, HTTP)
  GET {AccountAPIURL}/api_server/findaccountdeleteinfo?pid=..
      -> lista de servidores (dashboard[]) y de cuentas (account[])

  GET .../Manifests/{build}/{CDNType}/{plataforma}/{fichero}   (parches, HTTP)
      -> dlcontent.manifestlist (lista vacia) y, desde --patch-dir, los ficheros
         que el propio APK trae: android_astc.manifestlist, PatchVersion.txt

  GET /nmss/{anio}/android/{zona}/{juego}/{version}/{fichero}   (nmss.gcdn.netmarble.com)
      -> ficheros de reglas de la libreria de seguridad NMSS (nmssgt.ssv y luego
         nmssgt.ssd), desde --nmss-dir.  Sin ellos la libreria bloquea el hilo
         principal en el login

Cualquier otra ruta se REGISTRA y recibe un 404: asi vemos que mas pide el
cliente (p.ej. lo que le pide al host del CDN) sin inventarnos respuestas.

Uso:
    python fake_gmc2.py --public-url http://192.168.1.50:8080 \
                        --session-host 192.168.1.50 --session-port 9000
    python fake_gmc2.py --port 443 --tls-cert cert.pem --tls-key key.pem ...

Requisitos: solo Python 3 (libreria estandar, sin dependencias).

OJO: los NOMBRES de campo son reales; los VALORES marcados con  # GUESS  son
relleno razonable y se ajustan viendo como reacciona el cliente.
"""

import argparse
import json
import re
import secrets
import ssl
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DEFAULT_CDN_KEY_FILE = Path(__file__).resolve().parent.parent / "work" / "cdn_xor_key.txt"
DEFAULT_PATCH_DIR = Path(__file__).resolve().parent.parent / "work" / "obb_update"
DEFAULT_NMSS_DIR = Path(__file__).resolve().parent.parent / "work" / "nmss"

# Constantes que el SDK exige encontrar (SessionNetwork.NETMARBLES_URLS).
REQUIRED_URL_KEYS = [
    "attributionUrl", "applicationSignUrl", "authUrl", "consultUrl", "couponUrl",
    "gameInfoUrl", "loginUrl", "logUrl", "marblePopUrl", "noticeUrl", "pushUrl",
    "reviewInfoUrl", "reviewUrl", "webviewUrl", "cafeUrl", "latencyUrl",
    "columbusPushUrl", "eventCalendarUrl",
]

# Otras constantes de tipo URL que algun modulo del SDK busca con getUrl("...").
# Si faltan, el modulo falla con "<clave> is null or empty" (visto con termsUrl:
# el juego se queda en bucle llamando a TermsOfService.show()). Apuntan todas a
# este servidor con la clave como prefijo de ruta, para ver en el log cual se usa.
EXTRA_URL_KEYS = [
    "termsUrl", "agreementUrl", "coppaUrl", "buyLimitUrl", "profilesUrl", "profile_api_url",
    "promotionUrl", "logContextUrl", "secureLogUrl", "fraudFrontUrl", "midUrl",
    "IAPGatewayUrl", "iapSubscriptionUrl", "marbleProductUrl", "gameGuideUrl",
    "selfCertificationUrl", "reviewConsultUrl", "forumApiUrl", "forumServerUrl",
    "forumWebViewUrl", "ovenUrl", "emailAuthUrl", "emailAuthTokenUrl", "emailAuthViewUrl",
    "channel_connect_url", "marblepop_url", "webview_url",
]

CONFIG = {
    "public_url": "http://127.0.0.1:8080",   # como nos ve el cliente
    "session_host": "127.0.0.1",             # donde escucha fake_session.py
    "session_port": 9000,
    "cdn_key": b"",                          # clave XOR de los Config*.bin (vacia = sin cifrar)
    "game_host": "127.0.0.1",                # servidor de juego que anuncia getserverlist
    "game_port": 9100,
    "patch_dir": None,                       # ficheros de parches sacados del APK (Path)
    "nmss_dir": None,                        # ficheros de reglas de NMSS (Path)
    "account": 0,                            # id de una cuenta ya creada que anuncia getserverlist
}

# --- Etapa CDN del juego (lado Unreal, ANTES del SDK de Netmarble) -------------
# Plantillas leidas de libUE4.so (FPSCDNConfig):
#   {CDNAddress}/ConfigFiles/{CDNType}/{version}/Config_AOS.bin
#   {CDNAddress}/ConfigFiles/{CDNType}/ZoneConfig_AOS.bin
# El cliente hace  contenido[i] ^= clave[i % len(clave)]  y SOLO entonces lo pasa a
# FJsonSerializer. Un JSON en claro acaba en "Failed to download configuration file".
# La clave se saca del libUE4.so propio con tools/extract_cdn_key.py.
RE_CDN_CONFIG = re.compile(r"/ConfigFiles/([^/]+)/([^/]+)/Config_([^/.]+)\.bin$")
RE_ZONE_CONFIG = re.compile(r"/ConfigFiles/([^/]+)/ZoneConfig_([^/.]+)\.bin$")

RE_GMC2 = re.compile(r"^/gmc2/v4/constants/([^/]+)/versions/([^/]+)/?$")
RE_ACCESS_TOKEN = re.compile(r"^/mobileauth/v2/players/([^/]+)/deviceKeys/([^/]+)/accessToken/?$")
RE_SESSION_GROUP = re.compile(r"^/session/v2/sessionGroup/?$")
# Terminos de servicio (com.netmarble.uiview.tos.terms.TermsNetworkImpl):
#   GET  {termsUrl}/game/{gameCode}/terms?country=..&locale=..      lista de terminos
#   GET  {termsUrl}/game/{gameCode}/terms/{termsCode}?...           un termino
#   GET  {agreementUrl}/agreement/multiple?playerId=..&gameCode=..  lo ya aceptado
#   POST {agreementUrl}/agreement/multiple                          guardar aceptacion
# OJO: este modulo usa "resultCode"/"resultMessage", no "errorCode".
RE_TERMS = re.compile(r"/game/([^/]+)/terms(?:/([^/]+))?/?$")
RE_AGREEMENT = re.compile(r"/agreement/multiple/?$")
# API server del juego (lado Unreal, tras el sign-in del SDK):
#   GET {APIServerUrl}/api_server/getserverlist?pid={playerID}
# JSON en claro (aqui NO hay XOR). El prefijo de la ruta dice que URL de la config
# eligio el cliente: /api/account = AccountAPIURL, /api/region<N> = APIServerUrl_<N>.
RE_SERVER_LIST = re.compile(r"/api/([^/]+)/api_server/getserverlist/?$")
#   GET {AccountAPIURL}/api_server/findaccountdeleteinfo?pid={playerID}
# Lo pide la pantalla de titulo tras cargar las tablas y precompilar shaders.
RE_ACCOUNT_DELETE = re.compile(r"/api/([^/]+)/api_server/findaccountdeleteinfo/?$")
# Parches (FNEPatchService), tras elegir servidor:
#   GET {CDN}/Manifests/{version}_{md5[:5]}/{CDNType}/{plataforma}/dlcontent.manifestlist
# Visto: /projects2/Manifests/2.0.3_09ad5/STORE/AOS/dlcontent.manifestlist
#   GET .../Manifests/{...}/PatchVersion.txt   -> un entero decimal en texto
# GMC2 "antiguo" (mobileapi.netmarble.com). Lo usa el SDK de informes de fallos:
#   GET /v2/commonCs/getKey?serviceCode=crashReport&localeCode=..&zone=..&checksum=..
RE_COMMON_CS = re.compile(r"/v2/commonCs/getKey/?$")

# Ficheros del sistema de parches: /Manifests/{build}/{CDNType}/{plataforma}/{fichero}
RE_PATCH_FILE = re.compile(r"/Manifests/([^/]+)/([^/]+)/([^/]+)/([^/]+)$")

# Libreria de seguridad NMSS (libnmsssa.so): al arrancar y otra vez en el login baja
# por HTTP sus ficheros de reglas: nmssgt.ssv (16 bytes) y, cuando ese llega bien,
# nmssgt.ssd.  Con un 404 reintenta y, en el login,
# NmssSa.getCertValue() se queda esperando en el hilo principal de Android: el juego
# no manda MSG_ACCOUNT_LIST_C2S y Android acaba mostrando "no responde".
RE_NMSS_FILE = re.compile(r"^/nmss/.+/([^/]+)$")
DLCONTENT_MANIFESTLIST = "dlcontent.manifestlist"
PATCH_VERSION_FILE = "PatchVersion.txt"
# Relleno cuando no hay --patch-dir. El cliente guarda su version local en
# Update/PatchVersion.txt y la lee con strtol.                          # GUESS valor
PATCH_VERSION = "0"
REGIONS = range(0, 6)                        # GUESS: valores validos del enum de region


def cdn_config() -> dict:
    """
    Config_AOS.bin. Los NOMBRES de campo y su tipo (string/bool/numero/array/objeto)
    salen de FPSCDNConfig::LoadCDNConfigFromJsonString. El ANIDAMIENTO exacto y los
    valores son una reconstruccion sin validar contra el cliente  (# GUESS todo).
    """
    api = CONFIG["public_url"].rstrip("/") + "/api"
    off = {"USE_STATE": 0}
    return {
        "AndroidMarketURL": "", "IOSMarketURL": "",
        "UseSingular": False, "SingularDelay": 0, "UseIDFA": False, "LogPSO": False,
        "SkipMemberLogin": False, "UseCountryCheck": False, "UseLanguage": [],
        "UseAccessRevision": False, "AccessRevision": [],
        "UseAccessBuildRevision": False, "AccessBuildRevision": [],
        "UseOnDemendPatch": False, "UsePartPatch": False, "ImpactAllSkipYn": False,
        "ShowNetworkErrorToast": True, "UseMergediOSChunk": False, "UseLowMaterial": False,
        "RecommendRegion": [], "ExecCmds": [],
        "InfiniteLoopDetectConfig": {**off, "DETECT_DURATION_SEC": 0},
        "SpeedHackDetectConfig": {**off, "USE_BANISHMENT": 0, "USE_ADJUST_RTT": 0,
                                  "CHECK_ACCUMULATE_TIME": 0, "CHECK_SPEED_RATIO": 0,
                                  "CHECK_DETECT_COUNT": 0, "CHECK_CLEAR_RTT": 0},
        "TCPConnectionTimoutConfig": {**off, "CONNECTION_TIMEOUT": 10, "RESPONSE_TIMEOUT": 10},
        "APIServerType": "real",
        "APISeverList": [{                      # (sic) asi lo escribe el cliente
            "Type": "real",
            "NetmarbleSZone": "real",           # zona que el juego le fija al SDK de Netmarble
            "UseFakeAD": False,
            "AccountAPIURL": f"{api}/account",
            # SearchAPIServer busca la clave "APIServerUrl_<region>". Cada region lleva
            # su propio prefijo para ver en el log cual elige el cliente.
            "Detail": {f"APIServerUrl_{region}": f"{api}/region{region}" for region in REGIONS},
        }],
    }


def zone_config() -> dict:
    """ZoneConfig_AOS.bin -- campos de FPSCDNConfig::LoadZoneConfigFromJsonString."""
    return {
        "MaintenanceOn": False,
        "MaintenanceRegion": [],
        "ClientMinVersion": "2.0.3",            # GUESS: version del APK
        "ClientRecommendedVersion": "2.0.3",    # GUESS
        "IsRecommendServerTab": False,          # GUESS
        "IsRecommendServerPing": False,         # GUESS
    }


def xor_cdn(data: bytes, key: bytes) -> bytes:
    """Cifra/descifra un Config*.bin (XOR de clave repetida; es su propia inversa)."""
    if not key:
        return data
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def envelope(result_data: dict) -> dict:
    return {"errorCode": 0, "errorMessage": "Success", "resultData": result_data}


def gmc2_constants(client_ip: str) -> dict:
    base = CONFIG["public_url"].rstrip("/")
    constants = {key: f"{base}/{key}"                                 # GUESS: todas hacia nosotros
                 for key in REQUIRED_URL_KEYS + EXTRA_URL_KEYS}
    constants["authUrl"] = base
    constants["loginUrl"] = base
    # Confirmado: si no es "false", el socket de sesion se abre con TLS.
    constants["tcpSecureEnabled"] = "false"
    constants["useLogger"] = "false"
    return envelope({
        "constants": constants,
        "checksum": "mfr-revival-2",         # el cliente lo guarda y lo reenvia
        "geolocation": "US",                 # GUESS: codigo de pais
        "clientIp": client_ip,
        "geoIp": {"isoCity": ""},            # GUESS
    })


def access_token(player_id: str) -> dict:
    return envelope({
        "accessToken": "mfr-" + secrets.token_hex(16),   # pasa a ser el GameToken
        "player": {                                      # campos leidos: gameRegion, joinedCountryCode
            "playerId": player_id,                       # GUESS
            "gameRegion": "",                            # GUESS
            "joinedCountryCode": "US",                   # GUESS
        },
        "cipherKeyList": [],                             # GUESS: vacio
    })


def terms(single: bool) -> dict:
    """
    Sin terminos que aceptar: con la lista vacia TermsOfServiceManager devuelve
    RESULT_CLOSED_TERMS_EMPTY y no muestra ningun dialogo.
    """
    return {"resultCode": 0, "resultMessage": "Success",
            "resultData": {"terms": None if single else []}}


def agreement() -> dict:
    return {"resultCode": 0, "resultMessage": "Success", "resultData": {"agreementList": []}}


def server_list() -> dict:
    """
    Respuesta de getserverlist. Nombres y tipos leidos de
    FPSServerListPing::ResponseGetServerListHTTP (libUE4.so 0x38cbddc):
      raiz:       code (entero; != 0 es error), is_white_user, server_random_recommend,
                  server_random_list, server_recommend_disable (bool opcionales),
                  is_predownload (entero), dashboard[] y account[]
      dashboard:  ip (texto) y 15 enteros
      account:    un elemento por personaje ya creado: last_play_time, create_time,
                  delete_expire_time (numeros), name, entity_id, character_info (texto),
                  server_id, prev_server_id, squad_level (enteros), is_delete, is_impact (bool)
    Los VALORES son relleno: un servidor por region, todos hacia el servidor de juego
    falso, y ninguna cuenta (jugador nuevo).                             # GUESS todo

    Con --account se anuncia una cuenta en el primer servidor.  El cliente preselecciona
    el servidor de la cuenta con mayor last_play_time (0x38cdae8); sin cuentas no
    preselecciona ninguno y el boton de inicio abre la ventana de lista de servidores.
    character_info son dos enteros separados por '-' (0x38cd65c).        # GUESS su significado
    """
    dashboard = [{
        "server_id": region + 1, "region": region,
        "ip": CONFIG["game_host"], "port": CONFIG["game_port"],
        "badge": 0, "saturation_badge": 0, "restriction_badge": 0,
        "is_ios_inspect": 0, "is_aos_inspect": 0, "possible_white_list_user": 0,
        "category": 0, "category_order": 0, "region_order": region, "server_order": 0,
        "waiting_users": 0, "max_waiting_users": 0,
    } for region in REGIONS]
    now = int(datetime.now(timezone.utc).timestamp())
    return {
        "code": 0,
        "is_white_user": False,
        "server_random_recommend": False, "server_random_list": False,
        "server_recommend_disable": False,
        "is_predownload": 0,
        "dashboard": dashboard,
        "account": [{
            "name": "Revival", "entity_id": str(CONFIG["account"]), "character_info": "180-1",
            "server_id": dashboard[0]["server_id"], "prev_server_id": 0, "squad_level": 1,
            "last_play_time": now - 3600, "create_time": now - 86400, "delete_expire_time": 0,
            "is_delete": False, "is_impact": False,
        }] if CONFIG["account"] else [],
    }


def account_delete_info() -> dict:
    """
    Respuesta de findaccountdeleteinfo, leida de
    UPSCDNTitleWidget::ResponseCheckAccountDelete (libUE4.so 0x421099c):
      code (entero; 0 = bien), delete_expire_time y now (numeros), is_delete (bool opcional).
    Aqui: la cuenta no esta marcada para borrarse.                       # GUESS valores
    """
    return {"code": 0, "is_delete": False, "delete_expire_time": 0,
            "now": int(datetime.now(timezone.utc).timestamp())}


def manifest_list() -> dict:
    """
    dlcontent.manifestlist. Formato leido del analizador (libUE4.so 0x6b0fd54):
      version (texto, obligatorio y no vacio) y files[] con name, hash, remotefile
      (texto) y size (numero).
    Lista vacia = "no hay contenido descargable". Los ficheros reales estaban en el
    CDN de Netmarble y no se tienen.                                    # GUESS version
    """
    return {"version": "1", "files": []}


def patch_manifest_list(build: str, url_dir: str) -> dict:
    """
    <plataforma>.manifestlist (android_astc.manifestlist). NO es el formato de
    dlcontent: lo lee otro analizador (libUE4.so 0x6afd3dc).
      ClientVersion, BuildUrl  texto, OBLIGATORIOS: se leen sin comprobar que
                               existan; si faltan el cliente muere con SIGSEGV.
      MergedManifestlist, FullPatched  booleanos opcionales
      PatchVersion             entero
      files[]                  filename, uniqueFilename, URL, hash, hash256 (texto)
                               y length (numero)
      localize, shader, partpatch  objetos opcionales
    Solo es el RELLENO para cuando no hay --patch-dir: el APK trae el fichero
    real (ver tools/extract_patch_manifests.py) y lo normal es servir ese. Con
    este relleno el cliente no instala el contenido que lleva dentro y muere al
    cargar /Game/GameData/tabledata/Etc/TableManager.
                                                  # GUESS ClientVersion, BuildUrl
    """
    return {
        "ClientVersion": build,
        "BuildUrl": url_dir,
        "MergedManifestlist": False,
        "PatchVersion": int(PATCH_VERSION),
        "FullPatched": True,
        "files": [],
    }


def crash_report_constants(client_ip: str) -> dict:
    """
    Constantes del SDK de informes de fallos (net.netmarble.crash.impl.t):
      resCode  0 = usar "result"; 1 = error; 2 = sin cambios
      result   lista de {key, value}; con API="1" el SDK se inicializa.
    Interesa que se inicialice: el juego le pasa sus mensajes internos
    ("[MONSTER] ...") como migas y el SDK las guarda en
    <datos de la app>/files/nmscrash/bc_current/, que es el unico registro del
    cliente que se puede leer (ver tools/game-log.ps1).
    "result" va al final: el SDK calcula su checksum cortando el texto ahi.
    """
    return {"resCode": 0, "geoLocation": "US", "clientIp": client_ip,
            "result": [{"key": "API", "value": "1"}]}


def patch_file(name: str) -> bytes | None:
    """Fichero de parches tal cual lo trae el APK del usuario (--patch-dir), o None."""
    root = CONFIG["patch_dir"]
    if root is None or name in ("", ".", "..") or "\\" in name:
        return None
    f = root / name
    return f.read_bytes() if f.is_file() else None


def nmss_file(name: str) -> bytes | None:
    """Fichero de reglas de NMSS guardado por el usuario en --nmss-dir, o None."""
    root = CONFIG["nmss_dir"]
    if root is None or name in (".", "..") or "\\" in name:
        return None
    f = root / name
    return f.read_bytes() if f.is_file() else None


def session_group() -> dict:
    return envelope({"ip": CONFIG["session_host"], "port": CONFIG["session_port"]})


class Handler(BaseHTTPRequestHandler):
    server_version = "FakeNetmarbleGateway/0.2"

    def _log_request(self, body: bytes, note: str):
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        print(f"\n===== {ts}  {self.command} {self.path}   [{note}] =====")
        for k, v in self.headers.items():
            print(f"  {k}: {v}")
        if body:
            try:
                print("  BODY:", body.decode("utf-8"))
            except UnicodeDecodeError:
                print("  BODY(hex):", body[:256].hex())
        print("=" * 50, flush=True)

    def _send_bytes(self, status: int, content_type: str, payload: bytes):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, status: int, obj: dict):
        self._send_bytes(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

    def _send_cdn(self, obj: dict):
        self._send_bytes(200, "application/octet-stream",
                         xor_cdn(json.dumps(obj).encode("utf-8"), CONFIG["cdn_key"]))

    def _handle(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length else b""
        path = urlsplit(self.path).path

        if self.command == "GET" and (m := RE_CDN_CONFIG.search(path)):
            self._log_request(body, f"CDN config  CDNType={m.group(1)} version={m.group(2)} "
                                    f"plataforma={m.group(3)}")
            self._send_cdn(cdn_config())
        elif self.command == "GET" and (m := RE_ZONE_CONFIG.search(path)):
            self._log_request(body, f"Zone config  CDNType={m.group(1)} plataforma={m.group(2)}")
            self._send_cdn(zone_config())
        elif self.command == "GET" and RE_GMC2.match(path):
            self._log_request(body, "GMC2 constants")
            self._send_json(200, gmc2_constants(self.client_address[0]))
        elif self.command in ("GET", "PUT") and (m := RE_ACCESS_TOKEN.match(path)):
            self._log_request(body, "sign-in" if self.command == "GET" else "refresh token")
            self._send_json(200, access_token(m.group(1)))
        elif self.command == "GET" and RE_SESSION_GROUP.match(path):
            self._log_request(body, "sessionGroup")
            self._send_json(200, session_group())
        elif self.command == "GET" and (m := RE_TERMS.search(path)):
            self._log_request(body, f"terminos  gameCode={m.group(1)} termsCode={m.group(2)}")
            self._send_json(200, terms(single=m.group(2) is not None))
        elif self.command in ("GET", "POST") and RE_AGREEMENT.search(path):
            self._log_request(body, "acuerdos de terminos")
            self._send_json(200, agreement())
        elif self.command == "GET" and (m := RE_SERVER_LIST.search(path)):
            self._log_request(body, f"lista de servidores  via={m.group(1)}")
            self._send_json(200, server_list())
        elif self.command == "GET" and (m := RE_ACCOUNT_DELETE.search(path)):
            self._log_request(body, f"borrado de cuenta pendiente?  via={m.group(1)}")
            self._send_json(200, account_delete_info())
        elif (self.command == "GET" and RE_COMMON_CS.search(path) and CONFIG.get("crash_sdk", True)
              and parse_qs(urlsplit(self.path).query).get("serviceCode") == ["crashReport"]):
            self._log_request(body, "constantes del SDK de informes de fallos")
            self._send_bytes(200, "application/json; charset=utf-8",
                             json.dumps(crash_report_constants(self.client_address[0]),
                                        separators=(",", ":")).encode("utf-8"))
        elif self.command == "GET" and (m := RE_PATCH_FILE.search(path)):
            build, name = m.group(1), m.group(4)
            real = patch_file(name)
            if name == DLCONTENT_MANIFESTLIST:
                self._log_request(body, f"parches  build={build} fichero={name} (lista vacia)")
                self._send_json(200, manifest_list())
            elif real is not None:
                self._log_request(body, f"parches  build={build} fichero={name} "
                                        f"(copia del APK, {len(real)} bytes)")
                self._send_bytes(200, "application/octet-stream", real)
            elif name.endswith(".manifestlist"):
                self._log_request(body, f"parches  build={build} fichero={name} (RELLENO)")
                url_dir = CONFIG["public_url"] + path[:path.rfind("/")]
                self._send_json(200, patch_manifest_list(build, url_dir))
            elif name == PATCH_VERSION_FILE:
                self._log_request(body, f"parches  build={build} fichero={name} (RELLENO)")
                self._send_bytes(200, "text/plain", PATCH_VERSION.encode("ascii"))
            else:
                self._log_request(body, f"parches  build={build} fichero={name} NO DISPONIBLE -> 404")
                self._send_json(404, {"errorCode": 404, "errorMessage": "Not Found"})
        elif self.command == "GET" and (m := RE_NMSS_FILE.search(path)):
            real = nmss_file(m.group(1))
            if real is not None:
                self._log_request(body, f"NMSS  fichero={m.group(1)} ({len(real)} bytes)")
                self._send_bytes(200, "application/octet-stream", real)
            else:
                self._log_request(body, f"NMSS  fichero={m.group(1)} NO DISPONIBLE -> 404 "
                                        f"(ver --nmss-dir)")
                self._send_json(404, {"errorCode": 404, "errorMessage": "Not Found"})
        else:
            self._log_request(body, "RUTA DESCONOCIDA -> 404")
            self._send_json(404, {"errorCode": 404, "errorMessage": "Not Found"})

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _handle

    def log_message(self, *args):      # silenciar el log por defecto (usamos el nuestro)
        pass


def main():
    ap = argparse.ArgumentParser(description="Fake Netmarble gateway (GMC2 + auth + sessionGroup)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--public-url", help="URL base con la que el cliente llega a este servidor")
    ap.add_argument("--session-host", help="IP de fake_session.py que se le da al cliente")
    ap.add_argument("--session-port", type=int, default=9000)
    ap.add_argument("--game-host", help="IP del servidor de juego que anuncia getserverlist "
                                        "(por defecto, la de --session-host)")
    ap.add_argument("--game-port", type=int, default=9100)
    ap.add_argument("--account", type=int, default=0, metavar="ID_DE_CUENTA",
                    help="anunciar en getserverlist una cuenta ya creada en el primer servidor "
                         "(el cliente lo preselecciona); por defecto ninguna: jugador nuevo")
    ap.add_argument("--gateway", help="(obsoleto) http://IP:PUERTO del session server")
    ap.add_argument("--tls-cert", help="certificado PEM para servir HTTPS")
    ap.add_argument("--tls-key", help="clave privada PEM")
    ap.add_argument("--cdn-key-file", type=Path, default=DEFAULT_CDN_KEY_FILE,
                    help="clave XOR de Config_AOS.bin/ZoneConfig_AOS.bin "
                         "(la genera tools/extract_cdn_key.py; por defecto work/cdn_xor_key.txt)")
    ap.add_argument("--patch-dir", type=Path, default=DEFAULT_PATCH_DIR,
                    help="ficheros de parches sacados del APK del usuario "
                         "(tools/extract_patch_manifests.py; por defecto work/obb_update)")
    ap.add_argument("--nmss-dir", type=Path, default=DEFAULT_NMSS_DIR,
                    help="carpeta con nmssgt.ssv y nmssgt.ssd, los ficheros de reglas de "
                         "la libreria de seguridad NMSS (por defecto work/nmss; "
                         "server/README.md dice de donde salen)")
    ap.add_argument("--no-crash-sdk", action="store_true",
                    help="no dar al SDK de informes de fallos sus constantes: no se inicia, el "
                         "juego no guarda su registro (tools/game-log.ps1) y, a cambio, una caida "
                         "deja siempre un tombstone de Android con la traza")
    args = ap.parse_args()
    CONFIG["crash_sdk"] = not args.no_crash_sdk

    if args.nmss_dir.is_dir():
        CONFIG["nmss_dir"] = args.nmss_dir
        print(f"[fake_gmc2] ficheros de NMSS: {args.nmss_dir}")
    if args.patch_dir.is_dir():
        CONFIG["patch_dir"] = args.patch_dir
        print(f"[fake_gmc2] ficheros de parches: {args.patch_dir}")
    else:
        print(f"[fake_gmc2] AVISO: no existe {args.patch_dir}; se servira un manifiesto de "
              "relleno y el cliente no instalara su contenido. "
              "Ejecuta tools/extract_patch_manifests.py.")

    if args.cdn_key_file.is_file():
        CONFIG["cdn_key"] = args.cdn_key_file.read_bytes().strip()
        print(f"[fake_gmc2] clave CDN cargada ({len(CONFIG['cdn_key'])} bytes)")
    else:
        print(f"[fake_gmc2] AVISO: no existe {args.cdn_key_file}; los Config*.bin iran SIN cifrar "
              "y el cliente real los rechazara. Ejecuta tools/extract_cdn_key.py.")

    session_host, session_port = args.session_host, args.session_port
    if args.gateway:                   # compatibilidad con la linea de comandos antigua
        old = urlsplit(args.gateway)
        session_host = session_host or old.hostname
        session_port = old.port or session_port
    CONFIG["session_host"] = session_host or "127.0.0.1"
    CONFIG["session_port"] = session_port
    CONFIG["game_host"] = args.game_host or CONFIG["session_host"]
    CONFIG["game_port"] = args.game_port
    CONFIG["account"] = args.account
    scheme = "https" if args.tls_cert else "http"
    CONFIG["public_url"] = args.public_url or f"{scheme}://{CONFIG['session_host']}:{args.port}"

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    if args.tls_cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(args.tls_cert, args.tls_key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)

    print(f"[fake_gmc2] escuchando en {scheme}://{args.host}:{args.port}")
    print(f"[fake_gmc2] URL publica para las constantes = {CONFIG['public_url']}")
    print(f"[fake_gmc2] session server anunciado = {CONFIG['session_host']}:{CONFIG['session_port']}")
    print(f"[fake_gmc2] servidor de juego anunciado = {CONFIG['game_host']}:{CONFIG['game_port']}")
    print("[fake_gmc2] registra TODA peticion; las rutas desconocidas reciben 404.\n", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
