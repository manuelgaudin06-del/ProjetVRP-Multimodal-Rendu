"""Outils communs aux méthodes d'optimisation comparées.

Toutes les méthodes résolvent le MÊME problème : un VRP capacité (CVRP) où des
camions partent du dépôt, visitent des villes de livraison (chacune avec une
demande agrégée = somme des demandes de ses clients) et reviennent au dépôt, en
minimisant la **distance totale camion**. Les modes (rail/fluvial) ne sont pas
du ressort de la méthode : on compare l'algorithme de tournée, à villes/modes
identiques (cf. plan).

Représentation d'une solution : `routes` = liste de routes ; une route = liste
d'indices de villes dans `nodes` (indice 0 = dépôt, exclu des routes). Le dépôt
est implicite au départ et à l'arrivée de chaque route.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from ...models.vehicle import TransportMode, _COST_PER_KM, _CO2_PER_KM, _SPEED_KMH

_TRUCK = TransportMode.TRUCK
COST_PER_KM = _COST_PER_KM[_TRUCK]
CO2_PER_KM = _CO2_PER_KM[_TRUCK]
SPEED_KMH = _SPEED_KMH[_TRUCK]


@dataclass
class VRPInstance:
    """Instance CVRP dérivée d'un CityNetwork (camions uniquement)."""
    network: object                 # CityNetwork (évite l'import circulaire)
    nodes: list                     # [depot, ville1, ville2, ...] (objets City)
    demands: List[float]            # demande par nœud (dépôt = 0)
    matrix: List[List[float]]       # distances camion (km), symétrique
    capacity: float
    n_trucks: int
    max_route_hours: Optional[float] = None  # None = contrainte de temps désactivée
    route_time_offset_h: float = 0.0         # trunk + transbordement (constant/route)

    @property
    def n_cities(self) -> int:
        return len(self.nodes) - 1

    @property
    def total_demand(self) -> float:
        return sum(self.demands)

    @property
    def max_route_dist(self) -> Optional[float]:
        """Plafond de distance (km) équivalent à la contrainte de temps.

        La matrice est 100 % camion : temps de route = distance / SPEED_KMH,
        plus un offset constant par route (trunk multimodal + transbordement).
        La contrainte « ≤ H heures » se réduit donc à un plafond de distance.
        """
        if self.max_route_hours is None:
            return None
        return max(0.0, self.max_route_hours - self.route_time_offset_h) * SPEED_KMH


@dataclass
class MethodResult:
    """Résultat chronométré d'une méthode sur une instance."""
    key: str                        # "exacte" | "heuristique" | "metaheuristique" | "hybride"
    label: str                      # nom lisible (ex. "Held-Karp (exacte)")
    family: str                     # famille lisible (ex. "Exacte")
    feasible: bool
    distance: float = 0.0           # km (qualité ; plus petit = mieux)
    cost: float = 0.0               # €
    co2: float = 0.0                # kg
    time_ms: float = 0.0            # temps de résolution
    n_routes: int = 0
    note: str = ""                  # ex. "mur combinatoire O(n²·2ⁿ)"
    routes: List[List[int]] = field(default_factory=list)
    duration_h: float = 0.0         # durée cumulée des tournées camion (h)


def build_instance(network, capacity: float, n_trucks: int, start_node=None,
                   max_route_hours: Optional[float] = None,
                   route_time_offset_h: float = 0.0) -> VRPInstance:
    """Construit l'instance CVRP : dépôt + tous les clients, matrice camion via OSRM."""
    depot = network.depot
    real_start = start_node if start_node else depot
    clients = list(network.all_clients)
    nodes = [depot] + clients
    demands = [0.0] + [c.demand for c in clients]
    n = len(nodes)
    matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i != j:
                n_i = real_start if i == 0 else nodes[i]
                n_j = depot if j == 0 else nodes[j]
                matrix[i][j] = network.get_truck_distance(n_i, n_j)
    return VRPInstance(network, nodes, demands, matrix, capacity, n_trucks,
                       max_route_hours=max_route_hours,
                       route_time_offset_h=route_time_offset_h)


def route_distance(matrix: List[List[float]], route: List[int]) -> float:
    """Distance dépôt → … → dépôt d'une route (indices de villes, dépôt = 0)."""
    if not route:
        return 0.0
    d = matrix[0][route[0]]
    for a, b in zip(route, route[1:]):
        d += matrix[a][b]
    d += matrix[route[-1]][0]
    return d


def routes_distance(matrix: List[List[float]], routes: List[List[int]]) -> float:
    return sum(route_distance(matrix, r) for r in routes if r)


def nearest_neighbor_routes(inst: VRPInstance) -> List[List[int]]:
    """Solution initiale : plus proche voisin capacité- et temps-aware (multi-camions)."""
    unvisited = set(range(1, len(inst.nodes)))
    max_dist = inst.max_route_dist
    routes: List[List[int]] = []
    while unvisited:
        route: List[int] = []
        load = 0.0
        dist_so_far = 0.0  # distance parcourue sans le retour dépôt
        current = 0  # dépôt
        while True:
            best, best_d = None, float("inf")
            for j in unvisited:
                if load + inst.demands[j] > inst.capacity:
                    continue
                if (max_dist is not None
                        and dist_so_far + inst.matrix[current][j] + inst.matrix[j][0] > max_dist):
                    continue
                if inst.matrix[current][j] < best_d:
                    best_d, best = inst.matrix[current][j], j
            if best is None:
                break
            route.append(best)
            load += inst.demands[best]
            dist_so_far += inst.matrix[current][best]
            unvisited.discard(best)
            current = best
        if not route:
            # une ville dépasse à elle seule la capacité : on la place seule pour
            # ne pas boucler indéfiniment (instance infaisable, signalée ailleurs).
            j = unvisited.pop()
            route.append(j)
        routes.append(route)
    return routes


def solution_from_routes(network, routes: List[List[int]], nodes: list,
                         algorithm_name: str, scenario: str = "routier"):
    """Convertit des routes (indices) en CitySolution camion + dernier kilomètre.

    Réutilise les helpers de CityVRPAlgorithm (_make_leg, _add_last_mile) pour
    bénéficier de la géométrie et des KPIs existants. Import local : évite le
    cycle methods <-> city_vrp.
    """
    from ..city_vrp import CityVRPAlgorithm
    from ...models.city_graph import CityRoute, CitySolution
    from ...models.vehicle import Vehicle

    algo = CityVRPAlgorithm(network, scenario)
    sol = CitySolution(algorithm_name=algorithm_name, scenario=scenario)
    trucks = [v for v in network.vehicles if v.mode == _TRUCK]
    depot = nodes[0]
    for ri, route in enumerate(routes):
        if not route:
            continue
        veh = trucks[ri % len(trucks)] if trucks else Vehicle(
            id=ri, name=f"Camion_{ri + 1:02d}", mode=_TRUCK, capacity=0.0)
        cr = CityRoute(vehicle=veh)
        current = depot
        for idx in route:
            node = nodes[idx]
            d = network.get_truck_distance(current, node)
            cr.legs.append(algo._make_leg(current, node, _TRUCK, d))
            cr.cities_served.append(node)
            current = node
        d = network.get_truck_distance(current, depot)
        cr.legs.append(algo._make_leg(current, depot, _TRUCK, d))
        sol.routes.append(cr)
    # Plus besoin de _add_last_mile() puisque le routage est sur les clients
    return sol
