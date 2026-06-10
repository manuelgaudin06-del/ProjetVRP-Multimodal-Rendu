"""Méthode EXACTE — Held-Karp (programmation dynamique sur sous-ensembles).

Held-Karp résout le TSP de façon optimale en O(n²·2ⁿ) temps et O(n·2ⁿ) mémoire.
Son intérêt académique ici est double :
  1. fournir l'OPTIMUM exact comme référence sur les petites instances ;
  2. démontrer le « mur combinatoire » : au-delà de ~16 villes, ou dès qu'il faut
     plus d'un camion (CVRP exact), l'approche devient intraitable. Pour les
     instances moyennes mono-camion, le relais est pris par la formulation PLNE
     (voir exact_milp.py), orchestrée par le dispatcher exact.py.

On l'applique au cas mono-camion (capacité ≥ demande totale) : une seule tournée
optimale dépôt → toutes les villes → dépôt. Sinon : non applicable (mur).

Implémentation : la table de programmation dynamique est stockée dans des LISTES
2D indexées [mask][j] (et non un dict à clés tuple), ce qui supprime le coût des
hachages et accélère nettement la boucle interne en Python pur. La matrice n'est
pas supposée symétrique (un départ depuis un hub rend matrix[0][j] ≠ matrix[j][0]) :
on distingue donc l'aller depuis le dépôt et le retour vers le dépôt.
"""
from __future__ import annotations

from typing import List, Tuple

from .base import VRPInstance

MAX_CITIES = 16  # 2^16 ≈ 65 k sous-ensembles : limite raisonnable en Python pur


def solve(inst: VRPInstance) -> Tuple[List[List[int]], bool, str]:
    """Retourne (routes, feasible, note)."""
    n = inst.n_cities
    if n == 0:
        return [], True, ""
    if inst.total_demand > inst.capacity:
        return [], False, ("non applicable — demande totale > capacité d'un camion "
                           "(le CVRP exact multi-camions explose : mur combinatoire)")
    if n > MAX_CITIES:
        return [], False, (f"non applicable — {n} villes : mur combinatoire "
                           f"O(n²·2ⁿ) (limite {MAX_CITIES})")

    cities = list(range(1, n + 1))  # indices dans inst.nodes
    m = len(cities)
    M = inst.matrix

    # Pré-calcul des distances en indices locaux 0..m-1 (évite la double
    # indirection M[cities[a]][cities[b]] dans la boucle chaude).
    d_out = [M[0][c] for c in cities]            # dépôt(ligne 0) → ville a
    d_in = [M[c][0] for c in cities]             # ville a → dépôt(colonne 0)
    D = [[M[a][b] for b in cities] for a in cities]  # ville a → ville b

    INF = float("inf")
    size = 1 << m
    full = size - 1
    # C[mask][j] = coût min dépôt → … → cities[j] en ayant visité exactement 'mask'.
    # P[mask][j] = prédécesseur de j sur ce chemin (-1 = dépôt, -2 = état inatteint).
    C = [[INF] * m for _ in range(size)]
    P = [[-2] * m for _ in range(size)]
    for j in range(m):
        C[1 << j][j] = d_out[j]
        P[1 << j][j] = -1

    for mask in range(size):
        row = C[mask]
        for j in range(m):
            base = row[j]
            if base == INF:
                continue  # état inatteint (implique aussi que le bit j ∈ mask)
            Dj = D[j]
            for k in range(m):
                bit = 1 << k
                if mask & bit:
                    continue
                nmask = mask | bit
                cand = base + Dj[k]
                if cand < C[nmask][k]:
                    C[nmask][k] = cand
                    P[nmask][k] = j

    # Fermeture : retour au dépôt.
    best_cost, best_last = INF, -1
    full_row = C[full]
    for j in range(m):
        if full_row[j] == INF:
            continue
        cand = full_row[j] + d_in[j]
        if cand < best_cost:
            best_cost, best_last = cand, j

    if best_last < 0:
        return [], False, "non applicable — aucune tournée hamiltonienne trouvée"

    # Reconstruction de l'ordre (remontée des prédécesseurs).
    order: List[int] = []
    mask, j = full, best_last
    while j != -1:
        order.append(cities[j])
        pj = P[mask][j]
        mask ^= (1 << j)
        j = pj
    order.reverse()

    return [order], True, ""
