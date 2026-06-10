"""Méthode HYBRIDE — Clarke-Wright (construction) + recuit simulé (amélioration).

Combine la rapidité/qualité de construction des savings avec l'amélioration
locale du recuit : on initialise par Clarke-Wright, on raffine par recuit (Δ
incrémental), puis `anneal` applique une descente locale 2-opt/or-opt déterministe
finale. C'est « notre méthode » du rapport : meilleur compromis qualité/temps sur
les instances de taille moyenne (qualité proche du recuit pur pour une fraction du
temps, car on part d'une bonne base et on fait moins d'itérations).
"""
from __future__ import annotations

import random
from typing import Callable, List, Optional, Tuple

from . import clarke_wright
from .base import VRPInstance
from .simulated_annealing import SEED, anneal

# Recuit plus court que la métaheuristique pure : on part déjà d'une bonne solution.
ITERS = 8000


def solve(inst: VRPInstance, progress_callback: Optional[Callable] = None) -> Tuple[List[List[int]], bool, str]:
    if inst.n_cities == 0:
        return [], True, ""
    over = [i for i in range(1, inst.n_cities + 1) if inst.demands[i] > inst.capacity]
    if over:
        return [], False, "non applicable — une ville dépasse la capacité d'un camion"
    # Phase 1 : Construction rapide
    cw, cw_ok, _ = clarke_wright.solve(inst)
    if not cw_ok or not cw:
        return [], False, "Échec de Clarke-Wright initial"

    # Phase 2 : Amélioration locale (moins d'itérations suffisent car on part de haut)
    rng = random.Random(SEED)
    best = anneal(inst, cw, rng, iters=ITERS, progress_callback=progress_callback)
    
    note = ""
    if len(best) > inst.n_trucks:
        note = f"{len(best)} routes > {inst.n_trucks} camions disponibles"
    return best, True, note
