# -*- coding: utf-8 -*-
"""Génère hexanivo.html : canevas 1672x941 aux coordonnées de la maquette HEXANIVO.
Les textes sont placés par leur encre (mesurée sur la maquette) ; pos.json contient
les corrections issues du calage automatique (calib.py)."""
import base64, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
b64 = lambda p: base64.b64encode(open(os.path.join(HERE, p), "rb").read()).decode()
corr = json.load(open(os.path.join(HERE, "pos.json"))) if os.path.exists(os.path.join(HERE, "pos.json")) else {}

W = "#ffffff"
GRN_T = "#4ae39d"   # texte vert (pastille)
# id, texte démo, taille, graisse, couleur, encre x, encre y, classes/style en plus
TEXTS = [
 ("lab1", "Marque du véhicule", 20.1, 400, "#e9ebeb", 506, 13, ""),
 ("lab2", "Modèle du calculateur ECU", 20.4, 400, "#e9ebeb", 950, 13, ""),
 ("brand", "Audi", 25.5, 400, W, 608, 52, "max-width:240px;overflow:hidden;text-overflow:ellipsis"),
 ("ecu", "Bosch MED17.1.62", 26.4, 400, W, 1024, 53, "max-width:290px;overflow:hidden;text-overflow:ellipsis"),
 ("imp1", "Importer un fichier", 20.5, 500, W, 110, 174, ""),
 ("imp2", "(ORI / BIN)", 21.5, 500, W, 110, 198, ""),
 ("prep", "Type de préparation", 23.1, 600, W, 34, 287, ""),
 ("s1", "Stage 1", 23.9, 600, W, 122, 365, ""),
 ("s2", "Stage 2", 23.9, 600, W, 122, 441, ""),
 ("s3", "Stage 3", 23.9, 600, W, 122, 517, ""),
 ("sav1", "Sauvegarder le fichier", 18.8, 500, W, 108, 700, ""),
 ("sav2", "modifié", 18.8, 500, W, 108, 723, ""),
 ("title", "Cartographie (Hexadécimal) — Modification en direct", 26.0, 500, W, 416, 144, ""),
 ("pill", "Modification en cours...", 17.0, 500, GRN_T, 1155, 150, ""),
 ("hadr", "Adresse", 20.2, 500, W, 355, 213, ""),
 ("hori", "Fichier d’origine (ORI)", 20.4, 500, W, 575, 213, ""),
 ("hmod", "Fichier modifié (STAGE 1)", 20.5, 500, W, 1016, 215, ""),
 ("jt", "Journal des modifications", 22.0, 600, W, 397, 554, ""),
 ("st1", "Lecture du fichier d’origine", 19.4, 400, W, 402, 594, ""),
 ("st2", "Analyse de la cartographie", 19.4, 400, W, 402, 627, ""),
 ("st3", "Application du Stage 1...", 20.5, 600, "#2bd283", 403, 660, ""),
 ("st4", "Correction du checksum", 19.4, 400, W, 403, 693, ""),
 ("prog", "Progression de l’opération", 19.4, 400, W, 810, 619, ""),
 ("pct", "72 %", 24.0, 500, "#2fd68a", 1284, 649, ""),
 ("info", "Informations fichier", 24.0, 600, W, 1442, 150, ""),
 ("k1", "Nom :", 19.4, 400, W, 1442, 219, ""),
 ("v1", "Audi_MED17.1.62_ORI..bin", 18.0, 400, W, 1441, 243, "max-width:212px;overflow:hidden;text-overflow:ellipsis"),
 ("k2", "Taille :", 19.4, 400, W, 1444, 293, ""),
 ("v2", "2.00 Mo", 21.5, 400, W, 1446, 319, ""),
 ("k3", "Checksum :", 19.4, 400, W, 1450, 365, ""),
 ("v3", "A1B4C3D7", 21.5, 400, W, 1451, 391, ""),
 ("k4", "Statut :", 19.4, 400, W, 1452, 440, ""),
 ("ok", "OK", 20.6, 700, "#45d653", 1453, 467, "max-width:200px;overflow:hidden;text-overflow:ellipsis"),
 ("c1", "Correction checksum", 18.8, 600, W, 1466, 578, ""),
 ("c2", "automatique", 19.4, 600, W, 1467, 602, ""),
 ("gen", "GÉNÉRER LA CARTOGRAPHIE", 36.5, 600, W, 652, 801, ""),
]
CAP = 0.152   # (asc+desc normalisés) : haut des capitales = top + 0.152*taille
def tdiv(i, txt, fs, wt, col, x, y, extra):
    dx, dy = corr.get(i, [0, 0])
    left = x - 0.05 * fs + dx
    top = y - CAP * fs + dy
    return (f'<div id="t_{i}" class="t" style="left:{left:.1f}px;top:{top:.1f}px;font-size:{fs}px;'
            f'font-weight:{wt};color:{col};{extra}">{txt}</div>')
texts_html = "\n".join(tdiv(*t) for t in TEXTS)
lg = corr.get("logo", [0, 0])
hx = corr.get("hexrow", [0, 0])
hm = corr.get("hexmod", [0, 0])

tpl = open(os.path.join(HERE, "tpl.html"), encoding="utf-8").read()
out = (tpl.replace("{{FONT_SS3}}", b64("ss3.woff")).replace("{{FONT_LOGO}}", b64("logo.woff"))
          .replace("{{TEXTS}}", texts_html)
          .replace("{{LOGO_LEFT}}", f"{136 - 2 + lg[0]:.1f}").replace("{{LOGO_TOP}}", f"{32 - 0.1585*37.1 + lg[1]:.1f}")
          .replace("{{LOGO_SX}}", f"{corr.get('logo_sx', 1.2):.4f}").replace("{{ROW_DY}}", f"{hx[1]:.1f}").replace("{{ORI_DX}}", f"{hx[0]:.1f}").replace("{{MOD_DX}}", f"{hm[0]:.1f}"))
open(os.path.join(HERE, "hexanivo.html"), "w", encoding="utf-8").write(out)
print("hexanivo.html", len(out))
