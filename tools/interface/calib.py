# -*- coding: utf-8 -*-
"""Rend hexanivo.html à 1672x941 (mode aperçu = contenu de la maquette), mesure l'encre
de chaque texte dans la maquette et dans le rendu, affiche les écarts ; --apply met à jour pos.json."""
import os, sys, json
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/opt/pw-browsers"
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
MOCK = "/home/claude/mk/mock.png"

def render(path_html, out_png, w=1672, h=941):
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": w, "height": h})
        pg.goto("file://" + path_html)
        pg.wait_for_timeout(1200)
        pg.screenshot(path=out_png)
        b.close()

def ink(img, box, mode):
    x0, y0, x1, y1 = box
    s = img[y0:y1, x0:x1].astype(int)
    lum = s.mean(2); sat = s.max(2) - s.min(2)
    R, G, B = s[:, :, 0], s[:, :, 1], s[:, :, 2]
    if mode == "w":   m = (lum > 140) & (sat < 70)
    elif mode == "g": m = (G > R + 40) & (G > 110)
    elif mode == "lime": m = (G > R + 30) & (G > 120) & (R > 30)
    else:             m = (lum > 120) & (sat < 50)
    ys, xs = np.nonzero(m)
    if len(xs) == 0: return None
    return (x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1)

# id, boîte de recherche, mode
ITEMS = [
 ("logo", (128, 20, 400, 70), "logo"),
 ("lab1", (495, 6, 720, 37), "w"), ("lab2", (940, 6, 1250, 37), "w"),
 ("brand", (600, 46, 700, 82), "w"), ("ecu", (1012, 46, 1260, 82), "w"),
 ("imp1", (100, 168, 285, 196), "w"), ("imp2", (100, 196, 285, 224), "w"),
 ("prep", (28, 280, 250, 314), "w"),
 ("s1", (110, 352, 240, 398), "w"), ("s2", (110, 428, 240, 474), "w"), ("s3", (110, 505, 240, 548), "w"),
 ("sav1", (100, 694, 290, 721), "w"), ("sav2", (100, 721, 290, 745), "w"),
 ("title", (405, 136, 1010, 180), "w"), ("pill", (1150, 145, 1328, 172), "g"),
 ("hadr", (340, 205, 440, 238), "w"), ("hori", (560, 205, 780, 238), "w"), ("hmod", (980, 205, 1260, 238), "w"),
 ("jt", (390, 548, 650, 580), "w"),
 ("st1", (395, 588, 640, 618), "w"), ("st2", (395, 621, 640, 651), "w"), ("st3", (395, 654, 640, 686), "g"), ("st4", (395, 687, 640, 717), "w"),
 ("prog", (800, 612, 1030, 642), "w"), ("pct", (1270, 640, 1345, 676), "g"),
 ("info", (1432, 143, 1655, 180), "w"),
 ("k1", (1436, 214, 1500, 238), "w"), ("v1", (1436, 240, 1652, 265), "w"),
 ("k2", (1436, 288, 1520, 312), "w"), ("v2", (1436, 314, 1530, 338), "w"),
 ("k3", (1436, 360, 1560, 384), "w"), ("v3", (1436, 386, 1560, 410), "w"),
 ("k4", (1436, 435, 1530, 458), "w"), ("ok", (1445, 462, 1495, 488), "lime"),
 ("c1", (1460, 572, 1645, 598), "w"), ("c2", (1460, 598, 1645, 627), "w"),
 ("gen", (640, 790, 1110, 840), "w"),
 ("a0", (340, 250, 442, 277), "w"), ("a7", (340, 481, 442, 506), "w"),
 ("hexrow", (460, 250, 885, 275), "w"),   # ORI ligne 0
 ("hexmod", (905, 480, 1340, 504), "w"),  # MOD ligne 7 (sans cases vertes)
]

def main():
    apply = "--apply" in sys.argv
    html = os.path.join(HERE, "hexanivo.html"); png = os.path.join(HERE, "render.png")
    render(html, png)
    A = np.asarray(Image.open(MOCK).convert("RGB")); Bm = np.asarray(Image.open(png).convert("RGB"))
    corr = json.load(open(os.path.join(HERE, "pos.json")))
    worst = 0
    print(f"{'id':7s} {'maquette (x0,y0,x1,y1)':26s} {'rendu':26s}   dx   dy   dw")
    for i, box, mode in ITEMS:
        a = ink(A, box, mode); b = ink(Bm, box, mode)
        if a is None or b is None:
            print(f"{i:7s} manquant (maquette={a}, rendu={b})"); continue
        dx, dy, dw = int(a[0] - b[0]), int(a[1] - b[1]), int((a[2] - a[0]) - (b[2] - b[0]))
        worst = max(worst, abs(dx), abs(dy))
        print(f"{i:7s} {str(a):26s} {str(b):26s} {dx:4d} {dy:4d} {dw:4d}")
        if apply and i not in ("hmod", "a0", "a7"):
            c = corr.get(i, [0, 0])
            if i == "hexmod":
                corr[i] = [c[0] + dx, 0]
            else:
                corr[i] = [c[0] + dx, c[1] + dy]
            if i == "logo":
                sx = corr.get("logo_sx", 1.2); bw = b[2] - b[0]
                corr["logo_sx"] = round(float(sx * (a[2] - a[0]) / bw), 4)
    print("écart max:", worst)
    if apply:
        json.dump(corr, open(os.path.join(HERE, "pos.json"), "w"), indent=1)
        print("pos.json mis à jour")

if __name__ == "__main__":
    main()
