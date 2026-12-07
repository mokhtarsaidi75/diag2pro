# -*- coding: utf-8 -*-
"""Contrôle automatique exécuté sur Windows (GitHub Actions) AVANT la fabrication de l'exe.
Utilise la vraie bibliothèque pywebview et le vrai moteur de ecu_performance.py, sans afficher de fenêtre."""
import os, sys, time, json, random, tempfile, importlib.util, shutil

ROOT = os.path.join(tempfile.gettempdir(), "hx_smoke")
shutil.rmtree(ROOT, ignore_errors=True)
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME)
os.environ["USERPROFILE"] = HOME
os.environ["HOME"] = HOME
FAIL = []
def check(nom, ok, detail=""):
    print(("OK     " if ok else "ECHEC  ") + nom + (("  -- " + str(detail)) if detail else ""))
    if not ok:
        FAIL.append(nom)

import webview
check("pywebview importé", True, getattr(webview, "__version__", "?"))
spec = importlib.util.spec_from_file_location("app", os.path.join(os.path.dirname(__file__), "..", "ecu_performance.py"))
ep = importlib.util.module_from_spec(spec); spec.loader.exec_module(ep)
check("HOME du logiciel = dossier utilisateur de test", ep.HOME == HOME, ep.HOME)
for k in ("open", "folder", "save"):
    try:
        v = ep._dlg(k); check("type de fenêtre '%s' disponible" % k, v is not None, v)
    except Exception as e:
        check("type de fenêtre '%s' disponible" % k, False, e)

# base de test à la même structure que DIAG2PRO, avec des noms très longs (> 260 caractères au total)
db = os.path.join(HOME, "DIAG2PRO DATABASE [STAGE1 - STAGE 2 - STAGE 3]")
pack = os.path.join(db, "DIAG2PRO PACK STAGE1.2.3")
os.makedirs(os.path.join(db, "_A_VERIFIER_DIAG2PRO"))
rnd = random.Random(1)
def put(brand, name, data):
    d = ep.long_path(os.path.join(pack, brand))
    os.makedirs(d, exist_ok=True)
    with open(ep.long_path(os.path.join(pack, brand, name)), "wb") as f:
        f.write(data)
    return os.path.join(pack, brand, name)
o = bytearray(rnd.randbytes(2097152)); o[4096:4130] = b"EDC17_C06 0281017324 1037512345"
s1 = bytearray(o)
for i in range(0x42000, 0x42400, 3):
    s1[i] = (s1[i] + 0x14) & 255
longname = "BMW_320d_E90_2008_Turbo-Diesel__130KWKW_Bosch__O_73S3KB082A_" + "X" * 150 + "_501612"
po = put("BMW", longname + "_52E1.Original", bytes(o))
put("BMW", longname + "_423D.Stage1", bytes(s1))
put("BMW", longname + "_9A9A.Stage2+_DPF_OFF", bytes(s1))
for b in ("Audi", "VW"):
    x = bytes(rnd.randbytes(524288)); y = bytearray(x); y[100:110] = b"\x01" * 10
    put(b, b + "_A4_Bosch_0281012345_1111.Original", x); put(b, b + "_A4_Bosch_0281012345_2222.Stage1", bytes(y))
check("chemin de plus de 260 caractères", len(po) > 260, len(po))
check("lecture complète d'un chemin long", ep.read_full(po) == bytes(o))

api = ep.Api()
t0 = time.time(); st = api.state()
check("base trouvée sans fenêtre", (api.base or "").endswith("DIAG2PRO PACK STAGE1.2.3"), api.base)
check("une seule marque : BMW (Audi et VW de la base ignorés)", st.get("brands") == ["BMW"], st)
api.index_all()
while not api.index_status().get("all_done") and time.time() - t0 < 120:
    time.sleep(0.2)
check("analyse de la base terminée", api.index_status().get("all_done"), api.index_status())
check("calculateurs BMW", api.get_ecus("BMW") == ["Bosch EDC17C06"], api.get_ecus("BMW"))
check("logo BMW intégré", (api.get_logo("BMW") or "").startswith("data:image/png;base64,"))

def inject(data, name="client.bin"):
    p = os.path.join(HOME, name)
    with open(p, "wb") as f:
        f.write(data)
    d = ep.read_full(p)
    import hashlib
    api.cur = {"path": p, "data": d, "name": name, "size": len(d), "sha": hashlib.sha1(d).hexdigest(), "ids": ep.ids_in_bytes(d)}
    api.cur_match = None; api.result = None

inject(bytes(o))
m = api.identify()
check("original reconnu (stock) avec Stage 1 seul", m.get("status") == "stock" and m.get("stages") == ["Stage1"], m)
r = api.generate("BMW", m.get("ecu"), "Stage1")
check("Stage 1 généré = Stage 1 de la base", api.result == bytes(s1), r.get("error"))
inject(bytes(s1), "deja.bin")
m = api.identify()
check("fichier déjà Stage 1 bloqué", m.get("status") == "stage" and m.get("stages") == [], m)
check("génération refusée sur fichier déjà modifié", "SÉCURITÉ" in (api.generate("BMW", "Bosch EDC17C06", "Stage1").get("error") or ""))


# transfert vers un logiciel absent de la base (moteur seul, données synthétiques)
import random as _rd
_r = _rd.Random(7)
_B = bytes(_r.randbytes(1 << 20))
def _var(shift, tag):
    d = bytearray(_B[:0x30000] + _r.randbytes(shift) + _B[0x30000:])[:1 << 20]
    d[0x5000:0x5000 + len(tag)] = tag
    s_ = bytearray(d)
    for w in range(0x42000 + shift, 0x42400 + shift, 2):
        v = int.from_bytes(s_[w:w + 2], "little"); s_[w:w + 2] = min(65535, v * 108 // 100).to_bytes(2, "little")
    return bytes(d), bytes(s_)
_src = [_var(2 * k + 2, b"SW%02d" % k) for k in range(6)]
_cli, _exp = _var(40, b"CLIENT")
_res, _rep = ep.tf_generate(_cli, [("src%d" % k, (lambda p=p: p)) for k, p in enumerate(_src)])
check("transfert : Stage 1 adapté correct sur un logiciel inconnu", _res == _exp, _rep.get("error"))
_res2, _rep2 = ep.tf_generate(_exp, [("src%d" % k, (lambda p=p: p)) for k, p in enumerate(_src)])
check("transfert : fichier déjà modifié bloqué", _res2 is None and "SÉCURITÉ" in _rep2.get("error", ""), _rep2)

try:
    from webview.util import parse_file_type
    for _f in ep.FILE_TYPES:
        parse_file_type(_f)
    check("filtre de la fenêtre Ouvrir accepté par pywebview", True, ep.FILE_TYPES)
except ImportError:
    print("--   parse_file_type absent de cette version de pywebview (repli sans filtre prévu)")
except Exception as e:
    check("filtre de la fenêtre Ouvrir accepté par pywebview", False, e)
print("\n%s" % ("TOUS LES CONTROLES WINDOWS SONT OK" if not FAIL else "ECHECS : %s" % FAIL))
sys.exit(1 if FAIL else 0)
