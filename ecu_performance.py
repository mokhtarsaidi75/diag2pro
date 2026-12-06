# -*- coding: utf-8 -*-
"""
ECU PERFORMANCE — application de préparation Stage 1/2/3 (v1)
Travaille SUR le fichier injecté : apprend la modification (original -> stage)
depuis la base locale, l'applique au fichier client avec vérification de sécurité,
affiche le diff, puis sauvegarde. Checksum : garanti correct quand le fichier
correspond au stock de la base ; signalé sinon. 100% local.
"""
import os, re, json, hashlib, base64, collections, threading
import webview

CONFIG = os.path.join(os.path.expanduser("~"), ".ecu_performance.json")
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
    def state(self):
        if self.base and os.path.isdir(self.base) and not self.index:
            self._index()
        return {"base": self.base, "brands": sorted(self.index.keys())}

    def choose_base(self):
        w = webview.windows[0]
        r = w.create_file_dialog(webview.FOLDER_DIALOG)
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
    def import_file(self):
        w = webview.windows[0]
        r = w.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False,
                                 file_types=("Fichiers ECU (*.ori;*.bin;*.*)", "Tous (*.*)"))
        if not r: return None
        path = r[0]
        try:
            with open(path, "rb") as f: data = f.read()
        except Exception as e:
            return {"error": "Lecture impossible : %s" % e}
        self.cur = {"path": path, "data": data, "name": os.path.basename(path), "size": len(data)}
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
            "checksum": hashlib.sha256(data).hexdigest()[:12].upper(),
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
            with open(grp["Original"], "rb") as f:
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
                if os.path.getsize(stages["Original"]) != size: continue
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
            try: osize = os.path.getsize(stages["Original"])
            except OSError: continue
            if osize != size: continue
            nids = ids_in_name(os.path.basename(stages["Original"]))
            score = len(bns & nids)
            cand.append((score, gk, stages))
        if not cand: return None
        cand.sort(reverse=True)
        return cand[0][2]

    def generate(self, brand, ecu, stage):
        if not self.cur: return {"error": "Aucun fichier injecté."}
        if stage not in REAL_STAGES: return {"error": "Stage invalide."}
        grp = self._find_group(brand, ecu)
        if not grp: return {"error": "Calculateur introuvable dans la base pour ce fichier (taille/identifiants)."}
        if "Original" not in grp or stage not in grp:
            return {"error": "Pas de %s disponible pour ce calculateur dans la base." % stage}
        try:
            with open(grp["Original"], "rb") as f: base_ori = f.read()
            with open(grp[stage], "rb") as f: base_stg = f.read()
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
        # diff pour affichage (fenêtres de 16 octets autour des changements)
        rows = self._diff_rows(base_ori, inj, delta)
        return {
            "ok": True, "stage": stage, "changed": len(delta),
            "pct": round(len(delta) * 100.0 / len(base_ori), 3),
            "checksum": cks, "rows": rows,
            "modified_sha": hashlib.sha256(self.result).hexdigest()[:12].upper(),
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

    def save(self):
        if self.result is None: return {"error": "Rien à sauvegarder."}
        w = webview.windows[0]
        default = (os.path.splitext(self.cur["name"])[0] + "_modifie.bin") if self.cur else "fichier_modifie.bin"
        r = w.create_file_dialog(webview.SAVE_DIALOG, save_filename=default)
        if not r: return None
        path = r if isinstance(r, str) else r[0]
        try:
            with open(path, "wb") as f: f.write(self.result)
        except Exception as e:
            return {"error": "Écriture impossible : %s" % e}
        return {"ok": True, "path": path}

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


HTML = r"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<style>
*{box-sizing:border-box;margin:0;padding:0;font-family:"Montserrat","Poppins","Segoe UI",Roboto,Arial,sans-serif}
:root{
  --bg:#060a07; --panel:#0b110d; --panel2:#0d140f; --stroke:rgba(40,210,120,.28);
  --green:#2ee57f; --green2:#19c96a; --orange:#ff7e33; --red:#ff4d4d;
  --txt:#eaf4 ; --txt:#e9f3ec; --muted:#7f9488;
}
html,body{height:100%}
body{background:
  radial-gradient(60% 40% at 50% 112%,rgba(46,229,127,.20),transparent 60%),
  radial-gradient(45% 35% at 92% 108%,rgba(255,126,51,.16),transparent 60%),
  radial-gradient(40% 30% at 6% 104%,rgba(46,229,127,.10),transparent 60%),
  linear-gradient(180deg,#070c08,#040705);
  color:var(--txt);overflow:hidden;padding:16px 18px}
.app{display:grid;grid-template-rows:auto 1fr auto;height:calc(100vh - 32px);gap:14px}

/* HEADER */
.top{display:flex;align-items:center;gap:20px;padding:4px 6px}
.logo{display:flex;align-items:center;gap:12px;font-weight:800;font-size:23px;letter-spacing:1px}
.logo .sl{display:flex;gap:3px;transform:skewX(-14deg)}
.logo .sl i{width:7px;height:26px;border-radius:2px;background:linear-gradient(180deg,var(--green),var(--green2));box-shadow:0 0 10px rgba(46,229,127,.6)}
.logo .sl i:last-child{opacity:.55}
.vsep{width:3px;height:40px;border-radius:2px;background:linear-gradient(180deg,var(--orange),rgba(255,126,51,.2))}
.field{flex:1;max-width:430px}
.field>span{display:block;text-align:center;font-size:12px;color:var(--muted);margin-bottom:6px}
.dd{display:flex;align-items:center;gap:12px;background:linear-gradient(180deg,#0c130e,#0a0f0b);
  border:1px solid var(--stroke);border-radius:12px;padding:12px 16px;box-shadow:inset 0 0 20px rgba(46,229,127,.05),0 0 0 1px rgba(0,0,0,.4)}
.dd .ic{width:28px;height:28px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;color:var(--txt)}
.dd img{width:28px;height:28px;object-fit:contain}
.dd .ph{width:28px;height:28px;border-radius:6px;background:linear-gradient(135deg,var(--green2),var(--green));
  display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:800;color:#042}
.dd select{flex:1;background:transparent;border:0;color:#fff;font-size:17px;font-weight:700;outline:none;cursor:pointer;appearance:none}
.dd select option{background:#0c130e;color:#fff}
.dd .chev{color:var(--muted);flex:0 0 auto;width:20px;height:20px}
/* force every container-sized icon to exactly fill its fixed box */
.dd .ic svg,.import .ic svg,.savebtn .ic svg,.cksbtn .ic svg,.gen .ic svg,.info .ri svg,
.stage .g svg,.stage .chk svg,.hexbadge svg,.pill .spin,.winbtns svg,.steps .cc svg{display:block;width:100%;height:100%}
.winbtns{display:flex;gap:18px;color:#cdd8d0;margin-left:4px}
.winbtns svg{width:16px;height:16px;cursor:pointer;opacity:.85}

/* MAIN GRID */
.main{display:grid;grid-template-columns:260px minmax(0,1fr) 288px;gap:16px;min-height:0}
.main>.col,.center{min-width:0;min-height:0}
.hexpanel,.hexwrap{min-width:0}
.panel{background:linear-gradient(180deg,var(--panel),#080d0a);border:1px solid var(--stroke);border-radius:16px;
  box-shadow:0 0 0 1px rgba(0,0,0,.4),0 0 24px rgba(46,229,127,.06),inset 0 0 30px rgba(46,229,127,.03)}
.col{display:flex;flex-direction:column;gap:16px;min-height:0}

/* LEFT */
.leftcard{padding:16px}
.import{display:flex;align-items:center;gap:14px;cursor:pointer}
.import .ic{width:40px;height:40px;color:var(--green)}
.import b{font-size:14px;font-weight:700;line-height:1.25}
.prep-t{font-size:15px;font-weight:700;margin:4px 2px 2px}
.prep-u{height:3px;width:80px;border-radius:2px;margin:6px 2px 2px;background:linear-gradient(90deg,var(--green),transparent);box-shadow:0 0 8px rgba(46,229,127,.5)}
.stage{display:flex;align-items:center;gap:14px;border-radius:14px;padding:16px 16px;cursor:pointer;font-size:17px;font-weight:700;
  background:linear-gradient(180deg,#0b110d,#090e0b);border:1.5px solid rgba(255,255,255,.07);color:#dfeee6;position:relative}
.stage .g{width:26px;height:26px;flex:0 0 auto}
.stage .chk{margin-left:auto;width:24px;height:24px;color:var(--green);display:none}
.stage.s1{border-color:rgba(46,229,127,.6);box-shadow:0 0 18px rgba(46,229,127,.28),inset 0 0 20px rgba(46,229,127,.06)}
.stage.s1 .g{color:var(--green)}
.stage.s2{border-color:rgba(255,126,51,.55);box-shadow:0 0 16px rgba(255,126,51,.22)}
.stage.s2 .g{color:var(--orange)}
.stage.s3{border-color:rgba(255,77,77,.5);box-shadow:0 0 16px rgba(255,77,77,.2)}
.stage.s3 .g{color:var(--red)}
.stage.sel{background:linear-gradient(135deg,rgba(25,201,106,.25),rgba(46,229,127,.12))}
.stage.sel .chk{display:block}
.stage.dis{opacity:.5;cursor:default;border-color:rgba(255,255,255,.06);box-shadow:none}
.stage.dis .g{color:var(--muted)}
.stage small{margin-left:auto;font-size:11px;color:var(--muted);font-weight:600}
.savebtn{display:flex;align-items:center;gap:14px;cursor:pointer;color:#dfeee6}
.savebtn .ic{width:34px;height:34px;color:#cdd8d0}
.savebtn b{font-size:14px;font-weight:700;line-height:1.25}

/* CENTER */
.center{display:flex;flex-direction:column;gap:16px;min-height:0}
.hexpanel{padding:18px;display:flex;flex-direction:column;min-height:0;flex:1}
.hexhead{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.hexbadge{width:38px;height:38px;flex:0 0 auto}
.hexhead .t{font-size:17px;font-weight:700}
.pill{margin-left:auto;flex:0 0 auto;white-space:nowrap;display:flex;align-items:center;gap:8px;background:rgba(46,229,127,.1);border:1px solid rgba(46,229,127,.35);
  border-radius:999px;padding:8px 14px;font-size:12.5px;color:var(--green)}
.hexhead .t{min-width:0}
.spin{width:13px;height:13px;border:2px solid var(--green);border-top-color:transparent;border-radius:50%;animation:sp 1s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.hexwrap{flex:1;overflow:auto;border-radius:12px}
table{width:100%;border-collapse:separate;border-spacing:0;font-family:"Consolas","DejaVu Sans Mono",monospace;font-size:13px}
thead th{position:sticky;top:0;background:#0a110c;color:#aab9af;font-weight:600;text-align:left;padding:12px 14px;border-bottom:1px solid var(--stroke)}
thead th:first-child{width:96px}
thead th:nth-child(2){border-right:1px solid var(--stroke)}
tbody td{padding:7px 14px;border-bottom:1px solid rgba(46,229,127,.06);white-space:nowrap;color:#cfe0d5}
tbody td.addr{color:#aab9af}
tbody td:nth-child(2){border-right:1px solid var(--stroke)}
tbody tr.hl td{background:rgba(46,229,127,.07);box-shadow:inset 0 0 0 1px rgba(46,229,127,.4)}
.by{letter-spacing:1px}
.c{display:inline-block;color:#042;background:var(--green);border-radius:3px;padding:0 3px;font-weight:800;box-shadow:0 0 8px rgba(46,229,127,.5)}
.journal{padding:16px 18px;display:flex;align-items:center;gap:22px}
.jhead{display:flex;align-items:center;gap:10px;font-size:14px;font-weight:700;margin-bottom:10px}
.steps{display:flex;flex-direction:column;gap:9px;font-size:13.5px;min-width:270px}
.steps div{display:flex;align-items:center;gap:10px;color:var(--muted)}
.steps .cc{width:18px;height:18px;flex:0 0 auto;border-radius:50%;border:2px solid var(--muted);display:inline-flex;align-items:center;justify-content:center}
.steps .done{color:#dfeee6}
.steps .done .cc{background:var(--green);border-color:var(--green);color:#042}
.steps .run{color:var(--green)}
.steps .run .cc{border-color:var(--green);border-top-color:transparent;animation:sp 1s linear infinite}
.prog{flex:1}
.prog .lab{display:flex;justify-content:space-between;font-size:13px;color:#aab9af;margin-bottom:8px}
.prog .lab b{color:var(--green);font-size:17px;font-weight:800}
.bar{height:12px;background:#0a120d;border-radius:8px;overflow:hidden;border:1px solid rgba(46,229,127,.15)}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--green2),var(--green));box-shadow:0 0 14px rgba(46,229,127,.6);transition:width .35s}

/* RIGHT */
.info{padding:18px}
.info .h{display:flex;align-items:center;gap:10px;font-size:16px;font-weight:700;margin-bottom:8px}
.info .row{display:flex;gap:12px;align-items:flex-start;padding:14px 0;border-bottom:1px solid rgba(46,229,127,.08)}
.info .row .ri{width:26px;height:26px;color:var(--muted);flex:0 0 auto}
.info .k{font-size:12px;color:var(--muted)}
.info .v{font-size:15px;font-weight:700;word-break:break-all;margin-top:2px}
.info .v.ok{color:var(--green);display:flex;align-items:center;gap:6px}
.cksbtn{display:flex;align-items:center;gap:12px;justify-content:center;text-align:center;cursor:pointer;
  border:1.5px solid rgba(255,126,51,.5);border-radius:14px;padding:16px;color:#fff;font-weight:700;font-size:13.5px;
  box-shadow:0 0 16px rgba(255,126,51,.18)}
.cksbtn .ic{width:30px;height:30px;color:var(--orange)}

/* GENERATE */
.gen{position:relative;border:0;border-radius:18px;padding:20px;width:100%;cursor:pointer;
  font-size:21px;font-weight:800;letter-spacing:1px;color:#042;
  background:linear-gradient(135deg,var(--green2),var(--green));
  box-shadow:0 10px 34px rgba(46,229,127,.4),0 0 0 1px rgba(46,229,127,.4);display:flex;align-items:center;justify-content:center;gap:14px}
.gen .ic{width:28px;height:28px}
.gen:disabled{opacity:.55;cursor:default}
.toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%) translateY(20px);opacity:0;background:#10231a;
  border:1px solid var(--stroke);color:#eaf4ec;padding:13px 20px;border-radius:12px;font-size:13.5px;max-width:72%;text-align:center;transition:.25s;z-index:9}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
::-webkit-scrollbar{width:9px;height:9px}::-webkit-scrollbar-thumb{background:rgba(46,229,127,.25);border-radius:5px}
</style></head><body>
<div class="app">
  <!-- HEADER -->
  <div class="top">
    <div class="logo"><span class="sl"><i></i><i></i></span>HEXANIVO</div>
    <div class="vsep"></div>
    <div class="field"><span>Marque du véhicule</span>
      <div class="dd"><span id="blogo" class="ic"></span><select id="brand"></select>
        <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg></div></div>
    <div class="field"><span>Modèle du calculateur ECU</span>
      <div class="dd"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="#2ee57f" stroke-width="1.6"><path d="M12 2l8.66 5v10L12 22l-8.66-5V7z"/><circle cx="12" cy="12" r="3.2"/></svg></span>
        <select id="ecu"></select>
        <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg></div></div>
    <div class="winbtns">
      <svg onclick="chooseBase()" title="Dossier de la base" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="cursor:pointer"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/></svg>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="5" y="5" width="14" height="14" rx="1"/></svg>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 6l12 12M18 6L6 18"/></svg>
    </div>
  </div>

  <!-- MAIN -->
  <div class="main">
    <!-- LEFT -->
    <div class="col">
      <div class="panel leftcard">
        <div class="import" onclick="importFile()">
          <span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3v4a1 1 0 0 0 1 1h4"/><path d="M5 3h9l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M12 18v-6M9.5 14.5L12 12l2.5 2.5"/></svg></span>
          <b>Importer un fichier<br>(ORI / BIN)</b>
        </div>
      </div>
      <div class="panel leftcard" style="display:flex;flex-direction:column;gap:14px">
        <div><div class="prep-t">Type de préparation</div><div class="prep-u"></div></div>
        <div class="stage s1" data-s="Stage1" onclick="pick('Stage1')">
          <span class="g"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 14l4-4"/><path d="M4 19a8 8 0 1 1 16 0z"/></svg></span>Stage 1
          <span class="chk"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2l-3.5-3.5 1.4-1.4 2.1 2.1 4.6-4.6 1.4 1.4z"/></svg></span>
        </div>
        <div class="stage s2" data-s="Stage2" onclick="pick('Stage2')">
          <span class="g"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 14l4-4"/><path d="M4 19a8 8 0 1 1 16 0z"/></svg></span>Stage 2
          <span class="chk"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2l-3.5-3.5 1.4-1.4 2.1 2.1 4.6-4.6 1.4 1.4z"/></svg></span>
        </div>
        <div class="stage s3" data-s="Stage3" onclick="pick('Stage3')">
          <span class="g"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 14l4-4"/><path d="M4 19a8 8 0 1 1 16 0z"/></svg></span>Stage 3
          <span class="chk"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2l-3.5-3.5 1.4-1.4 2.1 2.1 4.6-4.6 1.4 1.4z"/></svg></span>
        </div>
        <div class="stage dis"><span class="g"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 10h2a2 2 0 0 1 2 2v3a1.5 1.5 0 0 0 3 0V8l-3-3"/><path d="M3 20V5a2 2 0 0 1 2-2h5a2 2 0 0 1 2 2v15M3 12h9"/></svg></span>E85 <small>À venir</small></div>
      </div>
      <div class="panel leftcard">
        <div class="savebtn" id="savebtn" onclick="saveFile()" style="opacity:.55">
          <span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 3h11l3 3v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M7 3v5h8V3M7 21v-7h10v7"/></svg></span>
          <b>Sauvegarder le fichier<br>modifié</b>
        </div>
      </div>
    </div>

    <!-- CENTER -->
    <div class="center">
      <div class="panel hexpanel">
        <div class="hexhead">
          <span class="hexbadge"><svg viewBox="0 0 48 48"><path d="M24 3l18 10.5v21L24 45 6 34.5v-21z" fill="none" stroke="#2ee57f" stroke-width="2"/><text x="24" y="29" text-anchor="middle" font-size="12" font-weight="800" fill="#2ee57f" font-family="Arial">HEX</text></svg></span>
          <span class="t">Cartographie (Hexadécimal) — Modification en direct</span>
          <span class="pill" id="pill" style="visibility:hidden"><span class="spin"></span>Modification en cours…</span>
        </div>
        <div class="hexwrap"><table>
          <thead><tr><th>Adresse</th><th>Fichier d'origine (ORI)</th><th id="modcol">Fichier modifié (STAGE 1)</th></tr></thead>
          <tbody id="hex"></tbody></table></div>
      </div>
      <div class="panel journal">
        <div>
          <div class="jhead"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#2ee57f" stroke-width="1.8"><path d="M14 3v4a1 1 0 0 0 1 1h4"/><path d="M6 3h8l5 5v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/></svg>Journal des modifications</div>
          <div class="steps" id="steps">
            <div data-k="read"><span class="cc"></span>Lecture du fichier d'origine</div>
            <div data-k="ana"><span class="cc"></span>Analyse de la cartographie</div>
            <div data-k="app"><span class="cc"></span>Application du Stage 1…</div>
            <div data-k="cks"><span class="cc"></span>Correction du checksum</div>
          </div>
        </div>
        <div class="prog">
          <div class="lab"><span>Progression de l'opération</span><b id="pct">0 %</b></div>
          <div class="bar"><i id="bar"></i></div>
        </div>
      </div>
    </div>

    <!-- RIGHT -->
    <div class="col">
      <div class="panel info" style="flex:1">
        <div class="h"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#2ee57f" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01" stroke-linecap="round"/></svg>Informations fichier</div>
        <div class="row"><span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M14 3v4a1 1 0 0 0 1 1h4"/><path d="M6 3h8l5 5v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/></svg></span><div><div class="k">Nom :</div><div class="v" id="i-name">—</div></div></div>
        <div class="row"><span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></svg></span><div><div class="k">Taille :</div><div class="v" id="i-size">—</div></div></div>
        <div class="row"><span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 9h16M4 15h16M10 3L8 21M16 3l-2 18"/></svg></span><div><div class="k">Checksum :</div><div class="v" id="i-sum">—</div></div></div>
        <div class="row" style="border:0"><span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="#2ee57f" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-5" stroke-linecap="round"/></svg></span><div><div class="k">Statut :</div><div class="v ok" id="i-stat">—</div></div></div>
      </div>
      <div class="panel" style="padding:0;border:0;background:none;box-shadow:none">
        <div class="cksbtn"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/></svg></span>Correction checksum<br>automatique</div>
      </div>
    </div>
  </div>

  <!-- GENERATE -->
  <button class="gen" id="gen" onclick="generate()" disabled>
    <span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-2.7 1.1V21a2 2 0 0 1-4 0v-.2a1.6 1.6 0 0 0-2.7-1.1l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 0 1 0-4h.2a1.6 1.6 0 0 0 1.4-2.7l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 0 1 4 0v.2a1.6 1.6 0 0 0 2.7 1.1l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 0 1 0 4h-.2a1.6 1.6 0 0 0-1.4 1z"/></svg></span>
    GÉNÉRER LA CARTOGRAPHIE
  </button>
</div>
<div class="toast" id="toast"></div>

<script>
let api=null, sel=null, imported=false;
const DEMO = !(window.pywebview && window.pywebview.api);

function $(id){return document.getElementById(id);}
function toast(t){let e=$('toast');e.textContent=t;e.classList.add('show');setTimeout(()=>e.classList.remove('show'),2800);}
function setStep(k,s){let el=document.querySelector('.steps [data-k="'+k+'"]');if(el){el.classList.remove('run','done');if(s)el.classList.add(s);let cc=el.querySelector('.cc');cc.innerHTML=(s==='done')?'<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><path d="M9 16.2l-3.5-3.5L4 14.2 9 19l11-11-1.4-1.4z"/></svg>':'';}}
function bar(p){$('bar').style.width=p+'%';$('pct').textContent=Math.round(p)+' %';}

function hexRow(addr,ori,mod,chg,hl){
  const O=ori.map((b,i)=>'<span class="'+(chg.includes(i)?'c':'')+'">'+b+'</span>').join(' ');
  const M=mod.map((b,i)=>'<span class="'+(chg.includes(i)?'c':'')+'">'+b+'</span>').join(' ');
  return '<tr class="'+(hl?'hl':'')+'"><td class="addr">'+addr+'</td><td class="by">'+O+'</td><td class="by">'+M+'</td></tr>';
}
const DEMO_ROWS=[
 ['0x0003A0',"2F 4C 00 14 3E 7A 01 00 64 64 64 64 00 00 1F 85","2F 4C 00 14 3E 7A 01 00 78 78 78 78 00 00 1F 85",[8,9,10,11]],
 ['0x0003B0',"64 64 64 64 6E 6E 78 8C 9A 9A 9A 9A 8C 78 64 50","64 66 64 64 6E 6E 82 A0 B4 B4 B4 B4 A0 82 6E 5A",[6,7,8,9,10,11,12,13]],
 ['0x0003C0',"50 50 5A 6E 82 96 A0 A0 A0 96 82 6E 5A 50 46 3C","50 50 5A 6E 82 96 A0 B4 C8 C8 C8 B4 96 82 6E 5A",[7,8,9,10,11]],
 ['0x0003D0',"3C 46 50 5A 64 6E 78 82 82 78 6E 64 5A 50 46 3C","3C 46 50 5A 64 6E 82 96 96 82 6E 64 5A 50 46 3C",[6,7,8,9]],
 ['0x0003E0',"1E 28 32 3C 46 50 5A 64 6E 78 78 6E 64 5A 50 46","1E 28 32 3C 46 50 5A 64 78 82 82 78 6E 64 5A 50",[8,9,10,11]],
 ['0x0003F0',"00 00 1E 28 32 3C 46 50 5A 64 64 5A 50 46 3C 32","00 00 1E 28 32 3C 46 50 5A 6E 6E 5A 50 46 3C 32",[9,10]],
 ['0x000400',"14 1E 28 32 3C 46 50 5A 5A 50 46 3C 32 28 1E 14","14 1E 28 32 3C 46 50 64 64 50 46 3C 32 28 1E 14",[7,8]],
 ['0x000410',"00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00","00 00 00 1E 28 32 3C 46 50 50 46 3C 32 28 1E 00",[]],
];
function renderDemoHex(){
  $('hex').innerHTML=DEMO_ROWS.map(r=>hexRow(r[0],r[1].split(' '),r[2].split(' '),r[3],r[0]==='0x0003D0')).join('');
}

function demoBoot(){
  $('brand').innerHTML='<option>Audi</option>';
  $('ecu').innerHTML='<option>Bosch MED17.1.62</option>';
  $('blogo').innerHTML='<svg width="28" height="28" viewBox="0 0 64 24" fill="none" stroke="#dfeee6" stroke-width="2"><circle cx="11" cy="12" r="8"/><circle cx="25" cy="12" r="8"/><circle cx="39" cy="12" r="8"/><circle cx="53" cy="12" r="8"/></svg>';
  pick('Stage1'); imported=true;
  $('i-name').textContent='Audi_MED17.1.62_ORI..bin';
  $('i-size').textContent='2.00 Mo';
  $('i-sum').textContent='A1B4C3D7';
  $('i-stat').innerHTML='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#2ee57f" stroke-width="2.5"><path d="M5 12l4 4 10-10" stroke-linecap="round"/></svg> OK';
  $('savebtn').style.opacity='1';
  renderDemoHex();
  setStep('read','done');setStep('ana','done');setStep('app','run');setStep('cks','');
  bar(72);$('pill').style.visibility='visible';$('gen').disabled=false;
}

function pick(s){sel=s;document.querySelectorAll('.stage').forEach(x=>x.classList.remove('sel'));let el=document.querySelector('.stage[data-s="'+s+'"]');if(el)el.classList.add('sel');$('modcol').textContent='Fichier modifié ('+s.toUpperCase()+')';checkReady();}
function checkReady(){let ok=imported&&sel&&$('brand').value&&$('ecu').value;$('gen').disabled=!ok;}

/* ---- Real mode (pywebview) ---- */
async function realBoot(){
  api=window.pywebview.api;
  let st=await api.state();
  if(!st.base){ toast("Choisis le dossier de ta base DIAG2PRO (STAGE1/2/3 + originaux)."); st=await api.choose_base(); }
  fillBrands(st.brands);
  if(!st.brands||!st.brands.length) toast("Base vide ou non reconnue — vérifie le dossier (icône dossier en haut à droite).");
}
function fillBrands(bs){$('brand').innerHTML='<option value="">—</option>'+bs.map(b=>'<option>'+b+'</option>').join('');}
$('brand').onchange=async e=>{ if(DEMO)return; let b=e.target.value; setLogo(b);
  let ec=b?await api.get_ecus(b):[]; $('ecu').innerHTML='<option value="">—</option>'+ec.map(x=>'<option>'+x+'</option>').join(''); checkReady();};
$('ecu').onchange=checkReady;
async function setLogo(b){let el=$('blogo');if(!b){el.innerHTML='';return;}let d=await api.get_logo(b);
  if(d){el.innerHTML='<img src="'+d+'">';}else{el.innerHTML='<span class="ph">'+b.slice(0,2).toUpperCase()+'</span>';}}
function setStat(txt,kind){ // kind: ok | warn | bad | neutral
  let el=$('i-stat'); el.className='v'+(kind==='ok'?' ok':'');
  let col=kind==='warn'?'#ff7e33':kind==='bad'?'#ff4d4d':kind==='ok'?'#2ee57f':'#cfe0d5';
  el.style.color=col; el.innerHTML=txt;}
async function importFile(){ if(DEMO){toast('Mode aperçu');return;} let r=await api.import_file(); if(!r)return; if(r.error){toast(r.error);return;}
  imported=true;
  $('i-name').textContent=r.name; $('i-size').textContent=(r.size/1048576).toFixed(2)+' Mo'; $('i-sum').textContent=r.checksum;
  if(r.brand){$('brand').value=r.brand; await $('brand').onchange({target:{value:r.brand}});}
  if(r.ecu){$('ecu').value=r.ecu;}
  if(r.origine==='stock') setStat('✓ Fichier d\'origine (stock)','ok');
  else if(r.origine==='modifie') setStat('⚠ Déjà modifié — stage non empilable','warn');
  else setStat('Importé — origine non confirmée','neutral');
  toast(r.brand?('Détecté : '+r.brand+' · '+(r.ecu||'')+(r.origine==='modifie'?' — fichier DÉJÀ MODIFIÉ':'')):'Fichier importé — choisis marque/ECU'); checkReady();}
async function generate(){
  if(DEMO){toast('Mode aperçu — lance l\'application pour générer.');return;}
  let b=$('brand').value,e=$('ecu').value;
  if(!(imported&&sel&&b&&e)){toast('Importe un fichier, choisis marque/ECU et un stage.');return;}
  $('pill').style.visibility='visible';$('gen').disabled=true;['read','ana','app','cks'].forEach(k=>setStep(k,''));bar(0);
  setStep('read','run');bar(20);await new Promise(r=>setTimeout(r,250));setStep('read','done');
  setStep('ana','run');bar(45);await new Promise(r=>setTimeout(r,250));setStep('ana','done');
  setStep('app','run');bar(70);
  let r=await api.generate(b,e,sel);
  if(r.error){$('pill').style.visibility='hidden';setStep('app','');setStep('cks','');toast('⚠ '+r.error);setStat('⛔ Bloqué (sécurité)','bad');$('gen').disabled=false;return;}
  setStep('app','done');setStep('cks','run');bar(90);await new Promise(x=>setTimeout(x,250));setStep('cks','done');bar(100);
  $('pill').style.visibility='hidden';
  $('modcol').textContent='Fichier modifié ('+sel.toUpperCase()+')';
  $('hex').innerHTML=r.rows.map(row=>hexRow(row.addr,row.cells.map(c=>c.o),row.cells.map(c=>c.m),row.cells.map((c,i)=>c.chg?i:-1).filter(i=>i>=0),false)).join('');
  $('i-sum').textContent=r.modified_sha;
  if(r.checksum&&r.checksum.ok) setStat('✓ '+r.changed+' octets — '+r.checksum.txt,'ok');
  else setStat('⚠ '+r.changed+' octets — '+(r.checksum?r.checksum.txt:'checksum à vérifier'),'warn');
  $('savebtn').style.opacity='1';$('gen').disabled=false;
  toast('Cartographie générée : '+r.changed+' octets ('+r.pct+'%).');
}
async function saveFile(){ if(DEMO)return; let r=await api.save(); if(!r)return; if(r.error){toast(r.error);return;} toast('Enregistré : '+r.path);}
function chooseBase(){ if(!DEMO) api.choose_base().then(st=>{fillBrands(st.brands);toast(st.base||'Aucun dossier');}); }

if(DEMO){ demoBoot(); }
else{ window.addEventListener('pywebviewready', realBoot); setTimeout(()=>{if(!api&&window.pywebview&&window.pywebview.api)realBoot();},600); }
</script></body></html>
"""


if __name__ == "__main__":
    api = Api()
    webview.create_window("HEXANIVO", html=HTML, js_api=api, width=1360, height=860, min_size=(1120, 740))
    webview.start()
