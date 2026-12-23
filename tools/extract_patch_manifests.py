#!/usr/bin/env python3
"""
extract_patch_manifests.py -- saca del APK del usuario los ficheros del sistema
de parches que el juego trae dentro (mecanismo "PatchInBuild").

El APK de MFR 2.0.3 lleva en assets/main.obb.png (un ZIP sin comprimir) el
contenido base ya empaquetado:

    Monster/Content/Update/android_astc.manifestlist   lista de manifiestos
    Monster/Content/Update/Monster_pakchunk*.manifest  uno por paquete (binario UE4)
    Monster/Content/Update/PatchVersion.txt            version de parche del build
    Monster/Content/Update/Install/pakchunk*.pak       el contenido (NO se extrae)

fake_gmc2.py sirve estos mismos ficheros (--patch-dir) cuando el cliente pide
/Manifests/{build}/{CDNType}/{plataforma}/...: asi el servidor anuncia
exactamente lo que el cliente ya trae y no hay nada que descargar.

Son ficheros de Netmarble: se quedan en work/ (ignorado por git), no en el repo.

Uso:
    python tools/extract_patch_manifests.py work/resign/base.apk
    python tools/extract_patch_manifests.py juego.apk -o work/obb_update
"""

import argparse
import json
import sys
import zipfile
from pathlib import Path

OBB_ENTRY = "assets/main.obb.png"
UPDATE_DIR = "Monster/Content/Update/"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "work" / "obb_update"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("apk", type=Path, help="APK del juego (el del usuario)")
    ap.add_argument("-o", "--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    with zipfile.ZipFile(args.apk) as apk:
        try:
            info = apk.getinfo(OBB_ENTRY)
        except KeyError:
            sys.exit(f"{args.apk} no contiene {OBB_ENTRY}")
        if info.compress_type != zipfile.ZIP_STORED:
            sys.exit(f"{OBB_ENTRY} esta comprimido; extraelo a un fichero y pasalo como APK")
        with apk.open(info) as raw, zipfile.ZipFile(raw) as obb:
            wanted = [i for i in obb.infolist()
                      if i.filename.startswith(UPDATE_DIR) and not i.is_dir()
                      and "/" not in i.filename[len(UPDATE_DIR):]]
            if not wanted:
                sys.exit(f"el OBB no tiene ficheros en {UPDATE_DIR}")
            args.out.mkdir(parents=True, exist_ok=True)
            for i in wanted:
                (args.out / i.filename[len(UPDATE_DIR):]).write_bytes(obb.read(i))
            paks = [i for i in obb.infolist() if i.filename.endswith(".pak")]

    print(f"{len(wanted)} ficheros -> {args.out}")
    version = args.out / "PatchVersion.txt"
    if version.is_file():
        print("PatchVersion.txt:", version.read_text(encoding="ascii").strip())
    for lst in sorted(args.out.glob("*.manifestlist")):
        d = json.loads(lst.read_text(encoding="utf-8-sig"))
        print(f"{lst.name}: ClientVersion={d.get('ClientVersion')} BuildUrl={d.get('BuildUrl')} "
              f"PatchVersion={d.get('PatchVersion')} FullPatched={d.get('FullPatched')} "
              f"files={len(d.get('files', []))}")
    print(f"contenido en el APK: {len(paks)} .pak, "
          f"{sum(i.file_size for i in paks) / 2**20:.0f} MB (no extraidos)")


if __name__ == "__main__":
    main()
