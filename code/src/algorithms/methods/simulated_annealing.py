"""Méthode MÉTAHEURISTIQUE — recuit simulé (simulated annealing).

Part d'une solution initiale (plus proche voisin / Clarke-Wright), puis explore le
voisinage par quatre mouvements (relocate, swap, or-opt, 2-opt) en acceptant parfois
des solutions pires selon une probabilité décroissante exp(−Δ/T). Refroidissement
géométrique, puis **descente locale déterministe finale** (2-opt + or-opt) qui « polit »
la meilleure solution — c'est ce qui fait de l'hybride un vrai métaheuristique + recherche
locale.

Graine aléatoire FIXE → résultats reproductibles (exigence du rapport).

Performance — calcul Δ INCRÉMENTAL
---------------------------------
Le coût d'un mouvement n'est PAS obtenu en recalculant toute la solution : chaque
opérateur calcule son Δ sur les seules arêtes modifiées (O(1) pour relocate/swap/
or-opt ; O(longueur du segment) pour le 2-opt qui inverse un segment). On maintient
le coût et la charge PAR ROUTE, mis à jour de façon incrémentale, et le coût courant
par accumulation. On ne clone plus toute la solution à chaque itération : on génère
le mouvement (« proposer »), et on ne l'applique que s'il est accepté.

La matrice peut être ASYMÉTRIQUE (départ depuis un hub ⇒ matrix[0][j] ≠ matrix[j][0]).
Les Δ sont donc calculés par lecture directe d'arêtes orientées ; le 2-opt, qui
renverse un segment, ajoute explicitement le Δ des arêtes internes inversées (nul si
la sous-matrice inter-villes est symétrique, mais on ne le suppose pas).
"""
from __future__ import annotations

import math
import random
from typing import Callable, List, Optional, Tuple

from .base import (VRPInstance, nearest_neighbor_routes, route_distance,
                   routes_distance)

SEED = 42
ITERS = 45000        # itérations du recuit
# Recuit auto-calibré (voir anneal) : pas de température « magique » codée en dur.
_P_START = 0.5       # proba d'accepter un mouvement « moyen » au départ
_T_END_FACTOR = 1e-4 # T finale = facteur × amplitude moyenne d'un mouvement (descente)
_RESTARTS = 30       # nb de ré-intensifications depuis 'best' sur la durée du recuit


def _clone(routes: List[List[int]]) -> List[List[int]]:
    return [r[:] for r in routes]


def _load(inst: VRPInstance, route: List[int]) -> float:
    return sum(inst.demands[i] for i in route)


# ── Opérateurs de voisinage ────────────────────────────────────────────────
# Chacun renvoie soit None (mouvement infaisable / sans objet), soit (delta, apply)
# où `apply()` réalise la mutation en place de `routes` + mise à jour O(1) des
# tableaux de coûts/charges par route. Le Δ est calculé AVANT toute mutation.

def _relocate(inst, routes, rc, rl, non_empty, rng):
    """Déplace une ville vers une autre route/position."""
    M, dem, cap = inst.matrix, inst.demands, inst.capacity
    md = inst.max_route_dist  # plafond km ↔ contrainte de temps (None = off)
    r1 = rng.choice(non_empty)
    R1 = routes[r1]
    i = rng.randrange(len(R1))
    c = R1[i]
    r2 = rng.randrange(len(routes))

    if r2 == r1:
        # Relocation intra-route : on reconstruit la route (gestion sûre du décalage).
        newR = R1[:i] + R1[i + 1:]
        pos = rng.randrange(len(newR) + 1)
        newR.insert(pos, c)
        new_cost = route_distance(M, newR)
        if md is not None and new_cost > md:
            return None
        delta = new_cost - rc[r1]

        def apply():
            routes[r1][:] = newR
            rc[r1] = new_cost
        return delta, apply

    R2 = routes[r2]
    if rl[r2] + dem[c] > cap:
        return None
    pa = R1[i - 1] if i > 0 else 0
    na = R1[i + 1] if i + 1 < len(R1) else 0
    d_rem = M[pa][na] - M[pa][c] - M[c][na]
    pos = rng.randrange(len(R2) + 1)
    pb = R2[pos - 1] if pos > 0 else 0
    nb = R2[pos] if pos < len(R2) else 0
    d_ins = M[pb][c] + M[c][nb] - M[pb][nb]
    # Les DEUX routes : d_rem peut être > 0 (pas d'inégalité triangulaire avec OSRM).
    if md is not None and (rc[r1] + d_rem > md or rc[r2] + d_ins > md):
        return None
    delta = d_rem + d_ins

    def apply():
        R1.pop(i)
        R2.insert(pos, c)
        rc[r1] += d_rem
        rc[r2] += d_ins
        rl[r1] -= dem[c]
        rl[r2] += dem[c]
    return delta, apply


def _swap(inst, routes, rc, rl, non_empty, rng):
    """Échange deux villes entre deux routes différentes."""
    if len(non_empty) < 2:
        return None
    M, dem, cap = inst.matrix, inst.demands, inst.capacity
    r1, r2 = rng.sample(non_empty, 2)
    R1, R2 = routes[r1], routes[r2]
    i = rng.randrange(len(R1))
    j = rng.randrange(len(R2))
    c1, c2 = R1[i], R2[j]
    nl1 = rl[r1] - dem[c1] + dem[c2]
    nl2 = rl[r2] - dem[c2] + dem[c1]
    if nl1 > cap or nl2 > cap:
        return None
    pa = R1[i - 1] if i > 0 else 0
    na = R1[i + 1] if i + 1 < len(R1) else 0
    pb = R2[j - 1] if j > 0 else 0
    nb = R2[j + 1] if j + 1 < len(R2) else 0
    d1 = (M[pa][c2] + M[c2][na]) - (M[pa][c1] + M[c1][na])
    d2 = (M[pb][c1] + M[c1][nb]) - (M[pb][c2] + M[c2][nb])
    md = inst.max_route_dist
    if md is not None and (rc[r1] + d1 > md or rc[r2] + d2 > md):
        return None
    delta = d1 + d2

    def apply():
        R1[i], R2[j] = c2, c1
        rc[r1] += d1
        rc[r2] += d2
        rl[r1], rl[r2] = nl1, nl2
    return delta, apply


def _or_opt(inst, routes, rc, rl, non_empty, rng):
    """Déplace un segment de 1 à 3 villes consécutives (orientation conservée)."""
    M, dem, cap = inst.matrix, inst.demands, inst.capacity
    r1 = rng.choice(non_empty)
    R1 = routes[r1]
    L = rng.randint(1, min(3, len(R1)))
    i = rng.randrange(len(R1) - L + 1)
    seg = R1[i:i + L]
    seg_dem = sum(dem[c] for c in seg)
    r2 = rng.randrange(len(routes))

    if r2 == r1:
        rest = R1[:i] + R1[i + L:]
        pos = rng.randrange(len(rest) + 1)
        newR = rest[:pos] + seg + rest[pos:]
        new_cost = route_distance(M, newR)
        if inst.max_route_dist is not None and new_cost > inst.max_route_dist:
            return None
        delta = new_cost - rc[r1]

        def apply():
            routes[r1][:] = newR
            rc[r1] = new_cost
        return delta, apply

    R2 = routes[r2]
    if rl[r2] + seg_dem > cap:
        return None
    s0, s1 = seg[0], seg[-1]
    # Coût interne du segment (conservé car le segment garde son ordre) : il quitte
    # rc[r1] et rejoint rc[r2]. Indispensable pour que les coûts PAR ROUTE restent
    # exacts (sinon un mouvement intra-route ultérieur lit un rc[r] faussé).
    internal = sum(M[seg[t]][seg[t + 1]] for t in range(L - 1))
    pa = R1[i - 1] if i > 0 else 0
    na = R1[i + L] if i + L < len(R1) else 0
    d_rem = M[pa][na] - M[pa][s0] - internal - M[s1][na]   # variation de rc[r1]
    pos = rng.randrange(len(R2) + 1)
    pb = R2[pos - 1] if pos > 0 else 0
    nb = R2[pos] if pos < len(R2) else 0
    d_ins = M[pb][s0] + internal + M[s1][nb] - M[pb][nb]   # variation de rc[r2]
    md = inst.max_route_dist
    if md is not None and (rc[r1] + d_rem > md or rc[r2] + d_ins > md):
        return None
    delta = d_rem + d_ins  # 'internal' s'annule → variation de coût totale inchangée

    def apply():
        del R1[i:i + L]
        R2[pos:pos] = seg
        rc[r1] += d_rem
        rc[r2] += d_ins
        rl[r1] -= seg_dem
        rl[r2] += seg_dem
    return delta, apply


def _two_opt(inst, routes, rc, rl, non_empty, rng):
    """Inverse un segment à l'intérieur d'une route (réduit les croisements)."""
    M = inst.matrix
    r1 = rng.choice(non_empty)
    R = routes[r1]
    if len(R) < 2:
        return None
    a = rng.randrange(len(R))
    b = rng.randrange(len(R))
    lo, hi = (a, b) if a <= b else (b, a)
    if lo == hi:
        return None
    prev = R[lo - 1] if lo > 0 else 0
    nxt = R[hi + 1] if hi + 1 < len(R) else 0
    d_bound = (M[prev][R[hi]] + M[R[lo]][nxt]) - (M[prev][R[lo]] + M[R[hi]][nxt])
    # Arêtes internes inversées (0 si sous-matrice symétrique).
    d_int = 0.0
    for t in range(lo, hi):
        d_int += M[R[t + 1]][R[t]] - M[R[t]][R[t + 1]]
    delta = d_bound + d_int
    if inst.max_route_dist is not None and rc[r1] + delta > inst.max_route_dist:
        return None

    def apply():
        R[lo:hi + 1] = R[lo:hi + 1][::-1]
        rc[r1] += delta
    return delta, apply


def _propose(inst, routes, rc, rl, rng):
    """Tire un mouvement et calcule son Δ sans muter la solution."""
    non_empty = [k for k in range(len(routes)) if routes[k]]
    if not non_empty:
        return None
    move = rng.random()
    if move < 0.30:
        return _relocate(inst, routes, rc, rl, non_empty, rng)
    if move < 0.55:
        return _swap(inst, routes, rc, rl, non_empty, rng)
    if move < 0.80:
        return _or_opt(inst, routes, rc, rl, non_empty, rng)
    return _two_opt(inst, routes, rc, rl, non_empty, rng)


# ── Descente locale déterministe finale ────────────────────────────────────

def _edges_symmetric(M, tol: float = 1e-6) -> bool:
    """La sous-matrice inter-villes (indices ≥ 1) est-elle symétrique ?"""
    n = len(M)
    for i in range(1, n):
        Mi = M[i]
        for j in range(i + 1, n):
            if abs(Mi[j] - M[j][i]) > tol:
                return False
    return True


def local_search(inst: VRPInstance, routes: List[List[int]],
                 max_passes: int = 50) -> List[List[int]]:
    """Optimum local par 2-opt (intra-route) + or-opt (intra/inter-route).

    Première amélioration, répété jusqu'à stabilité. Déterministe (aucun aléa) :
    « polit » la solution du recuit et renforce la reproductibilité.
    """
    M, dem, cap = inst.matrix, inst.demands, inst.capacity
    md = inst.max_route_dist  # plafond km ↔ contrainte de temps (None = off)
    routes = [r[:] for r in routes if r]
    sym = _edges_symmetric(M)

    passes = 0
    improved = True
    while improved and passes < max_passes:
        improved = False
        passes += 1

        # 2-opt intra-route.
        for R in routes:
            L = len(R)
            for i in range(L - 1):
                for j in range(i + 1, L):
                    prev = R[i - 1] if i > 0 else 0
                    nxt = R[j + 1] if j + 1 < L else 0
                    d_bound = (M[prev][R[j]] + M[R[i]][nxt]) - (M[prev][R[i]] + M[R[j]][nxt])
                    if sym:
                        d_int = 0.0
                    else:
                        d_int = sum(M[R[t + 1]][R[t]] - M[R[t]][R[t + 1]] for t in range(i, j))
                    if d_bound + d_int < -1e-9:
                        R[i:j + 1] = R[i:j + 1][::-1]
                        improved = True

        # or-opt : déplacer un segment de 1..3 villes vers une meilleure position.
        for ri in range(len(routes)):
            R1 = routes[ri]
            seg_len = 1
            while seg_len <= 3:
                moved = False
                i = 0
                while i + seg_len <= len(R1):
                    seg = R1[i:i + seg_len]
                    s0, s1 = seg[0], seg[-1]
                    seg_dem = sum(dem[c] for c in seg)
                    pa = R1[i - 1] if i > 0 else 0
                    na = R1[i + seg_len] if i + seg_len < len(R1) else 0
                    d_rem = M[pa][na] - M[pa][s0] - M[s1][na]
                    # Coût interne du segment : il s'annule dans le gain mais pas
                    # dans les distances PAR ROUTE (donneuse −internal, receveuse +internal).
                    internal = sum(M[seg[t]][seg[t + 1]] for t in range(seg_len - 1))
                    # Contrainte de temps : la route donneuse peut s'allonger
                    # (d_rem > 0 possible, matrice OSRM non triangulaire).
                    if md is not None and route_distance(M, R1) + d_rem - internal > md:
                        i += 1
                        continue
                    best = None  # (gain, rj, pos)
                    for rj in range(len(routes)):
                        R2 = routes[rj]
                        if rj == ri:
                            continue
                        if sum(dem[c] for c in R2) + seg_dem > cap:
                            continue
                        r2_dist = route_distance(M, R2) if md is not None else 0.0
                        for pos in range(len(R2) + 1):
                            pb = R2[pos - 1] if pos > 0 else 0
                            nb = R2[pos] if pos < len(R2) else 0
                            d_ins = M[pb][s0] + M[s1][nb] - M[pb][nb]
                            if md is not None and r2_dist + d_ins + internal > md:
                                continue
                            gain = d_rem + d_ins
                            if gain < -1e-9 and (best is None or gain < best[0]):
                                best = (gain, rj, pos)
                    if best is not None:
                        _, rj, pos = best
                        del R1[i:i + seg_len]
                        routes[rj][pos:pos] = seg
                        improved = True
                        moved = True
                        # R1 a changé : on relance ce segment depuis le début.
                        break
                    i += 1
                if not moved:
                    seg_len += 1

    return [r for r in routes if r]


# ── Recuit ─────────────────────────────────────────────────────────────────

def anneal(inst: VRPInstance, initial: List[List[int]], rng: random.Random,
           iters: int = ITERS, t0: Optional[float] = None, alpha: Optional[float] = None,
           progress_callback: Optional[Callable] = None) -> List[List[int]]:
    """Cœur du recuit, réutilisé par la méthode hybride.

    Deux garde-fous, sans lesquels le recuit ne battait jamais sa solution
    initiale (recuit == hybride == Clarke-Wright, au dixième de km près) :

    1. Température auto-calibrée (si t0/alpha non fournis) sur l'amplitude moyenne
       |Δ| d'un mouvement, échantillonnée autour de la solution initiale. Une T0
       fixe trop grande (ex. 1000 alors qu'un mouvement coûte ~100 km) fait
       accepter quasiment tous les mouvements → marche aléatoire divergente.
    2. Ré-intensification : on revient périodiquement sur la meilleure solution
       connue. Sinon 'current' s'éloigne vers des coûts élevés et n'y redescend
       jamais sous l'initiale, donc 'best' n'est jamais mis à jour.

    Suivi incrémental : `rc` (coût par route) et `rl` (charge par route) maintenus
    en O(1) par mouvement ; `cur_cost` accumulé. La dérive flottante est resynchronisée
    à chaque ré-intensification (recalcul exact de rc depuis 'best').
    """
    M = inst.matrix
    routes = _clone(initial)
    rc = [route_distance(M, r) for r in routes]
    rl = [_load(inst, r) for r in routes]
    cur_cost = sum(rc)
    best, best_cost = _clone(routes), cur_cost

    # Calibration : on échantillonne |Δ| de mouvements proposés (sans les appliquer).
    if t0 is None or alpha is None:
        deltas = []
        for _ in range(200):
            prop = _propose(inst, routes, rc, rl, rng)
            if prop is None:
                continue
            d = abs(prop[0])
            if d > 1e-9:
                deltas.append(d)
        scale = (sum(deltas) / len(deltas)) if deltas else 1.0
        if t0 is None:
            t0 = -scale / math.log(_P_START)
        if alpha is None:
            t_end = max(scale * _T_END_FACTOR, 1e-9)
            alpha = (t_end / t0) ** (1.0 / max(iters, 1))

    restart_every = max(1, iters // _RESTARTS)
    T = t0
    for k in range(iters):
        prop = _propose(inst, routes, rc, rl, rng)
        if prop is not None:
            delta, apply = prop
            if delta < 0 or rng.random() < math.exp(-delta / max(T, 1e-9)):
                apply()
                cur_cost += delta
                if cur_cost < best_cost - 1e-9:
                    best, best_cost = _clone(routes), cur_cost
                    if progress_callback:
                        progress_callback([r for r in best if r], best_cost)
                elif progress_callback and k % 200 == 0:
                    progress_callback([r for r in routes if r], cur_cost)
        # Ré-intensification périodique depuis la meilleure solution connue
        # (resynchronise au passage le coût courant — borne la dérive flottante).
        if k % restart_every == 0 and k > 0:
            routes = _clone(best)
            rc = [route_distance(M, r) for r in routes]
            rl = [_load(inst, r) for r in routes]
            cur_cost = best_cost
        T *= alpha

    # Polissage final déterministe (le vrai « + recherche locale » de l'hybride).
    return local_search(inst, best)


def solve(inst: VRPInstance, progress_callback: Optional[Callable] = None) -> Tuple[List[List[int]], bool, str]:
    if inst.n_cities == 0:
        return [], True, ""
    over = [i for i in range(1, inst.n_cities + 1) if inst.demands[i] > inst.capacity]
    if over:
        return [], False, "non applicable — une ville dépasse la capacité d'un camion"
    rng = random.Random(SEED)
    # Départ depuis la meilleure solution constructive (plus proche voisin ou
    # Clarke-Wright) : un recuit bien conçu part d'une bonne base, ce qui évite
    # de rester piégé loin de l'optimum sur les instances capacitaires.
    from . import clarke_wright
    nn = nearest_neighbor_routes(inst)
    cw, cw_ok, _ = clarke_wright.solve(inst)
    initial = nn
    if cw_ok and cw and routes_distance(inst.matrix, cw) < routes_distance(inst.matrix, nn):
        initial = cw
    best = anneal(inst, initial, rng, progress_callback=progress_callback)
    note = ""
    if len(best) > inst.n_trucks:
        note = f"{len(best)} routes > {inst.n_trucks} camions disponibles"
    return best, True, note
