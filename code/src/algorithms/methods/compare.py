"""Comparaison des familles de méthodes sur une même instance CVRP.

Mesure pour chaque famille : qualité (distance totale camion) et temps de
résolution (algorithme seul, sans géométrie). Sert le dashboard de comparaison.
"""
from __future__ import annotations

import time
from typing import Callable, List, Optional, Tuple

from . import clarke_wright, exact, hybrid, simulated_annealing
from .base import (COST_PER_KM, CO2_PER_KM, SPEED_KMH, MethodResult, VRPInstance,
                   build_instance, routes_distance)

# Ordre d'affichage + métadonnées des familles.
# « exacte » = dispatcher Held-Karp (n≤16) / PLNE-MTZ (n≤40) — voir exact.py.
METHODS = [
    ("exacte",          "Held-Karp / PLNE", "Exacte",         exact),
    ("heuristique",     "Clarke-Wright",   "Heuristique",     clarke_wright),
    ("metaheuristique", "Recuit simulé",   "Métaheuristique", simulated_annealing),
    ("hybride",         "Clarke-Wright + recuit", "Hybride",  hybrid),
]

_BY_KEY = {key: (label, family, mod) for key, label, family, mod in METHODS}


def run_method(key: str, inst: VRPInstance) -> MethodResult:
    """Exécute UNE méthode et renvoie son résultat chronométré."""
    label, family, mod = _BY_KEY[key]
    t0 = time.perf_counter()
    routes, feasible, note = mod.solve(inst)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    res = MethodResult(key=key, label=label, family=family, feasible=feasible,
                       time_ms=round(elapsed_ms, 3), note=note, routes=routes)
    if feasible:
        dist = routes_distance(inst.matrix, routes)
        res.distance = round(dist, 1)
        res.cost = round(dist * COST_PER_KM, 1)
        res.co2 = round(dist * CO2_PER_KM, 1)
        # Somme des durées de tournées (le makespan — max — serait l'alternative)
        res.duration_h = round(dist / SPEED_KMH, 2)
        res.n_routes = len([r for r in routes if r])
    return res


def compare_methods(network, capacity: float, n_trucks: int,
                    include_exact: bool = True,
                    max_route_hours: Optional[float] = None) -> Tuple[List[MethodResult], Optional[int], Optional[int]]:
    """Exécute les familles de méthodes sur la même instance.

    `include_exact=False` saute la famille « exacte » (Held-Karp / PLNE-DFJ), qui
    peut être lente sur les instances moyennes — utile pour comparer rapidement.

    Retourne (résultats, index meilleure qualité, index plus rapide).
    """
    inst = build_instance(network, capacity, n_trucks, max_route_hours=max_route_hours)
    keys = [key for key, _, _, _ in METHODS if include_exact or key != "exacte"]
    results = [run_method(key, inst) for key in keys]

    feas = [i for i, r in enumerate(results) if r.feasible and r.n_routes > 0]
    best_quality = min(feas, key=lambda i: results[i].distance) if feas else None
    fastest = min(feas, key=lambda i: results[i].time_ms) if feas else None
    return results, best_quality, fastest


def solve_routes(key: str, network, capacity: float, n_trucks: int,
                 progress_callback: Optional[Callable] = None, start_node=None,
                 max_route_hours: Optional[float] = None,
                 route_time_offset_h: float = 0.0):
    """Pour le moteur (city_vrp) : routes en objets via la méthode choisie."""
    inst = build_instance(network, capacity, n_trucks, start_node=start_node,
                          max_route_hours=max_route_hours,
                          route_time_offset_h=route_time_offset_h)
    _, _, mod = _BY_KEY[key]
    
    def on_progress(current_routes_idx, current_cost=None):
        if progress_callback:
            routes_cities = [[inst.nodes[i] for i in r] for r in current_routes_idx if r]
            progress_callback(routes_cities, current_cost)

    import inspect
    sig = inspect.signature(mod.solve)
    if "progress_callback" in sig.parameters:
        routes_idx, feasible, note = mod.solve(inst, progress_callback=on_progress)
    else:
        routes_idx, feasible, note = mod.solve(inst)
        
    routes_cities = [[inst.nodes[i] for i in r] for r in routes_idx if r]
    return routes_cities, feasible, note
