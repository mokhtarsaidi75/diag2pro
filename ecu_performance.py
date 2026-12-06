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
        return {
            "name": self.cur["name"], "size": len(data),
            "checksum": hashlib.sha256(data).hexdigest()[:12].upper(),
            "brand": det_brand, "ecu": det_ecu,
            "ids": sorted(bns)[:4],
        }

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
*{box-sizing:border-box;margin:0;padding:0;font-family:"Segoe UI",Roboto,Arial,sans-serif}
:root{--bg:#070d1a;--panel:#0c1526;--panel2:#0e1a30;--stroke:rgba(70,170,255,.22);
--cyan:#2fd8ff;--blue:#1c7bff;--txt:#e8f3ff;--muted:#8aa6c8;--ok:#28e07a;--warn:#ffb020;--bad:#ff5468;}
body{background:radial-gradient(120% 90% at 20% 0%,rgba(28,123,255,.18),transparent 55%),
radial-gradient(120% 90% at 90% 10%,rgba(47,216,255,.14),transparent 55%),linear-gradient(180deg,#060b16,#04070f);
color:var(--txt);height:100vh;overflow:hidden;padding:14px}
.app{display:grid;grid-template-rows:auto 1fr auto;height:100%;gap:12px}
.top{display:flex;align-items:center;gap:18px;padding:6px 8px}
.brandlogo{font-weight:900;font-size:22px;letter-spacing:.5px;display:flex;align-items:center;gap:8px}
.brandlogo .p{color:var(--cyan)}.brandlogo .arc{width:26px;height:18px;border:3px solid var(--cyan);border-bottom:none;border-radius:26px 26px 0 0;transform:skewX(-12deg)}
.sep{width:2px;height:34px;background:var(--stroke)}
.field{flex:1;max-width:420px}
.field label{display:block;font-size:11px;color:var(--muted);text-align:center;margin-bottom:4px}
.dd{display:flex;align-items:center;gap:10px;background:var(--panel);border:1px solid var(--stroke);border-radius:12px;padding:10px 14px;cursor:pointer}
.dd img{width:24px;height:24px;object-fit:contain}
.dd .ph{width:24px;height:24px;border-radius:6px;background:linear-gradient(135deg,var(--blue),var(--cyan));display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:800;color:#001}
.dd select{flex:1;background:transparent;border:0;color:var(--txt);font-size:15px;font-weight:700;outline:none;cursor:pointer}
.dd select option{background:#0c1526}
.main{display:grid;grid-template-columns:230px 1fr 250px;gap:12px;min-height:0}
.card{background:var(--panel);border:1px solid var(--stroke);border-radius:14px;padding:14px}
.col{display:flex;flex-direction:column;gap:12px;min-height:0}
.btn{border:0;border-radius:12px;padding:13px;font-size:13px;font-weight:700;cursor:pointer;color:#fff;
background:linear-gradient(135deg,#123,#0b1a30);border:1px solid var(--stroke);display:flex;align-items:center;gap:10px;justify-content:center;width:100%}
.btn.cyan{background:linear-gradient(135deg,var(--blue),var(--cyan));border:0;box-shadow:0 8px 22px rgba(28,123,255,.4);color:#021020}
.btn:disabled{opacity:.4;cursor:default}
.lbl{font-size:11px;color:var(--muted);margin:6px 2px}
.stage{display:flex;align-items:center;gap:10px;background:var(--panel2);border:1px solid var(--stroke);border-radius:12px;padding:12px;cursor:pointer;color:var(--txt);font-weight:700;font-size:14px}
.stage.sel{background:linear-gradient(135deg,var(--blue),var(--cyan));color:#021020;border:0;box-shadow:0 6px 18px rgba(28,123,255,.4)}
.stage.dis{opacity:.45;cursor:default}
.stage .ico{width:20px;height:20px;border:2px solid currentColor;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:10px}
.stage small{margin-left:auto;font-size:10px;opacity:.8}
.center{min-height:0;display:flex;flex-direction:column;gap:12px}
.hexhead{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.hexhead .t{font-weight:800;font-size:15px}
.live{margin-left:auto;font-size:12px;color:var(--cyan);display:flex;align-items:center;gap:6px}
.spin{width:12px;height:12px;border:2px solid var(--cyan);border-top-color:transparent;border-radius:50%;animation:sp 1s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.hexwrap{flex:1;overflow:auto;border-radius:10px;border:1px solid var(--stroke)}
table{width:100%;border-collapse:collapse;font-family:Consolas,monospace;font-size:12px}
th{position:sticky;top:0;background:#0a1322;color:var(--muted);font-weight:600;padding:8px;text-align:left;border-bottom:1px solid var(--stroke)}
td{padding:5px 8px;border-bottom:1px solid rgba(70,170,255,.08);white-space:nowrap}
td.addr{color:var(--cyan)}
.hx b{font-weight:400;color:#cfe4ff}
.hx .c{color:var(--cyan);font-weight:800;background:rgba(47,216,255,.14);border-radius:3px;padding:0 2px}
.journal{display:flex;gap:16px;align-items:center}
.steps{font-size:12px;display:flex;flex-direction:column;gap:6px}
.steps div{display:flex;align-items:center;gap:8px;color:var(--muted)}
.steps .d{width:14px;height:14px;border-radius:50%;border:2px solid var(--muted);display:inline-block}
.steps .done .d{background:var(--ok);border-color:var(--ok)}
.steps .done{color:var(--txt)}
.steps .run .d{border-color:var(--cyan);border-top-color:transparent;animation:sp 1s linear infinite}
.prog{flex:1}
.bar{height:8px;background:#0a1322;border-radius:5px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--blue),var(--cyan));transition:width .3s}
.info div{display:flex;flex-direction:column;gap:2px;padding:10px 0;border-bottom:1px solid rgba(70,170,255,.1)}
.info .k{font-size:11px;color:var(--muted)}.info .v{font-size:14px;font-weight:700;word-break:break-all}
.gen{width:100%;padding:18px;border:0;border-radius:16px;font-size:18px;font-weight:900;letter-spacing:.5px;cursor:pointer;
background:linear-gradient(135deg,var(--blue),var(--cyan));color:#021020;box-shadow:0 10px 30px rgba(28,123,255,.45)}
.gen:disabled{opacity:.5;cursor:default}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%) translateY(20px);opacity:0;background:#10233f;border:1px solid var(--stroke);padding:12px 18px;border-radius:12px;transition:.25s;font-size:13px;max-width:70%;text-align:center}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
</style></head><body>
<div class="app">
  <div class="top">
    <div class="brandlogo"><span class="arc"></span>ECU<span class="p">&nbsp;PERFORMANCE</span></div>
    <div class="sep"></div>
    <div class="field"><label>Marque du véhicule</label>
      <div class="dd"><span id="blogo" class="ph">?</span><select id="brand"></select></div></div>
    <div class="field"><label>Modèle du calculateur ECU</label>
      <div class="dd"><span class="ph">EC</span><select id="ecu"></select></div></div>
  </div>

  <div class="main">
    <div class="col">
      <button class="btn cyan" onclick="importFile()">📥 Importer un fichier (ORI / BIN)</button>
      <div class="lbl">Type de préparation</div>
      <div class="stage" data-s="Stage1" onclick="pick('Stage1')"><span class="ico">⏱</span>Stage 1</div>
      <div class="stage" data-s="Stage2" onclick="pick('Stage2')"><span class="ico">⏱</span>Stage 2</div>
      <div class="stage" data-s="Stage3" onclick="pick('Stage3')"><span class="ico">⏱</span>Stage 3</div>
      <div class="stage dis"><span class="ico">⛽</span>E85 <small>À venir</small></div>
      <button class="btn" id="savebtn" onclick="saveFile()" disabled>💾 Sauvegarder le fichier modifié</button>
      <button class="btn" onclick="chooseBase()">📂 Dossier de la base</button>
    </div>

    <div class="center">
      <div class="card" style="flex:1;display:flex;flex-direction:column;min-height:0">
        <div class="hexhead"><span class="t">Cartographie (Hexadécimal) — Modification en direct</span>
          <span class="live" id="live" style="display:none"><span class="spin"></span>Modification en cours…</span></div>
        <div class="hexwrap"><table><thead><tr><th>Adresse</th><th>Fichier d'origine (ORI)</th><th>Fichier modifié</th></tr></thead>
          <tbody id="hex"><tr><td colspan="3" style="padding:30px;color:var(--muted)">Importe un fichier, choisis un stage, puis « Générer ».</td></tr></tbody></table></div>
      </div>
      <div class="card journal">
        <div class="steps" id="steps">
          <div data-k="read"><span class="d"></span>Lecture du fichier d'origine</div>
          <div data-k="ana"><span class="d"></span>Analyse de la cartographie</div>
          <div data-k="app"><span class="d"></span>Application du stage</div>
          <div data-k="cks"><span class="d"></span>Correction / vérification du checksum</div>
        </div>
        <div class="prog"><div style="font-size:12px;color:var(--muted)">Progression de l'opération</div>
          <div class="bar"><i id="bar"></i></div></div>
      </div>
    </div>

    <div class="card info" id="info">
      <div style="font-weight:800;border:0"> ⓘ Informations fichier</div>
      <div><span class="k">Nom</span><span class="v" id="i-name">—</span></div>
      <div><span class="k">Taille</span><span class="v" id="i-size">—</span></div>
      <div><span class="k">Empreinte</span><span class="v" id="i-sum">—</span></div>
      <div><span class="k">Checksum</span><span class="v" id="i-cks">—</span></div>
      <div style="border:0"><span class="k">Statut</span><span class="v" id="i-stat">—</span></div>
    </div>
  </div>

  <button class="gen" id="gen" onclick="generate()" disabled>⚙ GÉNÉRER LA CARTOGRAPHIE</button>
</div>
<div class="toast" id="toast"></div>
<script>
let api=window.pywebview?window.pywebview.api:null, sel=null, imported=false;
function toast(t){let e=document.getElementById('toast');e.textContent=t;e.classList.add('show');setTimeout(()=>e.classList.remove('show'),2800);}
function setStep(k,s){let el=document.querySelector('.steps [data-k="'+k+'"]');if(el){el.classList.remove('run','done');if(s)el.classList.add(s);}}
function bar(p){document.getElementById('bar').style.width=p+'%';}

async function boot(){ if(!api){setTimeout(boot,150);return;} let st=await api.state(); fillBrands(st.brands); if(!st.base) toast("Choisis d'abord le dossier de ta base (bouton en bas à gauche)."); }
function fillBrands(bs){let s=document.getElementById('brand');s.innerHTML='<option value="">—</option>'+bs.map(b=>'<option>'+b+'</option>').join('');}
async function chooseBase(){let st=await api.choose_base();fillBrands(st.brands);toast(st.base?('Base : '+st.base):'Aucun dossier choisi');}
document.getElementById('brand').onchange=async e=>{let b=e.target.value;setLogo(b);let ec=b?await api.get_ecus(b):[];let s=document.getElementById('ecu');s.innerHTML='<option value="">—</option>'+ec.map(x=>'<option>'+x+'</option>').join('');checkReady();};
document.getElementById('ecu').onchange=checkReady;
async function setLogo(b){let el=document.getElementById('blogo');if(!b){el.className='ph';el.textContent='?';return;}let d=await api.get_logo(b);if(d){el.outerHTML='<img id="blogo" src="'+d+'">';}else{el.outerHTML='<span id="blogo" class="ph">'+b.slice(0,2).toUpperCase()+'</span>';}}

async function importFile(){let r=await api.import_file();if(!r)return;if(r.error){toast(r.error);return;}
  imported=true;
  document.getElementById('i-name').textContent=r.name;
  document.getElementById('i-size').textContent=(r.size/1048576).toFixed(2)+' Mo';
  document.getElementById('i-sum').textContent=r.checksum;
  document.getElementById('i-cks').textContent='—';document.getElementById('i-stat').textContent='Importé';
  if(r.brand){document.getElementById('brand').value=r.brand;await document.getElementById('brand').onchange({target:{value:r.brand}});}
  if(r.ecu){document.getElementById('ecu').value=r.ecu;}
  toast(r.brand?('Détecté : '+r.brand+' · '+(r.ecu||'')):'Fichier importé — sélectionne la marque/ECU si besoin');
  checkReady();}

function pick(s){if(document.querySelector('.stage[data-s="'+s+'"]'))  {sel=s;document.querySelectorAll('.stage').forEach(x=>x.classList.remove('sel'));document.querySelector('.stage[data-s="'+s+'"]').classList.add('sel');checkReady();}}
function checkReady(){let ok=imported&&sel&&document.getElementById('brand').value&&document.getElementById('ecu').value;document.getElementById('gen').disabled=!ok;}

async function generate(){
  let b=document.getElementById('brand').value,e=document.getElementById('ecu').value;
  if(!(imported&&sel&&b&&e)){toast('Importe un fichier, choisis la marque, l’ECU et un stage.');return;}
  document.getElementById('live').style.display='flex';document.getElementById('gen').disabled=true;
  ['read','ana','app','cks'].forEach(k=>setStep(k,''));bar(0);
  setStep('read','run');bar(20);await new Promise(r=>setTimeout(r,250));setStep('read','done');
  setStep('ana','run');bar(45);await new Promise(r=>setTimeout(r,250));setStep('ana','done');
  setStep('app','run');bar(70);
  let r=await api.generate(b,e,sel);
  if(r.error){document.getElementById('live').style.display='none';setStep('app','');toast('⚠ '+r.error);document.getElementById('i-stat').innerHTML='<span class="bad">Bloqué</span>';document.getElementById('gen').disabled=false;return;}
  setStep('app','done');setStep('cks','run');bar(90);await new Promise(r2=>setTimeout(r2,250));setStep('cks','done');bar(100);
  document.getElementById('live').style.display='none';
  renderHex(r.rows,r.stage);
  document.getElementById('i-cks').innerHTML=r.checksum.ok?'<span class="ok">'+r.checksum.txt+'</span>':'<span class="warn">'+r.checksum.txt+'</span>';
  document.getElementById('i-stat').innerHTML='<span class="ok">'+r.changed+' octets modifiés ('+r.pct+'%)</span>';
  document.getElementById('savebtn').disabled=false;document.getElementById('gen').disabled=false;
  toast('Cartographie générée : '+r.changed+' octets ('+r.pct+'%).');
}
function renderHex(rows,stage){
  let h=document.querySelector('thead tr');h.children[2].textContent='Fichier modifié ('+stage.toUpperCase()+')';
  let b=document.getElementById('hex');
  b.innerHTML=rows.map(r=>{
    let o=r.cells.map(c=>'<span class="'+(c.chg?'c':'')+'">'+c.o+'</span>').join(' ');
    let m=r.cells.map(c=>'<span class="'+(c.chg?'c':'')+'">'+c.m+'</span>').join(' ');
    return '<tr><td class="addr">'+r.addr+'</td><td class="hx"><b>'+o+'</b></td><td class="hx"><b>'+m+'</b></td></tr>';
  }).join('')||'<tr><td colspan=3 style="padding:20px;color:var(--muted)">Aucun changement à afficher.</td></tr>';
}
async function saveFile(){let r=await api.save();if(!r)return;if(r.error){toast(r.error);return;}toast('Enregistré : '+r.path);}
boot();
</script></body></html>"""


if __name__ == "__main__":
    api = Api()
    webview.create_window("ECU Performance", html=HTML, js_api=api, width=1320, height=820, min_size=(1100, 720))
    webview.start()
