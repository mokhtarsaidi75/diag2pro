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

# ---------------- transfert de Stage vers un logiciel absent de la base ----------------
# Principe : pour chaque zone modifiée par un Stage de la base (Original -> Stage), on retrouve
# la même zone dans le fichier du client grâce à des repères (petites séquences uniques présentes
# dans les deux fichiers), sans aucune adresse fixe : lecture OBD partielle ou complète, peu importe.
# Si les valeurs d'origine sont identiques : on reprend les valeurs du Stage. Si elles sont proches :
# on applique la même modification en proportion. Sinon : on ne touche pas.
# Plusieurs fichiers de la base sont utilisés ; une valeur n'est écrite que si assez de fichiers
# la modifient dans le même sens (valeur retenue : la médiane).
import array as _tf_array
import bisect as _tf_bisect

TF_FAMILIES = ("Bosch EDC17C06",)      # familles validées pour le transfert (on ajoute au fur et à mesure)
TF_K = 12                              # longueur d'un repère (octets)
TF_SOURCES = 20                        # nombre de fichiers de la base utilisés
TF_FRAC = 0.3                          # part minimale des fichiers qui doivent modifier une valeur
TF_MIN_SCORE = 0.5                     # ressemblance minimale d'un fichier de la base avec celui du client
TF_MIN_GOOD = 5                        # nombre minimal de fichiers ressemblants
TF_MAX_TUNED = 0.15                    # au-delà : fichier du client jugé déjà modifié


def tf_zones(o, s, gap=32):
    z = []
    n = min(len(o), len(s))
    step = 4096
    for a in range(0, n, step):
        if o[a:a + step] == s[a:a + step]:
            continue
        for k in range(a, min(a + step, n)):
            if o[k] != s[k]:
                if z and k - z[-1][1] <= gap:
                    z[-1][1] = k + 1
                else:
                    z.append([k, k + 1])
    for x in z:
        x[0] -= x[0] % 2
        x[1] += x[1] % 2
    return z


def tf_kmers(d, lo, hi):
    K = TF_K
    seen, dup = {}, set()
    for i in range(lo - lo % 2, hi - K, 2):
        m = d[i:i + K]
        if m.count(m[:2]) * 2 >= K or m.count(0) > K - 3 or m.count(255) > K - 3:
            continue
        if m in seen:
            dup.add(m)
        else:
            seen[m] = i
    for m in dup:
        del seen[m]
    return seen


def _tf_W(x, signed):
    a = _tf_array.array('h' if signed else 'H')
    a.frombytes(x)
    return a


def _tf_adapt(o, s, t):
    """o, s : zone d'origine / Stage du fichier de la base ; t : même zone chez le client."""
    if o == t:
        return s, "identique"
    signed = any(v >= 0xF000 for v in _tf_W(o, False)) or any(v >= 0xF000 for v in _tf_W(s, False))
    O, S, T = _tf_W(o, signed), _tf_W(s, signed), _tf_W(t, signed)
    idx = [i for i in range(len(O)) if O[i] != S[i]]
    if not idx:
        return None, "rien"
    dO = sum(abs(T[i] - O[i]) for i in idx)
    dS = sum(abs(T[i] - S[i]) for i in idx)
    if t == s or dS < dO * 0.5:
        return None, "deja"                       # le client a déjà des valeurs de Stage ici
    span = max(1, max(abs(v) for v in O))
    dev = sorted(abs(T[i] - O[i]) / max(abs(O[i]), span * 0.1) for i in idx)
    if dev[len(dev) // 2] > 0.25 or dev[-1] > 1.0:
        return None, "different"
    out = _tf_W(t, signed)
    lo, hi = (-32768, 32767) if signed else (0, 65535)
    for i in idx:
        if abs(O[i]) >= span * 0.1 and O[i] != 0 and (O[i] > 0) == (T[i] > 0):
            v = int(round(T[i] * S[i] / float(O[i])))
        else:
            v = T[i] + (S[i] - O[i])
        out[i] = max(lo, min(hi, v))
    return out.tobytes(), "proportion"


def _tf_locate(A, As, a, b, R=0x1000, need=2):
    K = TF_K
    i = _tf_bisect.bisect_left(As, a)
    L, Rr = [], []
    j = i - 1
    while j >= 0 and As[j] >= a - R and len(L) < need:
        if As[j] + K <= a:
            L.append(A[j][1] - A[j][0])
        j -= 1
    j = _tf_bisect.bisect_left(As, b)
    while j < len(As) and As[j] <= b + R and len(Rr) < need:
        Rr.append(A[j][1] - A[j][0])
        j += 1
    if L and Rr and L[0] == Rr[0] and (len(set(L)) == 1 or len(set(Rr)) == 1):
        return a + L[0]
    if len(L) >= need and len(set(L)) == 1 and not Rr:
        return a + L[0]
    if len(Rr) >= need and len(set(Rr)) == 1 and not L:
        return a + Rr[0]
    return None


def _tf_cands(A, As, a, b, R=0x1000, n=3):
    i = _tf_bisect.bisect_left(As, a)
    c = []
    for j in range(i - 1, max(-1, i - 1 - n), -1):
        if As[j] >= a - R:
            c.append(A[j][1] - A[j][0])
    j = _tf_bisect.bisect_left(As, b)
    for jj in range(j, min(len(As), j + n)):
        if As[jj] <= b + R:
            c.append(A[jj][1] - A[jj][0])
    return list(dict.fromkeys(c))


def tf_transfer(ob, sb, c, T):
    """Applique le Stage (ob -> sb) au fichier c. Renvoie (résultat, journal)."""
    Z = tf_zones(ob, sb)
    if not Z:
        return bytes(c), []
    lo, hi = max(0, Z[0][0] - 0x2000), min(len(ob), Z[-1][1] + 0x2000)
    S = tf_kmers(ob, lo, hi)
    A = sorted((s, T[m]) for m, s in S.items() if m in T)
    As = [s for s, _ in A]
    r = bytearray(c)
    log = []
    for a, b in Z:
        p = _tf_locate(A, As, a, b)
        new, how = None, "non retrouvee"
        if p is not None and 0 <= p and p + (b - a) <= len(c):
            new, how = _tf_adapt(ob[a:b], sb[a:b], bytes(c[p:p + b - a]))
        else:
            ok = []
            for d in _tf_cands(A, As, a, b):
                q = a + d
                if q < 0 or q + (b - a) > len(c):
                    continue
                nw, hw = _tf_adapt(ob[a:b], sb[a:b], bytes(c[q:q + b - a]))
                if hw == "deja":
                    ok.append((2, q, None, hw))
                elif nw is not None:
                    ok.append((0 if hw == "identique" else 1, q, nw, hw))
            ok.sort(key=lambda x: x[0])
            if ok and (len(ok) == 1 or ok[0][0] < ok[1][0]):
                _, p, new, how = ok[0]
            else:
                p, how = None, ("ambigue" if ok else "non retrouvee")
        if new is None:
            log.append((a, b, p if how == "deja" else None, how))
            continue
        r[p:p + b - a] = new
        log.append((a, b, p, how))
    return bytes(r), log


def tf_score(T, ob, sb):
    """Part des zones du Stage de la base dont le voisinage existe tel quel chez le client."""
    K = TF_K
    Z = tf_zones(ob, sb)
    hit = 0
    for a, b in Z:
        ks = [ob[i:i + K] for i in range(max(0, a - 48), a - K + 1, 2)] + \
             [ob[i:i + K] for i in range(b, min(len(ob) - K, b + 48), 2)]
        hit += any(k in T for k in ks)
    return hit / float(max(1, len(Z)))


def tf_generate(c, cands, progress=None):
    """c : fichier du client ; cands : liste (nom, lecture) de la même famille, où lecture() renvoie
    (original, stage) — les fichiers sont lus un par un pour ne pas tout garder en mémoire.
    Renvoie (résultat ou None, rapport)."""
    c = bytes(c)
    T = tf_kmers(c, 0, len(c))
    sc = []
    for i, (name, load) in enumerate(cands):
        if progress:
            progress("tri", i + 1, len(cands))
        try:
            ob, sb = load()
        except Exception:
            continue
        if ob == c:
            continue
        if sb == c:
            return None, {"error": "SÉCURITÉ : ce fichier est déjà le Stage d'un fichier de la base (%s). "
                                   "Opération bloquée (pas d'empilage)." % name}
        sc.append((tf_score(T, ob, sb), name, load))
    sc.sort(key=lambda x: -x[0])
    good = [x for x in sc if x[0] >= TF_MIN_SCORE]
    if len(good) < TF_MIN_GOOD:
        return None, {"error": "Pas assez de fichiers proches de ce logiciel dans la base (%d trouvé(s), %d nécessaires) : "
                               "transfert refusé par sécurité." % (len(good), TF_MIN_GOOD)}
    used = good[:TF_SOURCES]
    n = len(c) // 2
    C = _tf_W(c[:2 * n], False)
    prop = {}
    found = tuned = total = 0
    for k, (s, name, load) in enumerate(used):
        if progress:
            progress("transfert", k + 1, len(used))
        ob, sb = load()
        r, log = tf_transfer(ob, sb, c, T)
        R = _tf_W(r[:2 * n], False)
        for a, e, p, how in log:
            total += 1
            if how == "deja":
                tuned += 1
            if p is None or how == "deja":
                continue
            found += 1
            for i in range(p // 2, (p + e - a) // 2):
                if R[i] != C[i]:
                    prop.setdefault(i, []).append(R[i])
    if found + tuned and tuned / float(found + tuned) > TF_MAX_TUNED:
        return None, {"error": "SÉCURITÉ : ce fichier semble déjà reprogrammé (%d %% des cartes retrouvées ont déjà "
                               "des valeurs de Stage). Opération bloquée (pas d'empilage)."
                               % round(100.0 * tuned / (found + tuned))}
    out = _tf_array.array('H', C)
    need = max(2, TF_FRAC * len(used))
    words = 0
    for i, v in prop.items():
        if len(v) < need:
            continue
        hi = [x >= 0x8000 for x in v] + [C[i] >= 0x8000]
        if any(hi) and not all(hi) and len(set(v)) > 1:
            continue                                   # signe ambigu : on ne touche pas
        up = any(x > C[i] for x in v)
        dn = any(x < C[i] for x in v)
        if up and dn:
            continue                                   # les fichiers ne sont pas d'accord : on ne touche pas
        v = sorted(v)
        out[i] = v[(len(v) - 1) // 2]
        words += 1
    res = out.tobytes() + c[2 * n:]
    if words < 50:
        return None, {"error": "Trop peu de valeurs retrouvées avec certitude (%d) : transfert refusé par sécurité." % words}
    return res, {"sources": len(used), "best": round(used[0][0] * 100), "words": words,
                 "tuned_pct": round(100.0 * tuned / max(1, found + tuned), 1),
                 "found": found, "total": total, "names": [x[1] for x in used[:5]]}


def _exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

LOGOS_EMBED = {"bmw": "data:image/png;base64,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"}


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
        self.result_adapte = False
        self.gen_prog = None    # avancement du transfert {"phase","n","t"}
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
        self.result, self.result_stage, self.result_adapte = None, None, False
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

    # ---------- transfert vers un logiciel absent de la base ----------
    def _client_family(self):
        """Famille du fichier injecté, lue dans son contenu (jamais dans son nom)."""
        if not self.cur:
            return None
        if "fam" not in self.cur:
            d, ids = self.cur["data"], self.cur["ids"]
            hw = [x for x in ids if re.fullmatch(r"02[68]1[0-9]{6}", x)]
            sie = [x for x in ids if x.startswith("5WK9")]
            try:
                f, how = family("", len(d), content_tokens(d), hw, sie)
            except Exception as e:
                _log("famille du fichier client : %s" % e)
                f = None
            self.cur["fam"] = f
        return self.cur["fam"]

    def _tf_groups(self, brand, fam):
        """Groupes de la base de cette famille qui ont un Original et un Stage1 de même taille."""
        out = []
        for gk, g in self.groups.get(brand, {}).items():
            if self.labels.get(brand, {}).get(gk) == fam and "Stage1" in self._usable_stages(g):
                out.append(gk)
        return sorted(out)

    def _adapte_result(self, brand, fam):
        n = len(self._tf_groups(brand, fam))
        m = {"brand": brand, "gkey": None, "ecu": fam, "status": "adapte", "how": "transfert", "alt": 0,
             "file_stage": None, "stages": ["Stage1"], "ref": None, "n": n}
        self.cur_match = m
        return m

    def _adapte_possible(self, brand, fam):
        return fam in TF_FAMILIES and brand in self.ready and len(self._tf_groups(brand, fam)) >= TF_MIN_GOOD

    @safe
    def gen_status(self):
        return self.gen_prog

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
        # 2 bis) logiciel absent de la base, mais famille connue et transférable (ex. EDC17C06)
        fam = self._client_family()
        if fam in TF_FAMILIES:
            for b in sorted(self.ready):
                if self._adapte_possible(b, fam):
                    return self._adapte_result(b, fam)
        # 3) analyse pas encore finie : on passe en priorité les marques qui ont des fichiers de cette taille
        def prio(b):
            gs = self.groups.get(b, {})
            same = [g for g in gs.values() if "Original" in g and g["Original"][2] == size]
            named = bool(ids) and any(ids & ids_in_name(os.path.basename(g["Original"][0])) for g in same)
            return (0 if named else 1, -len(same), b)
        waiting = [b for b in self._brands() if b not in self.ready and b not in self.failed
                   and (fam in TF_FAMILIES or
                        any("Original" in g and g["Original"][2] == size for g in self.groups.get(b, {}).values()))]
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
        fam = self._client_family()
        adapt_ok = ecu in TF_FAMILIES and fam in (None, ecu) and self._adapte_possible(brand, ecu)
        if not cands:
            if adapt_ok:
                return self._adapte_result(brand, ecu)
            self.cur_match = None
            if fam and fam != ecu:
                return {"stages": [], "status": "famille", "fam": fam}
            return {"stages": [], "status": "inconnu"}
        cands.sort(key=lambda x: (-x[0], -x[1], x[2]))
        exact, sc, gk = cands[0]
        if not exact and sc == 0:
            if adapt_ok:
                return self._adapte_result(brand, ecu)      # aucun numéro en commun : transfert par repères
            if fam and fam != ecu:
                self.cur_match = None
                return {"stages": [], "status": "famille", "fam": fam}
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
        if m.get("status") == "adapte":
            return self._generate_adapte(m["brand"], m["ecu"], stage)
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
        if mism and self._adapte_possible(m["brand"], self.labels.get(m["brand"], {}).get(m["gkey"])) \
                and self._client_family() in (None, self.labels.get(m["brand"], {}).get(m["gkey"])):
            # mêmes numéros mais cartographies différentes : transfert par repères au lieu de la copie stricte
            fam = self.labels[m["brand"]][m["gkey"]]
            self._adapte_result(m["brand"], fam)
            return self._generate_adapte(m["brand"], fam, stage)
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
        self.result_adapte = False
        return {"ok": True, "stage": stage, "changed": len(delta), "pct": round(pct, 3), "checksum": cks,
                "rows": [], "chunks": (len(self.result) + CHUNK - 1) // CHUNK,
                "modified_crc": "%08X" % (zlib.crc32(self.result) & 0xFFFFFFFF),
                "ref": os.path.basename(g[stage][0])}

    def _generate_adapte(self, brand, fam, stage):
        """Stage pour un logiciel absent de la base : transfert par repères depuis les fichiers de la même famille."""
        if stage != "Stage1":
            return {"error": "Pour un logiciel absent de la base, seul le Stage 1 est disponible "
                             "(pas assez de %s de cette famille dans la base pour une valeur fiable)." % stage.replace("Stage", "Stage ")}
        gks = self._tf_groups(brand, fam)
        gs = self.groups[brand]

        def loader(gk):
            def load():
                return read_full(gs[gk]["Original"][0]), read_full(gs[gk]["Stage1"][0])
            return load

        def prog(phase, n, t):
            self.gen_prog = {"phase": phase, "n": n, "t": t}

        cands = [(os.path.basename(gs[gk]["Original"][0]), loader(gk)) for gk in gks]
        self.gen_prog = {"phase": "tri", "n": 0, "t": len(cands)}
        try:
            res, rep = tf_generate(self.cur["data"], cands, prog)
        finally:
            self.gen_prog = None
        if res is None:
            _log("transfert %s refusé : %s" % (fam, rep.get("error")))
            return {"error": rep.get("error", "Transfert impossible.")}
        if len(res) != self.cur["size"]:
            return {"error": "Erreur interne : taille du résultat différente du fichier injecté. Opération annulée."}
        d0 = self.cur["data"]
        changed = 0
        for a in range(0, len(res), 4096):
            if res[a:a + 4096] != d0[a:a + 4096]:
                changed += sum(1 for i in range(a, min(a + 4096, len(res))) if res[i] != d0[i])
        self.result = res
        self.result_stage = stage
        self.result_adapte = True
        _log("transfert %s : %d valeurs, %d fichiers de la base, %d octets modifiés" % (fam, rep["words"], rep["sources"], changed))
        return {"ok": True, "stage": stage, "changed": changed, "pct": round(changed * 100.0 / len(res), 3),
                "checksum": {"ok": False, "txt": "Stage 1 adapté à un logiciel absent de la base : CHECKSUM À CORRIGER avant écriture"},
                "rows": [], "chunks": (len(res) + CHUNK - 1) // CHUNK,
                "modified_crc": "%08X" % (zlib.crc32(res) & 0xFFFFFFFF),
                "ref": "%d fichiers %s de la base" % (rep["sources"], fam),
                "adapte": True, "report": rep}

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
        default = "%s_HEXANIVO_%s%s.bin" % (os.path.splitext(self.cur["name"])[0][:80], self.result_stage or "modifie",
                                             "_ADAPTE_CHECKSUM_A_CORRIGER" if self.result_adapte else "")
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
.stg.off{filter:grayscale(1) brightness(.55);opacity:.55;cursor:not-allowed;box-shadow:none!important}
.stg.off:hover{filter:grayscale(1) brightness(.55)}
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
    <g id="swL"><path d="M-300,786 C-120,795 -20,806 66,820 C150,834 230,852 300,870 C380,890 450,906 520,920 L520,941 L-300,941 Z" fill="url(#gband)"/>
      <g filter="url(#glow)" fill="none" stroke-width="2.2" stroke-linecap="round">
        <path d="M-300,786 C-120,795 -20,806 66,820 C150,834 230,852 300,870 C380,890 450,906 520,920" stroke="url(#gtl)"/>
        <path d="M30,846 C90,851 150,857 210,868 C260,877 310,888 360,898" stroke="url(#gol)"/></g></g>
    <g id="swR"><path d="M1150,925 C1240,895 1330,866 1422,843 C1520,818 1600,797 1662,785 C1760,770 1880,760 2000,754 L2000,941 L1150,941 Z" fill="url(#gband)"/>
      <g filter="url(#glow)" fill="none" stroke-width="2.2" stroke-linecap="round">
        <path d="M1150,925 C1240,895 1330,866 1422,843 C1520,818 1600,797 1662,785 C1760,770 1880,760 2000,754" stroke="url(#gtr)"/>
        <path d="M1360,898 C1400,888 1430,880 1452,874 C1500,862 1540,852 1572,848 C1620,840 1660,834 1700,830 C1800,820 1900,815 2000,812" stroke="url(#gor)"/></g></g>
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
  <div class="hdiv zLB" style="left:25px;top:658px;width:264px"></div>
  <div class="btnm zLB" style="left:22px;top:682px;width:270px;height:74px" onclick="saveFile()"></div>
  <!-- center -->
  <div id="pillbox" onclick="pillClick()"></div>
  <div id="tbl">
    <div id="thead"></div>
    <div id="rows"><div id="hint">Importez un fichier ORI / BIN pour afficher la cartographie</div></div>
    <div id="sepA"></div><div id="sepB"></div><div id="sepBglow"></div>
    <canvas id="mm" width="12" height="526" style="display:none"></canvas><div id="mmT" style="display:none"></div>
  </div>
  <div id="jdiv" class="hdiv zJ" style="left:340px;top:584px;width:995px"></div>
  <div id="vdiv" class="zJ"></div>
  <div id="barT" class="zJ"></div><div id="barF" class="zJ"></div>
  <!-- right -->
  <div class="hdiv zR" style="left:1385px;top:195px;width:260px"></div>
  <div class="hdiv zR" style="left:1385px;top:279px;width:260px"></div>
  <div class="hdiv zR" style="left:1385px;top:351px;width:260px"></div>
  <div class="hdiv zR" style="left:1385px;top:424px;width:260px"></div>
  <div class="hdiv zR" style="left:1385px;top:525px;width:260px"></div>
  <div class="btnm zR" style="left:1382px;top:559px;width:269px;height:82px" onclick="cksInfo()"></div>
  <!-- generate -->
  <div id="genglow" class="zG"></div>
  <div id="gen" class="zG" onclick="generate()"></div>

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
    <path id="hdiag" d="M1470,0 L1377,101" stroke="#2c3335" stroke-width="1.2"/>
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
      <g id="ga1" transform="translate(0,362)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG1)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#7cf96a" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#5bea58" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#5bea58"/></g>
      <g id="ga2" transform="translate(0,438)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG2)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#ff9a40" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#ff8424" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#ff8424"/></g>
      <g id="ga3" transform="translate(0,512.5)"><path d="M51.6,24.6 A21.2,21.2 0 1 1 93.4,24.6" stroke="url(#gG3)" stroke-width="3.6"/><path d="M58.5,9.6 l2.2,2 M65.6,4.6 l1,2.7 M86.5,9.6 l-2.2,2 M79.4,4.6 l-1,2.7" stroke="#ff5050" stroke-width="1.6" opacity=".85"/><path d="M72.5,22.6 L83.6,10.6" stroke="#ff3036" stroke-width="3.2"/><circle cx="72.5" cy="22.6" r="2.9" fill="#ff3036"/></g>
    </g>
    <!-- stage checks -->
    <g id="chk1" class="chk on"><circle cx="266" cy="375.5" r="13.7" fill="url(#gChk)"/><path d="M259.6,375.6 L264.2,380.2 L272.6,371.2" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <g id="chk2" class="chk"><circle cx="266" cy="451" r="13.7" fill="url(#gChk)"/><path d="M259.6,451.1 L264.2,455.7 L272.6,446.7" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <g id="chk3" class="chk"><circle cx="266" cy="526" r="13.7" fill="url(#gChk)"/><path d="M259.6,526.1 L264.2,530.7 L272.6,521.7" fill="none" stroke="#0a2610" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <!-- floppy -->
    <g id="gLB" fill="none" stroke="#f4f6f6" stroke-width="2.6" stroke-linejoin="round">
      <path d="M53,702.3 H77.2 L83.7,708.8 V734 Q83.7,736.7 81,736.7 H53 Q50.3,736.7 50.3,734 V705 Q50.3,702.3 53,702.3 Z"/>
      <path d="M57.6,702.3 V710.6 Q57.6,712 59,712 H72.6 Q74,712 74,710.6 V702.3"/>
      <path d="M69.4,705.2 V708.6" stroke-width="2.2"/>
      <path d="M57,736.7 V723.6 Q57,722 58.6,722 H75.4 Q77,722 77,723.6 V736.7"/>
    </g>
    <!-- HEX badge -->
    <g filter="url(#ig)"><polygon points="367,135.6 389.6,148.2 389.6,169.8 367,182.4 344.4,169.8 344.4,148.2" fill="rgba(46,233,154,.06)" stroke="#2ee99a" stroke-width="2.6" stroke-linejoin="round"/>
      <text x="367.2" y="165.2" text-anchor="middle" font-family="SS3" font-weight="700" font-size="17.5" fill="#35eca2">HEX</text></g>
    <!-- pill icon -->
    <g id="gP">
      <g id="pi_run"><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#1d5a40" stroke-width="3.2"/><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#3be596" stroke-width="3.2" stroke-dasharray="46.6 15.6" stroke-linecap="round" transform="rotate(-30 1130.6 158.2)"><animateTransform attributeName="transform" type="rotate" from="-30 1130.6 158.2" to="330 1130.6 158.2" dur="1.1s" repeatCount="indefinite"/></circle></g>
      <g id="pi_done" style="display:none"><circle cx="1130.6" cy="158.2" r="10.6" fill="#2fd17e"/><path d="M1125.4,158.3 L1129.2,162 L1136,154.8" fill="none" stroke="#0a2a17" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></g>
      <g id="pi_idle" style="display:none"><circle cx="1130.6" cy="158.2" r="9.9" fill="none" stroke="#3a8a69" stroke-width="3"/></g>
    </g>
    <g id="gJ"><!-- journal doc -->
    <g fill="none" stroke="#2eebb0" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round">
      <path d="M355.2,553.4 H368.6 L375,559.8 V577.2 Q375,578.6 373.6,578.6 H355.2 Q353.8,578.6 353.8,577.2 V554.8 Q353.8,553.4 355.2,553.4 Z"/>
      <path d="M368.6,553.4 V558.4 Q368.6,559.8 370,559.8 H375"/><path d="M358,567.2 H370.6 M358,572.4 H370.6"/>
    </g>
    <!-- steps -->
    <g id="si1" class="st done" transform="translate(367.5,605)"></g>
    <g id="si2" class="st done" transform="translate(367.5,637.6)"></g>
    <g id="si3" class="st run" transform="translate(368,671.5)"></g>
    <g id="si4" class="st pend" transform="translate(367.5,703.6)"></g></g>
    <g id="gR"><!-- info icon -->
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
    </g><!-- gear -->
    <g id="gG">
    <g fill="none" stroke="#fd8123" stroke-width="2.6" stroke-linejoin="round" id="gearIcon"></g>
    <circle cx="600.5" cy="816.5" r="5.4" fill="none" stroke="#fd8123" stroke-width="2.6"/></g>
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
const LAY={dx:0,dy:0,pct:0};
function fit(){
  const W=innerWidth,H=innerHeight,s=Math.min(W/1672,H/941);
  LAY.dx=Math.max(0,W/s-1672); LAY.dy=Math.max(0,H/s-941);
  const cv=$('cv'); cv.style.zoom=s; cv.style.left='0px'; cv.style.width=(1672+LAY.dx)+'px'; cv.style.height=(941+LAY.dy)+'px';
  if(LAY.ready) applyLayout();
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
function step4(txt,warn){const t=$('t_st4'); t.textContent=txt||'Correction du checksum'; if(warn) t.style.color='#f5902f';}
function setBar(p){LAY.pct=p;$('barF').style.width=((450+LAY.dx)*p/100)+'px';$('barF').style.display=p>0?'block':'none';$('t_pct').textContent=Math.round(p)+' %';}
function setPill(st){ const run=(st==='run'||st==='load');
  $('pi_run').style.display=run?'':'none'; $('pi_done').style.display=st==='done'?'':'none'; $('pi_idle').style.display=(st==='idle'||st==='ready')?'':'none';
  $('t_pill').textContent={run:'Modification en cours...',load:'Lecture du fichier...',done:'Modification terminée',ready:'Prêt à générer',idle:'En attente...'}[st];
  $('t_pill').style.color= st==='idle'?'#7fbfa2':'#4ae39d'; $('pillbox').style.cursor= st==='done'?'pointer':'default';}
function setStat(txt,kind){const e=$('t_ok');e.textContent=txt;e.style.color={ok:'#45d653',warn:'#f5902f',bad:'#f0504a',neutral:'#ffffff'}[kind]||'#fff';
  e.style.fontWeight=(kind==='neutral')?400:700; e.style.fontSize=(kind==='neutral')?'18px':'20.6px';}
function midTrunc(s,n){return s.length<=n?s:s.slice(0,n-10)+'..'+s.slice(-8);}
function fmtSize(n){return n>=1048576?(n/1048576).toFixed(2)+' Mo':(n/1024).toFixed(0)+' Ko';}
/* ---------- visionneuse hexadécimale : fichier complet, défilement virtuel ---------- */
const ORI_C=i=>341.5+LAY.dx/4+1.2+(i-7.5)*25.63*Math.min(1.25,(441+LAY.dx/2)/441)+ORI_DX;
const MOD_C=i=>789+3*LAY.dx/4+4+(i-7.5)*26.4*Math.min(1.25,(452+LAY.dx/2)/452)+MOD_DX;
const RH=32.8; let VIS=8, NV=10;
const HX=Array.from({length:256},(_,i)=>i.toString(16).toUpperCase().padStart(2,'0'));
const V={ori:null,mod:null,mask:null,base:0,n:0,len:0,pos:0,sel:-1,reveal:Infinity,dim:true,zones:[],zi:-1,scan:false,head:false,nchg:0};
let pool=[], avail=null, curMatch=null;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function buildPool(){
  const box=$('rows'); box.querySelectorAll('.row,.selbox').forEach(e=>e.remove()); pool=[];
  const sb=document.createElement('div'); sb.className='selbox'; sb.id='selbox'; sb.style.display='none'; sb.style.width=(1013+LAY.dx)+'px'; box.appendChild(sb);
  for(let k=0;k<NV;k++){
    const r=document.createElement('div'); r.className='row'; r.style.display='none'; r.style.width=(1015+LAY.dx)+'px';
    let h='<div class="ad"></div>';
    for(let j=0;j<16;j++) h+='<div class="b" style="left:'+(ORI_C(j)-13).toFixed(2)+'px"></div>';
    for(let j=0;j<16;j++) h+='<div class="bx" style="left:'+(MOD_C(j)-12.25).toFixed(2)+'px;top:'+(3.5-ROW_DY)+'px;display:none"></div>';
    for(let j=0;j<16;j++) h+='<div class="b m" style="left:'+(MOD_C(j)-13).toFixed(2)+'px"></div>';
    r.innerHTML=h; box.appendChild(r);
    const c=[...r.children];
    pool.push({el:r,ad:c[0],o:c.slice(1,17),bx:c.slice(17,33),m:c.slice(33,49)});
  }
}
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
function MMH(){return 263+LAY.dy;}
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
  const h=Math.max(12,VIS/V.n*MMH()), y=(V.pos/Math.max(1,maxPos()))*(MMH()-h);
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
  if(e.key==='F11'){e.preventDefault(); const a=A(); if(a) try{a.win_full();}catch(err){} return;}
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
/* ---------- mise en page : remplit tout l'écran (le canevas s'étire, rien n'est déformé) ---------- */
function T(id,x,y){const e=$(id); if(e) e.style.translate=x+'px '+y+'px';}
function applyLayout(){
  const dx=LAY.dx, dy=LAY.dy;
  $('winctl').style.left=(1505+dx)+'px'; $('hdiag').setAttribute('transform','translate('+dx+',0)');
  $('pl').style.height=(648+dy)+'px';
  document.querySelectorAll('.zLB').forEach(e=>e.style.translate='0px '+dy+'px');
  T('t_sav1',0,dy); T('t_sav2',0,dy); $('gLB').setAttribute('transform','translate(0,'+dy+')');
  $('ph').style.width=(1029+dx)+'px'; $('ph').style.height=(401+dy)+'px';
  $('tbl').style.width=(1017+dx)+'px'; $('tbl').style.height=(317+dy)+'px'; $('rows').style.height=(267+dy)+'px';
  $('pillbox').style.translate=dx+'px 0px'; T('t_pill',dx,0); $('gP').setAttribute('transform','translate('+dx+',0)');
  $('sepB').style.left=(561.5+dx/2)+'px'; $('sepBglow').style.left=(558+dx/2)+'px';
  const mm=$('mm'); mm.style.left=(1005+dx)+'px'; mm.style.height=MMH()+'px'; mm.height=Math.round(MMH()*2); $('mmT').style.left=(1003.5+dx)+'px';
  T('t_hori',dx/4,0); centerHmod();
  $('pj').style.width=(1029+dx)+'px'; $('pj').style.translate='0px '+dy+'px';
  document.querySelectorAll('.zJ').forEach(e=>e.style.translate='0px '+dy+'px');
  $('jdiv').style.width=(995+dx)+'px'; $('barT').style.width=(450+dx)+'px';
  ['t_jt','t_st1','t_st2','t_st3','t_st4','t_prog'].forEach(i=>T(i,0,dy)); T('t_pct',dx,dy);
  $('gJ').setAttribute('transform','translate(0,'+dy+')');
  $('pr').style.translate=dx+'px 0px'; $('pr').style.height=(603+dy)+'px';
  document.querySelectorAll('.zR').forEach(e=>e.style.translate=dx+'px 0px');
  ['t_info','t_k1','t_v1','t_k2','t_v2','t_k3','t_v3','t_k4','t_ok','t_c1','t_c2'].forEach(i=>T(i,dx,0));
  $('gR').setAttribute('transform','translate('+dx+',0)');
  document.querySelectorAll('.zG').forEach(e=>e.style.translate=(dx/2)+'px '+dy+'px'); T('t_gen',dx/2,dy);
  $('gG').setAttribute('transform','translate('+(dx/2)+','+dy+')');
  $('swoosh').style.translate='0px '+dy+'px'; $('swR').setAttribute('transform','translate('+dx+',0)');
  $('toast').style.left=(836+dx/2)+'px'; $('toast').style.top=(890+dy)+'px';
  VIS=Math.max(8,Math.floor((267+dy)/RH)); NV=VIS+2; buildPool(); setBar(LAY.pct||0); drawMM(); draw();
}
/* ---------- stages disponibles selon la base ---------- */
function setAvail(list){
  avail=list;
  [1,2,3].forEach(i=>{
    const on=!list||list.includes('Stage'+i);
    $('b_s'+i).classList.toggle('off',!on); $('t_s'+i).style.opacity=on?1:.4; $('ga'+i).style.opacity=on?1:.3;
  });
  if(list&&list.length&&!list.includes('Stage'+stage)) pick(parseInt(list[0].slice(5)));
  if(list&&!list.length) [1,2,3].forEach(i=>$('chk'+i).classList.remove('on'));
  else if(list) $('chk'+stage).classList.add('on');
}
function pick(n){
  if(avail&&!avail.includes('Stage'+n)){toast('Stage '+n+' : non disponible dans la base pour ce calculateur.');return;}
  stage=n;[1,2,3].forEach(i=>$('chk'+i).classList.toggle('on',i===n));
  $('t_hmod').textContent='Fichier modifié (STAGE '+n+')'; centerHmod();
  $('t_st3').textContent='Application du Stage '+n+'...';
  if(mode==='real'&&(generated||V.mod)&&!busy){ generated=false; resetMod(); [2,3,4].forEach(i=>setStep(i,'pend')); setBar(V.n?15:0); setPill(V.n?'ready':'idle'); $('t_v3').textContent=V.crcOri||'—'; }
}
function centerHmod(){const e=$('t_hmod');const w=e.getBoundingClientRect().width/(parseFloat($('cv').style.zoom)||1);e.style.left=(1125.5+3*LAY.dx/4-w/2)+'px';}
function brandLogo(b){
  const box=$('blogoBox');
  if(!b){box.innerHTML='';return;}
  box.innerHTML='<div style="height:26px;min-width:44px;padding:0 6px;border:2px solid #f2f4f4;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;color:#f2f4f4">'+b.slice(0,3).toUpperCase()+'</div>';
}
async function logoFor(b){const box=$('blogoBox'); if(api&&b){try{const d=await api.get_logo(b); if(d&&!d.error){box.innerHTML='<img src="'+d+'" style="max-width:76px;max-height:32px;object-fit:contain">';return;}}catch(e){}} brandLogo(b);}
function fillSelect(sel,items,ph){sel.innerHTML='<option value="">'+ph+'</option>'+items.map(x=>'<option>'+x+'</option>').join('');}
function showBrand(b){$('t_brand').textContent=b||'Choisir une marque'; $('t_brand').style.color=b?'#fff':'#8b9894'; $('t_brand').style.transform=b?'':'translateX(-85px)'; logoFor(b);}
function showEcu(v){$('t_ecu').textContent=v||'Choisir un calculateur'; $('t_ecu').style.color=v?'#fff':'#8b9894';}
/* Analyse d'une marque choisie dans le menu : n'utilise JAMAIS le verrou « busy »
   (l'import et la génération restent toujours disponibles pendant l'analyse). */
let brandReq=0;
async function indexBrand(b,req){
  const a=A(); if(!a||!b) return true;
  let st=await a.index_brand(b); if(!st||st.error||st.done) return true;
  while(st&&!st.error&&!st.done){
    if(req!==brandReq) return false;                       // une autre marque a été choisie entre-temps
    if(!busy&&!imported){ setPill('load'); $('t_pill').textContent=st.total?('Analyse '+b+' '+st.n+'/'+st.total):('Analyse '+b+'…'); }
    await sleep(300); st=await a.index_brand(b);
  }
  if(!busy) setPill(imported?'ready':'idle');
  if(st&&st.error) toast(st.error);
  return req===brandReq;
}
$('selBrand').onchange=async e=>{
  const b=e.target.value; if(e.target.blur) e.target.blur(); showBrand(b); showEcu('');
  const req=++brandReq;
  fillSelect($('selEcu'),[],'—');
  if(!api||!b) return;
  if(!(await indexBrand(b,req))) return;
  let ec=[]; try{ec=await api.get_ecus(b);}catch(err){toast('Erreur : '+err);} if(ec&&ec.error){toast(ec.error);ec=[];}
  if(req!==brandReq) return;                               // réponse périmée : on n'écrase pas la liste de la marque affichée
  fillSelect($('selEcu'),ec,'—');
  if(imported&&!busy&&(!curMatch||curMatch.brand!==b)){ const m=await api.identify(); if(req===brandReq&&m&&m.brand===b) await applyMatch(m,false); else if(!curMatch) setAvail([]); }
};
$('selEcu').onchange=async e=>{
  const v=e.target.value; if(e.target.blur) e.target.blur(); showEcu(v);
  if(!api||!imported||!v) return;
  const m=await api.match($('selBrand').value,v);
  if(m&&m.stages&&m.stages.length) await applyMatch(m,false);
  else { curMatch=null; setAvail([]); setStat('Non trouvé','warn');
    toast(m&&m.status==='ambigu'?'Plusieurs calculateurs '+v+' possibles et aucun numéro dans le fichier : impossible de choisir automatiquement.':m&&m.status==='famille'?'Ce fichier contient un '+m.fam+', pas un '+v+' : choix refusé.':'Aucun calculateur '+v+' de la base ne correspond à ce fichier (taille / numéros).'); }
};
async function applyMatch(m,announce=true){
  curMatch=(m&&m.brand)?m:null;
  if(!m||m.error){ if(m&&m.error) toast(m.error); setAvail([]); return; }
  if(m.brand){
    if(![...$('selBrand').options].some(o=>o.value===m.brand)) $('selBrand').insertAdjacentHTML('beforeend','<option>'+m.brand+'</option>');
    $('selBrand').value=m.brand; showBrand(m.brand);
    let ec=[]; try{ec=await api.get_ecus(m.brand);}catch(err){}
    fillSelect($('selEcu'),(ec&&!ec.error)?ec:[],'—'); $('selEcu').value=m.ecu; showEcu(m.ecu);
  }
  const st=m.stages||[];
  setAvail(st);
  const lst=st.map(s=>s.replace('Stage','Stage ')).join(', ');
  if(m.status==='stock'){ setStat('OK','ok'); if(announce) toast('Reconnu : '+m.brand+' · '+m.ecu+' — identique à l’original de la base. Disponible : '+(lst||'aucun stage')+(m.alt?' ('+m.alt+' autre(s) version(s) du même original dans la base)':'')); }
  else if(m.status==='stage'){ setStat('Déjà modifié','warn'); setAvail([]); setPill('idle'); $('t_pill').textContent='Fichier déjà modifié'; $('t_pill').style.color='#f5902f'; toast('Ce fichier est déjà le '+m.file_stage.replace('Stage','Stage ')+' de la base ('+m.brand+' · '+m.ecu+') : modification bloquée.'); }
  else if(m.status==='adapte'){ setStat('Adapté','neutral'); toast('Reconnu par son contenu : '+m.brand+' · '+m.ecu+' — logiciel absent de la base. Stage 1 adapté disponible : les cartographies seront retrouvées dans ton fichier à partir de '+m.n+' fichiers '+m.ecu+' de la base. Checksum à corriger après génération.'); }
  else if(m.status==='variante'){ setStat('Variante','neutral'); if(announce) toast('Reconnu par ses numéros : '+m.brand+' · '+m.ecu+' — fichier différent de l’original (VIN/immo…). Disponible : '+(lst||'aucun stage')); }
  else { setStat('Non reconnu','warn'); setAvail([]); setPill('idle'); $('t_pill').textContent='Non reconnu'; $('t_pill').style.color='#f5902f'; toast('Calculateur non reconnu automatiquement — choisissez la marque puis le modèle.'); }
}
async function identifyFlow(){
  const a=A(); let m=await a.identify(), told=false;
  while(m&&m.pending){
    if(!told){ toast('Première analyse de ta base en cours : le fichier sera reconnu automatiquement dès que sa marque sera analysée.'); told=true; }
    setPill('load'); $('t_pill').textContent='Identification '+m.done+'/'+m.total;
    await sleep(700); m=await a.identify();
  }
  setPill('ready');
  await applyMatch(m,true);
}
function idleUI(){
  showBrand(''); showEcu(''); ['v1','v2','v3'].forEach(k=>$('t_'+k).textContent='—'); setStat('—','neutral');
  V.ori=null;V.n=0;V.len=0;resetMod(); [1,2,3,4].forEach(i=>setStep(i,'pend')); step4(); setBar(0); setPill('idle'); setAvail(null); pick(1);
}
/* ---------- API (exe) ---------- */
function A(){ if(api) return api; if(window.pywebview&&window.pywebview.api) api=window.pywebview.api; return api; }
function win(c){const a=A(); if(!a) return; try{({min:()=>a.win_min(),max:()=>a.win_max(),close:()=>a.win_close()})[c]();}catch(e){}}
async function chooseBase(){const a=A(); if(!a||busy) return; let st; try{st=await a.choose_base();}catch(e){toast('Erreur : '+e);return;}
  if(st.error){toast(st.error);return;} brands=st.brands||[]; fillSelect($('selBrand'),brands,'—'); toast(st.base?('Base : '+st.base+' — '+brands.length+' marques'):'Aucun dossier choisi');
  if(brands.length){ try{ await a.index_all(); }catch(e){} pollIndex(); }}
let opening=false;
async function importFile(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour importer un fichier.');return;}
  if(busy){toast(V.scan?'Génération en cours : patientez quelques secondes.':'Lecture du fichier en cours : patientez.');return;}
  if(opening) return;
  opening=true; toast('Ouverture de l’explorateur de fichiers…');
  let r; try{ r=await a.import_file(); }catch(e){ opening=false; toast('Import impossible : '+(e&&e.message?e.message:e)); return; }
  opening=false;
  if(!r){ toast('Aucun fichier choisi.'); return; } if(r.error){toast(r.error);return;}
  busy=true; imported=true; generated=false; curMatch=null; resetMod();
  $('t_v1').textContent=midTrunc(r.name,26); $('t_v1').title=r.name;
  $('t_v2').textContent=fmtSize(r.size); $('t_v3').textContent=r.checksum; V.crcOri=r.checksum;
  [1,2,3,4].forEach(i=>setStep(i,'pend')); step4(); setStep(1,'run'); setPill('load'); setStat('…','neutral');
  try{ V.ori=await loadBuf(a,'ori',r.chunks,r.size,2,15); }
  catch(e){ busy=false; imported=false; setStep(1,'pend'); setPill('idle'); setBar(0); toast('Lecture impossible : '+e.message); return; }
  V.len=r.size; V.n=Math.ceil(r.size/16); V.base=0; V.pos=0; drawMM(); draw();
  setStep(1,'done'); setBar(15); setAvail([]);
  busy=false; setPill('ready');
  try{ await identifyFlow(); }catch(e){ toast('Identification impossible : '+e); }
  setPill('ready');
}
async function generate(){
  const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour générer.');return;}
  if(busy) return;
  const b=$('selBrand').value,e=$('selEcu').value;
  if(!imported||!V.ori){toast('Importez d’abord un fichier ORI / BIN.');return;}
  if(avail&&!avail.length){toast(curMatch&&curMatch.status==='stage'?'Fichier déjà modifié : génération bloquée.':'Aucun stage disponible pour ce fichier dans la base.');return;}
  if(!b||!e){toast('Choisissez la marque et le calculateur.');return;}
  busy=true; generated=false; resetMod(); setPill('run'); [1,2,3,4].forEach(i=>setStep(i,'pend')); step4();
  setStep(1,'done'); setStep(2,'run'); setBar(25);
  const adapt=curMatch&&curMatch.status==='adapte';
  if(adapt) toast('Recherche des cartographies dans ton fichier à partir des fichiers '+e+' de la base…');
  let gp=setInterval(async()=>{ try{ const g=await a.gen_status(); if(g&&g.t){ $('t_pill').textContent=(g.phase==='tri'?'Comparaison ':'Transfert ')+g.n+'/'+g.t; setBar(Math.round((g.phase==='tri'?25:30)+5*g.n/g.t)); } }catch(err){} },400);
  let r; try{ r=await a.generate(b,e,'Stage'+stage); }catch(err){ r={error:String(err)}; }
  clearInterval(gp);
  if(r.error){busy=false; setStep(2,'pend'); setPill('ready'); setBar(15); setStat('Bloqué','bad'); toast('⚠ '+r.error); return;}
  setStep(2,'done'); setStep(3,'run'); setBar(35);
  try{ V.mod=await loadBuf(a,'mod',r.chunks,V.len,35,45); }
  catch(err){ busy=false; V.mod=null; setStep(3,'pend'); setPill('ready'); toast('Lecture du résultat impossible : '+err.message); return; }
  computeMask(); V.dim=false; drawMM();
  await runScan();
  setStep(3,'done'); setStep(4,'run'); setBar(96); await sleep(260);
  if(r.checksum&&r.checksum.ok) setStep(4,'done'); else { setStep(4,'pend'); step4(r.adapte?'Checksum non corrigé : à corriger':'Checksum non corrigé : à vérifier',true); }
  setBar(100);
  $('t_v3').textContent=r.modified_crc||'—';
  if(r.checksum&&r.checksum.ok) setStat('OK','ok'); else setStat(r.adapte?'Checksum à corriger':'Checksum à vérifier','warn');
  generated=true; busy=false; setPill('done'); goZone(0);
  if(r.adapte&&r.report) toast('Stage 1 adapté : '+r.report.words+' valeurs modifiées ('+V.nchg+' octets, '+V.zones.length+' zone(s)), retrouvées à l’aide de '+r.report.sources+' fichiers de la base. ⚠ CHECKSUM À CORRIGER avant écriture dans le calculateur.');
  else toast(V.nchg+' octets modifiés dans '+V.zones.length+' zone(s) — '+(r.checksum?r.checksum.txt:'')+'. Molette pour parcourir, clic sur « Zone » ou flèches ← → pour changer de zone.');
}
async function saveFile(){const a=A(); if(!a){toast('Aperçu : lancez HEXANIVO.exe pour sauvegarder.');return;}
  if(V.scan){stopScan(); await sleep(350);}
  if(!generated){toast(imported?'Générez d’abord la cartographie.':'Importez un fichier puis générez la cartographie.');return;}
  let r; try{ r=await a.save(); }catch(e){toast('Sauvegarde impossible : '+e);return;}
  if(!r) return; if(r.error){toast(r.error);return;}
  toast((r.fallback?'Fenêtre d’enregistrement indisponible — fichier enregistré à côté de l’original : ':'Fichier enregistré : ')+r.path+(r.ok?'  ✓ vérifié':'  ⚠ vérification échouée'));}
function cksInfo(){toast('Checksum vérifié à chaque génération : conservé si le fichier est identique à l’original de la base, signalé sinon. Pour un Stage 1 adapté (logiciel absent de la base), le checksum doit être corrigé avec ton outil avant écriture.');}
function pillClick(){ if(V.zones.length&&!V.scan) goZone((V.zi+1)%V.zones.length); }
let IX=null;
async function pollIndex(){
  const a=A(); if(!a) return;
  while(true){
    let st; try{ st=await a.index_status(); }catch(e){ return; }
    if(!st||st.error) return;
    IX=st;
    if(!busy&&!imported){ setPill(st.all_done?'idle':'load');
      $('t_pill').textContent= st.all_done?('Base prête : '+st.total+' marques'):('Analyse base '+st.done+'/'+st.total); }
    if(st.all_done) return;
    await sleep(800);
  }
}
async function realBoot(){
  api=window.pywebview.api; idleUI();
  let st; try{ st=await api.state(); }catch(e){ toast('Erreur de démarrage : '+e); return; }
  if(st.error){toast(st.error);return;}
  brands=(st&&st.brands)||[]; fillSelect($('selBrand'),brands,'—');
  if(!brands.length){ toast('Base DIAG2PRO introuvable — clique sur le logo HEXANIVO pour indiquer son dossier.'); $('t_pill').textContent='Base introuvable'; return; }
  try{ await api.index_all(); }catch(e){}
  pollIndex();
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
  fillSelect($('selBrand'),['Audi'],'—'); $('selBrand').value='Audi'; showBrand('Audi');
  fillSelect($('selEcu'),['Bosch MED17.1.62'],'—'); $('selEcu').value='Bosch MED17.1.62'; showEcu('Bosch MED17.1.62');
  const n=DEMO_ROWS.length; V.ori=new Uint8Array(n*16); V.mod=new Uint8Array(n*16); V.mask=new Uint8Array(n*16);
  DEMO_ROWS.forEach((r,i)=>{ const o=r[0].split(' '),m=r[1].split(' ');
    for(let j=0;j<16;j++){V.ori[i*16+j]=parseInt(o[j],16);V.mod[i*16+j]=parseInt(m[j],16);} r[2].forEach(j=>V.mask[i*16+j]=1); });
  V.base=0x3A0; V.len=n*16; V.n=n; V.pos=0; V.sel=3; V.dim=false; V.reveal=Infinity; drawMM(); draw();
  setStep(1,'done');setStep(2,'done');setStep(3,'run');setStep(4,'pend'); setBar(72); setPill('run'); setStat('OK','ok'); pick(1);
}
LAY.ready=true; applyLayout();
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
        win = webview.create_window("HEXANIVO", frameless=True, easy_drag=False, **kw)
    except TypeError:
        win = webview.create_window("HEXANIVO", **kw)

    def _plein_ecran():
        for d in (0.05, 0.7):
            time.sleep(d)
            api.fill_screen()

    try:
        win.events.shown += lambda: threading.Thread(target=_plein_ecran, daemon=True).start()
    except Exception:
        pass
    webview.start()
