# -*- coding: utf-8 -*-
"""Nom de famille des calculateurs BMW (EDC16C35, MSD80, Motronic M1.3...) — jamais un numéro hardware.

Ordre de décision, du plus sûr au moins sûr :
 1. ce que le fichier dit de lui-même (descripteur Bosch « /1/EDC17_C06/ », « REGEMSD80 » chez Siemens...) ;
 2. le numéro hardware Bosch (0261... / 0281...) ou Siemens (5WK9...) d'après les tables vérifiées ;
 3. les numéros de logiciel connus (MS42 « 0110C6 », MS43 « 430056 »...) ;
 4. le nom de famille écrit dans le nom du fichier de la base ;
 5. le véhicule (M3, M5...) quand rien d'autre n'existe.
Si rien ne permet de conclure : None (le calculateur n'apparaît pas sous un faux nom).
"""
import re, collections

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
