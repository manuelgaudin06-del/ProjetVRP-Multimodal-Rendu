"""Méthode EXACTE scalable — formulation PLNE (programmation linéaire en nombres
entiers) du TSP mono-camion, résolue par PuLP + CBC avec élimination paresseuse
des sous-tours (Dantzig-Fulkerson-Johnson, DFJ).

Là où Held-Karp atteint son « mur » mémoire/temps vers ~16 villes, une formulation
PLNE confiée à un solveur (branch-and-cut de CBC) atteint encore l'OPTIMUM PROUVÉ
sur des instances *moyennes* (typiquement 17-40 villes mono-camion). C'est la brique
« exacte » des instances moyennes du dispatcher exact.py.

Pourquoi DFJ et pas MTZ ? La formulation compacte de Miller-Tucker-Zemlin tient en
O(n²) contraintes mais a une relaxation continue très lâche : sur des instances
clusterisées, CBC ne ferme pas le « gap » en temps raisonnable. DFJ part des seules
contraintes de degré, puis ajoute À LA DEMANDE les contraintes d'élimination de
sous-tours violées, ce qui donne une borne bien plus serrée et prouve l'optimum
beaucoup plus vite.

  Indices : 0 = dépôt, 1..n = villes ; N = n+1 nœuds.
  Variables : x[i,j] ∈ {0,1}  arc i→j emprunté (i ≠ j)
  Objectif  : min Σ c[i,j]·x[i,j]
  Degré     : Σ_i x[i,j] = 1 ∀j   et   Σ_j x[i,j] = 1 ∀i
  → la solution entière est une couverture par cycles disjoints.
  Sous-tours (DFJ, ajoutés à la volée pour chaque cycle S ⊊ {0..n}) :
              Σ_{i∈S} Σ_{j∈S, j≠i} x[i,j] ≤ |S| − 1

On itère « résoudre → détecter les sous-cycles → couper » jusqu'à obtenir un unique
circuit hamiltonien (= optimum prouvé). Si le budget temps est épuisé avant, on rend
honnêtement « non applicable » (pas de fausse solution « exacte »).

La matrice peut être asymétrique (départ depuis un hub) : la formulation par arcs
orientés x[i,j] la gère nativement.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional, Tuple

from .base import VRPInstance

# Budget de calcul total (toutes itérations de coupes confondues).
TIME_LIMIT_S = 30.0
_MAX_CUT_ITERS = 2000


def _find_cycles(succ: Dict[int, int], N: int) -> List[List[int]]:
    """Décompose la couverture par cycles (chaque nœud a un unique successeur)."""
    visited = [False] * N
    cycles: List[List[int]] = []
    for s in range(N):
        if visited[s] or s not in succ:
            continue
        cyc: List[int] = []
        cur = s
        while not visited[cur]:
            visited[cur] = True
            cyc.append(cur)
            cur = succ.get(cur)
            if cur is None:
                break
        cycles.append(cyc)
    return cycles


def _tour_from_succ(succ: Dict[int, int]) -> List[int]:
    """Ordre des villes (hors dépôt) en suivant les arcs depuis le dépôt 0."""
    order: List[int] = []
    cur = succ.get(0)
    guard = 0
    while cur is not None and cur != 0 and guard < len(succ) + 1:
        order.append(cur)
        cur = succ.get(cur)
        guard += 1
    return order


def solve(inst: VRPInstance, progress_callback: Optional[Callable] = None,
          time_limit: float = TIME_LIMIT_S) -> Tuple[List[List[int]], bool, str]:
    """Retourne (routes, feasible, note). `progress_callback` ignoré (résolution
    en un bloc par le solveur, sans itérations à diffuser)."""
    n = inst.n_cities
    if n == 0:
        return [], True, ""
    if inst.total_demand > inst.capacity:
        return [], False, ("non applicable — demande totale > capacité d'un camion "
                           "(le CVRP exact multi-camions explose : mur combinatoire)")
    if n == 1:
        return [[1]], True, ""

    try:
        import pulp
    except ImportError:
        return [], False, ("non applicable — PuLP non installé "
                           "(pip install pulp) pour la méthode exacte PLNE")

    M = inst.matrix
    N = n + 1
    nodes = range(N)

    prob = pulp.LpProblem("TSP_DFJ", pulp.LpMinimize)
    x = {(i, j): pulp.LpVariable(f"x_{i}_{j}", cat="Binary")
         for i in nodes for j in nodes if i != j}

    # Objectif : distance totale du circuit.
    prob += pulp.lpSum(M[i][j] * x[(i, j)] for (i, j) in x)

    # Degré : exactement un arc entrant et un sortant par nœud.
    for j in nodes:
        prob += pulp.lpSum(x[(i, j)] for i in nodes if i != j) == 1
    for i in nodes:
        prob += pulp.lpSum(x[(i, j)] for j in nodes if i != j) == 1

    deadline = time.perf_counter() + time_limit
    for _ in range(_MAX_CUT_ITERS):
        remaining = deadline - time.perf_counter()
        if remaining <= 0.0:
            return [], False, (f"non applicable — temps imparti dépassé "
                               f"({time_limit:.0f}s, PLNE/DFJ) — l'exact atteint son mur")
        solver = pulp.PULP_CBC_CMD(msg=0, timeLimit=max(1.0, remaining))
        prob.solve(solver)
        if pulp.LpStatus[prob.status] != "Optimal":
            return [], False, (f"non applicable — sous-problème PLNE non résolu "
                               f"(statut CBC : {pulp.LpStatus[prob.status]})")

        succ = {}
        for (i, j), var in x.items():
            val = var.value()
            if val is not None and val > 0.5:
                succ[i] = j

        cycles = _find_cycles(succ, N)
        if len(cycles) == 1 and len(cycles[0]) == N:
            order = _tour_from_succ(succ)
            if len(order) != n:
                return [], False, "non applicable — circuit PLNE incohérent"
            return [order], True, ""  # unique circuit hamiltonien = optimum prouvé

        # Couper chaque sous-tour strict détecté.
        for cyc in cycles:
            if len(cyc) < N:
                S = set(cyc)
                prob += pulp.lpSum(x[(i, j)] for i in S for j in S if i != j) <= len(S) - 1

    return [], False, "non applicable — trop de coupes de sous-tours (PLNE/DFJ)"
