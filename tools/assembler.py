# -*- coding: utf-8 -*-
"""Assemble ecu_performance.py = moteur (backend_head.py) + logos intégrés + interface (hexanivo.html) + lancement.
Usage : python tools/assembler.py <chemin hexanivo.html>
Le logo BMW déjà intégré dans ecu_performance.py est conservé tel quel."""
import os, re, sys, ast

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
html_path = sys.argv[1]
head = open(os.path.join(ROOT, "backend_head.py"), encoding="utf-8").read()
old = open(os.path.join(ROOT, "ecu_performance.py"), encoding="utf-8").read()
html = open(html_path, encoding="utf-8").read()

assert '"""' not in html, "l'interface contient des triples guillemets"
logos = re.search(r"^LOGOS_EMBED = \{.*\}$", old, re.M)
assert logos and '"bmw"' in logos.group(0), "logo BMW introuvable dans l'ancien fichier"
assert head.count("LOGOS_EMBED = {}") == 1
head = head.replace(re.search(r"^LOGOS_EMBED = \{\}.*$", head, re.M).group(0), logos.group(0))
main = old[old.index('if __name__ == "__main__":'):]
out = head.rstrip("\n") + "\n\n" + 'HTML = r"""' + html + '"""\n\n' + main
ast.parse(out)
open(os.path.join(ROOT, "ecu_performance.py"), "w", encoding="utf-8").write(out)
print("ecu_performance.py assemblé :", len(out), "caractères")
