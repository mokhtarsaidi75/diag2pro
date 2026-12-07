# -*- coding: utf-8 -*-
"""
HEXANIVO — préparation Stage 1/2/3 sur le fichier du client, à partir de la base locale.
- Identifie le calculateur par son CONTENU (empreinte exacte, numéros Bosch/Siemens,
  type écrit dans le fichier), jamais par le nom du fichier client.
- N'active que les stages réellement présents dans la base pour ce calculateur.
- Applique la modification (original -> stage) au fichier client avec contrôle de sécurité.
- N'utilise jamais les fichiers « anti-pollution » (DPF/EGR/AdBlue/…), immo ou Vmax.
100 % local : aucun fichier ne quitte le PC.
"""
import os, re, sys, json, hashlib, base64, collections, threading, zlib, time, traceback, functools
import webview

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".ecu_performance.json")
CACHE = os.path.join(HOME, ".hexanivo_index.json")
LOG = os.path.join(HOME, "HEXANIVO_journal.txt")
CHUNK = 1 << 20          # transfert du fichier vers l'interface par blocs de 1 Mo
REAL_STAGES = ("Stage1", "Stage2", "Stage3")
SKIP_DIRS = ("_a_verifier_diag2pro", "claude outputs")
EXCL = ("dpf", "fap", "egr", "adblue", "scr", "dtc", "cat", "lambda", "off", "flap", "swirl",
        "nox", "o2", "mappack", "immo", "vmax", "pop", "burble", "launch")
ACTIVE_BRANDS = ("BMW",)   # on commence par BMW uniquement (les autres marques seront ajoutées une par une)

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

def read_full(p, tries=8):
    """Lecture complète et vérifiée : octets lus = taille du fichier. En cas de coupure, reprise à l'octet exact."""
    size = os.stat(long_path(p)).st_size
    buf = bytearray()
    for _ in range(tries):
        with open(long_path(p), "rb") as f:
            f.seek(len(buf))
            while len(buf) < size:
                chunk = f.read(min(65536, size - len(buf)))
                if not chunk:
                    break
                buf += chunk
        if len(buf) == size:
            return bytes(buf)
        time.sleep(0.05)
    raise IOError("lecture incomplète de %s (%d / %d octets)" % (os.path.basename(p), len(buf), size))

NOMS = {"import_file": "Import", "identify": "Identification", "generate": "Génération", "save": "Sauvegarde",
        "choose_base": "Choix de la base", "read_chunk": "Lecture", "state": "Démarrage", "get_ecus": "Calculateurs",
        "index_brand": "Analyse de la base", "match": "Recherche du calculateur"}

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

# ---------------- noms de fichiers de la base ----------------
def stage_of(name):
    """(stage, rang) ; rang 0 = version standard, 1 = variante (Stage1+++…). (None, 9) = fichier écarté."""
    e = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if any(x in e for x in EXCL):
        return None, 9
    if e.startswith("original"):
        return "Original", (0 if e == "original" else 1)
    m = re.match(r"stage([123])(.*)$", e)
    if not m or m.group(2)[:1].isdigit():
        return None, 9
    return "Stage" + m.group(1), (0 if m.group(2) == "" else 1)

def group_key(name):
    no_ext = name.rsplit(".", 1)[0] if "." in name else name
    parts = no_ext.split("_")
    if len(parts) > 1 and re.fullmatch(r"[0-9A-Fa-f]{3,5}", parts[-1]):
        parts = parts[:-1]
    return "_".join(parts)

# ---------------- identification par le contenu ----------------
HW_RE = re.compile(rb"(02[68]1[0-9]{6})")
SW_RE = re.compile(rb"(10[34]7[0-9A-Z]{6})")
SIE_RE = re.compile(rb"(5WK9[0-9]{4})")
LABEL_RULES = [
    ("EDC17", re.compile(rb"EDC17[_ ]?(C[P]?[0-9]{2}|U[0-9]{2})")),
    ("EDC16", re.compile(rb"EDC16[_ ]?(C[P]?[0-9]{2}|U[0-9]{2})")),
    ("EDC15", re.compile(rb"EDC15[_ ]?(C[0-9]{1,2}|P[0-9]?|M|V[0-9]?)")),
    ("MEVD17", re.compile(rb"MEV?D17[._ ]?([0-9])[._ ]?([0-9])?")),
    ("MED17", re.compile(rb"MED17[._ ]?([0-9])[._ ]?([0-9])?")),
    ("MSD8", re.compile(rb"MSD8([0-9])")),
    ("MSV", re.compile(rb"MSV([789][0-9])")),
    ("MSS", re.compile(rb"MSS([5-7][0-9])")),
    ("MS4", re.compile(rb"MS4([0-5])[._ ]?([0-9])")),
    ("MED9", re.compile(rb"MED9[._]([0-9])")),
    ("ME9", re.compile(rb"ME9[._]([0-9])")),
    ("ME7", re.compile(rb"ME7[._]([0-9])[._]?([0-9])?")),
    ("M", re.compile(rb"(?<![A-Za-z0-9])M([1-5])[._]([0-9])(?:[._]([0-9]))?(?![0-9])")),
    ("DDE", re.compile(rb"DDE([0-9])?[._ ]?([0-9]{1,2})?")),
]
SIEMENS_FAM = ("MSD", "MSV", "MSS", "MS4")

def _fmt(k, m):
    g = [x.decode() for x in m.groups() if x]
    if k in ("EDC17", "EDC16", "EDC15"): return k + g[0]
    if k in ("MEVD17", "MED17"): return k + "." + ".".join(g)
    if k == "MSD8": return "MSD8" + g[0]
    if k in ("MSV", "MSS"): return k + g[0]
    if k == "MS4": return "MS4%s.%s" % (g[0], g[1])
    if k in ("MED9", "ME9"): return k + "." + g[0]
    if k == "ME7": return "ME7." + ".".join(g)
    if k == "DDE": return ("DDE" + ".".join(g)) if g else "DDE"
    return "M" + ".".join(g)

def label_from_content(d):
    for k, rx in LABEL_RULES:
        c = collections.Counter(_fmt(k, m) for m in rx.finditer(d))
        if c:
            lab = c.most_common(1)[0][0]
            return ("Siemens " if k.startswith(SIEMENS_FAM) else "Bosch ") + lab
    c = collections.Counter(m.group(1).decode() for m in HW_RE.finditer(d))
    if c:
        return "Bosch " + c.most_common(1)[0][0]
    return None

MAKERS = ("Bosch", "Siemens", "Continental", "Delphi", "Marelli", "Denso", "Valeo", "Sagem", "Visteon", "Kefico", "Temic", "Lucas", "Trw")
def label_from_name(n):
    for pat in [r"EDC17C\w{2,3}", r"EDC17CP\w{2}", r"EDC16CP\w{2}", r"EDC16C\w{2}", r"EDC16U\w{2}", r"EDC15\w{1,3}",
                r"MED17\.\d+\.\d+", r"MEVD17\.\d+", r"MED9\.\d+", r"ME7\.\d+\.\d+", r"ME7\.\d+", r"SID\d+\w*",
                r"SIMOS\d*\.?\d*", r"MG1\w*", r"MD1\w*", r"DCM\d\.\d", r"PCR\d\.\d"]:
        m = re.search(pat, n, re.I)
        if m: return m.group().upper()
    m = re.search(r"(%s)_+(02[68]1[0-9]{6}|5WK9[0-9]{4})" % "|".join(MAKERS), n, re.I)
    if m: return "%s %s" % (m.group(1).capitalize(), m.group(2).upper())
    m = re.search(r"(%s)" % "|".join(MAKERS), n, re.I)
    return m.group(1).capitalize() if m else "Autre"

def ids_in_bytes(d):
    s = set(m.group(1).decode() for m in HW_RE.finditer(d))
    s |= set(m.group(1).decode() for m in SW_RE.finditer(d))
    s |= set(m.group(1).decode() for m in SIE_RE.finditer(d))
    return s

def ids_in_name(name):
    return set(re.findall(r"02[68]1[0-9]{6}|10[34]7[0-9A-Z]{6}|5WK9[0-9]{4}", name.upper()))

# ================= Nom de famille des calculateurs BMW (jamais un numéro hardware) =================

# ---- 1. contenu ----
BOS_DESC = re.compile(rb"/[0-9]/([A-Z][A-Z0-9_.]{2,18})/[0-9A-Z]{1,4}/")
SIE_DESC = re.compile(rb"REGE(MSD8[0-9]|MSV[78][0-9]|MSS[5-7][0-9])")
FAM_STR = re.compile(rb"(EDC1[5-7]_?C[P]?[0-9]{1,2}|EDC1[5-7]_?U[0-9]{1,2}|MEV?D17[._]?[0-9](?:[._][0-9])*|MED17[._][0-9](?:[._][0-9])*"
                     rb"|ME[DV]?9[._][0-9](?:[._][0-9])?|ME7[._][0-9](?:[._][0-9])?|MSD8[0-9]|MSV[78][0-9]"
                     rb"|MSS[5-7][0-9]|MS4[0-5]|BMS4[0-9]|BMS[-_ ]?KP)")

def content_tokens(d):
    """Jetons de famille trouvés dans le fichier (petit dictionnaire, mémorisé dans le cache)."""
    return {"bos": dict(collections.Counter(m.group(1).decode() for m in BOS_DESC.finditer(d)).most_common(6)),
            "sie": dict(collections.Counter(m.group(1).decode() for m in SIE_DESC.finditer(d)).most_common(4)),
            "str": dict(collections.Counter(m.group(1).decode() for m in FAM_STR.finditer(d)).most_common(8))}

def _edc(tok):
    t = tok.replace("_", "")
    m = re.fullmatch(r"EDC1([5-7])((?:C[P]?|U)[0-9]{1,2})((?:C[0-9]{2})*)", t)
    if not m:
        return None
    extra = re.findall(r"C[0-9]{2}", m.group(3))
    return "Bosch EDC1%s%s" % (m.group(1), m.group(2)) + ("".join("/" + x for x in extra))

def from_content(ft):
    if not ft:
        return None
    bos, sie, st = ft.get("bos", {}), ft.get("sie", {}), ft.get("str", {})
    edc_str = {k.replace("_", ""): v for k, v in st.items() if k.startswith("EDC")}
    # EDC16 : le descripteur « EDC16C31 » est la base logicielle BMW ; le type réel (C35 / CP35) est écrit à part.
    for real in ("EDC16CP35", "EDC16C35"):
        if edc_str.get(real, 0) >= 2:
            return "Bosch " + real
    for k, _ in sorted(bos.items(), key=lambda x: -x[1]):
        f = _edc(k)
        if f:
            return f
        if re.fullmatch(r"M[1-5]\.[0-9](\.[0-9])?", k):
            return "Bosch " + k
    for k, _ in sorted(st.items(), key=lambda x: -x[1]):
        m = re.fullmatch(r"MEVD17[._]?([0-9])((?:[._][0-9])*)", k)
        if m:
            return "Bosch MEVD17." + m.group(1) + m.group(2).replace("_", ".")
    if "MED17" in bos:
        return "Bosch MED17"
    for k in sie:
        return "Siemens " + k
    for k, _ in sorted(st.items(), key=lambda x: -x[1]):
        if re.fullmatch(r"MSD8[01]|MSV[78]0|MSS5[024]|MSS6[05]|MS4[0-5]", k):
            return "Siemens " + k
        if re.fullmatch(r"BMS4[0-9]", k):
            return "Bosch " + k
    for k, _ in sorted(st.items(), key=lambda x: -x[1]):
        f = _edc(k)
        if f:
            return f
    return None

# ---- 2. numéros hardware (tables vérifiées) ----
def _r(a, b):
    return ["%010d" % i for i in range(int(a), int(b) + 1)]

BOSCH_HW = {}
def _add(fam, nums):
    for n in nums:
        BOSCH_HW[n] = fam
# essence
_add("Bosch M1.0", ["0261200027", "0261200042", "0261200073", "0261200074", "0261200081"])
_add("Bosch M1.1", ["0261200150", "0261200152", "0261200153", "0261200154", "0261200163"])
_add("Bosch M1.3", ["0261200157", "0261200164", "0261200172", "0261200173", "0261200174", "0261200178",
                             "0261200179", "0261200380", "0261200381", "0261200382", "0261200524", "0261200525", "0261200526"])
_add("Bosch ML3.1", ["0261200071", "0261200090", "0261200091", "0261200092"])
_add("Bosch M1.7", ["0261200175", "0261200520", "0261203069", "0261200522", "0261203481", "0261203590", "0261203660", "0261203661"]
     + _r("0261203276", "0261203282"))
_add("Bosch M3.1", ["0261200400", "0261200402", "0261200403", "0261200405"])
_add("Bosch M3.3", ["0261200404", "0261203484", "0261203075", "0261203506"])
_add("Bosch M3.3.1", ["0261200413"])
_add("Bosch BMS43", ["0261203447", "0261204173"])
_add("Bosch BMS46", ["0261204420"])
_add("Bosch M5.2", ["0261203473", "0261203474", "0261203667"])
_add("Bosch M5.2.1", ["0261204467"])
_add("Bosch ME7.2", ["0261204620", "0261207106"])
_add("Bosch MEV9.2", _r("0261201102", "0261201108") + ["0261201159", "0261201160", "0261208539", "0261208540", "0261208582"])
_add("Bosch MED9.2.1", ["0261S02002"])
_add("Bosch BMS-KP", ["0261209388"])
# diesel
_add("Bosch EDC1.1", ["0281001043", "0281001064", "0281001066", "0281001077", "0281001078", "0281001080",
                      "0281001088", "0281001089", "0281001090"])
_add("Bosch EDC1.2.3", _r("0281001117", "0281001120") + ["0281001163", "0281001164", "0281001175", "0281001176"]
     + _r("0281001180", "0281001184") + ["0281001193", "0281001194"])
_add("Bosch EDC1.3.1", ["0281001167", "0281001201", "0281001211", "0281001243", "0281001373", "0281001711"]
     + _r("0281001292", "0281001302") + _r("0281001378", "0281001387"))
_add("Bosch EDC15M", ["0281001445"])
_add("Bosch EDC15C4", ["0281001830", "0281010144", "0281010314", "0281010435", "0281010830", "0281010843",
                       "0281010844", "0281011267"])

def from_bosch_hw(hw):
    if not hw:
        return None
    if hw in BOSCH_HW:
        return BOSCH_HW[hw]
    if hw.startswith("0261209"):           # 0261209xxx : ME9.2 (N42 / N46 / N62), vérifié sur 001/002/005/007/010/020
        return "Bosch ME9.2"
    return None

SIEMENS_HW = [  # (préfixe 5WK9..., famille) — du plus précis au plus large
    ("5WK9002", "Siemens MS40"), ("5WK9003", "Siemens MS40"),
    ("5WK9018", "Siemens MS41"), ("5WK9022", "Siemens MS41"), ("5WK9026", "Siemens MS41"),
    ("5WK9037", "Siemens MS42"),
    ("5WK9000", "Siemens MS43"), ("5WK9001", "Siemens MS43"),
    ("5WK930", "Siemens MS45"),
    ("5WK936", "Siemens MSD80"), ("5WK937", "Siemens MSD81"),
    ("5WK980", "Siemens MSV70"), ("5WK9007", "Siemens MSV70"),
    ("5WK9312", "Siemens MSS52"), ("5WK9321", "Siemens MSS54"),
]
def from_siemens_hw(sid, size):
    if not sid:
        return None
    if sid.startswith("5WK9032"):          # 5WK9032x : MS41 (flash 256 Ko) ou MS42 (512 Ko)
        return "Siemens MS41" if size <= 262144 else "Siemens MS42"
    for p, f in SIEMENS_HW:
        if sid.startswith(p):
            return f
    return None

# ---- 3. numéros de logiciel / pièce BMW connus ----
SW_RULES = [
    (re.compile(r"0[ _]?090799[ _]?14"), "Bosch EDC15C4"),
    # logiciels Bosch M57 / M67 (DDE4.x) confirmés EDC15C4 : 351761, 351632, 361837, 350667, 359384 (sources de fichiers d'origine)
    (re.compile(r"(?<!\d)(?:1037)?3(?:50667|51513|51632|51761|59328|59384|61837)(?!\d)"), "Bosch EDC15C4"),
    (re.compile(r"0110(?:0)?(?:C6|CA|AD)"), "Siemens MS42"),
    (re.compile(r"(?<!\d)4300(?:37|55|56|64|66|69)(?!\d)|4300056010000"), "Siemens MS43"),
    (re.compile(r"00600(?:41|59)010000"), "Siemens MS41"),
    (re.compile(r"(?<!\d)(?:7500255|7526753|1430844)(?!\d)"), "Siemens MS42"),
    (re.compile(r"(?<!\d)(?:1429861|1429373|1432401|1440176)(?!\d)"), "Siemens MS41"),
    (re.compile(r"(?<!\d)1430940(?!\d)"), "Bosch BMS46"),
    (re.compile(r"8300BE"), "Bosch BMS43"),
    (re.compile(r"(?<!\d)0?7557809(?!\d)"), "Bosch ME9.2"),
]

# ---- 4. famille écrite dans le nom du fichier ----
NAME_FAM = [
    (re.compile(r"(?<![A-Z0-9])(MSS5[024]|MSS6[05])(?![0-9])"), "Siemens {}"),
    (re.compile(r"(?<![A-Z0-9])(MSD8[01])(?![0-9])"), "Siemens {}"),
    (re.compile(r"(?<![A-Z0-9])(MSV[78]0)(?![0-9])"), "Siemens {}"),
    (re.compile(r"(?<![A-Z0-9])(MS4[0-5])(?![0-9])"), "Siemens {}"),
]

# ---- 5. véhicule (moteurs M, sans autre indice) ----
def from_vehicle(n):
    u = n.upper()
    if re.search(r"E39_M5|SERIE_5.*\(E39\).*M5|\(M5\)", u):
        return "Siemens MSS52"
    if re.search(r"E46_M3", u):
        return "Siemens MSS54"
    if re.search(r"E36_M3", u):
        return "Siemens MSS50"
    if re.search(r"E9[0-3].*(?:_M3|4\.0I)|E9[0-3]_M3", u):
        return "Siemens MSS60"
    if re.search(r"E6[0-4].*(?:_M5|_M6|5\.0I_V10|V10)", u):
        return "Siemens MSS65"
    return None

HW_IN_NAME = re.compile(r"(?<!\d)(02[68]1[0-9S][0-9]{5})(?!\d)")
SIE_IN_NAME = re.compile(r"5\s?W\s?K\s?9[-_ ]?([0-9]{3,5})", re.I)

def family(name, size, ft, hw_content=(), sie_content=(), override=None):
    """Nom de famille du calculateur, ou None. `override` : table sha1 -> famille (comparaison de contenu)."""
    f = from_content(ft)
    if f:
        return f, "contenu"
    u = name.upper()
    u = re.sub(r"(?<!\d)02612\.(\d{3})(?!\d)", r"0261200\1", u)      # « 02612.091 » = 0261200091
    for hw in list(HW_IN_NAME.findall(u)) + list(hw_content):
        f = from_bosch_hw(hw)
        if f:
            return f, "n° hardware Bosch"
    sids = ["5WK9" + m for m in SIE_IN_NAME.findall(u)] + list(sie_content)
    for sid in sids:
        f = from_siemens_hw(sid, size)
        if f:
            return f, "n° Siemens"
    for rx, f in SW_RULES:
        if rx.search(u):
            return f, "n° logiciel"
    for rx, fmt in NAME_FAM:
        m = rx.search(u)
        if m:
            return fmt.format(m.group(1)), "nom du fichier"
    f = from_vehicle(name)
    if f:
        return f, "véhicule"
    return None, None

def learn_hw(entries):
    """entries : [(nom, famille_lue_dans_le_contenu)] -> {n° hardware Bosch: famille majoritaire}."""
    c = collections.defaultdict(collections.Counter)
    for n, f in entries:
        if f:
            for hw in set(HW_IN_NAME.findall(n.upper())):
                c[hw][f] += 1
    return {hw: cnt.most_common(1)[0][0] for hw, cnt in c.items()}

def family_full(name, size, ft, hw_content=(), sie_content=(), learned=None, sha=None):
    """family() + numéro hardware déjà lu dans un autre fichier de la base + table établie par comparaison du code."""
    f, how = family(name, size, ft, hw_content, sie_content)
    if f:
        return f, how
    if learned:
        for hw in HW_IN_NAME.findall(name.upper()):
            if hw in learned:
                return learned[hw], "même n° hardware qu'un fichier nommé"
    if sha and sha in COMPARED:
        return COMPARED[sha], "comparaison du code"
    return None, None

# Fichiers de la base sans aucun indice, nommés par comparaison du code (empreinte SHA-1 de l'Original).
COMPARED = {
    "af4139bf70274d1407e19dba37fb8ab82206ddad": "Bosch M1.3",
    "22d1d20364be7915d3736392f3b7ea61360654f7": "Bosch M1.7",
    "933090e20dc7d638612d89652773373f0168fcb7": "Bosch BMS46",
    "839c2a5a8ebb5b421aee0a88d01479abc69b5b27": "Bosch BMS46",
    "3927f2eec81cc13db20ae32c75827be5ad1061dd": "Siemens MS41",
    "f8bdb432eca921dd6146447bd0e83c2ebf7cd1db": "Siemens MS41",
    "3e8769e6f401b8a0022e8fdf7bb90c6aef040184": "Siemens MS41",
    "665b248558cc59087d104547e8aa5cd6a499bed6": "Bosch ME9.2",
    "21d39817050cfa294fbaf798d31aedeeb4f84c98": "Bosch ME9.2",
    "50804f37b576e773ee39d71acb563ba7db16d7af": "Bosch EDC15C4",
    "38124731a359a189331463de518c305c27419b26": "Siemens MSD81",
    "390982976187a231e57d101d514ff0880887444c": "Siemens MSD81",
    "ff13b0f9de6c8f30b360a58dd8b1c76fc8fed888": "Siemens MSD81",
    "673f63ae6736eb161e03c8e9124a3fa420160d11": "Siemens MSD81",
    "d85f936e1bdc5d201bc3d9fa7503b2f919122d46": "Siemens MSD81",
    "4df49eed4b26cdeef7676f7c1a7c62dec0599fbd": "Siemens MSD81",
    "db27d99bea115e349701380430f74adb76a1865a": "Siemens MSD81",
    "795cdbdb6a04d185c785ac7d54dbb5d2a6ed6deb": "Siemens MSD81",
    "7d5922e94be09b5d35a4b02eb5749979e1f740ec": "Siemens MSD81",
    "42a5214ab9ed0b958549b9d7ea5aca826c855ef6": "Siemens MSD80",
    "3b2bf6529854e7e252d0cd893b3c01c45a0fadb1": "Siemens MSD80",
    "528ad0564a81367d3f60a585e390abaf3f2888f0": "Siemens MSD80",
    "4028333986e717fbc6182dfb806e06798cd92d0b": "Siemens MSD80",
    "fb86d6245f471c926a303a3196e6a9ec53d73660": "Siemens MSD80",
    "16b1a2f4a1f569bb07332ff3d603c8c36bf48325": "Siemens MSD80",
    "329a67d26c95bdffc2d02913ed887cbdeaccc0d6": "Siemens MSD80",
}

# Filtres de la fenêtre « Ouvrir » (format exigé par pywebview : « Nom (*.ext;*.ext) »)
FILE_TYPES = ("Fichiers ECU (*.bin;*.ori)", "Tous les fichiers (*.*)")

def _exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

LOGOS_EMBED = {}   # rempli à la construction : {"bmw": "data:image/png;base64,..."}


class Api:
    def __init__(self):
        self.base = None
        self.groups = {}        # marque -> gkey -> {stage: (chemin, rang, taille)}
        self.brand_files = {}   # marque -> [chemins]
        self.cache = {}         # chemin -> {"s","m","sha","ft","ids"}  (ft : indices de famille lus dans un Original)
        self.ready = set()      # marques analysées (contenu)
        self.labels = {}        # marque -> gkey -> libellé calculateur
        self.sha_idx = collections.defaultdict(list)  # sha -> [(marque, gkey, stage)]
        self.progress = {}      # marque -> [faits, total, en_cours]
        self.lock = threading.Lock()
        self.failed = set()     # marques dont l'analyse a échoué (pour ne pas boucler)
        self._queue = []        # marques à analyser, dans l'ordre
        self._current = None    # marque en cours d'analyse
        self._worker = None
        self.last_dir = ""
        self.cur = None         # fichier injecté {path,data,name,size,sha,ids}
        self.cur_match = None   # {"brand","gkey","label","status","stages",...}
        self.result = None
        self.result_stage = None
        self._maxed = True
        self._load_cfg()
        self._load_cache()

    # ---------- configuration / mémoire ----------
    def _load_cfg(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                c = json.load(f)
            self.base = c.get("base")
            self.last_dir = c.get("last_dir", "") or ""
        except Exception:
            self.base = None

    def _save_cfg(self):
        try:
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump({"base": self.base, "last_dir": self.last_dir}, f)
        except Exception:
            pass

    def _load_cache(self):
        try:
            with open(CACHE, encoding="utf-8") as f:
                c = json.load(f)
            if c.get("v") in (2, 3):
                self.cache = c.get("files", {})
        except Exception:
            self.cache = {}

    def _save_cache(self):
        try:
            tmp = CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"v": 3, "files": self.cache}, f)
            os.replace(tmp, CACHE)
        except Exception as e:
            _log("cache non enregistré : %s" % e)

    # ---------- base : noms (rapide) ----------
    def _scan_names(self):
        self.groups, self.brand_files = {}, {}
        self.ready, self.labels, self.sha_idx = set(), {}, collections.defaultdict(list)
        if not (self.base and os.path.isdir(self.base)):
            return
        top = os.path.normcase(os.path.abspath(self.base))
        for dp, dirs, files in os.walk(self.base):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            if os.path.normcase(os.path.abspath(dp)) == top:
                dirs[:] = [d for d in dirs if d.upper() in ACTIVE_BRANDS]
                continue
            for fn in files:
                st, rk = stage_of(fn)
                if st is None:
                    continue
                p = os.path.join(dp, fn)
                brand = os.path.basename(dp)
                try:
                    size = os.path.getsize(long_path(p))
                except OSError:
                    continue
                g = self.groups.setdefault(brand, {}).setdefault(group_key(fn), {})
                if st not in g or rk < g[st][1] or (rk == g[st][1] and fn < os.path.basename(g[st][0])):
                    g[st] = (p, rk, size)
                self.brand_files.setdefault(brand, []).append(p)

    def _usable_stages(self, g):
        if "Original" not in g:
            return []
        osz = g["Original"][2]
        return [s for s in REAL_STAGES if s in g and g[s][2] == osz]

    def _brands(self):
        return sorted(b for b, gs in self.groups.items()
                      if b.upper() in ACTIVE_BRANDS and any(self._usable_stages(g) for g in gs.values()))

    def _looks_like_base(self, d):
        """Vrai si le dossier contient au moins 2 sous-dossiers (marques) avec des fichiers .Original/.StageX."""
        n = 0
        try:
            subs = [e for e in os.scandir(d) if e.is_dir()]
        except OSError:
            return False
        for e in subs[:300]:
            if e.name.lower() in SKIP_DIRS or e.name.startswith("."):
                continue
            try:
                for i, f in enumerate(os.scandir(e.path)):
                    if i > 80:
                        break
                    if stage_of(f.name)[0]:
                        n += 1
                        break
            except OSError:
                pass
            if n >= 2:
                return True
        return False

    def _resolve_base(self, c):
        """Accepte le dossier DATABASE ou directement le dossier PACK ; renvoie le dossier dont les sous-dossiers sont les marques."""
        if not c or not os.path.isdir(c):
            return None
        try:
            kids = [e.path for e in os.scandir(c) if e.is_dir()]
        except OSError:
            return None
        for k in kids:
            if "pack" in os.path.basename(k).lower() and self._looks_like_base(k):
                return k
        if self._looks_like_base(c):
            return c
        for k in kids:
            if os.path.basename(k).lower() not in SKIP_DIRS and self._looks_like_base(k):
                return k
        return None

    def _find_base(self):
        """Cherche la base sans ouvrir de fenêtre : dossier enregistré, puis dossiers « DIAG2PRO… »
        à côté du logiciel, dans le dossier utilisateur, le Bureau, Documents, Téléchargements."""
        cands = [self.base] if self.base else []
        for r in (_exe_dir(), HOME, os.path.join(HOME, "Desktop"), os.path.join(HOME, "Bureau"),
                  os.path.join(HOME, "Documents"), os.path.join(HOME, "Downloads"), os.path.join(HOME, "Téléchargements")):
            try:
                for e in os.scandir(r):
                    if e.is_dir() and "diag2pro" in e.name.lower():
                        cands.append(e.path)
            except OSError:
                pass
        for c in cands:
            b = self._resolve_base(c)
            if b:
                return b
        return None

    @safe
    def state(self):
        if not (self.base and os.path.isdir(self.base) and self._looks_like_base(self.base)):
            b = self._find_base()
            if b and b != self.base:
                self.base = b
                self._save_cfg()
        if self.base and os.path.isdir(self.base) and not self.groups:
            self._scan_names()
        return {"base": self.base, "brands": self._brands()}

    @safe
    def choose_base(self):
        """Uniquement sur clic de l'utilisateur (logo HEXANIVO)."""
        r = webview.windows[0].create_file_dialog(_dlg("folder"), directory=self.base or HOME)
        if r:
            picked = r if isinstance(r, str) else r[0]
            b = self._resolve_base(picked)
            if not b:
                return {"base": self.base, "brands": self._brands(),
                        "error": "Ce dossier ne contient pas de base Stage (sous-dossiers par marque avec fichiers .Original / .Stage1…)."}
            self.base = b
            self._save_cfg()
            with self.lock:
                self._queue = []
            self._scan_names()
            self.failed = set()
        return {"base": self.base, "brands": self._brands()}

    # ---------- base : contenu (une fois par marque, mémorisé) ----------
    def _index_worker(self, brand):
        try:
            gs = self.groups.get(brand, {})
            paths = []
            for g in gs.values():
                if not self._usable_stages(g):
                    continue
                for st, (p, rk, sz) in g.items():
                    if st == "Original" or st in REAL_STAGES:
                        paths.append((p, st))
            self.progress[brand] = [0, len(paths), True]
            changed = False
            for i, (p, st) in enumerate(paths):
                try:
                    stt = os.stat(long_path(p))
                except OSError:
                    self.progress[brand][0] = i + 1
                    continue
                c = self.cache.get(p)
                if (not c or c.get("s") != stt.st_size or abs(c.get("m", 0) - stt.st_mtime) > 1
                        or (st == "Original" and "ft" not in c)):
                    try:
                        d = read_full(p)
                    except (IOError, OSError) as e:
                        _log(str(e)); self.progress[brand][0] = i + 1
                        continue
                    c = {"s": stt.st_size, "m": stt.st_mtime, "sha": hashlib.sha1(d).hexdigest(),
                         "ft": content_tokens(d) if st == "Original" else None,
                         "ids": sorted(ids_in_bytes(d))[:12]}
                    self.cache[p] = c
                    changed = True
                self.progress[brand][0] = i + 1
            labels, idx = self._families(gs), []
            for gk, g in gs.items():
                if not self._usable_stages(g):
                    continue
                for st, (p, rk, sz) in g.items():
                    c = self.cache.get(p)
                    if c:
                        idx.append((c["sha"], (brand, gk, st)))
            with self.lock:
                self.labels[brand] = labels
                for sha, v in idx:
                    if v not in self.sha_idx[sha]:
                        self.sha_idx[sha].append(v)
                self.ready.add(brand)
            if changed:
                self._save_cache()
        except Exception as e:
            _log("analyse %s : %s\n%s" % (brand, e, traceback.format_exc()))
        finally:
            if brand in self.progress:
                self.progress[brand][2] = False

    def _families(self, gs):
        """Nom de famille de chaque calculateur (EDC16C35, MSD80…) : contenu, n° hardware/Siemens/logiciel,
        puis même n° hardware qu'un fichier de la base dont le contenu porte le nom, puis table de comparaison."""
        first = {}
        for gk, g in gs.items():
            if not self._usable_stages(g):
                continue
            o, osz = g["Original"][0], g["Original"][2]
            c = self.cache.get(o, {})
            ids = c.get("ids", [])
            hw = [x for x in ids if re.fullmatch(r"02[68]1[0-9]{6}", x)]
            sie = [x for x in ids if x.startswith("5WK9")]
            first[gk] = family(os.path.basename(o), osz, c.get("ft"), hw, sie)
        learned = learn_hw([(os.path.basename(gs[gk]["Original"][0]), f) for gk, (f, how) in first.items() if how == "contenu"])
        out = {}
        for gk, (f, how) in first.items():
            if not f:
                o, osz = gs[gk]["Original"][0], gs[gk]["Original"][2]
                c = self.cache.get(o, {})
                f, how = family_full(os.path.basename(o), osz, c.get("ft"), learned=learned, sha=c.get("sha"))
            out[gk] = f          # None = calculateur non identifié (n'apparaît pas dans le menu)
        return out

    def _ensure_worker(self):
        with self.lock:
            if self._worker is not None:
                return
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()

    def _worker_loop(self):
        while True:
            with self.lock:
                q = [b for b in self._queue if b not in self.ready and b not in self.failed and b in self.groups]
                self._queue = q
                if not q:
                    self._current = None
                    self._worker = None
                    return
                b = q[0]
                self._current = b
            self._index_worker(b)
            with self.lock:
                if b not in self.ready:
                    self.failed.add(b)
                if b in self._queue:
                    self._queue.remove(b)
                self._current = None

    def _status(self):
        bs = self._brands()
        done = sum(1 for b in bs if b in self.ready or b in self.failed)
        cur = self._current
        p = self.progress.get(cur, [0, 0, False]) if cur else [0, 0, False]
        return {"done": done, "total": len(bs), "all_done": done >= len(bs), "brand": cur, "n": p[0], "t": p[1]}

    @safe
    def index_all(self):
        """Analyse toute la base, marque par marque (une seule fois : le résultat est mémorisé)."""
        with self.lock:
            known = set(self._queue)
            self._queue += [b for b in self._brands() if b not in self.ready and b not in known]
        self._ensure_worker()
        return self._status()

    @safe
    def index_status(self):
        return self._status()

    @safe
    def index_brand(self, brand):
        """Marque choisie dans le menu : elle passe en priorité."""
        if not brand or brand not in self.groups:
            return {"done": True, "n": 0, "total": 0}
        if brand in self.ready or brand in self.failed:
            return {"done": True, "n": 1, "total": 1}
        with self.lock:
            q = [b for b in self._queue if b != brand]
            head = [self._current] if self._current and self._current != brand else []
            self._queue = head + [brand] + [b for b in q if b not in head]
        self._ensure_worker()
        p = self.progress.get(brand, [0, 0, False])
        return {"done": False, "n": p[0], "total": p[1]}

    @safe
    def get_ecus(self, brand):
        if brand not in self.ready:
            return []
        return sorted({f for f in self.labels.get(brand, {}).values() if f}, key=lambda s: s.lower())

    # ---------- import ----------
    @safe
    def import_file(self):
        start = self.last_dir if self.last_dir and os.path.isdir(self.last_dir) else ""
        w = webview.windows[0]
        try:
            r = w.create_file_dialog(_dlg("open"), directory=start, allow_multiple=False, file_types=FILE_TYPES)
        except (ValueError, TypeError) as e:          # filtre refusé par une autre version de pywebview : sans filtre
            _log("filtre de fichiers refusé (%s) : ouverture sans filtre" % e)
            r = w.create_file_dialog(_dlg("open"), directory=start, allow_multiple=False)
        if not r:
            return None
        path = r if isinstance(r, str) else r[0]
        self.last_dir = os.path.dirname(path)
        self._save_cfg()
        data = read_full(path)
        self.cur = {"path": path, "data": data, "name": os.path.basename(path), "size": len(data),
                    "sha": hashlib.sha1(data).hexdigest(), "ids": ids_in_bytes(data)}
        self.cur_match = None
        self.result, self.result_stage = None, None
        return {"name": self.cur["name"], "size": len(data),
                "checksum": "%08X" % (zlib.crc32(data) & 0xFFFFFFFF),
                "chunks": (len(data) + CHUNK - 1) // CHUNK}

    def _pick_primary(self, hits):
        """Parmi plusieurs groupes au contenu d'origine identique : le plus complet, puis l'ordre alphabétique."""
        def key(h):
            b, gk = h
            g = self.groups[b][gk]
            return (-len(self._usable_stages(g)), sum(g[s][1] for s in self._usable_stages(g)), gk)
        return sorted(set(hits), key=key)[0]

    def _result(self, brand, gk, status, how, alt=0, stage_of_file=None):
        g = self.groups[brand][gk]
        m = {"brand": brand, "gkey": gk, "ecu": self.labels.get(brand, {}).get(gk) or "Calculateur non identifié",
             "status": status, "how": how, "alt": alt, "file_stage": stage_of_file,
             "stages": [] if status == "stage" else self._usable_stages(g),
             "ref": os.path.basename(g["Original"][0])}
        self.cur_match = m
        return m

    @safe
    def identify(self):
        """Identifie le fichier injecté dans la base. Peut demander l'analyse d'une marque d'abord."""
        if not self.cur:
            return {"error": "Aucun fichier importé."}
        sha, size, ids = self.cur["sha"], self.cur["size"], self.cur["ids"]
        # 1) contenu identique à un fichier de la base
        hits = list(self.sha_idx.get(sha, []))
        oh = [(b, gk) for b, gk, st in hits if st == "Original"]
        if oh:
            b, gk = self._pick_primary(oh)
            return self._result(b, gk, "stock", "exact", alt=len(set(oh)) - 1)
        sh = [(b, gk, st) for b, gk, st in hits if st in REAL_STAGES]
        if sh:
            b, gk, st = sh[0]
            return self._result(b, gk, "stage", "exact", stage_of_file=st)
        # 2) mêmes numéros (Bosch / logiciel / Siemens) et même taille, dans les marques déjà analysées
        best, score = None, 0
        for b in list(self.ready):
            for gk, g in self.groups.get(b, {}).items():
                st = self._usable_stages(g)
                if not st or g["Original"][2] != size:
                    continue
                c = self.cache.get(g["Original"][0], {})
                sc = len(ids & set(c.get("ids", []))) * 2 + len(ids & ids_in_name(gk))
                if sc > score:
                    best, score = (b, gk), sc
        if best:
            return self._result(best[0], best[1], "variante", "numeros")
        # 3) analyse pas encore finie : on passe en priorité les marques qui ont des fichiers de cette taille
        def prio(b):
            gs = self.groups.get(b, {})
            same = [g for g in gs.values() if "Original" in g and g["Original"][2] == size]
            named = bool(ids) and any(ids & ids_in_name(os.path.basename(g["Original"][0])) for g in same)
            return (0 if named else 1, -len(same), b)
        waiting = [b for b in self._brands() if b not in self.ready and b not in self.failed
                   and any("Original" in g and g["Original"][2] == size for g in self.groups.get(b, {}).values())]
        if waiting:
            with self.lock:
                head = [self._current] if self._current else []
                self._queue = head + sorted([b for b in waiting if b not in head], key=prio) + \
                              [b for b in self._queue if b not in waiting and b not in head]
            self._ensure_worker()
            st = self._status()
            st.update({"pending": True, "stages": [], "waiting": len(waiting)})
            return st
        return {"status": "inconnu", "stages": []}

    @safe
    def match(self, brand, ecu):
        """Choix manuel marque + calculateur : on cherche le groupe correspondant au fichier injecté."""
        if not self.cur or brand not in self.ready:
            return {"stages": []}
        size, ids, sha = self.cur["size"], self.cur["ids"], self.cur["sha"]
        cands = []
        for gk, g in self.groups.get(brand, {}).items():
            if self.labels.get(brand, {}).get(gk) != ecu or not self._usable_stages(g) or g["Original"][2] != size:
                continue
            c = self.cache.get(g["Original"][0], {})
            exact = 1 if c.get("sha") == sha else 0
            sc = len(ids & set(c.get("ids", []))) * 2 + len(ids & ids_in_name(gk))
            cands.append((exact, sc, gk))
        if not cands:
            self.cur_match = None
            return {"stages": [], "status": "inconnu"}
        cands.sort(key=lambda x: (-x[0], -x[1], x[2]))
        exact, sc, gk = cands[0]
        if not exact and sc == 0 and len(cands) > 1:
            self.cur_match = None
            return {"stages": [], "status": "ambigu", "n": len(cands)}
        return self._result(brand, gk, "stock" if exact else "variante", "manuel")

    # ---------- génération ----------
    @safe
    def generate(self, brand, ecu, stage):
        if not self.cur:
            return {"error": "Aucun fichier injecté."}
        if stage not in REAL_STAGES:
            return {"error": "Stage invalide."}
        m = self.cur_match
        if not m or m["brand"] != brand:
            m = self.match(brand, ecu) if brand in self.ready else None
            if not m or not m.get("gkey"):
                return {"error": "Calculateur non trouvé dans la base pour ce fichier (marque / modèle / taille / numéros)."}
        if m.get("status") == "stage":
            return {"error": "SÉCURITÉ : ce fichier est déjà un %s de la base. Opération bloquée (pas d'empilage)." % m.get("file_stage")}
        g = self.groups[m["brand"]][m["gkey"]]
        if stage not in self._usable_stages(g):
            return {"error": "Pas de %s dans la base pour ce calculateur." % stage}
        base_ori = read_full(g["Original"][0])
        base_stg = read_full(g[stage][0])
        inj = bytearray(self.cur["data"])
        if len(base_ori) != len(base_stg) or len(base_ori) != len(inj):
            return {"error": "Tailles incohérentes entre la base et le fichier injecté."}
        delta = []
        for a in range(0, len(base_ori), 4096):
            if base_ori[a:a + 4096] != base_stg[a:a + 4096]:
                delta.extend(i for i in range(a, min(a + 4096, len(base_ori))) if base_ori[i] != base_stg[i])
        if not delta:
            return {"error": "Aucune différence entre l'original et le %s dans la base." % stage}
        pct = len(delta) * 100.0 / len(base_ori)
        if pct > 25:
            return {"error": "Le %s de la base modifie %.0f %% du fichier : ce n'est probablement pas le même logiciel. Opération refusée." % (stage, pct)}
        mism = sum(1 for i in delta if inj[i] != base_ori[i])
        if mism:
            return {"error": "SÉCURITÉ : le fichier injecté diffère de l'original de la base sur %d octet(s) de la zone modifiée → fichier déjà modifié ou autre logiciel. Opération bloquée." % mism}
        for i in delta:
            inj[i] = base_stg[i]
        identical_stock = (self.cur["sha"] == self.cache.get(g["Original"][0], {}).get("sha")) or bytes(self.cur["data"]) == base_ori
        if identical_stock:
            cks = {"ok": True, "txt": "checksum conservé (fichier identique à l'original de la base)"}
        else:
            cks = {"ok": False, "txt": "fichier différent de l'original de la base (VIN/immo…) : checksum à vérifier avant écriture"}
        self.result = bytes(inj)
        self.result_stage = stage
        return {"ok": True, "stage": stage, "changed": len(delta), "pct": round(pct, 3), "checksum": cks,
                "rows": [], "chunks": (len(self.result) + CHUNK - 1) // CHUNK,
                "modified_crc": "%08X" % (zlib.crc32(self.result) & 0xFFFFFFFF),
                "ref": os.path.basename(g[stage][0])}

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
        fallback, path = False, None
        try:
            r = webview.windows[0].create_file_dialog(_dlg("save"), directory=src_dir, save_filename=default)
            if not r:
                return None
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

    # ---------- logos ----------
    def get_logo(self, brand):
        if not brand:
            return None
        e = LOGOS_EMBED.get(brand.lower())
        if e:
            return e
        for fol in (os.path.join(_exe_dir(), "logos"), os.path.join(HOME, "HEXANIVO_logos"), os.path.join(os.getcwd(), "logos")):
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
                p = os.path.join(fol, brand + ext)
                if os.path.isfile(p):
                    try:
                        with open(p, "rb") as f:
                            mime = "svg+xml" if ext == ".svg" else ("jpeg" if ext == ".jpg" else ext.strip("."))
                            return "data:image/%s;base64,%s" % (mime, base64.b64encode(f.read()).decode())
                    except Exception:
                        pass
        return None

    # ---------- fenêtre (sans barre Windows) ----------
    def _hwnd(self):
        if os.name != "nt":
            return 0
        import ctypes
        try:
            return int(webview.windows[0].native.Handle.ToInt64())
        except Exception:
            u = ctypes.windll.user32
            u.FindWindowW.restype = ctypes.c_void_p
            return u.FindWindowW(None, "HEXANIVO") or 0

    def _work_area(self, hwnd):
        import ctypes
        from ctypes import wintypes
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        u = ctypes.windll.user32
        u.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
        return mi.rcWork

    def _place(self, full):
        """full=True : occupe tout l'écran (hors barre des tâches). False : fenêtre centrée 1360x860."""
        if os.name != "nt":
            return False
        import ctypes
        hwnd = self._hwnd()
        if not hwnd:
            return False
        r = self._work_area(hwnd)
        W, H = r.right - r.left, r.bottom - r.top
        if full:
            x, y, w, h = r.left, r.top, W, H
        else:
            w, h = min(1360, W), min(860, H)
            x, y = r.left + (W - w) // 2, r.top + (H - h) // 2
        u = ctypes.windll.user32
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x0020 | 0x0040)   # NOZORDER | FRAMECHANGED | SHOWWINDOW
        self._maxed = full
        return True

    def fill_screen(self):
        try:
            if not self._place(True):
                w = webview.windows[0]
                if hasattr(w, "maximize"): w.maximize()
                self._maxed = True
        except Exception as e:
            _log("plein écran : %s" % e)

    def win_min(self):
        try: webview.windows[0].minimize()
        except Exception: pass

    def win_max(self):
        try:
            if not self._place(not self._maxed):
                w = webview.windows[0]
                if self._maxed: w.restore()
                elif hasattr(w, "maximize"): w.maximize()
                self._maxed = not self._maxed
        except Exception as e:
            _log("agrandir : %s" % e)

    def win_full(self):
        """F11 : plein écran total (masque aussi la barre des tâches)."""
        try: webview.windows[0].toggle_fullscreen()
        except Exception as e: _log("F11 : %s" % e)

    def win_close(self):
        try: webview.windows[0].destroy()
        except Exception: pass
