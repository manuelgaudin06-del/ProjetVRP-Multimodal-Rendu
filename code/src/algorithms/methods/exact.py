"""Famille EXACTE — dispatcher entre les deux moteurs exacts.

La « méthode exacte » du comparatif s'adapte automatiquement à la taille de
l'instance, tout en garantissant l'optimum :

  • n ≤ 16 (mono-camion)        → Held-Karp (DP, optimum quasi instantané)
  • 17 ≤ n ≤ SEUIL_MILP         → PLNE/MTZ via CBC (optimum prouvé sur moyen format)
  • n > SEUIL_MILP, ou multi-camions → non applicable (« mur combinatoire »)

Cette indirection laisse `held_karp` et `exact_milp` indépendants et testables
isolément ; seul ce module connaît la règle de bascule.
"""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from . import exact_milp, held_karp
from .base import VRPInstance, route_distance

# Au-delà, même la PLNE devient trop coûteuse pour un usage interactif.
SEUIL_MILP = 40


def _check_max_time(inst: VRPInstance, result: Tuple[List[List[int]], bool, str]
                    ) -> Tuple[List[List[int]], bool, str]:
    """Vérifie a posteriori la contrainte de temps sur le tour exact (mono-camion).

    L'optimum TSP est unique : s'il dépasse le budget temps, aucune tournée
    mono-camion ne le respecte — on rend « non applicable » plutôt qu'un faux
    exact (les moteurs held_karp / exact_milp restent inchangés et testables).
    """
    routes, feasible, note = result
    md = inst.max_route_dist
    if not feasible or md is None or not routes:
        return result
    from .base import SPEED_KMH
    dist = route_distance(inst.matrix, routes[0])
    if dist > md:
        h = dist / SPEED_KMH + inst.route_time_offset_h
        return [], False, (f"non applicable — tournée optimale {h:.1f} h > "
                           f"{inst.max_route_hours:.0f} h max (mono-camion)")
    return result


def solve(inst: VRPInstance, progress_callback: Optional[Callable] = None
          ) -> Tuple[List[List[int]], bool, str]:
    n = inst.n_cities
    if n == 0:
        return [], True, ""
    if n <= held_karp.MAX_CITIES:
        return _check_max_time(inst, held_karp.solve(inst))
    if n <= SEUIL_MILP:
        return _check_max_time(inst, exact_milp.solve(inst, progress_callback))
    return [], False, (f"non applicable — {n} villes : au-delà du seuil exact "
                       f"({SEUIL_MILP}) — mur combinatoire")
