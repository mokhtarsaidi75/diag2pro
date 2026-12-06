# -*- coding: utf-8 -*-
"""
DIAG2PRO - Nettoyeur de base ECU
Déplace (jamais ne supprime) les fichiers à problème / à vérifier d'une base
Original / Stage 1 / 2 / 3 vers un dossier de quarantaine, avec aperçu et journal.
100% local. Rien n'est envoyé sur Internet.
"""
import os, hashlib, shutil, csv, threading, queue, collections, datetime
import tkinter as tk
from tkinter import filedialog, messagebox, ttk, scrolledtext

QUAR = "_A_VERIFIER_DIAG2PRO"
REAL_STAGES = ("Stage1", "Stage2", "Stage3")

def stage_of(name):
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    low = name.lower()
    if "original" in ext: return "Original"
    if "stage1" in ext: return "Stage1"
    if "stage2" in ext: return "Stage2"
    if "stage3" in ext: return "Stage3"
    if "mappack" in ext or "mappack" in low: return "Mappack"
    return None

def group_key(name):
    no_ext = name.rsplit(".", 1)[0] if "." in name else name
    parts = no_ext.split("_")
    if len(parts) > 1 and all(c in "0123456789abcdefABCDEF" for c in parts[-1]) and 3 <= len(parts[-1]) <= 5:
        parts = parts[:-1]
    return "_".join(parts)

def sha(path, limit=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b: break
            h.update(b)
    return h.hexdigest()

def diff_ratio(a, b):
    """Ratio approximatif d'octets différents (échantillonné)."""
    sa, sb = os.path.getsize(a), os.path.getsize(b)
    if sa != sb: return 1.0
    step = max(1, sa // 20000)
    diff = tot = 0
    with open(a, "rb") as fa, open(b, "rb") as fb:
        da, db = fa.read(), fb.read()
    for i in range(0, sa, step):
        tot += 1
        if da[i] != db[i]: diff += 1
    return diff / tot if tot else 0.0

def useful_ratio(path):
    with open(path, "rb") as f:
        d = f.read()
    if not d: return 0.0
    step = max(1, len(d) // 20000)
    n = c = 0
    for i in range(0, len(d), step):
        c += 1
        if d[i] not in (0, 0xFF): n += 1
    return n / c if c else 0.0


class Cleaner:
    def __init__(self, root):
        self.root = root
        self.base = None
        self.plan = []          # (abspath, relpath, reason_folder, detail)
        self.q = queue.Queue()
        root.title("DIAG2PRO — Nettoyeur de base ECU")
        root.geometry("820x600")
        root.configure(bg="#0f1016")

        top = tk.Frame(root, bg="#0f1016"); top.pack(fill="x", padx=16, pady=12)
        tk.Label(top, text="DIAG2PRO — Nettoyeur de base", fg="#ffffff", bg="#0f1016",
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Label(root, text="Déplace (ne supprime jamais) les fichiers à problème / à vérifier vers une quarantaine. 100% local.",
                 fg="#9aa0b2", bg="#0f1016", font=("Segoe UI", 9)).pack(anchor="w", padx=16)

        bar = tk.Frame(root, bg="#0f1016"); bar.pack(fill="x", padx=16, pady=10)
        self.b_choose = tk.Button(bar, text="1. Choisir le dossier de la base", command=self.choose,
                                  bg="#e23b3b", fg="white", relief="flat", font=("Segoe UI", 10, "bold"),
                                  padx=14, pady=8, cursor="hand2")
        self.b_choose.pack(side="left")
        self.deep = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="Vérifier aussi le contenu (plus long, recommandé)", variable=self.deep,
                       bg="#0f1016", fg="#c7ccda", selectcolor="#1b1e29", activebackground="#0f1016",
                       activeforeground="#fff", font=("Segoe UI", 9)).pack(side="left", padx=12)

        self.b_move = tk.Button(root, text="2. Déplacer vers la quarantaine", command=self.confirm_move,
                                bg="#2b2f3a", fg="#8b90a0", relief="flat", font=("Segoe UI", 10, "bold"),
                                padx=14, pady=8, state="disabled")
        self.b_move.pack(anchor="w", padx=16)

        self.pb = ttk.Progressbar(root, mode="determinate"); self.pb.pack(fill="x", padx=16, pady=(10, 4))
        self.status = tk.Label(root, text="Sélectionne ton dossier de base pour commencer.",
                               fg="#9aa0b2", bg="#0f1016", font=("Segoe UI", 9)); self.status.pack(anchor="w", padx=16)

        self.log = scrolledtext.ScrolledText(root, bg="#0b0c12", fg="#d7dbe6", relief="flat",
                                             font=("Consolas", 9), height=22)
        self.log.pack(fill="both", expand=True, padx=16, pady=12)
        self.root.after(100, self.poll)

    def say(self, t): self.q.put(t)

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple):
                    kind = item[0]
                    if kind == "status": self.status.config(text=item[1])
                    elif kind == "pb": self.pb["value"] = item[1]; self.pb["maximum"] = item[2]
                    elif kind == "done_scan": self.after_scan()
                    elif kind == "done_move": self.after_move(item[1])
                else:
                    self.log.insert("end", item + "\n"); self.log.see("end")
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def choose(self):
        d = filedialog.askdirectory(title="Choisir le dossier de la base")
        if not d: return
        self.base = d
        self.b_choose.config(state="disabled")
        self.b_move.config(state="disabled", bg="#2b2f3a", fg="#8b90a0")
        self.log.delete("1.0", "end")
        threading.Thread(target=self.scan, daemon=True).start()

    # ---------- SCAN + PLAN ----------
    def scan(self):
        base = self.base
        self.say("Dossier : " + base)
        self.say("Lecture des fichiers…")
        allfiles = []
        for dirpath, dirs, files in os.walk(base):
            if QUAR in dirpath.split(os.sep):   # ne jamais re-traiter la quarantaine
                continue
            dirs[:] = [d for d in dirs if d != QUAR]
            for fn in files:
                full = os.path.join(dirpath, fn)
                try: size = os.path.getsize(full)
                except OSError: continue
                allfiles.append((full, fn, size))
        self.say("%d fichiers trouvés." % len(allfiles))

        groups = collections.defaultdict(list)
        for full, fn, size in allfiles:
            brand = os.path.basename(os.path.dirname(full))
            st = stage_of(fn)
            key = brand + " ▸ " + group_key(fn)
            groups[key].append({"full": full, "name": fn, "size": size, "stage": st,
                                "rel": os.path.relpath(full, base)})

        self.say("%d calculateurs (groupes). Construction du plan…" % len(groups))
        plan = []
        moved = set()
        gl = list(groups.values())
        total = len(gl)
        deep = self.deep.get()
        for idx, files in enumerate(gl):
            if idx % 50 == 0:
                self.q.put(("pb", idx, total))
                self.q.put(("status", "Analyse : %d / %d groupes…" % (idx, total)))

            def add(f, folder, detail):
                if f["full"] in moved: return
                moved.add(f["full"])
                plan.append((f["full"], f["rel"], folder, detail))

            unknown = [f for f in files if f["stage"] is None]
            known = [f for f in files if f["stage"] in ("Original",) + REAL_STAGES]
            originals = [f for f in known if f["stage"] == "Original"]
            stages = [f for f in known if f["stage"] in REAL_STAGES]

            for f in unknown:
                add(f, "NON_RECONNU", "Nom non reconnu")

            # tailles incohérentes : on déplace les intrus (taille != taille majoritaire)
            if known:
                sizes = collections.Counter(f["size"] for f in known)
                ref_size = sizes.most_common(1)[0][0]
                for f in known:
                    if f["size"] != ref_size:
                        add(f, "PROBLEMES", "Taille %dKo ≠ groupe (%dKo)" % (f["size"]//1024, ref_size//1024))
            else:
                ref_size = None

            stages = [f for f in stages if f["full"] not in moved]
            originals = [f for f in originals if f["full"] not in moved]

            # stage sans original
            if stages and not originals:
                for f in stages:
                    add(f, "PROBLEMES", "Stage sans fichier original")

            # doublons : garder une copie par type de stage, déplacer les autres
            bystage = collections.defaultdict(list)
            for f in stages:
                if f["full"] not in moved: bystage[f["stage"]].append(f)
            for stg, lst in bystage.items():
                if len(lst) > 1:
                    for f in lst[1:]:
                        add(f, "DOUBLONS", "Doublon de %s (copie en trop)" % stg)

            # contrôle du contenu
            if deep and originals:
                orig = originals[0]
                try:
                    if useful_ratio(orig["full"]) < 0.02:
                        add(orig, "PROBLEMES", "Original quasi vide / corrompu")
                    else:
                        oh = sha(orig["full"])
                        for f in stages:
                            if f["full"] in moved: continue
                            if f["size"] != orig["size"]: continue
                            if sha(f["full"]) == oh:
                                add(f, "PROBLEMES", "%s identique à l'original (aucune modif)" % f["stage"])
                            else:
                                r = diff_ratio(orig["full"], f["full"])
                                if r > 0.40:
                                    add(f, "PROBLEMES", "%s diffère de %d%% (probablement pas le même fichier)"
                                        % (f["stage"], round(r*100)))
                except OSError:
                    pass

            # original seul (aucun stage du tout dans le groupe)
            remaining_stages = [f for f in files if f["stage"] in REAL_STAGES and f["full"] not in moved]
            if originals and not any(f["stage"] in REAL_STAGES for f in files):
                for f in originals:
                    if f["full"] not in moved:
                        add(f, "ORIGINAL_SEUL", "Original seul (aucun stage)")

        self.plan = plan
        self.q.put(("pb", total, total))
        cats = collections.Counter(p[2] for p in plan)
        self.say("")
        self.say("===== APERÇU (rien n'a été déplacé) =====")
        self.say("Fichiers à déplacer : %d" % len(plan))
        for c in ("PROBLEMES", "DOUBLONS", "ORIGINAL_SEUL", "NON_RECONNU"):
            self.say("   %-14s : %d" % (c, cats.get(c, 0)))
        self.say("")
        self.say("Exemples :")
        for p in plan[:15]:
            self.say("   [%s] %s  —  %s" % (p[2], os.path.basename(p[0]), p[3]))
        if len(plan) > 15:
            self.say("   … et %d autres." % (len(plan) - 15))
        self.q.put(("done_scan",))

    def after_scan(self):
        n = len(self.plan)
        if n:
            self.b_move.config(state="normal", bg="#e23b3b", fg="white",
                               text="2. Déplacer %d fichiers vers la quarantaine" % n)
            self.status.config(text="Aperçu prêt. Vérifie ci-dessus, puis clique pour déplacer. Rien n'est supprimé.")
        else:
            self.status.config(text="Aucun fichier à déplacer — ta base est propre ✓")
        self.b_choose.config(state="normal")

    # ---------- MOVE ----------
    def confirm_move(self):
        n = len(self.plan)
        if not n: return
        if not messagebox.askyesno("Confirmer",
            "Déplacer %d fichiers vers :\n%s\n\nRien n'est supprimé — les fichiers sont seulement déplacés "
            "(réversible). Un journal sera créé. Continuer ?" % (n, os.path.join(self.base, QUAR))):
            return
        self.b_move.config(state="disabled", bg="#2b2f3a", fg="#8b90a0")
        self.b_choose.config(state="disabled")
        threading.Thread(target=self.do_move, daemon=True).start()

    def do_move(self):
        base = self.base
        qroot = os.path.join(base, QUAR)
        log_rows = []
        ok = err = 0
        total = len(self.plan)
        for i, (full, rel, folder, detail) in enumerate(self.plan):
            if i % 25 == 0:
                self.q.put(("pb", i, total))
                self.q.put(("status", "Déplacement : %d / %d…" % (i, total)))
            dest = os.path.join(qroot, folder, rel)
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                d = dest
                k = 2
                while os.path.exists(d):
                    root_, ext_ = os.path.splitext(dest)
                    d = "%s__%d%s" % (root_, k, ext_); k += 1
                shutil.move(full, d)
                log_rows.append([folder, rel, os.path.relpath(d, base), str(os.path.getsize(d) if os.path.exists(d) else ""), detail])
                ok += 1
            except Exception as e:
                log_rows.append([folder, rel, "ERREUR", "", detail + " | " + str(e)])
                err += 1
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        logpath = os.path.join(qroot, "journal_nettoyage_%s.csv" % stamp)
        try:
            os.makedirs(qroot, exist_ok=True)
            with open(logpath, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["motif", "fichier_origine", "destination", "taille_octets", "detail"])
                w.writerows(log_rows)
        except Exception:
            logpath = "(journal non écrit)"
        self.q.put(("pb", total, total))
        self.q.put(("done_move", (ok, err, logpath)))

    def after_move(self, res):
        ok, err, logpath = res
        self.say("")
        self.say("===== TERMINÉ =====")
        self.say("Déplacés : %d   |   Erreurs : %d" % (ok, err))
        self.say("Quarantaine : " + os.path.join(self.base, QUAR))
        self.say("Journal : " + logpath)
        self.status.config(text="Terminé. Ta base est nettoyée ; les fichiers déplacés sont dans %s (réversible)." % QUAR)
        self.b_choose.config(state="normal")
        messagebox.showinfo("Terminé",
            "Nettoyage terminé.\n\nDéplacés : %d\nErreurs : %d\n\nLes fichiers sont dans le dossier %s "
            "(rien n'est supprimé). Le journal liste tout." % (ok, err, QUAR))


if __name__ == "__main__":
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", 1.2)
    except Exception:
        pass
    Cleaner(root)
    root.mainloop()
