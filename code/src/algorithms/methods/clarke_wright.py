"""Méthode HEURISTIQUE — Clarke & Wright (algorithme des savings).

Construction rapide et de bonne qualité d'un CVRP :
  1. au départ, une route dédiée par ville : dépôt → i → dépôt ;
  2. pour chaque paire (i, j), gain de fusion s(i,j) = d(0,i) + d(0,j) − d(i,j) ;
  3. on fusionne par gains décroissants, si i et j sont des EXTRÉMITÉS de routes
     différentes et que la capacité le permet.

Complexité ~ O(n² log n). Pas d'optimum garanti, mais très scalable.
"""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from .base import VRPInstance, route_distance


def solve(inst: VRPInstance, progress_callback: Optional[Callable] = None) -> Tuple[List[List[int]], bool, str]:
    n = inst.n_cities
    if n == 0:
        return [], True, ""
    M = inst.matrix
    cap = inst.capacity
    dem = inst.demands
    max_dist = inst.max_route_dist  # plafond km ↔ contrainte de temps (None = off)

    # Faisabilité : aucune ville ne doit dépasser à elle seule la capacité.
    over = [i for i in range(1, n + 1) if dem[i] > cap]
    if over:
        return [], False, "non applicable — une ville dépasse la capacité d'un camion"

    # Une route par ville.
    routes: List[List[int]] = [[i] for i in range(1, n + 1)]
    route_of = {i: ri for ri, route in enumerate(routes) for i in route}
    load = {ri: dem[route[0]] for ri, route in enumerate(routes)}

    # Savings décroissants.
    savings = []
    for i in range(1, n + 1):
        for j in range(i + 1, n + 1):
            savings.append((M[0][i] + M[0][j] - M[i][j], i, j))
    savings.sort(reverse=True)

    for s, i, j in savings:
        if s <= 0:
            break
        ri, rj = route_of[i], route_of[j]
        if ri == rj:
            continue
        a, b = routes[ri], routes[rj]
        if load[ri] + load[rj] > cap:
            continue
        # i et j doivent être aux extrémités de leurs routes respectives.
        if a[-1] == i and b[0] == j:
            merged = a + b
        elif a[-1] == i and b[-1] == j:
            merged = a + b[::-1]
        elif a[0] == i and b[0] == j:
            merged = a[::-1] + b
        elif a[0] == i and b[-1] == j:
            merged = b + a
        else:
            continue
        # Contrainte de temps : recalcul exact de la route fusionnée (la ligne 0
        # de la matrice peut être asymétrique — départ hub — le saving ne suffit pas).
        if max_dist is not None and route_distance(M, merged) > max_dist:
            continue
        routes[ri] = merged
        load[ri] += load[rj]
        for c in b:
            route_of[c] = ri
        routes[rj] = []
        load[rj] = 0.0

        if progress_callback:
            # Pour éviter de spammer, on peut appeler à chaque fusion (il y en a < N)
            progress_callback([r for r in routes if r], None)

    final = [r for r in routes if r]
    note = ""
    if len(final) > inst.n_trucks:
        note = f"{len(final)} routes > {inst.n_trucks} camions disponibles"
    return final, True, note
