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
