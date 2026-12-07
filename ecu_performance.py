# -*- coding: utf-8 -*-
"""
ECU PERFORMANCE — application de préparation Stage 1/2/3 (v1)
Travaille SUR le fichier injecté : apprend la modification (original -> stage)
depuis la base locale, l'applique au fichier client avec vérification de sécurité,
affiche le diff, puis sauvegarde. Checksum : garanti correct quand le fichier
correspond au stock de la base ; signalé sinon. 100% local.
"""
import os, re, json, hashlib, base64, collections, threading, zlib, time, traceback, functools
import webview

CONFIG = os.path.join(os.path.expanduser("~"), ".ecu_performance.json")
LOG = os.path.join(os.path.expanduser("~"), "HEXANIVO_journal.txt")
CHUNK = 1 << 20   # transfert du fichier vers l'interface par blocs de 1 Mo

def _log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")
    except Exception:
        pass

def long_path(p):
    """Chemins Windows de plus de 260 caractères (noms très longs de la base)."""
    if os.name == "nt" and p and not p.startswith("\\\\?\\"):
        ap = os.path.abspath(p)
        if len(ap) >= 240:
            return "\\\\?\\" + ap
    return p

NOMS = {"import_file": "Import", "generate": "Génération", "save": "Sauvegarde",
        "choose_base": "Choix de la base", "read_chunk": "Lecture", "state": "Démarrage", "get_ecus": "Calculateurs"}

def safe(fn):
    @functools.wraps(fn)
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            _log("ERREUR %s : %s\n%s" % (fn.__name__, e, traceback.format_exc()))
            return {"error": "%s impossible : %s  (détails : %s)" % (NOMS.get(fn.__name__, fn.__name__), e, LOG)}
    return w

def _dlg(kind):
    FD = getattr(webview, "FileDialog", None)
    if FD is not None:
        return {"open": FD.OPEN, "folder": FD.FOLDER, "save": FD.SAVE}[kind]
    return {"open": webview.OPEN_DIALOG, "folder": webview.FOLDER_DIALOG, "save": webview.SAVE_DIALOG}[kind]
REAL_STAGES = ("Stage1", "Stage2", "Stage3")

# ---------------- utilitaires base ----------------
def stage_of(name):
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    low = name.lower()
    if "original" in ext: return "Original"
    if "stage1" in ext: return "Stage1"
    if "stage2" in ext: return "Stage2"
    if "stage3" in ext: return "Stage3"
    return None

def group_key(name):
    no_ext = name.rsplit(".", 1)[0] if "." in name else name
    parts = no_ext.split("_")
    if len(parts) > 1 and all(c in "0123456789abcdefABCDEF" for c in parts[-1]) and 3 <= len(parts[-1]) <= 5:
        parts = parts[:-1]
    return "_".join(parts)

def detect_ecu_label(name):
    for pat in [r"EDC17C\w+", r"EDC17CP\w+", r"EDC16CP\w+", r"EDC16C\w+", r"EDC16U\w+",
                r"MED17\.\d+\.\d+", r"MED17\.\d+", r"MED17", r"MEDV?17", r"ME17\.\d+", r"MED9\.\d+",
                r"ME7\.\d+\.\d+", r"ME7\.\d+", r"ME7", r"EDC17", r"EDC16", r"EDC15",
                r"MG1\w*", r"MD1\w*", r"SID\d+\w*", r"DCM\d\.\d", r"CRD\d", r"SIMOS\d*\.?\d*", r"MSA\d+"]:
        m = re.search(pat, name, re.I)
        if m: return m.group().upper()
    m = re.search(r"Bosch_?(\d{9,10})", name)
    if m: return "Bosch " + m.group(1)
    for maker in ("Delphi", "Siemens", "Continental", "Marelli", "Temic", "Kefico", "Sagem", "Valeo", "Bosch", "Trw"):
        if re.search(maker, name, re.I): return maker
    return "Autre"

BOSCH_RE = re.compile(rb"0\d{9}")

def ids_in_bytes(data):
    return set(m.group().decode() for m in BOSCH_RE.finditer(data[:len(data)]))

def ids_in_name(name):
    return set(re.findall(r"0\d{9}", name))


class Api:
    def __init__(self):
        self.base = None
        self.index = {}   # brand -> ecu -> { gkey: {Original:path, Stage1:path,...} }
        self.bosch_map = collections.defaultdict(list)  # bosch number -> [(brand,ecu,gkey)]
        self.cur = None   # fichier injecté courant {path,data,name,size}
        self.result = None
        self.result_stage = None
        self._load_cfg()

    # ---------- config ----------
    def _load_cfg(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                self.base = json.load(f).get("base")
        except Exception:
            self.base = None

    def _save_cfg(self):
        try:
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump({"base": self.base}, f)
        except Exception:
            pass

    # ---------- base ----------
    @safe
    def state(self):
        if self.base and os.path.isdir(self.base) and not self.index:
            self._index()
        return {"base": self.base, "brands": sorted(self.index.keys())}

    @safe
    def choose_base(self):
        w = webview.windows[0]
        r = w.create_file_dialog(_dlg("folder"))
        if not r: return {"base": self.base, "brands": sorted(self.index.keys())}
        self.base = r[0]
        self._save_cfg()
        self._index()
        return {"base": self.base, "brands": sorted(self.index.keys())}

    def _index(self):
        self.index = {}
        self.bosch_map = collections.defaultdict(list)
        base = self.base
        for dp, dirs, files in os.walk(base):
            if "_A_VERIFIER_DIAG2PRO" in dp.split(os.sep): continue
            for fn in files:
                st = stage_of(fn)
                if st is None: continue
                brand = os.path.basename(os.path.dirname(os.path.join(dp, fn)))
                ecu = detect_ecu_label(fn)
                gk = group_key(fn)
                self.index.setdefault(brand, {}).setdefault(ecu, {}).setdefault(gk, {})[st] = os.path.join(dp, fn)
                for bn in ids_in_name(fn):
                    self.bosch_map[bn].append((brand, ecu, gk))

    def get_ecus(self, brand):
        return sorted(self.index.get(brand, {}).keys())

    # ---------- import ----------
    @safe
    def import_file(self):
        w = webview.windows[0]
        r = w.create_file_dialog(_dlg("open"), allow_multiple=False,
                                 file_types=("Fichiers ECU (*.ori;*.bin;*.*)", "Tous (*.*)"))
        if not r: return None
        path = r if isinstance(r, str) else r[0]
        try:
            with open(long_path(path), "rb") as f: data = f.read()
        except Exception as e:
            return {"error": "Lecture impossible : %s" % e}
        self.cur = {"path": path, "data": data, "name": os.path.basename(path), "size": len(data)}
        self.result = None; self.result_stage = None
        # détection par contenu
        bns = ids_in_bytes(data)
        det_brand = det_ecu = None
        for bn in bns:
            if bn in self.bosch_map:
                det_brand, det_ecu, _ = self.bosch_map[bn][0]
                break
        # statut stock / déjà modifié : on compare au fichier Original de la base du même groupe
        origine = self._origine_status(det_brand, det_ecu, data)
        return {
            "name": self.cur["name"], "size": len(data),
            "checksum": "%08X" % (zlib.crc32(data) & 0xFFFFFFFF),
            "chunks": (len(data) + CHUNK - 1) // CHUNK,
            "brand": det_brand, "ecu": det_ecu,
            "ids": sorted(bns)[:4],
            "origine": origine,   # "stock" | "modifie" | "inconnu"
        }

    def _origine_status(self, brand, ecu, data):
        """Compare le fichier injecté au fichier Original de la base (même taille + identifiants)."""
        if not brand or not ecu:
            return "inconnu"
        grp = self._match_group_data(brand, ecu, data)
        if not grp or "Original" not in grp:
            return "inconnu"
        try:
            with open(long_path(grp["Original"]), "rb") as f:
                ori = f.read()
        except Exception:
            return "inconnu"
        if len(ori) != len(data):
            return "inconnu"
        return "stock" if ori == data else "modifie"

    def _match_group_data(self, brand, ecu, data):
        size = len(data); bns = ids_in_bytes(data)
        groups = self.index.get(brand, {}).get(ecu, {})
        best = None; best_score = -1
        for gk, stages in groups.items():
            if "Original" not in stages: continue
            try:
                if os.path.getsize(long_path(stages["Original"])) != size: continue
            except OSError:
                continue
            nids = ids_in_name(os.path.basename(stages["Original"]))
            score = len(bns & nids)
            if score > best_score:
                best_score, best = score, stages
        return best

    # ---------- génération ----------
    def _find_group(self, brand, ecu):
        """Trouve le groupe de la base correspondant au fichier injecté."""
        if not self.cur: return None
        data = self.cur["data"]; size = len(data)
        bns = ids_in_bytes(data)
        groups = self.index.get(brand, {}).get(ecu, {})
        cand = []
        for gk, stages in groups.items():
            if "Original" not in stages: continue
            try: osize = os.path.getsize(long_path(stages["Original"]))
            except OSError: continue
            if osize != size: continue
            nids = ids_in_name(os.path.basename(stages["Original"]))
            score = len(bns & nids)
            cand.append((score, gk, stages))
        if not cand: return None
        cand.sort(reverse=True)
        return cand[0][2]

    @safe
    def generate(self, brand, ecu, stage):
        if not self.cur: return {"error": "Aucun fichier injecté."}
        if stage not in REAL_STAGES: return {"error": "Stage invalide."}
        grp = self._find_group(brand, ecu)
        if not grp: return {"error": "Calculateur introuvable dans la base pour ce fichier (taille/identifiants)."}
        if "Original" not in grp or stage not in grp:
            return {"error": "Pas de %s disponible pour ce calculateur dans la base." % stage}
        try:
            with open(long_path(grp["Original"]), "rb") as f: base_ori = f.read()
            with open(long_path(grp[stage]), "rb") as f: base_stg = f.read()
        except Exception as e:
            return {"error": "Lecture base impossible : %s" % e}
        inj = bytearray(self.cur["data"])
        if len(base_ori) != len(base_stg) or len(base_ori) != len(inj):
            return {"error": "Tailles incohérentes entre la base et le fichier injecté."}
        # delta original -> stage
        delta = [i for i in range(len(base_ori)) if base_ori[i] != base_stg[i]]
        if not delta:
            return {"error": "Aucune différence entre l'original et le %s dans la base." % stage}
        # vérification de sécurité : aux offsets modifiés, l'injecté doit = l'original de base
        mism = [i for i in delta if inj[i] != base_ori[i]]
        if mism:
            return {"error": "SÉCURITÉ : le fichier injecté diffère de l'original de la base sur %d octet(s) de la zone de modification → fichier déjà modifié ou mauvais soft. Opération bloquée." % len(mism)}
        # application au fichier injecté
        for i in delta:
            inj[i] = base_stg[i]
        # checksum
        identical_stock = (bytes(self.cur["data"]) == base_ori)
        if identical_stock:
            cks = {"ok": True, "txt": "OK — checksum conservé (fichier conforme au stock de la base)"}
        else:
            cks = {"ok": False, "txt": "À corriger par l'outil de flash (fichier variante — recalcul checksum non encore activé pour cette famille)"}
        self.result = bytes(inj)
        self.result_stage = stage
        rows = []   # l'interface lit le fichier complet par blocs (read_chunk)
        return {
            "ok": True, "stage": stage, "changed": len(delta),
            "pct": round(len(delta) * 100.0 / len(base_ori), 3),
            "checksum": cks, "rows": rows, "chunks": (len(self.result) + CHUNK - 1) // CHUNK,
            "modified_sha": hashlib.sha256(self.result).hexdigest()[:12].upper(),
            "modified_crc": "%08X" % (zlib.crc32(self.result) & 0xFFFFFFFF),
        }

    def _diff_rows(self, ori, mod, delta, max_rows=220):
        lines = sorted(set((i // 16) * 16 for i in delta))[:max_rows]
        dset = set(delta)
        out = []
        for base_off in lines:
            o = ori[base_off:base_off + 16]
            m = mod[base_off:base_off + 16]
            cells = []
            for k in range(len(o)):
                cells.append({"o": "%02X" % o[k], "m": "%02X" % m[k], "chg": (base_off + k) in dset})
            out.append({"addr": "0x%06X" % base_off, "cells": cells})
        return out

    @safe
    def read_chunk(self, kind, i):
        data = self.cur["data"] if kind == "ori" else self.result
        if not data:
            return ""
        i = int(i)
        return base64.b64encode(data[i * CHUNK:(i + 1) * CHUNK]).decode()

    @safe
    def save(self):
        if self.result is None or not self.cur:
            return {"error": "Rien à sauvegarder : générez d'abord la cartographie."}
        src_dir = os.path.dirname(self.cur["path"])
        default = "%s_HEXANIVO_%s.bin" % (os.path.splitext(self.cur["name"])[0][:80], self.result_stage or "modifie")
        fallback = False
        path = None
        try:
            r = webview.windows[0].create_file_dialog(_dlg("save"), directory=src_dir, save_filename=default)
            if not r:
                return None                      # annulé par l'utilisateur
            path = r if isinstance(r, str) else r[0]
        except Exception as e:
            _log("Fenêtre d'enregistrement indisponible : %s\n%s" % (e, traceback.format_exc()))
            fallback = True
            path = os.path.join(src_dir, default)
            k = 1
            while os.path.exists(long_path(path)):
                path = os.path.join(src_dir, "%s_%d.bin" % (os.path.splitext(default)[0], k)); k += 1
        if not os.path.splitext(path)[1]:
            path += ".bin"
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.cur["path"])):
            return {"error": "Sécurité : le fichier d'origine ne peut pas être écrasé. Choisissez un autre nom."}
        with open(long_path(path), "wb") as f:
            f.write(self.result)
        with open(long_path(path), "rb") as f:
            ok = (f.read() == self.result)
        _log("Sauvegarde %s (%d octets) vérifiée=%s" % (path, len(self.result), ok))
        return {"ok": ok, "path": path, "fallback": fallback}

    def _preview_rows(self, data, n):
        """Premières lignes du fichier pour l'affichage du tableau dès l'import (lecture seule)."""
        out = []
        for i in range(min(n, (len(data) + 15) // 16)):
            chunk = data[i * 16:(i + 1) * 16]
            cells = [{"o": "%02X" % b, "m": "%02X" % b, "chg": False} for b in chunk]
            out.append({"addr": "0x%06X" % (i * 16), "cells": cells})
        return out

    # ---------- fenêtre (sans barre Windows) ----------
    def win_min(self):
        try: webview.windows[0].minimize()
        except Exception: pass

    def win_max(self):
        w = webview.windows[0]
        try:
            if getattr(self, "_maxed", True):
                w.restore(); self._maxed = False
            else:
                if hasattr(w, "maximize"): w.maximize()
                else: w.toggle_fullscreen()
                self._maxed = True
        except Exception:
            pass

    def win_close(self):
        try: webview.windows[0].destroy()
        except Exception: pass

    # ---------- logos ----------
    def get_logo(self, brand):
        folder = os.path.join(os.path.dirname(os.path.abspath(CONFIG)), "logos")
        try:
            folder2 = os.path.join(os.getcwd(), "logos")
        except Exception:
            folder2 = folder
        for fol in (folder2, folder):
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
                p = os.path.join(fol, brand + ext)
                if os.path.isfile(p):
                    try:
                        with open(p, "rb") as f:
                            mime = "svg+xml" if ext == ".svg" else ext.strip(".")
                            return "data:image/%s;base64,%s" % (mime, base64.b64encode(f.read()).decode())
                    except Exception:
                        pass
        return None


HTML = r"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>HEXANIVO</title>
<style>
@font-face{font-family:"SS3";src:url(data:font/woff;base64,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) format("woff");font-weight:200 900;font-style:normal}
@font-face{font-family:"HXLogo";src:url(data:font/woff;base64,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) format("woff");font-weight:700;font-style:italic}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:100%;height:100%;overflow:hidden;background:#0b0f10}
body{font-family:"SS3",sans-serif;color:#fff;-webkit-font-smoothing:antialiased;user-select:none;cursor:default}
#cv{position:absolute;left:0;top:0;width:1672px;height:941px}
.a{position:absolute}
.t{position:absolute;white-space:nowrap;line-height:1;pointer-events:none;z-index:5}
/* header */
#hband{position:absolute;left:-1400px;width:4472px;top:0;height:102px;background:linear-gradient(180deg,#131a1b 0%,#0f1415 100%);border-bottom:1px solid #2d3234}
#drag{position:absolute;left:-1400px;width:4472px;top:0;height:101px;z-index:1}
.dd{position:absolute;top:38px;height:48px;border-radius:8px;border:1.5px solid #5d6366;background:linear-gradient(180deg,#121718 0%,#0c1011 100%);z-index:2}
.dd select{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;font-size:18px}
.dd select option{background:#11171a;color:#fff}
#t_logo{position:absolute;font-family:"HXLogo";font-style:italic;font-weight:700;font-size:37.1px;line-height:1;white-space:nowrap;
  transform-origin:0 0;letter-spacing:0;background:linear-gradient(180deg,#ffffff 0%,#eceeee 45%,#b4b8ba 100%);-webkit-background-clip:text;background-clip:text;color:transparent;z-index:3;cursor:pointer}
#vsep{position:absolute;left:438px;top:22px;width:2px;height:51px;background:linear-gradient(180deg,rgba(232,103,29,.25),#e8671d 18%,#e8671d 82%,rgba(232,103,29,.25))}
#winctl{position:absolute;left:1505px;top:20px;width:160px;height:40px;z-index:4}
#winctl .hit{position:absolute;top:0;height:40px;cursor:pointer;border-radius:6px}
#winctl .hit:hover{background:rgba(255,255,255,.06)}
#winctl .hit.close:hover{background:rgba(232,60,60,.35)}
/* panels */
.panel{position:absolute;border-radius:12px;border:1px solid #2b3133;box-shadow:inset 0 1px 0 rgba(255,255,255,.05)}
#pl{left:9px;top:128px;width:296px;height:648px;background:linear-gradient(180deg,#13191a 0%,#0e1314 40%,#0a0f11 100%)}
#ph{left:322px;top:125px;width:1029px;height:401px;background:linear-gradient(180deg,#141a1c 0%,#101517 100%);border-top-color:#3d4446}
#pj{left:322px;top:540px;width:1029px;height:189px;background:linear-gradient(180deg,#0f1416 0%,#0b1012 100%)}
#pr{left:1367px;top:129px;width:296px;height:603px;background:linear-gradient(180deg,#121819 0%,#0d1214 100%)}
.btnm{position:absolute;border-radius:10px;border:1.5px solid #7adfc1;background:linear-gradient(180deg,#12231f 0%,#0c1916 100%);
  box-shadow:0 0 9px rgba(70,215,165,.32),inset 0 0 14px rgba(70,215,165,.10);cursor:pointer}
.btnm:hover{filter:brightness(1.12)}
.stg{position:absolute;left:23px;width:269px;border-radius:10px;cursor:pointer;border:1.6px solid}
#b_s1{top:341px;height:66px;border-color:#3be4ab;background:linear-gradient(90deg,#0e512e 0%,#0b3d24 40%,#08301c 100%);
  box-shadow:0 0 12px rgba(45,230,160,.45),inset 0 0 18px rgba(45,230,160,.14)}
#b_s2{top:419px;height:64px;border-color:#efa063;background:linear-gradient(90deg,#3d2011 0%,#2c1b11 40%,#201712 100%);
  box-shadow:0 0 10px rgba(240,140,70,.32),inset 0 0 16px rgba(240,140,70,.10)}
#b_s3{top:494px;height:64px;border-color:#f0605a;background:linear-gradient(90deg,#371415 0%,#291617 40%,#211516 100%);
  box-shadow:0 0 10px rgba(240,80,80,.30),inset 0 0 16px rgba(240,80,80,.10)}
.stg:hover{filter:brightness(1.1)}
.hdiv{position:absolute;height:1px;background:#3a4042}
/* hex table */
#tbl{position:absolute;left:330px;top:195px;width:1017px;height:317px;border-radius:8px;background:#0f1415;border:1px solid #232a2c;overflow:hidden}
#thead{position:absolute;left:0;top:0;width:100%;height:49px;background:linear-gradient(180deg,#283233 0%,#212a2b 100%);border-bottom:1px solid #313b3c}
#sepA{position:absolute;left:120px;top:0;width:1.5px;height:100%;background:linear-gradient(180deg,#495153 0,#495153 49px,#3f4648 49px)}
#sepB{position:absolute;left:561.5px;top:0;width:1.5px;height:100%;background:linear-gradient(180deg,#54dec6 0,#54dec6 49px,#454c4e 49px);}
#sepBglow{position:absolute;left:558px;top:6px;width:8px;height:38px;background:radial-gradient(closest-side,rgba(84,222,198,.45),transparent)}
#rows{position:absolute;left:0;top:50px;width:100%;height:267px;overflow:hidden;z-index:2}
.row .b.dim{color:#63716d}
#mm{position:absolute;left:1005px;top:52px;width:6px;height:263px;border-radius:3px;cursor:pointer;z-index:3}
#mmT{position:absolute;left:1003.5px;top:52px;width:9px;height:20px;border-radius:4px;background:rgba(255,255,255,.26);border:1px solid rgba(255,255,255,.38);z-index:4;cursor:grab}
#sepA,#sepB,#sepBglow{z-index:1}
#rows::-webkit-scrollbar{width:0;height:0}
.row{position:absolute;left:0;width:1015px;height:33px}
.row .ad{position:absolute;left:0;width:120px;top:3px;height:33px;line-height:33px;text-align:center;font-size:19.6px;font-weight:400;color:#fff;font-feature-settings:"tnum"}
.row.sel .ad{font-weight:700}
.row .b{position:absolute;top:0;width:26px;height:33px;line-height:33px;text-align:center;font-size:18.5px;color:#e6eaea;font-feature-settings:"tnum"}
.row .bx{position:absolute;width:24.5px;height:23px;border-radius:3px;background:linear-gradient(180deg,#118048 0%,#0b6237 100%);
  border:1px solid rgba(70,235,160,.55);box-shadow:0 0 6px rgba(40,230,150,.35)}
.row .b.c{color:#dcffec;font-weight:600}
.selbox{position:absolute;left:1px;width:1013px;height:34px;border-radius:6px;border:1.5px solid #46c690;
  background:linear-gradient(90deg,#123628 0%,#0f2c21 100%);box-shadow:0 0 10px rgba(60,220,150,.30)}
#hint{position:absolute;left:50%;top:108px;transform:translateX(-50%);padding:6px 16px;background:#0f1415;white-space:nowrap;text-align:center;font-size:19px;color:#7d8a86;display:none}
#pillbox{position:absolute;left:1106px;top:138px;width:227px;height:39px;border-radius:8px;background:linear-gradient(180deg,#173329,#11261f);border:1.5px solid #4b9c7b;box-shadow:0 0 8px rgba(60,220,150,.18),inset 0 0 10px rgba(60,220,150,.08)}
#barT{position:absolute;left:809px;top:652px;width:450px;height:20px;border-radius:10px;background:#161d1e;border:1px solid #283032}
#barF{position:absolute;left:809px;top:652px;width:333px;height:20px;border-radius:10px;background:linear-gradient(90deg,#16c477 0%,#18dc87 50%,#30fbc4 100%);
  box-shadow:0 0 14px rgba(40,240,170,.5);transition:width .35s}
#vdiv{position:absolute;left:768px;top:601px;width:2px;height:112px;background:#2f3537}
/* generate */
#gen{position:absolute;left:452px;top:774px;width:762px;height:82px;border-radius:12px;border:2px solid transparent;cursor:pointer;
  background:linear-gradient(180deg,#136a4b 0%,#0b4232 38%,#073026 70%,#062a22 100%) padding-box,
             linear-gradient(180deg,#e7943f 0%,#cf8a42 50%,#c2a45a 100%) border-box;
  box-shadow:0 -3px 22px rgba(240,130,45,.42),0 0 6px rgba(240,140,60,.35),0 12px 20px -12px rgba(38,214,132,.9)}
#gen:hover{filter:brightness(1.08)}
#genglow{position:absolute;left:560px;top:852px;width:546px;height:18px;background:radial-gradient(closest-side,rgba(40,225,140,.75),rgba(40,225,140,0));pointer-events:none}
#icons{position:absolute;left:0;top:0;width:1672px;height:941px;pointer-events:none;z-index:3;overflow:visible}
#swoosh{position:absolute;left:-1400px;top:700px;width:4472px;height:241px;pointer-events:none}
.st .v{display:none}.st.done .v.done,.st.run .v.run,.st.pend .v.pend{display:inline}
.spin{animation:sp 1.1s linear infinite;transform-box:fill-box;transform-origin:center}
@keyframes sp{to{transform:rotate(360deg)}}
.chk{display:none}.chk.on{display:inline}
#toast{position:absolute;left:836px;top:890px;transform:translateX(-50%);max-width:1100px;background:#10231a;border:1px solid #2f6a52;color:#e8f5ee;
  padding:10px 20px;border-radius:10px;font-size:18px;white-space:normal;width:max-content;max-width:1150px;text-align:center;opacity:0;transition:opacity .25s;z-index:9;pointer-events:none}
#toast.show{opacity:1}
</style></head><body>
<div id="cv">
  <div id="hband"></div>
  <svg id="swoosh" viewBox="-1400 700 4472 241" preserveAspectRatio="none">
    <defs>
      <linearGradient id="gtl" gradientUnits="userSpaceOnUse" x1="-300" y1="0" x2="520" y2="0"><stop offset="0" stop-color="#34e0b0" stop-opacity="0"/><stop offset=".38" stop-color="#34e0b0" stop-opacity=".9"/><stop offset=".72" stop-color="#2fd6a4" stop-opacity=".75"/><stop offset="1" stop-color="#2fd6a4" stop-opacity="0"/></linearGradient>
      <linearGradient id="gol" gradientUnits="userSpaceOnUse" x1="30" y1="0" x2="360" y2="0"><stop offset="0" stop-color="#ff6a1a" stop-opacity="0"/><stop offset=".3" stop-color="#ff6a1a" stop-opacity=".85"/><stop offset=".75" stop-color="#e2561a" stop-opacity=".6"/><stop offset="1" stop-color="#e2561a" stop-opacity="0"/></linearGradient>
      <linearGradient id="gtr" gradientUnits="userSpaceOnUse" x1="1150" y1="0" x2="2000" y2="0"><stop offset="0" stop-color="#34e0b0" stop-opacity="0"/><stop offset=".35" stop-color="#34e0b0" stop-opacity=".8"/><stop offset=".65" stop-color="#3be6b8" stop-opacity=".95"/><stop offset="1" stop-color="#3be6b8" stop-opacity="0"/></linearGradient>
      <linearGradient id="gor" gradientUnits="userSpaceOnUse" x1="1360" y1="0" x2="2000" y2="0"><stop offset="0" stop-color="#ff6a1a" stop-opacity="0"/><stop offset=".3" stop-color="#ff6a1a" stop-opacity=".85"/><stop offset=".7" stop-color="#ff7a24" stop-opacity=".8"/><stop offset="1" stop-color="#ff7a24" stop-opacity="0"/></linearGradient>
      <filter id="glow" x="-5%" y="-50%" width="110%" height="200%"><feGaussianBlur stdDeviation="2.6" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
      <linearGradient id="gband" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff" stop-opacity=".028"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/></linearGradient>
    </defs>
    <path d="M-300,786 C-120,795 -20,806 66,820 C150,834 230,852 300,870 C380,890 450,906 520,920 L520,941 L-300,941 Z" fill="url(#gband)"/>
    <path d="M1150,925 C1240,895 1330,866 1422,843 C1520,818 1600,797 1662,785 C1760,770 1880,760 2000,754 L2000,941 L1150,941 Z" fill="url(#gband)"/>
    <g filter="url(#glow)" fill="none" stroke-width="2.2" stroke-linecap="round">
      <path d="M-300,786 C-120,795 -20,806 66,820 C150,834 230,852 300,870 C380,890 450,906 520,920" stroke="url(#gtl)"/>
      <path d="M30,846 C90,851 150,857 210,868 C260,877 310,888 360,898" stroke="url(#gol)"/>
      <path d="M1150,925 C1240,895 1330,866 1422,843 C1520,818 1600,797 1662,785 C1760,770 1880,760 2000,754" stroke="url(#gtr)"/>
      <path d="M1360,898 C1400,888 1430,880 1452,874 C1500,862 1540,852 1572,848 C1620,840 1660,834 1700,830 C1800,820 1900,815 2000,812" stroke="url(#gor)"/>
    </g>
  </svg>
  <div id="drag" class="pywebview-drag-region"></div>
  <!-- header -->
  <div id="t_logo" style="left:135.0px;top:27.1px;transform:scaleX(1.2097)" onclick="chooseBase()" title="Dossier de la base">HEXANIVO</div>
  <div id="vsep"></div>
  <div class="dd" style="left:503px;width:391px"><select id="selBrand"></select></div>
  <div class="dd" style="left:946px;width:414px"><select id="selEcu"></select></div>
  <div id="blogoBox" class="a" style="left:518px;top:46px;width:80px;height:34px;z-index:3;pointer-events:none;display:flex;align-items:center;justify-content:center"></div>
  <div id="winctl">
    <div class="hit" style="left:0;width:44px" onclick="win('min')"></div>
    <div class="hit" style="left:57px;width:44px" onclick="win('max')"></div>
    <div class="hit close" style="left:115px;width:44px" onclick="win('close')"></div>
    <svg class="a" style="left:0;top:0;pointer-events:none" width="160" height="40" fill="none" stroke="#fff" stroke-linecap="square">
      <path d="M12,20.5 H32" stroke-width="2.6"/>
      <rect x="70.1" y="10.1" width="16.8" height="16.8" rx="1" stroke-width="2.2"/>
      <path d="M127.2,11.2 L142.8,26.8 M142.8,11.2 L127.2,26.8" stroke-width="2.3"/>
    </svg>
  </div>
  <!-- panels -->
  <div id="pl" class="panel"></div>
  <div id="ph" class="panel"></div>
  <div id="pj" class="panel"></div>
  <div id="pr" class="panel"></div>
  <!-- left -->
  <div class="btnm" style="left:22px;top:148px;width:270px;height:93px" onclick="importFile()"></div>
  <div class="hdiv" style="left:25px;top:266px;width:264px"></div>
  <div class="a" style="left:26px;top:319px;width:240px;height:2px;background:linear-gradient(90deg,#e07a26 0%,#cc681c 22%,rgba(148,67,20,.85) 48%,rgba(66,36,20,.6) 74%,rgba(30,25,20,0) 100%)"></div>
  <div id="b_s1" class="stg" onclick="pick(1)"></div>
  <div id="b_s2" class="stg" onclick="pick(2)"></div>
  <div id="b_s3" class="stg" onclick="pick(3)"></div>
  <div class="hdiv" style="left:25px;top:658px;width:264px"></div>
  <div class="btnm" style="left:22px;top:682px;width:270px;height:74px" onclick="saveFile()"></div>
  <!-- center -->
  <div id="pillbox" onclick="pillClick()"></div>
  <div id="tbl">
    <div id="thead"></div>
    <div id="rows"><div id="hint">Importez un fichier ORI / BIN pour afficher la cartographie</div></div>
    <div id="sepA"></div><div id="sepB"></div><div id="sepBglow"></div>
    <canvas id="mm" width="12" height="526" style="display:none"></canvas><div id="mmT" style="display:none"></div>
  </div>
  <div class="hdiv" style="left:340px;top:584px;width:995px"></div>
  <div id="vdiv"></div>
  <div id="barT"></div><div id="barF"></div>
  <!-- right -->
  <div class="hdiv" style="left:1385px;top:195px;width:260px"></div>
  <div class="hdiv" style="left:1385px;top:279px;width:260px"></div>
  <div class="hdiv" style="left:1385px;top:351px;width:260px"></div>
  <div class="hdiv" style="left:1385px;top:424px;width:260px"></div>
  <div class="hdiv" style="left:1385px;top:525px;width:260px"></div>
  <div class="btnm" style="left:1382px;top:559px;width:269px;height:82px" onclick="cksInfo()"></div>
  <!-- generate -->
  <div id="genglow"></div>
  <div id="gen" onclick="generate()"></div>

  <!-- ICONS (coordonnées maquette) -->
  <svg id="icons" viewBox="0 0 1672 941">
    <defs>
      <linearGradient id="gS1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#48dea0"/><stop offset="1" stop-color="#2e9e6c"/></linearGradient>
      <linearGradient id="gS2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#45dc9e"/><stop offset=".62" stop-color="#33a873"/><stop offset=".8" stop-color="#1e5f43"/><stop offset="1" stop-color="#1a553d"/></linearGradient>
      <linearGradient id="gArr" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#46f2a2"/><stop offset="1" stop-color="#1fbf72"/></linearGradient>
      <linearGradient id="gG1" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#86ff3f"/><stop offset="1" stop-color="#3ee36f"/></linearGradient>
      <linearGradient id="gG2" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ffa23a"/><stop offset="1" stop-color="#ff7418"/></linearGradient>
      <linearGradient id="gG3" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ff4747"/><stop offset="1" stop-color="#ff1e2b"/></linearGradient>
      <linearGradient id="gChk" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6cf54d"/><stop offset="1" stop-color="#3fcd3b"/></linearGradient>
      <linearGradient id="gStep" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#38e488"/><stop offset="1" stop-color="#1fb862"/></linearGradient>
      <filter id="ig" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="1.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
    </defs>
    <!-- header diagonal -->
    <path d="M1470,0 L1377,101" stroke="#2c3335" stroke-width="1.2"/>
    <!-- logo slashes -->
    <g filter="url(#ig)"><polygon points="85,25.5 98,25.5 67.5,65 54,65" fill="url(#gS1)"/><polygon points="107,25.5 120,25.5 89,64.5 76,64.5" fill="url(#gS2)"/></g>
    <!-- dropdown chevrons -->
    <path d="M864.6,60.6 L870.6,66.6 L876.6,60.6 M1330.4,60.6 L1336.4,66.6 L1342.4,60.6" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
    <!-- ECU chip icon -->
    <g fill="none" stroke="#eef0f0" stroke-width="2.2" stroke-linecap="round">
      <circle cx="979.2" cy="63.2" r="16.3"/>
      <rect x="970.4" y="55.6" width="17.6" height="15.2" rx="1.6" stroke-width="2"/>
      <path d="M974.8,55.6 V70.8 M983.6,55.6 V70.8" stroke-width="1.9"/>
      <path d="M966.9,59 H970.4 M966.9,63.2 H970.4 M966.9,67.4 H970.4 M988,59 H991.5 M988,63.2 H991.5 M988,67.4 H991.5" stroke-width="1.7"/>
    </g>
    <!-- import icon -->
    <g fill="none" stroke="#f4f6f6" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round">
      <path d="M71.2,215.7 H53 Q50.3,215.7 50.3,213 V177 Q50.3,174.3 53,174.3 H71.4 L83.7,186.6 V195.5"/>
      <path d="M71.4,174.3 V184 Q71.4,186.6 74,186.6 H83.7"/>
    </g>
    <path d="M82.6,198.8 L92.2,210.3 H86.1 V221.2 H79.1 V210.3 H73 Z" fill="url(#gArr)"/>
    <!-- gauges -->
    <g id="gauges" fill="none" stroke-linecap="round">
      <g transform="translate(0,362)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG1)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#7cf96a" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#5bea58" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#5bea58"/></g>
      <g transform="translate(0,438)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG2)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#ff9a40" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#ff8424" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#ff8424"/></g>
      <g transform="translate(0,512.5)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG3)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#ff5050" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#ff3036" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#ff3036"/></g>
    </g>
    <!-- stage checks -->
    <g id="chk1" class="chk on"><circle cx="266" cy="375.5" r="13.7" fill="url(#gChk)"/><path d="M259.6,375.6 L264.2,380.2 L272.6,371.2" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <g id="chk2" class="chk"><circle cx="266" cy="451" r="13.7" fill="url(#gChk)"/><path d="M259.6,451.1 L264.2,455.7 L272.6,446.7" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <g id="chk3" class="chk"><circle cx="266" cy="526" r="13.7" fill="url(#gChk)"/><path d="M259.6,526.1 L264.2,530.7 L272.6,521.7" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <!-- floppy -->
    <g fill="none" stroke="#f4f6f6" stroke-width="2.6" stroke-linejoin="round">
      <path d="M53,702.3 H77.2 L83.7,708.8 V734 Q83.7,736.7 81,736.7 H53 Q50.3,736.7 50.3,734 V705 Q50.3,702.3 53,702.3 Z"/>
      <path d="M57.6,702.3 V710.6 Q57.6,712 59,712 H72.6 Q74,712 74,710.6 V702.3"/>
      <path d="M69.4,705.2 V708.6" stroke-width="2.2"/>
      <path d="M57,736.7 V723.6 Q57,722 58.6,722 H75.4 Q77,722 77,723.6 V736.7"/>
    </g>
    <!-- HEX badge -->
    <g filter="url(#ig)"><polygon points="367,135.6 389.6,148.2 389.6,169.8 367,182.4 344.4,169.8 344.4,148.2" fill="rgba(46,233,154,.06)" stroke="#2ee99a" stroke-width="2.6" stroke-linejoin="round"/>
      <text x="367.2" y="165.2" text-anchor="middle" font-family="SS3" font-weight="700" font-size="17.5" fill="#35eca2">HEX</text></g>
    <!-- pill icon -->
    <g id="pillIcon">
      <g id="pi_run"><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#1d5a40" stroke-width="3.2"/><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#3be596" stroke-width="3.2" stroke-dasharray="46.6 15.6" stroke-linecap="round" transform="rotate(-30 1130.6 158.2)"><animateTransform attributeName="transform" type="rotate" from="-30 1130.6 158.2" to="330 1130.6 158.2" dur="1.1s" repeatCount="indefinite"/></circle></g>
      <g id="pi_done" style="display:none"><circle cx="1130.6" cy="158.2" r="10.6" fill="#2fd17e"/><path d="M1125.4,158.3 L1129.2,162 L1136,154.8" fill="none" stroke="#0a2a17" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></g>
      <g id="pi_idle" style="display:none"><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#3a8a69" stroke-width="3"/></g>
    </g>
    <!-- journal doc -->
    <g fill="none" stroke="#2eebb0" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round">
      <path d="M355.2,553.4 H368.6 L375,559.8 V577.2 Q375,578.6 373.6,578.6 H355.2 Q353.8,578.6 353.8,577.2 V554.8 Q353.8,553.4 355.2,553.4 Z"/>
      <path d="M368.6,553.4 V558.4 Q368.6,559.8 370,559.8 H375"/><path d="M358,567.2 H370.6 M358,572.4 H370.6"/>
    </g>
    <!-- steps -->
    <g id="si1" class="st done" transform="translate(367.5,605)"></g>
    <g id="si2" class="st done" transform="translate(367.5,637.6)"></g>
    <g id="si3" class="st run" transform="translate(368,671.5)"></g>
    <g id="si4" class="st pend" transform="translate(367.5,703.6)"></g>
    <!-- info icon -->
    <g fill="none" stroke="#f4701f"><circle cx="1405" cy="161" r="15.6" stroke-width="2.8"/></g>
    <circle cx="1405" cy="153.4" r="2.3" fill="#f4701f"/><rect x="1403.4" y="158.3" width="3.2" height="11.2" rx="1.3" fill="#f4701f"/>
    <!-- right icons -->
    <g fill="none" stroke="#f2f4f4" stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round">
      <path d="M1396.6,229.2 H1409 L1416.8,237 V253.4 Q1416.8,254.8 1415.4,254.8 H1396.6 Q1395.2,254.8 1395.2,253.4 V230.6 Q1395.2,229.2 1396.6,229.2 Z"/>
      <path d="M1409,229.2 V235.6 Q1409,237 1410.4,237 H1416.8"/><path d="M1399.6,243.6 H1412.4 M1399.6,248.6 H1412.4"/>
      <ellipse cx="1408" cy="305.6" rx="12.9" ry="4.2"/>
      <path d="M1395.1,305.6 V327.2 A12.9,4.2 0 0 0 1420.9,327.2 V305.6 M1395.1,312.8 A12.9,4.2 0 0 0 1420.9,312.8 M1395.1,320 A12.9,4.2 0 0 0 1420.9,320"/>
      <rect x="1396.3" y="374.3" width="29.6" height="29.6" rx="4.2" stroke-width="2.3"/>
      <path d="M1407.3,381 L1405.3,397.4 M1416.9,381 L1414.9,397.4 M1401.4,386.2 H1420.8 M1400.6,392.6 H1420"/>
    </g>
    <g fill="none" stroke="#48dc48" stroke-linecap="round" stroke-linejoin="round"><circle cx="1412" cy="463" r="16.6" stroke-width="2.7"/><path d="M1404.6,463.4 L1410,468.8 L1419.4,458.6" stroke-width="2.8"/></g>
    <!-- chip (checksum btn) -->
    <g fill="none" stroke="#33eaae" stroke-width="2.3" stroke-linecap="round" filter="url(#ig)">
      <rect x="1409.2" y="585.7" width="29.6" height="29.6" rx="3.2"/>
      <path d="M1416,578.6 V585.7 M1424,578.6 V585.7 M1432,578.6 V585.7 M1416,615.3 V622.4 M1424,615.3 V622.4 M1432,615.3 V622.4 M1401.8,593 H1409.2 M1401.8,600.5 H1409.2 M1401.8,608 H1409.2 M1438.8,593 H1446.2 M1438.8,600.5 H1446.2 M1438.8,608 H1446.2"/>
    </g>
    <!-- gear -->
    <g fill="none" stroke="#fd8123" stroke-width="2.6" stroke-linejoin="round" id="gearIcon"></g>
    <circle cx="600.5" cy="816.5" r="5.4" fill="none" stroke="#fd8123" stroke-width="2.6"/>
  </svg>
  <!-- step icon templates are filled by JS -->
  <div id="t_lab1" class="t" style="left:504.0px;top:11.9px;font-size:20.1px;font-weight:400;color:#e9ebeb;">Marque du véhicule</div>
<div id="t_lab2" class="t" style="left:948.0px;top:11.9px;font-size:20.4px;font-weight:400;color:#e9ebeb;">Modèle du calculateur ECU</div>
<div id="t_brand" class="t" style="left:607.7px;top:50.1px;font-size:25.5px;font-weight:400;color:#ffffff;max-width:240px;overflow:hidden;text-overflow:ellipsis">Audi</div>
<div id="t_ecu" class="t" style="left:1021.7px;top:51.0px;font-size:26.4px;font-weight:400;color:#ffffff;max-width:290px;overflow:hidden;text-overflow:ellipsis">Bosch MED17.1.62</div>
<div id="t_imp1" class="t" style="left:108.0px;top:172.9px;font-size:20.5px;font-weight:500;color:#ffffff;">Importer un fichier</div>
<div id="t_imp2" class="t" style="left:107.9px;top:196.7px;font-size:21.5px;font-weight:500;color:#ffffff;">(ORI / BIN)</div>
<div id="t_prep" class="t" style="left:33.8px;top:284.5px;font-size:23.1px;font-weight:600;color:#ffffff;">Type de préparation</div>
<div id="t_s1" class="t" style="left:119.8px;top:363.4px;font-size:23.9px;font-weight:600;color:#ffffff;">Stage 1</div>
<div id="t_s2" class="t" style="left:120.8px;top:440.4px;font-size:23.9px;font-weight:600;color:#ffffff;">Stage 2</div>
<div id="t_s3" class="t" style="left:120.8px;top:515.4px;font-size:23.9px;font-weight:600;color:#ffffff;">Stage 3</div>
<div id="t_sav1" class="t" style="left:107.1px;top:700.1px;font-size:18.8px;font-weight:500;color:#ffffff;">Sauvegarder le fichier</div>
<div id="t_sav2" class="t" style="left:107.1px;top:723.1px;font-size:18.8px;font-weight:500;color:#ffffff;">modifié</div>
<div id="t_title" class="t" style="left:414.7px;top:142.0px;font-size:26.0px;font-weight:500;color:#ffffff;">Cartographie (Hexadécimal) — Modification en direct</div>
<div id="t_pill" class="t" style="left:1153.2px;top:149.4px;font-size:17.0px;font-weight:500;color:#4ae39d;">Modification en cours...</div>
<div id="t_hadr" class="t" style="left:355.0px;top:210.9px;font-size:20.2px;font-weight:500;color:#ffffff;">Adresse</div>
<div id="t_hori" class="t" style="left:573.0px;top:210.9px;font-size:20.4px;font-weight:500;color:#ffffff;">Fichier d’origine (ORI)</div>
<div id="t_hmod" class="t" style="left:1015.0px;top:211.9px;font-size:20.5px;font-weight:500;color:#ffffff;">Fichier modifié (STAGE 1)</div>
<div id="t_jt" class="t" style="left:395.9px;top:551.7px;font-size:22.0px;font-weight:600;color:#ffffff;">Journal des modifications</div>
<div id="t_st1" class="t" style="left:400.0px;top:593.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Lecture du fichier d’origine</div>
<div id="t_st2" class="t" style="left:402.0px;top:627.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Analyse de la cartographie</div>
<div id="t_st3" class="t" style="left:402.0px;top:658.9px;font-size:20.5px;font-weight:600;color:#2bd283;">Application du Stage 1...</div>
<div id="t_st4" class="t" style="left:402.0px;top:692.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Correction du checksum</div>
<div id="t_prog" class="t" style="left:808.0px;top:618.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Progression de l’opération</div>
<div id="t_pct" class="t" style="left:1282.8px;top:646.4px;font-size:24.0px;font-weight:500;color:#2fd68a;">72 %</div>
<div id="t_info" class="t" style="left:1439.8px;top:148.4px;font-size:24.0px;font-weight:600;color:#ffffff;">Informations fichier</div>
<div id="t_k1" class="t" style="left:1440.0px;top:218.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Nom :</div>
<div id="t_v1" class="t" style="left:1441.1px;top:242.3px;font-size:18.0px;font-weight:400;color:#ffffff;max-width:212px;overflow:hidden;text-overflow:ellipsis">Audi_MED17.1.62_ORI..bin</div>
<div id="t_k2" class="t" style="left:1443.0px;top:292.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Taille :</div>
<div id="t_v2" class="t" style="left:1444.9px;top:315.7px;font-size:21.5px;font-weight:400;color:#ffffff;">2.00 Mo</div>
<div id="t_k3" class="t" style="left:1449.0px;top:364.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Checksum :</div>
<div id="t_v3" class="t" style="left:1450.9px;top:388.7px;font-size:21.5px;font-weight:400;color:#ffffff;">A1B4C3D7</div>
<div id="t_k4" class="t" style="left:1451.0px;top:438.1px;font-size:19.4px;font-weight:400;color:#ffffff;">Statut :</div>
<div id="t_ok" class="t" style="left:1451.0px;top:463.9px;font-size:20.6px;font-weight:700;color:#45d653;max-width:200px;overflow:hidden;text-overflow:ellipsis">OK</div>
<div id="t_c1" class="t" style="left:1465.1px;top:577.1px;font-size:18.8px;font-weight:600;color:#ffffff;">Correction checksum</div>
<div id="t_c2" class="t" style="left:1466.0px;top:601.1px;font-size:19.4px;font-weight:600;color:#ffffff;">automatique</div>
<div id="t_gen" class="t" style="left:650.2px;top:798.5px;font-size:36.5px;font-weight:600;color:#ffffff;">GÉNÉRER LA CARTOGRAPHIE</div>
  <div id="toast"></div>
</div>
<script>
const $=id=>document.getElementById(id);
let api=null, mode=null, stage=1, imported=false, generated=false, brands=[], busy=false;
const ROW_DY=-3.0, ORI_DX=0.0, MOD_DX=-1.0;
/* ---------- mise à l'échelle : canevas 1672x941 identique à la maquette ---------- */
function fit(){
  const W=innerWidth,H=innerHeight,s=Math.min(W/1672,H/941),band=(W-1672*s)/2;
  const cv=$('cv'); cv.style.zoom=s; cv.style.left=(band/s)+'px';
  $('winctl').style.left=(1505+band/s)+'px';
}
addEventListener('resize',fit); fit();
/* ---------- icônes générées ---------- */
(function(){
  // roue crantée (8 dents)
  const cx=600.5,cy=816.5,R=20.2,r=15.4,n=8; let d='';
  for(let i=0;i<n;i++){
    const a0=(i/n)*2*Math.PI-Math.PI/2, tw=0.21, gap=(Math.PI/n)-tw;
    const pts=[[r,a0-tw-gap*0.9],[R,a0-tw*0.78],[R,a0+tw*0.78],[r,a0+tw+gap*0.9]];
    pts.forEach((p,j)=>{const x=cx+p[0]*Math.cos(p[1]),y=cy+p[0]*Math.sin(p[1]);d+=(i===0&&j===0?'M':'L')+x.toFixed(2)+','+y.toFixed(2)+' ';});
  }
  $('gearIcon').innerHTML='<path d="'+d+'Z"/>';
  const done='<g class="v done"><circle r="10.6" fill="url(#gStep)"/><path d="M-5,0.2 L-1.4,3.8 L5.2,-3.2" fill="none" stroke="#07301a" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></g>';
  const run='<g class="v run"><circle r="9.4" fill="none" stroke="#155a3a" stroke-width="3"/><circle r="9.4" fill="none" stroke="#33e39b" stroke-width="3" stroke-dasharray="41 18" stroke-linecap="round" transform="rotate(150)"><animateTransform attributeName="transform" type="rotate" from="150" to="510" dur="1.1s" repeatCount="indefinite"/></circle></g>';
  const pend='<g class="v pend"><circle r="9.6" fill="none" stroke="#6d7375" stroke-width="2.2"/></g>';
  ['si1','si2','si3','si4'].forEach(id=>$(id).innerHTML=done+run+pend);
})();
/* ---------- utilitaires ---------- */
function toast(t){const e=$('toast');e.textContent=t;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),3600);}
function setStep(i,s){const e=$('si'+i);e.classList.remove('done','run','pend');e.classList.add(s);
  const t=$('t_st'+i); t.style.color=(s==='run')?'#2bd283':'#fff'; t.style.fontWeight=(s==='run')?600:400; t.style.fontSize=(s==='run')?'20.5px':'19.4px';}
function setBar(p){$('barF').style.width=(450*p/100)+'px';$('barF').style.display=p>0?'block':'none';$('t_pct').textContent=Math.round(p)+' %';}
function setPill(st){ const run=(st==='run'||st==='load');
  $('pi_run').style.display=run?'':'none'; $('pi_done').style.display=st==='done'?'':'none'; $('pi_idle').style.display=(st==='idle'||st==='ready')?'':'none';
  $('t_pill').textContent={run:'Modification en cours...',load:'Lecture du fichier...',done:'Modification terminée',ready:'Prêt à générer',idle:'En attente...'}[st];
  $('t_pill').style.color= st==='idle'?'#7fbfa2':'#4ae39d'; $('pillbox').style.cursor= st==='done'?'pointer':'default';}
function setStat(txt,kind){const e=$('t_ok');e.textContent=txt;e.style.color={ok:'#45d653',warn:'#f5902f',bad:'#f0504a',neutral:'#ffffff'}[kind]||'#fff';
  e.style.fontWeight=(kind==='neutral')?400:700; e.style.fontSize=(kind==='neutral')?'18px':'20.6px';}
function midTrunc(s,n){return s.length<=n?s:s.slice(0,n-10)+'..'+s.slice(-8);}
function fmtSize(n){return n>=1048576?(n/1048576).toFixed(2)+' Mo':(n/1024).toFixed(0)+' Ko';}
/* ---------- visionneuse hexadécimale : fichier complet, défilement virtuel ---------- */
const ORI_C=i=>150.5+25.63*i+ORI_DX, MOD_C=i=>595+26.4*i+MOD_DX;
const RH=32.8, NV=10, VIS=8, MMH=263;
const HX=Array.from({length:256},(_,i)=>i.toString(16).toUpperCase().padStart(2,'0'));
const V={ori:null,mod:null,mask:null,base:0,n:0,len:0,pos:0,sel:-1,reveal:Infinity,dim:true,zones:[],zi:-1,scan:false,head:false,nchg:0};
const pool=[];
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(function buildPool(){
  const box=$('rows');
  const sb=document.createElement('div'); sb.className='selbox'; sb.id='selbox'; sb.style.display='none'; box.appendChild(sb);
  for(let k=0;k<NV;k++){
    const r=document.createElement('div'); r.className='row'; r.style.display='none';
    let h='<div class="ad"></div>';
    for(let j=0;j<16;j++) h+='<div class="b" style="left:'+(ORI_C(j)-13).toFixed(2)+'px"></div>';
    for(let j=0;j<16;j++) h+='<div class="bx" style="left:'+(MOD_C(j)-12.25).toFixed(2)+'px;top:'+(3.5-ROW_DY)+'px;display:none"></div>';
    for(let j=0;j<16;j++) h+='<div class="b m" style="left:'+(MOD_C(j)-13).toFixed(2)+'px"></div>';
    r.innerHTML=h; box.appendChild(r);
    const c=[...r.children];
    pool.push({el:r,ad:c[0],o:c.slice(1,17),bx:c.slice(17,33),m:c.slice(33,49)});
  }
})();
function maxPos(){return Math.max(0,V.n-VIS);}
function draw(){
  $('hint').style.display=V.n?'none':'block';
  if(V.pos>maxPos())V.pos=maxPos(); if(V.pos<0)V.pos=0;
  const p0=Math.floor(V.pos), fr=V.pos-p0;
  for(let k=0;k<NV;k++){
    const P=pool[k], idx=p0+k;
    if(idx>=V.n){P.el.style.display='none';continue;}
    P.el.style.display=''; P.el.style.top=((k-fr)*RH+1.5+ROW_DY)+'px';
    P.el.classList.toggle('sel',!V.head&&idx===V.sel);
    P.ad.textContent='0x'+(V.base+idx*16).toString(16).toUpperCase().padStart(6,'0');
    const off=idx*16, rev=idx<=V.reveal;
    for(let j=0;j<16;j++){
      const o=off+j;
      if(o>=V.len){P.o[j].textContent='';P.m[j].textContent='';P.bx[j].style.display='none';continue;}
      P.o[j].textContent=HX[V.ori[o]];
      const ch=!!(V.mask&&V.mask[o]&&rev);
      P.m[j].textContent=HX[(ch&&V.mod)?V.mod[o]:V.ori[o]];
      P.bx[j].style.display=ch?'':'none';
      P.m[j].className=ch?'b m c':(V.dim?'b m dim':'b m');
    }
  }
  const sb=$('selbox');
  if(V.head){sb.style.display='';sb.style.top=(3*RH+1.5+0.9)+'px';}
  else if(V.sel>=0&&V.sel>=p0-1&&V.sel<=p0+NV){sb.style.display='';sb.style.top=((V.sel-V.pos)*RH+1.5+0.9)+'px';}
  else sb.style.display='none';
  drawThumb();
}
/* barre de navigation à droite : position + emplacement des modifications */
function drawMM(){
  const c=$('mm'),t=$('mmT'),show=V.n>VIS;
  c.style.display=t.style.display=show?'':'none'; if(!show) return;
  const g=c.getContext('2d'),H=c.height,W=c.width; g.clearRect(0,0,W,H);
  g.fillStyle='#1b2325'; g.fillRect(0,0,W,H);
  g.fillStyle='#35e6a0';
  V.zones.forEach(z=>{const y=z.s/V.n*H,h=Math.max(3,(z.e-z.s+1)/V.n*H); g.fillRect(0,y,W,h);});
}
function drawThumb(){
  if(V.n<=VIS) return;
  const h=Math.max(12,VIS/V.n*MMH), y=(V.pos/Math.max(1,maxPos()))*(MMH-h);
  const t=$('mmT'); t.style.height=h+'px'; t.style.top=(52+y)+'px';
}
function gotoPos(p,anim){
  stopScan();
  p=Math.max(0,Math.min(maxPos(),p));
  if(!anim){V.pos=p;draw();return;}
  const s=V.pos,t0=performance.now(),T=420;
  const f=t=>{const u=Math.min(1,(t-t0)/T),e=1-Math.pow(1-u,3); V.pos=s+(p-s)*e; draw(); if(u<1) requestAnimationFrame(f);};
  requestAnimationFrame(f);
}
$('tbl').addEventListener('wheel',e=>{ if(!V.n) return; e.preventDefault();
  const d=e.deltaMode===1?e.deltaY:e.deltaY/RH; gotoPos(V.pos+d,false); },{passive:false});
(function(){
  const c=$('mm'); let drag=false;
  const at=e=>{const r=c.getBoundingClientRect(); const y=(e.clientY-r.top)/r.height; gotoPos(y*V.n-VIS/2,false);};
  c.addEventListener('mousedown',e=>{drag=true;at(e);e.preventDefault();});
  $('mmT').addEventListener('mousedown',e=>{drag=true;e.preventDefault();});
  addEventListener('mousemove',e=>{if(drag)at(e);}); addEventListener('mouseup',()=>drag=false);
})();
addEventListener('keydown',e=>{
  if(!V.n||document.activeElement&&document.activeElement.tagName==='SELECT') return;
  const k=e.key, m={ArrowDown:1,ArrowUp:-1,PageDown:VIS,PageUp:-VIS};
  if(k in m){gotoPos(V.pos+m[k],false);e.preventDefault();}
  else if(k==='Home'){gotoPos(0,true);e.preventDefault();}
  else if(k==='End'){gotoPos(maxPos(),true);e.preventDefault();}
  else if(k==='ArrowRight'&&V.zones.length){goZone((V.zi+1)%V.zones.length);e.preventDefault();}
  else if(k==='ArrowLeft'&&V.zones.length){goZone((V.zi-1+V.zones.length)%V.zones.length);e.preventDefault();}
});
function computeMask(){
  const m=new Uint8Array(V.len); let c=0;
  for(let i=0;i<V.len;i++) if(V.ori[i]!==V.mod[i]){m[i]=1;c++;}
  V.mask=m; V.nchg=c; computeZones();
}
function computeZones(){
  const z=[]; let cur=null;
  for(let r=0;r<V.n;r++){
    const o=r*16; let any=false;
    for(let j=0;j<16&&o+j<V.len;j++) if(V.mask[o+j]){any=true;break;}
    if(any){ if(cur&&r-cur.e<=3) cur.e=r; else {cur={s:r,e:r}; z.push(cur);} }
  }
  V.zones=z; V.zi=-1;
}
function goZone(k){
  if(!V.zones.length) return;
  V.zi=k; const z=V.zones[k]; V.sel=z.s; gotoPos(z.s-3,true);
  $('t_pill').textContent='Zone '+(k+1)+' / '+V.zones.length+'  ›';
}
function stopScan(){ if(V.scan){V.scan=false;V.head=false;V.reveal=Infinity;} }
function runScan(){
  return new Promise(res=>{
    const mp=maxPos(), T=Math.min(9000,Math.max(3500,V.n*0.05));
    V.scan=true; V.head=true; V.sel=-1; V.pos=0; V.reveal=2; const t0=performance.now();
    const step=t=>{
      if(!V.scan){draw();res();return;}
      const u=Math.min(1,(t-t0)/T), e=u<.5?2*u*u:1-Math.pow(-2*u+2,2)/2;
      V.pos=e*mp; V.reveal=Math.floor(V.pos)+3; setBar(45+50*u); draw();
      if(u<1) requestAnimationFrame(step); else {V.scan=false;V.head=false;V.reveal=Infinity;draw();res();}
    };
    requestAnimationFrame(step);
  });
}
async function loadBuf(a,kind,chunks,len,b0,b1){
  const out=new Uint8Array(len); let off=0;
  for(let i=0;i<chunks;i++){
    const s=await a.read_chunk(kind,i);
    if(s&&s.error) throw new Error(s.error);
    const bin=atob(s||''); for(let k=0;k<bin.length;k++) out[off+k]=bin.charCodeAt(k);
    off+=bin.length; setBar(b0+(b1-b0)*(i+1)/chunks);
  }
  if(off!==len) throw new Error('lecture incomplète ('+off+' / '+len+' octets)');
  return out;
}
function resetMod(){ V.mod=null;V.mask=null;V.zones=[];V.zi=-1;V.sel=-1;V.dim=true;V.nchg=0;stopScan();drawMM();draw(); }
/* ---------- état de l'interface ---------- */
function pick(n){
  stage=n;[1,2,3].forEach(i=>$('chk'+i).classList.toggle('on',i===n));
  $('t_hmod').textContent='Fichier modifié (STAGE '+n+')'; centerHmod();
  $('t_st3').textContent='Application du Stage '+n+'...';
  if(mode==='real'&&(generated||V.mod)&&!busy){ generated=false; resetMod(); [2,3,4].forEach(i=>setStep(i,'pend')); setBar(V.n?15:0); setPill(V.n?'ready':'idle'); $('t_v3').textContent=V.crcOri||'—'; }
}
function centerHmod(){const e=$('t_hmod');const w=e.getBoundingClientRect().width/(parseFloat($('cv').style.zoom)||1);e.style.left=(1125.5-w/2)+'px';}
function brandLogo(b){
  const box=$('blogoBox');
  if(!b){box.innerHTML='';return;}
  if(b.toLowerCase()==='audi'){box.innerHTML='<svg width="80" height="34" viewBox="518 46 80 34" fill="none" stroke="#f2f4f4" stroke-width="2.5"><circle cx="535.6" cy="62.6" r="10.2"/><circle cx="550.3" cy="62.6" r="10.2"/><circle cx="564.9" cy="62.6" r="10.2"/><circle cx="579.6" cy="62.6" r="10.2"/></svg>';return;}
  box.innerHTML='<div style="height:26px;min-width:44px;padding:0 6px;border:2px solid #f2f4f4;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;color:#f2f4f4">'+b.slice(0,3).toUpperCase()+'</div>';
}
async function logoFor(b){const box=$('blogoBox'); if(api&&b){try{const d=await api.get_logo(b); if(d){box.innerHTML='<img src="'+d+'" style="max-width:76px;max-height:30px;object-fit:contain">';return;}}catch(e){}} brandLogo(b);}
function fillSelect(sel,items,ph){sel.innerHTML='<option value="">'+ph+'</option>'+items.map(x=>'<option>'+x+'</option>').join('');}
$('selBrand').onchange=async e=>{const b=e.target.value; if(e.target.blur) e.target.blur();
  $('t_brand').textContent=b||'Choisir une marque'; $('t_brand').style.color=b?'#fff':'#8b9894'; $('t_brand').style.transform=b?'':'translateX(-85px)'; logoFor(b);
  if(api){let ec=[]; try{ec=b?await api.get_ecus(b):[];}catch(err){toast('Erreur : '+err);} if(ec&&ec.error){toast(ec.error);ec=[];}
    fillSelect($('selEcu'),ec,'—'); $('t_ecu').textContent='Choisir un calculateur'; $('t_ecu').style.color='#8b9894';}};
$('selEcu').onchange=e=>{const v=e.target.value; if(e.target.blur) e.target.blur(); $('t_ecu').textContent=v||'Choisir un calculateur'; $('t_ecu').style.color=v?'#fff':'#8b9894';};
function idleUI(){
  $('t_brand').textContent='Choisir une marque';$('t_brand').style.color='#8b9894';$('t_brand').style.transform='translateX(-85px)';brandLogo('');
  $('t_ecu').textContent='Choisir un calculateur';$('t_ecu').style.color='#8b9894';
  ['v1','v2','v3'].forEach(k=>$('t_'+k).textContent='—'); setStat('—','neutral');
  V.ori=null;V.n=0;V.len=0;resetMod(); [1,2,3,4].forEach(i=>setStep(i,'pend')); setBar(0); setPill('idle'); pick(1);
}
/* ---------- API (exe) ---------- */
function A(){ if(api) return api; if(window.pywebview&&window.pywebview.api) api=window.pywebview.api; return api; }
function win(c){const a=A(); if(!a) return; try{({min:()=>a.win_min(),max:()=>a.win_max(),close:()=>a.win_close()})[c]();}catch(e){}}
async function chooseBase(){const a=A(); if(!a||busy) return; let st; try{st=await a.choose_base();}catch(e){toast('Erreur : '+e);return;}
  if(st.error){toast(st.error);return;} brands=st.brands||[]; fillSelect($('selBrand'),brands,'—'); toast(st.base?('Base : '+st.base):'Aucun dossier choisi');}
async function importFile(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour importer un fichier.');return;}
  if(busy){toast('Opération en cours…');return;}
  let r; try{ r=await a.import_file(); }catch(e){toast('Import impossible : '+e);return;}
  if(!r) return; if(r.error){toast(r.error);return;}
  busy=true; imported=true; generated=false; resetMod();
  $('t_v1').textContent=midTrunc(r.name,26); $('t_v1').title=r.name;
  $('t_v2').textContent=fmtSize(r.size); $('t_v3').textContent=r.checksum; V.crcOri=r.checksum;
  [1,2,3,4].forEach(i=>setStep(i,'pend')); setStep(1,'run'); setPill('load');
  try{ V.ori=await loadBuf(a,'ori',r.chunks,r.size,2,15); }
  catch(e){ busy=false; imported=false; setStep(1,'pend'); setPill('idle'); setBar(0); toast('Lecture impossible : '+e.message); return; }
  V.len=r.size; V.n=Math.ceil(r.size/16); V.base=0; V.pos=0; drawMM(); draw();
  setStep(1,'done'); setBar(15); setPill('ready');
  if(r.brand){ $('selBrand').value=r.brand; await $('selBrand').onchange({target:{value:r.brand}}); }
  if(r.ecu){ $('selEcu').value=r.ecu; $('selEcu').onchange({target:{value:r.ecu}}); }
  if(r.origine==='stock') setStat('OK','ok'); else if(r.origine==='modifie') setStat('Déjà modifié','warn'); else setStat('Importé','neutral');
  busy=false;
  toast(r.brand?('Détecté : '+r.brand+' · '+(r.ecu||'')+(r.origine==='modifie'?' — fichier DÉJÀ MODIFIÉ':'')):'Fichier chargé — choisissez la marque et le calculateur');
}
async function generate(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour générer.');return;}
  if(busy) return;
  const b=$('selBrand').value,e=$('selEcu').value;
  if(!imported||!V.ori){toast('Importez d’abord un fichier ORI / BIN.');return;}
  if(!b||!e){toast('Choisissez la marque et le calculateur.');return;}
  busy=true; generated=false; resetMod(); setPill('run'); [1,2,3,4].forEach(i=>setStep(i,'pend'));
  setStep(1,'done'); setStep(2,'run'); setBar(25);
  let r; try{ r=await a.generate(b,e,'Stage'+stage); }catch(err){ r={error:String(err)}; }
  if(r.error){busy=false; setStep(2,'pend'); setPill('ready'); setBar(15); setStat('Bloqué','bad'); toast('⚠ '+r.error); return;}
  setStep(2,'done'); setStep(3,'run'); setBar(35);
  try{ V.mod=await loadBuf(a,'mod',r.chunks,V.len,35,45); }
  catch(err){ busy=false; V.mod=null; setStep(3,'pend'); setPill('ready'); toast('Lecture du résultat impossible : '+err.message); return; }
  computeMask(); V.dim=false; drawMM();
  await runScan();
  setStep(3,'done'); setStep(4,'run'); setBar(96); await sleep(260); setStep(4,'done'); setBar(100);
  $('t_v3').textContent=r.modified_crc||r.modified_sha;
  if(r.checksum&&r.checksum.ok) setStat('OK','ok'); else setStat('Checksum à vérifier','warn');
  generated=true; busy=false; setPill('done'); goZone(0);
  toast(V.nchg+' octets modifiés dans '+V.zones.length+' zone(s) — molette pour parcourir, clic sur « Zone » ou flèches ← → pour passer d’une zone à l’autre.');
}
async function saveFile(){const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour sauvegarder.');return;}
  if(V.scan){stopScan(); await sleep(350);}
  if(!generated){toast(imported?'Générez d’abord la cartographie.':'Importez un fichier puis générez la cartographie.');return;}
  let r; try{ r=await a.save(); }catch(e){toast('Sauvegarde impossible : '+e);return;}
  if(!r) return; if(r.error){toast(r.error);return;}
  toast((r.fallback?'Fenêtre d’enregistrement indisponible — fichier enregistré à côté de l’original : ':'Fichier enregistré : ')+r.path+(r.ok?'  ✓ vérifié':'  ⚠ vérification échouée'));}
function cksInfo(){toast('Checksum vérifié à chaque génération : conservé si le fichier est d’origine, signalé sinon.');}
function pillClick(){ if(V.zones.length&&!V.scan) goZone((V.zi+1)%V.zones.length); }
async function realBoot(){
  api=window.pywebview.api; idleUI();
  let st; try{ st=await api.state(); }catch(e){ toast('Erreur de démarrage : '+e); return; }
  if(st.error){toast(st.error);return;}
  if(!st.base){toast('Choisissez le dossier de votre base (STAGE 1/2/3 + originaux).'); try{st=await api.choose_base();}catch(e){}}
  brands=(st&&st.brands)||[]; fillSelect($('selBrand'),brands,'—');
  if(!brands.length) toast('Base vide ou non reconnue — cliquez sur le logo HEXANIVO pour choisir le dossier.');
}
/* ---------- aperçu (identique à la maquette) ---------- */
const DEMO_ROWS=[
 ['2F 4C 00 14 3E 7A 01 00 64 64 64 64 00 00 1F 85','2F 4C 00 14 3E 7A 01 00 78 78 78 78 00 00 1F 85',[8,9,10,11]],
 ['64 64 64 64 6E 6E 78 8C 9A 9A 9A 9A 8C 78 64 50','64 66 64 64 6E 6E 82 A0 B4 B4 B4 B4 A0 82 6E 5A',[6,7,8,9,10,11,12,13]],
 ['50 50 5A 6E 82 96 A0 A0 A0 96 82 6E 5A 50 46 3C','50 50 5A 6E 82 96 A0 B4 C8 C8 C8 B4 96 82 6E 5A',[7,8,9,10,11]],
 ['3C 46 50 5A 64 6E 78 82 82 78 6E 64 5A 50 46 3C','3C 46 50 5A 64 6E 82 96 96 82 6E 64 5A 50 46 3C',[6,7,8]],
 ['1E 28 32 3C 46 50 5A 64 6E 78 78 6E 64 5A 50 46','1E 28 32 3C 46 50 5A 64 78 82 82 78 6E 64 5A 50',[8,9,10,11]],
 ['00 00 1E 28 32 3C 46 50 5A 64 64 5A 50 46 3C 32','00 00 1E 28 32 3C 46 50 5A 6E 6E 5A 50 46 3C 32',[9,10]],
 ['14 1E 28 32 3C 46 50 5A 5A 50 46 3C 32 28 1E 14','14 1E 28 32 3C 46 50 64 64 50 46 3C 32 28 1E 14',[7,8]],
 ['00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00','00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00',[]]];
function demoBoot(){
  fillSelect($('selBrand'),['Audi'],'—'); $('selBrand').value='Audi'; brandLogo('Audi');
  fillSelect($('selEcu'),['Bosch MED17.1.62'],'—'); $('selEcu').value='Bosch MED17.1.62';
  const n=DEMO_ROWS.length; V.ori=new Uint8Array(n*16); V.mod=new Uint8Array(n*16); V.mask=new Uint8Array(n*16);
  DEMO_ROWS.forEach((r,i)=>{ const o=r[0].split(' '),m=r[1].split(' ');
    for(let j=0;j<16;j++){V.ori[i*16+j]=parseInt(o[j],16);V.mod[i*16+j]=parseInt(m[j],16);} r[2].forEach(j=>V.mask[i*16+j]=1); });
  V.base=0x3A0; V.len=n*16; V.n=n; V.pos=0; V.sel=3; V.dim=false; V.reveal=Infinity; drawMM(); draw();
  setStep(1,'done');setStep(2,'done');setStep(3,'run');setStep(4,'pend'); setBar(72); setPill('run'); setStat('OK','ok'); pick(1);
}
function startReal(){ if(mode==='real') return; mode='real'; realBoot(); }
function startDemo(){ if(mode) return; mode='demo'; demoBoot(); }
document.fonts.ready.then(()=>centerHmod());
window.addEventListener('pywebviewready', startReal);
if(window.pywebview&&window.pywebview.api) startReal();
setTimeout(()=>{ if(!mode){ if(window.pywebview&&window.pywebview.api) startReal(); else if(!window.pywebview) startDemo(); } }, 400);
// dans l'exe, jamais de données d'exemple : on attend le moteur
setTimeout(()=>{ if(!mode && window.pywebview){ if(window.pywebview.api) startReal(); else idleUI(); } }, 1500);
</script></body></html>
"""


if __name__ == "__main__":
    api = Api()
    kw = dict(html=HTML, js_api=api, width=1360, height=860, min_size=(1100, 640), background_color="#0B0F10")
    try:
        webview.create_window("HEXANIVO", frameless=True, easy_drag=False, maximized=True, **kw)
    except TypeError:
        try:
            webview.create_window("HEXANIVO", frameless=True, easy_drag=False, **kw)
        except TypeError:
            webview.create_window("HEXANIVO", **kw)
    webview.start()
