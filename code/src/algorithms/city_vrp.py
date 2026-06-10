"""Nearest-Neighbor VRP algorithm on a city graph — hub-and-spoke multimodal.

Modèle commun à tous les scénarios non routiers : **hub-and-spoke**.
  1. Tronçon principal (trunk) dépôt → hub multimodal par rail/fluvial.
  2. Transbordement au hub (modélisé par le changement de mode entre legs).
  3. Distribution inter-villes (plus proche voisin) : chaque tronçon emprunte le
     mode le plus avantageux disponible — camion par défaut, mais rail/fluvial dès
     qu'une liaison existe et qu'elle est plus économique (cout) ou moins émettrice
     (eco). Un changement de mode entre deux tronçons = transbordement.
  4. Retour au dépôt par le meilleur mode disponible (rail/fluvial si avantageux).
  5. Dernier kilomètre : toujours en camion, mini-tournée vers chaque client.

Quatre scénarios :
  routier    - camion seul, plus proche voisin, + dernier kilomètre
  cout       - hub-and-spoke, hub choisi pour minimiser le coût du trunk
  eco        - hub-and-spoke, hub choisi pour minimiser le CO2 du trunk
  multimodal - hub-and-spoke, trunk non-routier le moins cher (multimodalité forcée)
"""
from __future__ import annotations
import math
from typing import Callable, Optional, Set, Union

from ..models.city_graph import (
    City, CityClient, CityLeg, CityNetwork, CityRole, CityRoute, CitySolution, LastMileTour,
    _COST_PER_KM, _CO2_PER_KM, transfer_time_h, transfer_cost_eur,
)
from ..models.vehicle import TransportMode, Vehicle, _SPEED_KMH

_TRUCK_SPEED = _SPEED_KMH[TransportMode.TRUCK]


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance haversine (km) entre deux points (lat, lon)."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    x = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(x), math.sqrt(1 - x))


class CityVRPAlgorithm:

    # Étiquettes des méthodes de routage camion (familles d'algorithmes comparées).
    METHOD_LABELS = {
        "ppv":             "Plus proche voisin",
        "exacte":          "Held-Karp / PLNE (exacte)",
        "heuristique":     "Clarke-Wright (heuristique)",
        "metaheuristique": "Recuit simulé (métaheuristique)",
        "hybride":         "Clarke-Wright + recuit (hybride)",
    }

    def __init__(self, network: CityNetwork, scenario: str = "cout",
                 method: str = "ppv",
                 max_route_hours: Optional[float] = None) -> None:
        self.network = network
        self.scenario = scenario
        # method = famille d'algorithme pour la tournée camion ("ppv" = historique).
        self.method = method if method in self.METHOD_LABELS else "ppv"
        # Temps maximal d'une tournée (h), trunk + transbordement inclus. None = off.
        self.max_route_hours = max_route_hours

    @property
    def name(self) -> str:
        labels = {
            "routier":    "Plus Proche Voisin - Routier seul",
            "cout":       "Hub-and-Spoke - Optimisation cout",
            "eco":        "Hub-and-Spoke - Optimisation CO2",
            "multimodal": "Hub-and-Spoke - Multimodal",
            "hybride":    "Hub-and-Spoke - Hybride cout + CO2",
        }
        if self.method != "ppv":
            return f"Routage camion - {self.METHOD_LABELS[self.method]}"
        return labels.get(self.scenario, "Plus Proche Voisin")

    def solve(self, progress_callback: Optional[Callable] = None) -> CitySolution:
        if self.method != "ppv":
            # Une méthode d'algorithme explicite pilote la tournée des camions
            # (CVRP camion sur toutes les villes de livraison).
            solution = self._solve_with_method(progress_callback)
        elif self.scenario == "routier":
            solution = self._solve_standard()
        else:
            solution = self._solve_hub_and_spoke()
        # Le concept de dernier kilomètre est abandonné : le routage se fait
        # directement de client en client, la solution est déjà globale.
        return solution

    # ── Routage par famille de méthode (exacte / heuristique / méta / hybride) ─

    def _solve_with_method(self, progress_callback: Optional[Callable] = None) -> CitySolution:
        """Tournée camion (CVRP) résolue par la méthode choisie.

        En cas d'instance non applicable pour la méthode (ex. Held-Karp au-delà du
        mur combinatoire), repli sur le plus proche voisin pour que l'interface
        affiche quand même une solution, avec une mention dans le nom.
        """
        from .methods.compare import solve_routes

        trucks = [v for v in self.network.vehicles if v.mode == TransportMode.TRUCK]
        capacity = trucks[0].capacity if trucks else 0.0
        n_trucks = len(trucks)
        
        hub = None
        trunk_mode = None
        if self.scenario != "routier":
            hubs = [c for c in self.network.cities if c.role != CityRole.DEPOT and c.clients]
            trunk_candidates = []
            for city in hubs:
                for m in self.network.available_modes(self.network.depot, city):
                    if m == TransportMode.TRUCK:
                        continue
                    d = self.network.distance_km(self.network.depot, city, m)
                    if d < math.inf:
                        trunk_candidates.append((self._trunk_weight(d, m), city, m))
            if trunk_candidates:
                _, hub, trunk_mode = min(trunk_candidates, key=lambda x: x[0])

        # Offset temporel constant par route : trunk multimodal + transbordement.
        offset_h = 0.0
        if hub is not None and trunk_mode is not None:
            d_trunk = self.network.distance_km(self.network.depot, hub, trunk_mode)
            offset_h = (d_trunk / _SPEED_KMH[trunk_mode]
                        + transfer_time_h(trunk_mode, TransportMode.TRUCK))

        routes_cities, feasible, note = solve_routes(
            self.method, self.network, capacity, n_trucks, progress_callback=progress_callback,
            start_node=hub, max_route_hours=self.max_route_hours,
            route_time_offset_h=offset_h)

        if not feasible or not routes_cities:
            fallback = self._solve_hub_and_spoke() if self.scenario != "routier" else self._solve_standard()
            fallback.algorithm_name = (
                f"{self.METHOD_LABELS[self.method]} — non applicable "
                f"({note or 'repli plus proche voisin'})")
            return fallback

        solution = CitySolution(algorithm_name=self.name, scenario=self.scenario)
        depot = self.network.depot
        for ri, cities in enumerate(routes_cities):
            veh = trucks[ri % len(trucks)] if trucks else None
            route = CityRoute(vehicle=veh)
            current: Union[City, CityClient] = depot
            
            if hub and trunk_mode:
                dist = self.network.distance_km(current, hub, trunk_mode)
                route.legs.append(self._make_leg(current, hub, trunk_mode, dist))
                route.cities_served.append(hub)
                current = hub

            for city in cities:
                dist = self.network.get_truck_distance(current, city)
                route.legs.append(self._make_leg(current, city, TransportMode.TRUCK, dist))
                route.cities_served.append(city)
                current = city
            dist = self.network.get_truck_distance(current, depot)
            route.legs.append(self._make_leg(current, depot, TransportMode.TRUCK, dist))
            solution.routes.append(route)
        return solution

    # ── Routier : plus proche voisin camion seul ─────────────────────────────

    def _solve_standard(self) -> CitySolution:
        solution = CitySolution(algorithm_name=self.name, scenario=self.scenario)
        depot = self.network.depot
        trucks = [v for v in self.network.vehicles if v.mode == TransportMode.TRUCK]

        unvisited: Set[CityClient] = set(self.network.all_clients)

        for vehicle in trucks:
            if not unvisited:
                break
            route = self._build_route(vehicle, depot, unvisited)
            if route.num_clients > 0:
                solution.routes.append(route)

        return solution

    # ── Hub-and-spoke multimodal (cout / eco / multimodal) ───────────────────

    def _solve_hub_and_spoke(self) -> CitySolution:
        """Tronçon principal rail/fluvial vers un hub, puis distribution multimodale.

        Le hub est la ville directement reliée au dépôt par un mode non routier
        qui minimise l'objectif du scénario (coût ou CO2). La distribution et le
        retour empruntent ensuite, sur chaque tronçon, le meilleur mode disponible
        (camion par défaut, rail/fluvial s'il existe une liaison plus avantageuse).
        En l'absence de toute infrastructure rail/fluvial, la tournée se rabat sur
        un trajet camion pur.
        """
        solution = CitySolution(algorithm_name=self.name, scenario=self.scenario)
        depot = self.network.depot
        trucks = [v for v in self.network.vehicles if v.mode == TransportMode.TRUCK]

        unvisited: Set[CityClient] = set(self.network.all_clients)
        hubs = [c for c in self.network.cities if c.role != CityRole.DEPOT and c.clients]

        for truck in trucks:
            if not unvisited:
                break

            route = CityRoute(vehicle=truck)
            remaining = truck.capacity

            # 1) Tronçon principal : dépôt → hub par le meilleur mode non routier
            trunk_candidates = []
            for city in hubs:
                if city.total_demand > remaining:
                    continue
                for m in self.network.available_modes(depot, city):
                    if m == TransportMode.TRUCK:
                        continue
                    d = self.network.distance_km(depot, city, m)
                    if d < math.inf:
                        trunk_candidates.append((self._trunk_weight(d, m), city, m))

            current: Union[City, CityClient] = depot
            elapsed_h = 0.0  # temps écoulé : trunk + transbordement + distribution
            if trunk_candidates:
                _, hub, trunk_mode = min(trunk_candidates, key=lambda x: x[0])
                dist = self.network.distance_km(depot, hub, trunk_mode)
                route.legs.append(self._make_leg(depot, hub, trunk_mode, dist))
                route.cities_served.append(hub)
                current = hub
                elapsed_h = (dist / _SPEED_KMH[trunk_mode]
                             + transfer_time_h(trunk_mode, TransportMode.TRUCK))

            # 2) Distribution locale sur les clients restants
            while unvisited:
                best: Optional[CityClient] = None
                best_d = math.inf
                best_arrival = 0.0
                for c in unvisited:
                    if c.demand > remaining:
                        continue
                    d = self.network.get_truck_distance(current, c)
                    arrival = self._arrival_h(elapsed_h, d, c)
                    if arrival is None:  # fenêtre temporelle violée
                        continue
                    # Contrainte de temps : arrivée (attente incluse) + retour dépôt.
                    if self.max_route_hours is not None:
                        back = self.network.get_truck_distance(c, depot)
                        if arrival + back / _TRUCK_SPEED > self.max_route_hours:
                            continue
                    if d < best_d:
                        best_d = d
                        best = c
                        best_arrival = arrival
                if best is None:
                    break
                mode = TransportMode.TRUCK # Clients can only be reached by truck
                route.legs.append(self._make_leg(current, best, mode, best_d))
                route.cities_served.append(best)
                remaining -= best.demand
                elapsed_h = best_arrival
                unvisited.discard(best)
                current = best

            # 3) Retour au dépôt
            if route.cities_served:
                # Retour par camion direct au dépôt (simplification, pour éviter de re-chercher un hub)
                dist = self.network.get_truck_distance(current, depot)
                route.legs.append(self._make_leg(current, depot, TransportMode.TRUCK, dist))
                solution.routes.append(route)

        return solution

    def _trunk_weight(self, dist: float, mode: TransportMode) -> float:
        """Score du tronçon principal selon l'objectif du scénario (coût ou CO2).

        Pour les objectifs coût, le transbordement au hub (mode → camion de
        distribution) entre dans la balance : le mode non routier doit amortir
        son coût fixe de rupture de charge pour être retenu.
        """
        if self.scenario == "eco":
            return dist * _CO2_PER_KM[mode]
        if self.scenario == "hybride":
            # Multi-objectif 50/50 : coût (transbordement inclus) et CO2, chacun
            # normalisé par le facteur camion → deux termes en « km-équivalents »
            # comparables (méthode scalaire la plus simple du multi-objectifs).
            ct = _COST_PER_KM[TransportMode.TRUCK]
            et = _CO2_PER_KM[TransportMode.TRUCK]
            cost = dist * _COST_PER_KM[mode] + transfer_cost_eur(mode, TransportMode.TRUCK)
            return 0.5 * cost / ct + 0.5 * (dist * _CO2_PER_KM[mode]) / et
        # cout & multimodal : le moins cher, coût fixe de transbordement inclus
        return (dist * _COST_PER_KM[mode]
                + transfer_cost_eur(mode, TransportMode.TRUCK))

    # ── Dernier kilomètre : mini-tournée camion vers les clients ─────────────

    def _add_last_mile(self, solution: CitySolution) -> None:
        """Ajoute la tournée camion du dernier kilomètre pour chaque ville servie."""
        for route in solution.routes:
            for city in route.cities_served:
                tour = self._build_last_mile_tour(city)
                if tour is not None:
                    route.last_mile.append(tour)

    def _build_last_mile_tour(self, city: City) -> Optional[LastMileTour]:
        """Plus proche voisin sur les clients d'une ville, départ et retour au centre."""
        pending = list(city.clients)
        if not pending:
            return None
        ordered = []
        distances = []
        cur_lat, cur_lon = city.lat, city.lon
        while pending:
            nxt = min(pending, key=lambda c: _haversine_km(cur_lat, cur_lon, c.lat, c.lon))
            distances.append(_haversine_km(cur_lat, cur_lon, nxt.lat, nxt.lon))
            ordered.append(nxt)
            cur_lat, cur_lon = nxt.lat, nxt.lon
            pending.remove(nxt)
        # Pas de retour au centre-ville : le dernier kilomètre s'arrête au dernier
        # client livré (le centre n'est pas un client, ce trajet n'aurait pas de sens).
        return LastMileTour(hub=city, stops=ordered, distances=distances)

    # ── Shared helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _arrival_h(elapsed_h: float, dist_km: float, client) -> Optional[float]:
        """Heure d'arrivée chez un client, fenêtre temporelle comprise.

        Arrivée avant tw_start → attente (l'heure saute à tw_start, et cette
        attente consomme le budget temps de la tournée). Arrivée après tw_end →
        None (candidat refusé). Client sans fenêtre : simple cumul du trajet.
        """
        arrival = elapsed_h + dist_km / _TRUCK_SPEED
        tw_start = getattr(client, "tw_start", None)
        tw_end = getattr(client, "tw_end", None)
        if tw_start is not None and arrival < tw_start:
            arrival = tw_start
        if tw_end is not None and arrival > tw_end:
            return None
        return arrival

    def _best_mode(self, from_city: City, to_city: City) -> Optional[TransportMode]:
        available = self.network.available_modes(from_city, to_city)
        if not available:
            return None
        if self.scenario == "routier":
            return TransportMode.TRUCK if TransportMode.TRUCK in available else None
        if self.scenario == "eco":
            return min(
                available,
                key=lambda m: self.network.distance_km(from_city, to_city, m) * _CO2_PER_KM[m],
            )
        if self.scenario == "hybride":
            ct = _COST_PER_KM[TransportMode.TRUCK]
            et = _CO2_PER_KM[TransportMode.TRUCK]
            return min(
                available,
                key=lambda m: (0.5 * self.network.distance_km(from_city, to_city, m) * _COST_PER_KM[m] / ct
                               + 0.5 * self.network.distance_km(from_city, to_city, m) * _CO2_PER_KM[m] / et),
            )
        # "cout" and fallback: cheapest cost/km
        return min(
            available,
            key=lambda m: self.network.distance_km(from_city, to_city, m) * _COST_PER_KM[m],
        )

    def _leg_score(self, from_city: City, to_city: City, mode: TransportMode) -> float:
        d = self.network.distance_km(from_city, to_city, mode)
        return d * _CO2_PER_KM[mode] if self.scenario == "eco" else d

    def _make_leg(
        self, city_from: Union[City, CityClient], city_to: Union[City, CityClient], mode: TransportMode, dist: float
    ) -> CityLeg:
        """Build a CityLeg with geometry matching the chosen transport mode."""
        conn = None
        if hasattr(city_from, "role") and hasattr(city_to, "role"):
            conn = self.network.connection(city_from, city_to)
        wpts = list(conn.get_waypoints(mode)) if conn else []
        return CityLeg(
            city_from=city_from,
            city_to=city_to,
            mode=mode,
            distance_km=dist,
            waypoints=wpts,
        )

    def _build_route(
        self,
        vehicle: Vehicle,
        depot: City,
        unvisited: Set[CityClient],
    ) -> CityRoute:
        route = CityRoute(vehicle=vehicle)
        current: Union[City, CityClient] = depot
        remaining = vehicle.capacity
        elapsed_h = 0.0  # temps écoulé depuis le départ du dépôt

        while True:
            best_client: Optional[CityClient] = None
            best_score = math.inf
            best_arrival = 0.0

            for candidate in list(unvisited):
                if candidate.demand > remaining:
                    continue
                dist = self.network.get_truck_distance(current, candidate)
                arrival = self._arrival_h(elapsed_h, dist, candidate)
                if arrival is None:  # fenêtre temporelle violée
                    continue
                # Contrainte de temps : arrivée (attente incluse) + retour dépôt
                # doivent tenir dans le budget.
                if self.max_route_hours is not None:
                    back = self.network.get_truck_distance(candidate, depot)
                    if arrival + back / _TRUCK_SPEED > self.max_route_hours:
                        continue
                score = dist * _CO2_PER_KM[TransportMode.TRUCK] if self.scenario == "eco" else dist
                if score < best_score:
                    best_score = score
                    best_client = candidate
                    best_arrival = arrival

            if best_client is None:
                break

            dist = self.network.get_truck_distance(current, best_client)
            route.legs.append(self._make_leg(current, best_client, TransportMode.TRUCK, dist))
            route.cities_served.append(best_client)
            remaining -= best_client.demand
            elapsed_h = best_arrival
            unvisited.discard(best_client)
            current = best_client

        if route.cities_served:
            dist = self.network.get_truck_distance(current, depot)
            route.legs.append(self._make_leg(current, depot, TransportMode.TRUCK, dist))

        return route
