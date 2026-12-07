# -*- coding: utf-8 -*-
"""Banc de contrôle HEXANIVO : l'interface réelle (Chromium) branchée sur le vrai moteur Python
de ecu_performance.py, sur une base de test à la même structure que la base DIAG2PRO.
Les fenêtres Windows (ouvrir / enregistrer / dossier) sont simulées et journalisées."""
import os, sys, json, types, random, time, shutil, hashlib, importlib.util
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/opt/pw-browsers"
ROOT = "/tmp/hxint"; HOME = ROOT + "/home"
APP = os.environ.get("HX_APP", "/home/claude/diag2pro/ecu_performance.py")
OUT = ROOT + "/captures"
RES = []
def check(nom, ok, detail=""):
    RES.append((nom, bool(ok), detail)); print(("  OK   " if ok else "  ÉCHEC ") + nom + (("  — " + str(detail)) if detail else ""))

def build_base(bad_config=False):
    shutil.rmtree(ROOT, ignore_errors=True); os.makedirs(OUT)
    db = HOME + "/DIAG2PRO DATABASE [STAGE1 - STAGE 2 - STAGE 3]"
    pack = db + "/DIAG2PRO PACK STAGE1.2.3"
    for d in (pack, db + "/_A_VERIFIER_DIAG2PRO", db + "/Claude outputs", HOME + "/Desktop/Clients"):
        os.makedirs(d, exist_ok=True)
    rnd = random.Random(42)
    F = {}
    def put(brand, name, data):
        os.makedirs(pack + "/" + brand, exist_ok=True)
        open(pack + "/" + brand + "/" + name, "wb").write(data); return pack + "/" + brand + "/" + name
    def mk(size, txt=b""):
        d = bytearray(rnd.randbytes(size)); d[4096:4096 + len(txt)] = txt; return d
    # BMW EDC17C06 : Original + Stage1 seulement
    o = mk(2097152, b"EDC17_C06 0281017324 1037512345"); s1 = bytearray(o)
    for i in range(0x42000, 0x42400, 3): s1[i] = (s1[i] + 0x14) & 255
    F["bmw_edc_ori"] = put("BMW", "BMW_320d_E90_2008_Turbo-Diesel__130KWKW_Bosch__O_73S3KB082A_501612_52E1.Original", o)
    F["bmw_edc_s1"] = put("BMW", "BMW_320d_E90_2008_Turbo-Diesel__130KWKW_Bosch__O_73S3KB082A_501612_423D.Stage1", s1)
    F["bmw_edc_dpf"] = put("BMW", "BMW_320d_E90_2008_Turbo-Diesel__130KWKW_Bosch__O_73S3KB082A_501612_9A9A.Stage2+_DPF_OFF", bytes(s1))
    # BMW MSD80 : Original + Stage1 + Stage2
    o2 = mk(1048576, b"MSD80 5WK93628"); a1 = bytearray(o2); a2 = bytearray(o2)
    for i in range(0x20000, 0x20200, 2): a1[i] ^= 0x11
    for i in range(0x20000, 0x20600, 2): a2[i] ^= 0x22
    F["bmw_msd_ori"] = put("BMW", "BMW_3_SERIE_335i_2007___225.1KWKW_Siemens_5WK93628__777227_B05E.Original", o2)
    put("BMW", "BMW_3_SERIE_335i_2007___225.1KWKW_Siemens_5WK93628__777227_907B.Stage1", a1)
    put("BMW", "BMW_3_SERIE_335i_2007___225.1KWKW_Siemens_5WK93628__777227_1C2D.Stage2", a2)
    F["bmw_msd_o2"] = o2
    # BMW ancien Motronic 32 Ko, aucun numéro dans le contenu
    o3 = mk(32768); t3 = bytearray(o3); t3[0x5000:0x5020] = b"\x55" * 32
    F["bmw_m13_ori"] = put("BMW", "BMW_E30_325i_1990_Benzin___125KWKW_Bosch_0261200153_Bosch__355367_A98D.Original", o3)
    put("BMW", "BMW_E30_325i_1990_Benzin___125KWKW_Bosch_0261200153_Bosch__355367_B111.Stage1", t3)
    # BMW sans nom de famille dans le contenu : nommés par le n° hardware (EDC15M, EDC1.3.1) — jamais par le numéro
    o4 = mk(262144); t4 = bytearray(o4); t4[0x8000:0x8040] = b"\x66" * 64
    F["bmw_m47_ori"] = put("BMW", "BMW_E46_320D_2001_Turbodiesel___100KWKW_Bosch_0281001445_Bosch__351343-344_298A.Original", o4)
    put("BMW", "BMW_E46_320D_2001_Turbodiesel___100KWKW_Bosch_0281001445_Bosch__351343-344_2A11.Stage1", t4)
    o5 = mk(32768); t5 = bytearray(o5); t5[0x3000:0x3010] = b"\x77" * 16
    put("BMW", "BMW_E36_325TDS_1996_Turbodiesel___105.2KWKW_Bosch_0281001201_Bosch__355705_8000.Original", o5)
    put("BMW", "BMW_E36_325TDS_1996_Turbodiesel___105.2KWKW_Bosch_0281001201_Bosch__355705_8111.Stage1", t5)
    # autres marques (dont des fichiers de 2 Mo) : présentes dans la base mais NON proposées (BMW uniquement pour l'instant)
    for b in ("Audi", "Peugeot", "Renault", "VW", "Mercedes Benz", "Volvo"):
        for k in range(6):
            x = mk(2097152 if k % 2 == 0 else 524288, b"EDC16C34 0281012345"); y = bytearray(x); y[0x1000:0x1010] = b"\x01" * 16
            put(b, "%s_Modele_%d_Bosch_028101%04d_%04X.Original" % (b.replace(" ", "_"), k, k, k), x)
            put(b, "%s_Modele_%d_Bosch_028101%04d_%04X.Stage1" % (b.replace(" ", "_"), k, k, k + 7), y)
    # BMW EDC17C06 : 6 autres logiciels de la même famille (cartographies décalées), sans numéro dans le contenu,
    # pour le transfert vers un logiciel absent de la base
    B = mk(2097152, b"/1/EDC17_C06/11/")
    def variante(shift, tag):
        d = bytearray(B[:0x30000] + rnd.randbytes(shift) + B[0x30000:])[:2097152]
        d[0x5000:0x5000 + len(tag)] = tag
        st = bytearray(d)
        for w in range(0x42000 + shift, 0x42400 + shift, 2):
            v = int.from_bytes(st[w:w + 2], "little"); st[w:w + 2] = min(65535, v * 108 // 100).to_bytes(2, "little")
        return d, st
    for k in range(6):
        d, st = variante(2 * k + 2, b"SWTEST%02d" % k)
        put("BMW", "BMW_120d_E87_2009_Turbo-Diesel__130KWKW_Bosch__O_TEST%d_A%03d.Original" % (k, k), d)
        put("BMW", "BMW_120d_E87_2009_Turbo-Diesel__130KWKW_Bosch__O_TEST%d_B%03d.Stage1" % (k, k), st)
    dc, stc = variante(40, b"SWCLIENT9")
    F["c_adapt_attendu"] = bytes(stc)
    open(db + "/_A_VERIFIER_DIAG2PRO/BMW_piege_0001.Original", "wb").write(bytes(10))
    open(db + "/Claude outputs/BMW_piege_0002.Original", "wb").write(bytes(10))
    # fichiers « clients » (hors base)
    c = HOME + "/Desktop/Clients/"
    open(c + "client_320d_ori.bin", "wb").write(o); F["c_ori"] = c + "client_320d_ori.bin"
    open(c + "client_320d_deja_stage1.bin", "wb").write(s1); F["c_s1"] = c + "client_320d_deja_stage1.bin"
    open(c + "client_e30.bin", "wb").write(o3); F["c_m13"] = c + "client_e30.bin"
    v = bytearray(o2); v[0xF0000:0xF0008] = b"VINVINVI"; open(c + "client_335i_autre_vin.bin", "wb").write(v); F["c_var"] = c + "client_335i_autre_vin.bin"
    open(c + "inconnu.bin", "wb").write(mk(65536)); F["c_unk"] = c + "inconnu.bin"
    open(c + "client_320d_m47.bin", "wb").write(o4); F["c_m47"] = c + "client_320d_m47.bin"
    open(c + "client_120d_logiciel_inconnu.bin", "wb").write(dc); F["c_adapt"] = c + "client_120d_logiciel_inconnu.bin"
    open(c + "client_120d_deja_modifie.bin", "wb").write(stc); F["c_adapt_s1"] = c + "client_120d_deja_modifie.bin"
    F["base_s1"] = bytes(s1)
    if bad_config:
        open(HOME + "/.ecu_performance.json", "w").write(json.dumps({"base": "C"}))
    return F

class FakeWin:
    def __init__(self): self.calls = []; self.next = []; self.native = None
    def create_file_dialog(self, kind=None, directory="", allow_multiple=False, save_filename="", file_types=()):
        self.calls.append({"kind": str(kind), "directory": directory, "save_filename": save_filename})
        return self.next.pop(0) if self.next else None
    def minimize(self): pass
    def restore(self): pass
    def destroy(self): pass

def load_app():
    os.environ["HOME"] = HOME
    fake = types.ModuleType("webview"); fake.OPEN_DIALOG = 10; fake.FOLDER_DIALOG = 20; fake.SAVE_DIALOG = 30
    win = FakeWin(); fake.windows = [win]; sys.modules["webview"] = fake
    spec = importlib.util.spec_from_file_location("hexanivo_app", APP); ep = importlib.util.module_from_spec(spec); spec.loader.exec_module(ep)
    real = ep.read_full
    def slow(p, tries=8):  # première analyse volontairement lente, pour tester l'attente
        time.sleep(float(os.environ.get("HX_SLOW", "0.25"))); return real(p, tries)   # analyse lente, comme au 1er lancement sur la vraie base
    ep.read_full = slow
    return ep, win

INIT = """
window.pywebview={api:new Proxy({},{get:(t,n)=>(...a)=>window.__py(String(n),JSON.stringify(a)).then(r=>JSON.parse(r))})};
window.__errs=[]; window.addEventListener('error',e=>window.__errs.push(String(e.message)));
window.addEventListener('DOMContentLoaded',()=>setTimeout(()=>window.dispatchEvent(new Event('pywebviewready')),30));
"""

def run(bad_config=False, tag="A"):
    from playwright.sync_api import sync_playwright
    F = build_base(bad_config); ep, win = load_app(); api = ep.Api()
    def bridge(name, args):
        a = json.loads(args); r = getattr(api, name)(*a)
        return json.dumps(r)
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1920, "height": 1032})
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.expose_function("__py", bridge); pg.add_init_script(INIT)
        html = ROOT + "/app.html"; open(html, "w", encoding="utf-8").write(ep.HTML)
        pg.goto("file://" + html); pg.wait_for_timeout(1500)
        snap = lambda n: pg.screenshot(path="%s/%s_%s.png" % (OUT, tag, n))
        ev = pg.evaluate
        print("\n=== Scénario %s %s ===" % (tag, "(config abîmée)" if bad_config else "(premier lancement)"))
        check("aucune fenêtre ouverte au démarrage", len(win.calls) == 0, win.calls)
        check("base trouvée automatiquement", (api.base or "").endswith("DIAG2PRO PACK STAGE1.2.3"), api.base)
        opts = ev("[...document.getElementById('selBrand').options].map(o=>o.value).filter(Boolean)")
        check("une seule marque dans le menu : BMW", opts == ["BMW"], opts)
        check("les autres marques de la base ne sont pas analysées", sorted(api.groups) == ["BMW"], sorted(api.groups))
        check("dossiers _A_VERIFIER / Claude outputs ignorés", all("piege" not in os.path.basename(x) for b_ in api.brand_files.values() for x in b_))
        snap("1_demarrage")
        # choix de la marque plusieurs fois de suite pendant l'analyse (cause du bouton « Importer » bloqué)
        for v in ("BMW", "", "BMW", "", "BMW"):
            ev("$('selBrand').value=%r; $('selBrand').onchange({target:$('selBrand')})" % v); pg.wait_for_timeout(60)
        pg.wait_for_timeout(300)
        check("pendant l'analyse, rien ne bloque le bouton Importer", ev("busy") is False, ev("busy"))
        # vrai clic souris au centre du bouton « Importer » (vérifie aussi qu'aucun élément ne le recouvre)
        box = ev("(()=>{const r=document.querySelector('[onclick=\"importFile()\"]').getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
        top_el = ev("(()=>{const e=document.elementFromPoint(%f,%f);return e?e.getAttribute('onclick'):null})()" % tuple(box))
        check("le bouton Importer est cliquable (rien par-dessus)", top_el == "importFile()", top_el)
        n0 = len(win.calls); win.next = [F["c_ori"]]; pg.mouse.click(*box)
        pg.wait_for_timeout(400)
        check("clic sur Importer : l'explorateur de fichiers s'ouvre", len(win.calls) == n0 + 1 and win.calls[-1]["kind"] in ("10", "FileDialog.OPEN"), win.calls[n0:])
        pg.wait_for_function("()=>!busy && imported && document.getElementById('t_ok').textContent!=='…' && document.getElementById('t_pill').textContent.indexOf('Identification')<0", timeout=60000)
        pg.wait_for_timeout(600); snap("2_import_bmw")
        check("marque reconnue automatiquement = BMW", ev("$('selBrand').value") == "BMW", ev("$('selBrand').value"))
        check("logo BMW affiché", ev("!!document.querySelector('#blogoBox img')"))
        check("calculateur affiché = Bosch EDC17C06", ev("$('t_ecu').textContent") == "Bosch EDC17C06", ev("$('t_ecu').textContent"))
        ecus = ev("[...$('selEcu').options].map(o=>o.value).filter(Boolean)")
        import re as _re
        check("menu calculateurs BMW : noms de famille attendus", {"Bosch EDC17C06", "Siemens MSD80", "Bosch M1.1", "Bosch EDC15M", "Bosch EDC1.3.1"} <= set(ecus), ecus)
        check("menu calculateurs : aucun numéro hardware, aucun nom vague", all(not _re.search(r"\d{6}", e) and e not in ("Bosch", "Siemens", "Autre", "Bosch DDE") for e in ecus), ecus)
        check("seul Stage 1 actif (Stage 2 DPF_OFF écarté)", ev("JSON.stringify(avail)") == '["Stage1"]' and ev("$('b_s2').classList.contains('off') && $('b_s3').classList.contains('off') && !$('b_s1').classList.contains('off')"), ev("JSON.stringify(avail)"))
        check("statut = OK (identique à l'original)", ev("$('t_ok').textContent") == "OK")
        # génération + sauvegarde
        ev("setTimeout(generate,0)"); pg.wait_for_function("()=>generated===true", timeout=60000); pg.wait_for_timeout(700); snap("3_generation")
        check("génération : octets modifiés en vert", ev("V.nchg") > 0, ev("V.nchg"))
        check("fichier identique à l'original : « Correction du checksum » coché", ev("$('t_st4').textContent") == "Correction du checksum" and ev("$('si4').classList.contains('done')"), ev("$('t_st4').textContent"))
        outp = HOME + "/Desktop/Clients/resultat_stage1.bin"; win.next = [outp]
        ev("setTimeout(saveFile,0)"); pg.wait_for_timeout(1200); snap("4_sauvegarde")
        check("sauvegarde : fichier écrit", os.path.exists(outp))
        check("sauvegarde : identique au Stage 1 de la base", os.path.exists(outp) and open(outp, "rb").read() == F["base_s1"])
        check("fenêtre d'enregistrement ouverte dans le dossier du client", win.calls and win.calls[-1]["directory"].endswith("Clients"), win.calls[-1] if win.calls else None)
        check("nom proposé = …_HEXANIVO_Stage1.bin", win.calls[-1]["save_filename"].endswith("_HEXANIVO_Stage1.bin"), win.calls[-1]["save_filename"])
        # fichier déjà en Stage 1
        win.next = [F["c_s1"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(500); snap("5_deja_stage1")
        check("fichier déjà Stage 1 : bloqué, tous les stages grisés", ev("$('t_ok').textContent") == "Déjà modifié" and ev("['b_s1','b_s2','b_s3'].every(i=>$(i).classList.contains('off'))"))
        check("dialogue d'import ouvert dans le dernier dossier utilisé", win.calls[-1]["directory"].endswith("Clients"), win.calls[-1]["directory"])
        # ancien Motronic sans numéros
        win.next = [F["c_m13"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(500)
        check("E30 0261200153 : reconnu, nommé « Bosch M1.1 »", ev("$('selBrand').value") == "BMW" and ev("$('t_ecu').textContent") == "Bosch M1.1" and ev("$('t_ok').textContent") == "OK" and ev("JSON.stringify(avail)") == '["Stage1"]', (ev("$('t_ecu').textContent"), ev("JSON.stringify(avail)")))
        # variante (autre VIN)
        win.next = [F["c_var"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(500); snap("6_variante")
        check("MSD80 autre VIN : reconnu par numéros, Stage 1 + Stage 2 actifs", ev("$('t_ecu').textContent") == "Siemens MSD80" and ev("JSON.stringify(avail)") == '["Stage1","Stage2"]', (ev("$('t_ecu').textContent"), ev("JSON.stringify(avail)"), ev("$('t_ok').textContent")))
        ev("pick(2)"); ev("setTimeout(generate,0)"); pg.wait_for_function("()=>generated===true", timeout=60000); pg.wait_for_timeout(400)
        check("MSD80 variante : Stage 2 généré, checksum signalé « à vérifier »", ev("$('t_ok').textContent") == "Checksum à vérifier", ev("$('t_ok').textContent"))
        check("MSD80 variante : journal « checksum non corrigé : à vérifier »", "à vérifier" in ev("$('t_st4').textContent") and not ev("$('si4').classList.contains('done')"), ev("$('t_st4').textContent"))
        # fichier inconnu
        win.next = [F["c_unk"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(500); snap("7_inconnu")
        check("fichier inconnu : « Non reconnu », stages grisés", ev("$('t_ok').textContent") == "Non reconnu" and ev("['b_s1','b_s2','b_s3'].every(i=>$(i).classList.contains('off'))"))
        # choix manuel : BMW puis un calculateur par son nom de famille
        win.next = [F["c_m47"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(400)
        check("E46 320d 136 ch (0281001445) : nommé « Bosch EDC15M »", ev("$('t_ecu').textContent") == "Bosch EDC15M", ev("$('t_ecu').textContent"))
        ev("$('selEcu').value='Bosch EDC15M'; $('selEcu').onchange({target:$('selEcu')})"); pg.wait_for_timeout(800)
        check("choix manuel du calculateur par son nom : Stage 1 actif", ev("JSON.stringify(avail)") == '["Stage1"]', ev("JSON.stringify(avail)"))
        # EDC17C06 dont le logiciel n'est pas dans la base : Stage 1 adapté
        win.next = [F["c_adapt"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(500); snap("8_adapte")
        check("EDC17C06 logiciel absent de la base : statut « Adapté », Stage 1 seul actif", ev("$('t_ok').textContent") == "Adapté" and ev("$('t_ecu').textContent") == "Bosch EDC17C06" and ev("JSON.stringify(avail)") == '["Stage1"]', (ev("$('t_ok').textContent"), ev("$('t_ecu').textContent"), ev("JSON.stringify(avail)")))
        ev("pick(1)"); ev("setTimeout(generate,0)"); pg.wait_for_function("()=>generated===true || $('t_ok').textContent==='Bloqué'", timeout=60000); pg.wait_for_timeout(500); snap("9_adapte_genere")
        check("Stage 1 adapté généré, statut « Checksum à corriger »", ev("generated") and ev("$('t_ok').textContent") == "Checksum à corriger", ev("$('t_ok').textContent"))
        check("journal : checksum affiché « non corrigé », pas coché en vert", "non corrigé" in ev("$('t_st4').textContent") and not ev("$('si4').classList.contains('done')"), ev("$('t_st4').textContent"))
        outa = HOME + "/Desktop/Clients/resultat_adapte.bin"; win.next = [outa]
        ev("setTimeout(saveFile,0)"); pg.wait_for_timeout(1200)
        check("nom proposé = …_HEXANIVO_Stage1_ADAPTE_CHECKSUM_A_CORRIGER.bin", win.calls[-1]["save_filename"].endswith("_HEXANIVO_Stage1_ADAPTE_CHECKSUM_A_CORRIGER.bin"), win.calls[-1]["save_filename"])
        res = open(outa, "rb").read() if os.path.exists(outa) else b""
        exp = F["c_adapt_attendu"]
        check("Stage 1 adapté : cartographie modifiée au bon endroit (+8 %), rien d'autre", res == exp, "%d octets différents de l'attendu" % sum(1 for a, b2 in zip(res, exp) if a != b2) if res else "pas de fichier")
        win.next = [F["c_adapt_s1"]]; ev("setTimeout(importFile,0)"); pg.wait_for_function("()=>!busy && document.getElementById('t_ok').textContent!=='…'", timeout=60000); pg.wait_for_timeout(400)
        ev("pick(1)"); ev("setTimeout(generate,0)"); pg.wait_for_function("()=>!busy", timeout=60000); pg.wait_for_timeout(400); snap("10_adapte_deja_modifie")
        check("EDC17C06 inconnu déjà modifié : génération bloquée", ev("$('t_ok').textContent") == "Bloqué" and not ev("generated"), ev("$('t_ok').textContent"))
        pg.wait_for_function("()=>IX&&IX.all_done", timeout=120000)
        check("analyse complète de la base terminée", ev("IX.all_done"), ev("JSON.stringify(IX)"))
        check("aucune fenêtre ouverte sans clic (hors import/enregistrement)", all(c["kind"] != "20" and "FOLDER" not in c["kind"] for c in win.calls), [c["kind"] for c in win.calls])
        check("aucune erreur JavaScript", not errs and not ev("window.__errs.length"), errs + ev("window.__errs"))
        b.close()

if __name__ == "__main__":
    run(False, "A")
    run(True, "B")
    ok = sum(1 for r in RES if r[1]); print("\nRÉSULTAT : %d / %d contrôles réussis" % (ok, len(RES)))
    sys.exit(0 if ok == len(RES) else 1)
