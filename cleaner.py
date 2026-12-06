# -*- coding: utf-8 -*-
"""
DIAG2PRO - Nettoyeur de base ECU (v2)
Déplace (jamais ne supprime) les fichiers à problème / doublons / noms non reconnus
vers une quarantaine, avec aperçu et journal. Laisse les "original seul" en place.
Bouton Restaurer pour remettre la quarantaine dans la base.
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

def sha(path):
    h = hashlib.sha256()
    with open(long_path(path), "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b: break
            h.update(b)
    return h.hexdigest()

def diff_ratio(a, b):
    sa, sb = os.path.getsize(long_path(a)), os.path.getsize(long_path(b))
    if sa != sb: return 1.0
    step = max(1, sa // 20000)
    with open(long_path(a), "rb") as fa, open(long_path(b), "rb") as fb:
        da, db = fa.read(), fb.read()
    diff = tot = 0
    for i in range(0, sa, step):
        tot += 1
        if da[i] != db[i]: diff += 1
    return diff / tot if tot else 0.0

def useful_ratio(path):
    with open(long_path(path), "rb") as f:
        d = f.read()
    if not d: return 0.0
    step = max(1, len(d) // 20000)
    n = c = 0
    for i in range(0, len(d), step):
        c += 1
        if d[i] not in (0, 0xFF): n += 1
    return n / c if c else 0.0

def long_path(p):
    # Contourne la limite Windows de 260 caractères (MAX_PATH)
    if os.name == "nt":
        p = os.path.abspath(p)
        if not p.startswith("\\\\?\\"):
            p = ("\\\\?\\UNC\\" + p[2:]) if p.startswith("\\\\") else ("\\\\?\\" + p)
    return p

def unique_dest(dest):
    d, k = dest, 2
    while os.path.exists(long_path(d)):
        r, e = os.path.splitext(dest)
        d = "%s__%d%s" % (r, k, e); k += 1
    return d


class Cleaner:
    def __init__(self, root):
        self.root = root
        self.base = None
        self.plan = []
        self.kept_original_seul = 0
        self.q = queue.Queue()
        root.title("DIAG2PRO — Nettoyeur de base ECU (v2)")
        root.geometry("860x640")
        root.configure(bg="#0f1016")

        top = tk.Frame(root, bg="#0f1016"); top.pack(fill="x", padx=16, pady=12)
        tk.Label(top, text="DIAG2PRO — Nettoyeur de base", fg="#fff", bg="#0f1016",
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Label(root, text="Déplace (jamais ne supprime) les problèmes / doublons / noms non reconnus. Les « original seul » restent en place. 100% local.",
                 fg="#9aa0b2", bg="#0f1016", font=("Segoe UI", 9), wraplength=820, justify="left").pack(anchor="w", padx=16)

        bar = tk.Frame(root, bg="#0f1016"); bar.pack(fill="x", padx=16, pady=10)
        self.b_choose = tk.Button(bar, text="1. Choisir le dossier de la base", command=self.choose,
                                  bg="#e23b3b", fg="white", relief="flat", font=("Segoe UI", 10, "bold"),
                                  padx=14, pady=8, cursor="hand2")
        self.b_choose.pack(side="left")
        self.deep = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="Vérifier aussi le contenu (recommandé)", variable=self.deep,
                       bg="#0f1016", fg="#c7ccda", selectcolor="#1b1e29", activebackground="#0f1016",
                       activeforeground="#fff", font=("Segoe UI", 9)).pack(side="left", padx=12)
        self.b_restore = tk.Button(bar, text="♻ Restaurer la quarantaine", command=self.open_restore,
                                   bg="#2b2f3a", fg="#c7ccda", relief="flat", font=("Segoe UI", 10, "bold"),
                                   padx=12, pady=8, state="disabled", cursor="hand2")
        self.b_restore.pack(side="right")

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
                    k = item[0]
                    if k == "status": self.status.config(text=item[1])
                    elif k == "pb": self.pb["value"] = item[1]; self.pb["maximum"] = max(1, item[2])
                    elif k == "done_scan": self.after_scan()
                    elif k == "done_move": self.after_move(item[1])
                    elif k == "done_restore": self.after_restore(item[1])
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
        self.b_restore.config(state="normal" if os.path.isdir(os.path.join(d, QUAR)) else "disabled")
        threading.Thread(target=self.scan, daemon=True).start()

    # ---------- SCAN ----------
    def scan(self):
        base = self.base
        self.say("Dossier : " + base)
        self.say("Lecture des fichiers…")
        allfiles = []
        for dirpath, dirs, files in os.walk(base):
            if QUAR in dirpath.split(os.sep):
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
            groups[brand + " ▸ " + group_key(fn)].append(
                {"full": full, "name": fn, "size": size, "stage": stage_of(fn),
                 "rel": os.path.relpath(full, base)})
        self.say("%d calculateurs (groupes). Construction du plan…" % len(groups))

        plan, moved = [], set()
        kept_os = 0
        gl = list(groups.values())
        total = len(gl)
        deep = self.deep.get()
        for idx, files in enumerate(gl):
            if idx % 50 == 0:
                self.q.put(("pb", idx, total))
                self.q.put(("status", "Analyse : %d / %d groupes…" % (idx, total)))

            def add(f, folder, detail):
                if f["full"] in moved: return
                moved.add(f["full"]); plan.append((f["full"], f["rel"], folder, detail))

            unknown = [f for f in files if f["stage"] is None]
            known = [f for f in files if f["stage"] in ("Original",) + REAL_STAGES]
            originals = [f for f in known if f["stage"] == "Original"]
            stages = [f for f in known if f["stage"] in REAL_STAGES]

            for f in unknown:
                add(f, "NON_RECONNU", "Nom non reconnu")

            if known:
                sizes = collections.Counter(f["size"] for f in known)
                ref = sizes.most_common(1)[0][0]
                for f in known:
                    if f["size"] != ref:
                        add(f, "PROBLEMES", "Taille %dKo != groupe (%dKo)" % (f["size"]//1024, ref//1024))

            stages = [f for f in stages if f["full"] not in moved]
            originals = [f for f in originals if f["full"] not in moved]

            if stages and not originals:
                for f in stages:
                    add(f, "PROBLEMES", "Stage sans fichier original")

            bystage = collections.defaultdict(list)
            for f in stages:
                if f["full"] not in moved: bystage[f["stage"]].append(f)
            for stg, lst in bystage.items():
                if len(lst) > 1:
                    for f in lst[1:]:
                        add(f, "DOUBLONS", "Doublon de %s (copie en trop)" % stg)

            if deep and originals:
                orig = originals[0]
                try:
                    if useful_ratio(orig["full"]) < 0.02:
                        add(orig, "PROBLEMES", "Original quasi vide / corrompu")
                    else:
                        oh = sha(orig["full"])
                        for f in stages:
                            if f["full"] in moved or f["size"] != orig["size"]: continue
                            if sha(f["full"]) == oh:
                                add(f, "PROBLEMES", "%s identique a l'original (aucune modif)" % f["stage"])
                            else:
                                r = diff_ratio(orig["full"], f["full"])
                                if r > 0.40:
                                    add(f, "PROBLEMES", "%s differe de %d%% (probablement pas le meme fichier)"
                                        % (f["stage"], round(r*100)))
                except OSError:
                    pass

            # ORIGINAL SEUL : on NE DEPLACE PLUS (laissés en place), on compte juste
            if originals and not any(f["stage"] in REAL_STAGES for f in files):
                kept_os += len(originals)

        self.plan = plan
        self.kept_original_seul = kept_os
        self.q.put(("pb", total, total))
        cats = collections.Counter(p[2] for p in plan)
        self.say("")
        self.say("===== APERCU (rien n'a ete deplace) =====")
        self.say("Fichiers a deplacer : %d" % len(plan))
        for c in ("PROBLEMES", "DOUBLONS", "NON_RECONNU"):
            self.say("   %-12s : %d" % (c, cats.get(c, 0)))
        self.say("   %-12s : %d (laisses en place, non deplaces)" % ("ORIGINAL_SEUL", kept_os))
        self.say("")
        for p in plan[:15]:
            self.say("   [%s] %s  —  %s" % (p[2], os.path.basename(p[0]), p[3]))
        if len(plan) > 15:
            self.say("   … et %d autres." % (len(plan) - 15))
        self.q.put(("done_scan",))

    def after_scan(self):
        n = len(self.plan)
        if n:
            self.b_move.config(state="normal", bg="#e23b3b", fg="white",
                               text="2. Deplacer %d fichiers vers la quarantaine" % n)
            self.status.config(text="Apercu pret. Les « original seul » (%d) restent en place. Rien n'est supprime."
                               % self.kept_original_seul)
        else:
            self.status.config(text="Aucun fichier a deplacer — base propre (hors original seul, laisses en place).")
        self.b_choose.config(state="normal")

    # ---------- MOVE ----------
    def confirm_move(self):
        n = len(self.plan)
        if not n: return
        if not messagebox.askyesno("Confirmer",
            "Deplacer %d fichiers vers :\n%s\n\nRien n'est supprime (reversible). Un journal sera cree. Continuer ?"
            % (n, os.path.join(self.base, QUAR))):
            return
        self.b_move.config(state="disabled", bg="#2b2f3a", fg="#8b90a0")
        self.b_choose.config(state="disabled")
        threading.Thread(target=self.do_move, daemon=True).start()

    def do_move(self):
        base, qroot = self.base, os.path.join(self.base, QUAR)
        rows, ok, err = [], 0, 0
        total = len(self.plan)
        for i, (full, rel, folder, detail) in enumerate(self.plan):
            if i % 25 == 0:
                self.q.put(("pb", i, total)); self.q.put(("status", "Deplacement : %d / %d…" % (i, total)))
            dest = unique_dest(os.path.join(qroot, folder, rel))
            try:
                os.makedirs(long_path(os.path.dirname(dest)), exist_ok=True)
                shutil.move(long_path(full), long_path(dest))
                rows.append([folder, rel, os.path.relpath(dest, base), detail]); ok += 1
            except Exception as e:
                if err == 0: self.say("   ERREUR (exemple) : %s" % str(e))
                rows.append([folder, rel, "ERREUR", detail + " | " + str(e)]); err += 1
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        logpath = os.path.join(qroot, "journal_nettoyage_%s.csv" % stamp)
        try:
            os.makedirs(long_path(qroot), exist_ok=True)
            with open(long_path(logpath), "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["motif", "fichier_origine", "destination", "detail"]); w.writerows(rows)
        except Exception:
            logpath = "(journal non ecrit)"
        self.q.put(("pb", total, total)); self.q.put(("done_move", (ok, err, logpath)))

    def after_move(self, res):
        ok, err, logpath = res
        self.say(""); self.say("===== TERMINE ====="); self.say("Deplaces : %d | Erreurs : %d" % (ok, err))
        self.say("Quarantaine : " + os.path.join(self.base, QUAR)); self.say("Journal : " + logpath)
        self.status.config(text="Termine. Base nettoyee ; fichiers deplaces dans %s (reversible)." % QUAR)
        self.b_choose.config(state="normal")
        self.b_restore.config(state="normal")
        messagebox.showinfo("Termine", "Nettoyage termine.\n\nDeplaces : %d\nErreurs : %d\n\nTout est dans %s (rien supprime)."
                            % (ok, err, QUAR))

    # ---------- RESTORE ----------
    def open_restore(self):
        qroot = os.path.join(self.base, QUAR)
        if not os.path.isdir(qroot):
            messagebox.showinfo("Restaurer", "Aucune quarantaine trouvee dans ce dossier."); return
        cats = []
        for d in sorted(os.listdir(qroot)):
            p = os.path.join(qroot, d)
            if os.path.isdir(p):
                cnt = sum(len(fs) for _, _, fs in os.walk(p))
                if cnt: cats.append((d, cnt))
        if not cats:
            messagebox.showinfo("Restaurer", "La quarantaine est vide."); return
        win = tk.Toplevel(self.root); win.title("Restaurer depuis la quarantaine"); win.configure(bg="#0f1016")
        tk.Label(win, text="Choisis ce que tu veux remettre dans la base :", fg="#fff", bg="#0f1016",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=16, pady=12)
        vars_ = {}
        for name, cnt in cats:
            v = tk.BooleanVar(value=(name == "ORIGINAL_SEUL"))
            vars_[name] = v
            tk.Checkbutton(win, text="%s  (%d fichiers)" % (name, cnt), variable=v, bg="#0f1016",
                           fg="#d7dbe6", selectcolor="#1b1e29", activebackground="#0f1016",
                           font=("Segoe UI", 10)).pack(anchor="w", padx=20)
        def go():
            chosen = [n for n, v in vars_.items() if v.get()]
            if not chosen:
                messagebox.showinfo("Restaurer", "Rien de selectionne."); return
            if not messagebox.askyesno("Confirmer", "Remettre dans la base :\n- " + "\n- ".join(chosen) + " ?"):
                return
            win.destroy()
            self.b_choose.config(state="disabled")
            threading.Thread(target=lambda: self.do_restore(chosen), daemon=True).start()
        tk.Button(win, text="Restaurer la selection", command=go, bg="#22c55e", fg="white", relief="flat",
                  font=("Segoe UI", 10, "bold"), padx=14, pady=8, cursor="hand2").pack(pady=14, padx=16, anchor="e")

    def do_restore(self, cats):
        base, qroot = self.base, os.path.join(self.base, QUAR)
        ok = err = 0
        items = []
        for cat in cats:
            catroot = os.path.join(qroot, cat)
            for dirpath, _, files in os.walk(catroot):
                for fn in files:
                    src = os.path.join(dirpath, fn)
                    items.append((src, os.path.relpath(src, catroot)))
        total = len(items)
        self.say(""); self.say("===== RESTAURATION ====="); self.say("%d fichiers a remettre…" % total)
        for i, (src, rel) in enumerate(items):
            if i % 25 == 0:
                self.q.put(("pb", i, total)); self.q.put(("status", "Restauration : %d / %d…" % (i, total)))
            dest = unique_dest(os.path.join(base, rel))
            try:
                os.makedirs(long_path(os.path.dirname(dest)), exist_ok=True)
                shutil.move(long_path(src), long_path(dest)); ok += 1
            except Exception as e:
                self.say("   ERREUR %s : %s" % (rel, e)); err += 1
        # nettoie les dossiers vides de la quarantaine
        for cat in cats:
            for dp, dirs, files in os.walk(os.path.join(qroot, cat), topdown=False):
                try:
                    if not os.listdir(dp): os.rmdir(dp)
                except OSError: pass
        self.q.put(("pb", total, total)); self.q.put(("done_restore", (ok, err)))

    def after_restore(self, res):
        ok, err = res
        self.say("Restaures : %d | Erreurs : %d" % (ok, err))
        self.status.config(text="Restauration terminee : %d fichiers remis dans la base." % ok)
        self.b_choose.config(state="normal")
        messagebox.showinfo("Restaurer", "Restauration terminee.\nRemis dans la base : %d\nErreurs : %d" % (ok, err))


if __name__ == "__main__":
    root = tk.Tk()
    try: root.tk.call("tk", "scaling", 1.2)
    except Exception: pass
    Cleaner(root)
    root.mainloop()
