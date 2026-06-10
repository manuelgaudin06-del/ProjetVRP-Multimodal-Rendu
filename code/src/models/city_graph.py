"""City-graph data model for multimodal VRP on real geographic networks."""
from __future__ import annotations
import math
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple, Union

from .vehicle import TransportMode, Vehicle

# Limite les requêtes Overpass simultanées (rail/fluvial). Au-delà, les serveurs
# publics renvoient des 429 et le routeur réel retombe sur les tracés artisanaux.
_OVERPASS_SEM = threading.Semaphore(3)

_COST_PER_KM: Dict[TransportMode, float] = {
    TransportMode.TRUCK: 1.20,
    TransportMode.RAIL:  0.60,
    TransportMode.RIVER: 0.40,
}
_CO2_PER_KM: Dict[TransportMode, float] = {
    TransportMode.TRUCK: 0.250,
    TransportMode.RAIL:  0.050,
    TransportMode.RIVER: 0.060,
}
_SPEED_KMH: Dict[TransportMode, float] = {
    TransportMode.TRUCK: 80.0,
    TransportMode.RAIL:  120.0,
    TransportMode.RIVER: 15.0,
}

# Temps et coût de transbordement standard par couple de modes, aux plateformes
# multimodales. Clés symétriques (frozenset) : l'ordre des modes n'importe pas.
# Le temps impacte la durée des routes (total_time), le coût € impacte total_cost
# (rupture de charge : grue/portique, manutention) — le CO2 reste hors modèle.
_TRANSFER_TIME_H: Dict[frozenset, float] = {
    frozenset({TransportMode.TRUCK, TransportMode.RIVER}): 2.0,
    frozenset({TransportMode.RIVER, TransportMode.RAIL}):  3.0,
    frozenset({TransportMode.TRUCK, TransportMode.RAIL}):  1.0,
}

_TRANSFER_COST_EUR: Dict[frozenset, float] = {
    frozenset({TransportMode.TRUCK, TransportMode.RIVER}): 80.0,
    frozenset({TransportMode.RIVER, TransportMode.RAIL}):  100.0,
    frozenset({TransportMode.TRUCK, TransportMode.RAIL}):  50.0,
}


def transfer_time_h(mode_a: TransportMode, mode_b: TransportMode) -> float:
    """Temps de transbordement (h) entre deux modes. 0 si modes identiques."""
    if mode_a == mode_b:
        return 0.0
    return _TRANSFER_TIME_H.get(frozenset({mode_a, mode_b}), 0.0)


def transfer_cost_eur(mode_a: TransportMode, mode_b: TransportMode) -> float:
    """Coût fixe (€) d'un transbordement entre deux modes. 0 si modes identiques."""
    if mode_a == mode_b:
        return 0.0
    return _TRANSFER_COST_EUR.get(frozenset({mode_a, mode_b}), 0.0)


class CityRole(Enum):
    DEPOT = "depot"
    HUB   = "hub"


@dataclass
class CityClient:
    id: int
    name: str
    demand: float
    lat: float
    lon: float
    city_id: int
    # Fenêtre temporelle optionnelle [tw_start, tw_end] en heures depuis le
    # départ du dépôt (t₀). None = client sans contrainte horaire.
    tw_start: Optional[float] = None
    tw_end: Optional[float] = None

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CityClient):
            return NotImplemented
        return self.id == other.id


@dataclass
class City:
    id: int
    name: str
    lat: float
    lon: float
    role: CityRole
    clients: List[CityClient] = field(default_factory=list)
    rail_hub: Optional[Tuple[float, float]] = None
    river_hub: Optional[Tuple[float, float]] = None

    @property
    def total_demand(self) -> float:
        return sum(c.demand for c in self.clients)

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, City):
            return NotImplemented
        return self.id == other.id

    def __repr__(self) -> str:
        return f"City({self.id}, {self.name!r}, {self.role.value})"


@dataclass
class Connection:
    """Transport link between two cities.

    waypoints       : road geometry from OSRM (truck), populated by fetch_route_geometries()
    rail_waypoints  : OSM railway geometry from Overpass (fallback: hand-crafted)
    river_waypoints : OSM waterway geometry from Overpass (fallback: hand-crafted)
    """
    from_id: int
    to_id: int
    distances_km: Dict[TransportMode, float]
    waypoints: List[Tuple[float, float]] = field(default_factory=list)
    rail_waypoints: List[Tuple[float, float]] = field(default_factory=list)
    river_waypoints: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def modes(self) -> List[TransportMode]:
        return list(self.distances_km.keys())

    def get_waypoints(self, mode: TransportMode) -> List[Tuple[float, float]]:
        """Return the geometry appropriate for the given transport mode."""
        if mode == TransportMode.RAIL and self.rail_waypoints:
            return self.rail_waypoints
        if mode == TransportMode.RIVER and self.river_waypoints:
            return self.river_waypoints
        return self.waypoints  # TRUCK or fallback


@dataclass
class CityLeg:
    city_from: Union[City, CityClient]
    city_to: Union[City, CityClient]
    mode: TransportMode
    distance_km: float
    waypoints: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def cost(self) -> float:
        return self.distance_km * _COST_PER_KM[self.mode]

    @property
    def co2(self) -> float:
        return self.distance_km * _CO2_PER_KM[self.mode]

    @property
    def time_h(self) -> float:
        return self.distance_km / _SPEED_KMH[self.mode]


@dataclass
class LastMileTour:
    """Mini-tournée camion du dernier kilomètre depuis un hub/ville vers ses clients.

    Le camion part du centre de la ville (hub), livre chaque client dans l'ordre du
    plus proche voisin, puis revient au point de départ. Toujours en mode TRUCK :
    le dernier kilomètre n'est jamais ferroviaire ni fluvial.

    distances : len(stops) + 1 tronçons — hub→stop0, stop_i→stop_{i+1}, …, dernier→hub.
    """
    hub: City
    stops: List[CityClient] = field(default_factory=list)
    distances: List[float] = field(default_factory=list)
    waypoints: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def total_distance(self) -> float:
        return sum(self.distances)

    @property
    def cost(self) -> float:
        return self.total_distance * _COST_PER_KM[TransportMode.TRUCK]

    @property
    def co2(self) -> float:
        return self.total_distance * _CO2_PER_KM[TransportMode.TRUCK]

    @property
    def time_h(self) -> float:
        return self.total_distance / _SPEED_KMH[TransportMode.TRUCK]

    @property
    def polyline(self) -> List[Tuple[float, float]]:
        """Tracé (lat, lon) : tracé routier OSRM s'il a été récupéré, sinon ligne droite.

        Part du centre-ville (point d'entrée du camion dans la zone) et enchaîne les
        clients ; pas de retour au centre.
        """
        if self.waypoints:
            return self.waypoints
        pts = [(self.hub.lat, self.hub.lon)]
        pts.extend((c.lat, c.lon) for c in self.stops)
        return pts


@dataclass
class CityRoute:
    vehicle: Vehicle
    legs: List[CityLeg] = field(default_factory=list)
    cities_served: List[Union[City, CityClient]] = field(default_factory=list)
    last_mile: List[LastMileTour] = field(default_factory=list)

    @property
    def last_mile_distance(self) -> float:
        return sum(t.total_distance for t in self.last_mile)

    @property
    def last_mile_cost(self) -> float:
        return sum(t.cost for t in self.last_mile)

    @property
    def last_mile_co2(self) -> float:
        return sum(t.co2 for t in self.last_mile)

    @property
    def last_mile_time(self) -> float:
        return sum(t.time_h for t in self.last_mile)

    @property
    def total_distance(self) -> float:
        return sum(leg.distance_km for leg in self.legs) + self.last_mile_distance

    @property
    def total_cost(self) -> float:
        return (sum(leg.cost for leg in self.legs) + self.last_mile_cost
                + self.transfer_cost)

    @property
    def total_co2(self) -> float:
        return sum(leg.co2 for leg in self.legs) + self.last_mile_co2

    @property
    def total_time(self) -> float:
        return (sum(leg.time_h for leg in self.legs)
                + self.transfer_time + self.last_mile_time)

    @property
    def transfers(self) -> List[Tuple["City", TransportMode, TransportMode, float]]:
        """Transbordements de la route : (ville, mode_avant, mode_apres, temps_h).

        Un transbordement a lieu à chaque jonction de deux legs consécutifs de
        modes différents ; la ville est le point de jonction (legs[i].city_from).
        """
        result: List[Tuple["City", TransportMode, TransportMode, float]] = []
        for i in range(1, len(self.legs)):
            prev_mode = self.legs[i - 1].mode
            curr_mode = self.legs[i].mode
            if prev_mode != curr_mode:
                t = transfer_time_h(prev_mode, curr_mode)
                result.append((self.legs[i].city_from, prev_mode, curr_mode, t))
        return result

    @property
    def transfer_time(self) -> float:
        return sum(t for _, _, _, t in self.transfers)

    @property
    def transfer_cost(self) -> float:
        return sum(transfer_cost_eur(m_a, m_b) for _, m_a, m_b, _ in self.transfers)

    @property
    def total_demand(self) -> float:
        return sum(c.total_demand if hasattr(c, "total_demand") else c.demand for c in self.cities_served)

    @property
    def num_clients(self) -> int:
        return sum(len(c.clients) if hasattr(c, "clients") else 1 for c in self.cities_served)

    @property
    def modes_used(self) -> set:
        return {leg.mode for leg in self.legs}

    @property
    def ordered_cities(self) -> List[City]:
        """Séquence ordonnée des villes visitées, dérivée des legs.

        Inclut le point de départ (dépôt) puis chaque ville d'arrivée. Les
        répétitions consécutives (ex. retour au dépôt) sont dédupliquées afin
        de lister les clients dans l'ordre réel de la tournée.
        """
        if not self.legs:
            return []
        seq: List[City] = [self.legs[0].city_from]
        for leg in self.legs:
            if not seq or seq[-1].id != leg.city_to.id:
                seq.append(leg.city_to)
        return seq

    def __repr__(self) -> str:
        if not self.legs:
            return f"CityRoute({self.vehicle.name}: empty)"
        stops = " -> ".join(leg.city_to.name for leg in self.legs)
        return f"CityRoute({self.vehicle.name}: {self.legs[0].city_from.name} -> {stops})"


@dataclass
class CitySolution:
    routes: List[CityRoute] = field(default_factory=list)
    algorithm_name: str = ""
    scenario: str = ""

    @property
    def total_cost(self) -> float:
        return sum(r.total_cost for r in self.routes)

    @property
    def total_co2(self) -> float:
        return sum(r.total_co2 for r in self.routes)

    @property
    def total_distance(self) -> float:
        return sum(r.total_distance for r in self.routes)

    @property
    def num_routes(self) -> int:
        return len(self.routes)

    @property
    def num_clients_served(self) -> int:
        return sum(r.num_clients for r in self.routes)

    @property
    def platforms_used(self) -> List["City"]:
        """Villes distinctes où un transbordement multimodal a lieu (ordre stable)."""
        seen: Dict[int, "City"] = {}
        for route in self.routes:
            for city, _, _, _ in route.transfers:
                seen.setdefault(city.id, city)
        return list(seen.values())

    def routes_by_city(self) -> Dict[int, "CityRoute"]:
        """Mappe chaque city_id desservie vers la route (camion) qui la sert.

        Réutilisé par l'onglet Résultats et la carte pour relier chaque client
        à son camion. Si plusieurs routes servent une même ville, la première
        rencontrée est conservée.
        """
        mapping: Dict[int, "CityRoute"] = {}
        for route in self.routes:
            for city in route.cities_served:
                mapping.setdefault(city.id, route)
        return mapping

    @property
    def num_transfers(self) -> int:
        return sum(len(r.transfers) for r in self.routes)

    @property
    def total_transfer_time(self) -> float:
        return sum(r.transfer_time for r in self.routes)

    @property
    def total_transfer_cost(self) -> float:
        return sum(r.transfer_cost for r in self.routes)

    @property
    def total_time(self) -> float:
        return sum(r.total_time for r in self.routes)

    def summary(self) -> dict:
        return {
            "algorithm":         self.algorithm_name,
            "scenario":          self.scenario,
            "routes":            self.num_routes,
            "clients_served":    self.num_clients_served,
            "total_distance_km": round(self.total_distance, 2),
            "total_cost_eur":    round(self.total_cost, 2),
            "total_co2_kg":      round(self.total_co2, 2),
            "num_transfers":     self.num_transfers,
            "total_transfer_time_h": round(self.total_transfer_time, 2),
            "total_transfer_cost_eur": round(self.total_transfer_cost, 2),
            "total_time_h":      round(self.total_time, 2),
        }

    def __repr__(self) -> str:
        return (
            f"CitySolution({self.algorithm_name!r}, {self.num_routes} routes, "
            f"cost={self.total_cost:.2f}EUR, co2={self.total_co2:.2f}kg)"
        )


class CityNetwork:

    def __init__(
        self,
        cities: List[City],
        connections: List[Connection],
        vehicles: List[Vehicle],
    ) -> None:
        self.cities = cities
        self.connections = connections
        self.vehicles = vehicles
        self._city_by_id: Dict[int, City] = {c.id: c for c in cities}
        self._index: Dict[Tuple[int, int], Connection] = {}
        for c in connections:
            self._index[(c.from_id, c.to_id)] = c
            self._index[(c.to_id, c.from_id)] = Connection(
                from_id=c.to_id,
                to_id=c.from_id,
                distances_km=dict(c.distances_km),
                waypoints=list(reversed(c.waypoints)),
                rail_waypoints=list(reversed(c.rail_waypoints)),
                river_waypoints=list(reversed(c.river_waypoints)),
            )
            
        # Auto-détection des plateformes multimodales depuis les tracés
        for c in connections:
            a = self._city_by_id[c.from_id]
            b = self._city_by_id[c.to_id]
            if TransportMode.RAIL in c.distances_km and c.rail_waypoints:
                a.rail_hub = c.rail_waypoints[0]
                b.rail_hub = c.rail_waypoints[-1]
            if TransportMode.RIVER in c.distances_km and c.river_waypoints:
                a.river_hub = c.river_waypoints[0]
                b.river_hub = c.river_waypoints[-1]

    def get_city(self, city_id: int) -> City:
        return self._city_by_id[city_id]

    def connection(self, a: City, b: City) -> Optional[Connection]:
        return self._index.get((a.id, b.id))

    def available_modes(self, a: City, b: City) -> List[TransportMode]:
        conn = self.connection(a, b)
        modes: List[TransportMode] = list(conn.modes) if conn else []
        if TransportMode.TRUCK not in modes:
            modes.insert(0, TransportMode.TRUCK)
        return modes

    def distance_km(self, a: City, b: City, mode: TransportMode) -> float:
        conn = self.connection(a, b)
        if conn is not None and mode in conn.distances_km:
            return conn.distances_km[mode]
        if mode == TransportMode.TRUCK:
            return self._haversine_km(a, b) * 1.25
        return math.inf

    def get_truck_distance(self, a, b) -> float:
        """Distance routière exacte depuis OSRM Table, ou repli Haversine. Fonctionne avec City et CityClient."""
        def _get_id(node):
            if hasattr(node, "role"):  # City
                return "depot" if node.role.value == "depot" else f"railhub_{node.id}" # Simplification, on peut utiliser le client le plus proche
            return f"client_{node.id}" # CityClient
            
        ida, idb = _get_id(a), _get_id(b)
        if hasattr(self, "distance_matrix") and (ida, idb) in self.distance_matrix:
            return self.distance_matrix[(ida, idb)]
            
        # Fallback haversine
        R = 6371.0
        phi1 = math.radians(a.lat)
        phi2 = math.radians(b.lat)
        dphi = math.radians(b.lat - a.lat)
        dlam = math.radians(b.lon - a.lon)
        x = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
        return (R * 2 * math.atan2(math.sqrt(x), math.sqrt(1 - x))) * 1.25

    def _haversine_km(self, a: City, b: City) -> float:
        R = 6371.0
        phi1 = math.radians(a.lat)
        phi2 = math.radians(b.lat)
        dphi = math.radians(b.lat - a.lat)
        dlam = math.radians(b.lon - a.lon)
        x = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
        return R * 2 * math.atan2(math.sqrt(x), math.sqrt(1 - x))

    def _fetch_overpass_geometry(
        self,
        ca: City,
        cb: City,
        tag_filter: str,
        timeout: float = 20.0,
        max_dev_km: float = 40.0,
        min_coverage: float = 1.0,
        dedup_bucket_km: float = 0.0,
        dominant_name_only: bool = False,
    ) -> List[Tuple[float, float]]:
        """Query Overpass API for OSM way geometry between two cities.

        min_coverage       : minimum projection coverage (km along A-B) for a way to be kept.
        dedup_bucket_km    : if >0, keep only the best-aligned way per bucket along A-B.
                             Prevents parallel rail tracks from creating polygon artifacts.
        dominant_name_only : if True, after filtering keep only ways whose OSM name is the
                             most frequent among accepted ways. Eliminates tributary rivers
                             and canals that pass through the bounding box but are not the
                             main waterway (e.g. La Risle in the Seine corridor).
        Returns empty list on any error so the hand-crafted fallback is preserved.
        """
        import urllib.request
        import urllib.parse
        import json as _json

        buf = 0.4
        lat_min = min(ca.lat, cb.lat) - buf
        lat_max = max(ca.lat, cb.lat) + buf
        lon_min = min(ca.lon, cb.lon) - buf
        lon_max = max(ca.lon, cb.lon) + buf

        query = (
            f"[out:json][timeout:{int(timeout)}];\n"
            f"way[{tag_filter}]({lat_min:.4f},{lon_min:.4f},{lat_max:.4f},{lon_max:.4f});\n"
            f"out geom;"
        )
        try:
            encoded = urllib.parse.urlencode({"data": query}).encode("utf-8")
            req = urllib.request.Request(
                "https://overpass-api.de/api/interpreter",
                data=encoded,
                headers={
                    "User-Agent": "VRP-UPHF/1.0",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = _json.loads(resp.read())
        except Exception:
            return []

        cos_lat = math.cos(math.radians((ca.lat + cb.lat) / 2.0))
        ab_lat = (cb.lat - ca.lat) * 111.32
        ab_lon = (cb.lon - ca.lon) * 111.32 * cos_lat
        ab_len = math.hypot(ab_lat, ab_lon)
        if ab_len < 1.0:
            return [(ca.lat, ca.lon), (cb.lat, cb.lon)]
        # Tolérance de dépassement : 10 % de la distance, bornée entre 1 km et 5 km.
        # Empêche d'inclure des tronçons de canal au-delà de la ville destination.
        overshoot = min(5.0, max(1.0, ab_len * 0.10))

        # Grouper les noeuds par way OSM — ne jamais mélanger des noeuds de ways
        # différents : le tri global par projection crée des artefacts polygonaux
        # quand plusieurs lignes parallèles couvrent la bounding box.
        way_groups: List[Tuple[float, float, List[Tuple[float, float]], str]] = []
        for el in result.get("elements", []):
            if el.get("type") != "way" or "geometry" not in el:
                continue
            way_pts = [(n["lat"], n["lon"]) for n in el["geometry"]]
            if len(way_pts) < 2:
                continue
            way_projs: List[float] = []
            way_perps: List[float] = []
            for lat, lon in way_pts:
                pt_lat = (lat - ca.lat) * 111.32
                pt_lon = (lon - ca.lon) * 111.32 * cos_lat
                way_projs.append((pt_lat * ab_lat + pt_lon * ab_lon) / ab_len)
                way_perps.append(abs(pt_lat * ab_lon - pt_lon * ab_lat) / ab_len)
            min_proj = min(way_projs)
            max_proj = max(way_projs)
            mean_perp = sum(way_perps) / len(way_perps)
            coverage = max_proj - min_proj
            if (mean_perp > max_dev_km or coverage < min_coverage
                    or max_proj < -overshoot or min_proj > ab_len + overshoot):
                continue
            way_name = el.get("tags", {}).get("name", "")
            way_groups.append((min_proj, mean_perp, way_pts, way_name))

        if not way_groups:
            return []

        # Filtre par nom dominant : élimine les voies concurrentes nommées différemment.
        # Ex rivière : "La Risle" filtrée quand "La Seine" domine (57 vs 31 ways).
        # Pour le rail : les ways SANS nom (tronçons légitimes sans tag name dans OSM)
        # sont conservés — seuls les ways avec un nom CONCURRENT sont retirés.
        if dominant_name_only:
            from collections import Counter as _Counter
            name_freq = _Counter(w[3] for w in way_groups if w[3])
            if name_freq:
                top_name = name_freq.most_common(1)[0][0]
                way_groups = [w for w in way_groups if not w[3] or w[3] == top_name]

        if not way_groups:
            return []

        # Déduplication par zone de projection : pour le ferroviaire, garder un seul way
        # (le mieux aligné) par tranche de dedup_bucket_km le long de A-B.
        # Élimine les voies de garage, faisceaux de triage et lignes parallèles
        # qui créent des artefacts polygonaux autour des grandes gares.
        if dedup_bucket_km > 0.0:
            buckets: dict = {}
            for proj_start, mean_perp, way_pts, way_name in way_groups:
                bucket = int(proj_start / dedup_bucket_km)
                if bucket not in buckets or mean_perp < buckets[bucket][1]:
                    buckets[bucket] = (proj_start, mean_perp, way_pts, way_name)
            way_groups = sorted(buckets.values(), key=lambda w: w[0])

        # Trier les ways de A vers B ; à projection égale, privilégier le mieux aligné
        way_groups.sort(key=lambda w: (w[0], w[1]))

        # Redresser la direction interne de chaque way : un way OSM peut être stocké B→A,
        # ce qui crée un zigzag quand on enchaîne des ways triés de A vers B.
        corrected: list = []
        for proj_start, mean_perp, way_pts, way_name in way_groups:
            if len(way_pts) >= 2:
                p0 = ((way_pts[0][0] - ca.lat) * 111.32 * ab_lat
                      + (way_pts[0][1] - ca.lon) * 111.32 * cos_lat * ab_lon) / ab_len
                p1 = ((way_pts[-1][0] - ca.lat) * 111.32 * ab_lat
                      + (way_pts[-1][1] - ca.lon) * 111.32 * cos_lat * ab_lon) / ab_len
                if p0 > p1:
                    way_pts = list(reversed(way_pts))
            corrected.append((proj_start, mean_perp, way_pts, way_name))
        way_groups = corrected

        # Traiter les noeuds way par way sans tri global : un tri global par projection
        # recombinerait des noeuds de lignes parallèles et recréerait le polygone.
        result_pts: List[Tuple[float, float]] = []
        for _, _, way_pts, _ in way_groups:
            for lat, lon in way_pts:
                pt_lat = (lat - ca.lat) * 111.32
                pt_lon = (lon - ca.lon) * 111.32 * cos_lat
                proj = (pt_lat * ab_lat + pt_lon * ab_lon) / ab_len
                perp = abs(pt_lat * ab_lon - pt_lon * ab_lat) / ab_len
                if not (-overshoot <= proj <= ab_len + overshoot and perp <= max_dev_km):
                    continue
                if result_pts:
                    prev = result_pts[-1]
                    d = math.hypot(
                        (lat - prev[0]) * 111320,
                        (lon - prev[1]) * 111320 * cos_lat,
                    )
                    if d <= 250:
                        continue
                result_pts.append((lat, lon))

        if not result_pts:
            return []

        # N'ajouter le centre-ville en début/fin de tracé que si la route ne se termine
        # pas déjà près de la ville. Évite le "rayon" centre-ville → gare qui crée des
        # polygones autour des grandes gares (Rouen-Sotteville, Lille-Flandres…).
        def _dist_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
            return math.hypot((lat1 - lat2) * 111.32, (lon1 - lon2) * 111.32 * cos_lat)

        if _dist_km(result_pts[0][0], result_pts[0][1], ca.lat, ca.lon) > 2.0:
            result_pts.insert(0, (ca.lat, ca.lon))
        if _dist_km(result_pts[-1][0], result_pts[-1][1], cb.lat, cb.lon) > 2.0:
            result_pts.append((cb.lat, cb.lon))

        return result_pts

    def _osm_graph_route(
        self,
        ca: "City",
        cb: "City",
        osm_filter: str,
        timeout: float = 20.0,
        bbox_margin_km: float = 20.0,
        mode: str = "rail",
    ) -> List[Tuple[float, float]]:
        """Shortest path on an OSM infrastructure graph (Overpass → NetworkX → Dijkstra).

        Logique intégrée depuis CodeItineraireTrain.py et CodeItineraireFluvial.py.

        Rail : snap sur le graphe complet d'abord → vérifie le chemin → réduit à la
               plus grande CC seulement en cas de rupture topologique.
        River : réduit immédiatement à la plus grande CC (cours d'eau continu).

        Retourne une liste vide en cas d'échec → le fallback OSRM prend le relais.
        """
        try:
            import networkx as nx
            import requests as _requests
            import time as _time
        except ImportError:
            return []

        if self._haversine_km(ca, cb) < 0.5:
            return []

        # Timeouts calqués sur les scripts fonctionnels (CodeItineraireTrain/Fluvial)
        query_timeout = 180 if mode == "rail" else 120
        http_timeout = 90 if mode == "rail" else 60

        # Bounding box corridor A→B + marge adaptative
        cos_lat = math.cos(math.radians((ca.lat + cb.lat) / 2.0))
        margin_lat = bbox_margin_km / 111.32
        margin_lon = bbox_margin_km / max(111.32 * cos_lat, 1.0)
        lat_min = min(ca.lat, cb.lat) - margin_lat
        lat_max = max(ca.lat, cb.lat) + margin_lat
        lon_min = min(ca.lon, cb.lon) - margin_lon
        lon_max = max(ca.lon, cb.lon) + margin_lon

        query = (
            f"[out:json][timeout:{query_timeout}];\n"
            f"way[{osm_filter}]({lat_min:.4f},{lon_min:.4f},{lat_max:.4f},{lon_max:.4f});\n"
            f"(._;>;);\n"
            f"out body;\n"
        )
        _overpass_servers = [
            "https://lz4.overpass-api.de/api/interpreter",
            "https://z.overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "http://overpass-api.de/api/interpreter",
        ]
        _headers = {
            "User-Agent": "RouteurFerroviaireFluvial/1.0 (contact: manuel.gaudin@groupecat.com)",
            "Accept-Encoding": "gzip, deflate",
        }
        data = None
        with _OVERPASS_SEM:
            for _url in _overpass_servers:
                try:
                    resp = _requests.post(_url, data={"data": query}, headers=_headers, timeout=http_timeout)
                    if resp.status_code == 200:
                        data = resp.json()
                        break
                    elif resp.status_code == 429:
                        _time.sleep(3)
                except Exception:
                    continue
        if data is None:
            return []

        # Construction du graphe NetworkX avec poids Haversine (km)
        G = nx.Graph()
        osm_nodes: dict = {}
        for el in data.get("elements", []):
            if el.get("type") == "node":
                osm_nodes[el["id"]] = (el["lat"], el["lon"])
                G.add_node(el["id"], pos=(el["lat"], el["lon"]))
        for el in data.get("elements", []):
            if el.get("type") == "way":
                nds = el.get("nodes", [])
                for i in range(len(nds) - 1):
                    u, v = nds[i], nds[i + 1]
                    if u in osm_nodes and v in osm_nodes:
                        a_pos, b_pos = osm_nodes[u], osm_nodes[v]
                        phi1, phi2 = math.radians(a_pos[0]), math.radians(b_pos[0])
                        dphi = math.radians(b_pos[0] - a_pos[0])
                        dlam = math.radians(b_pos[1] - a_pos[1])
                        hav = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
                        dist_km = 6371.0 * 2 * math.atan2(math.sqrt(hav), math.sqrt(1 - hav))
                        if not G.has_edge(u, v):
                            G.add_edge(u, v, weight=dist_km)

        if G.number_of_nodes() == 0:
            return []

        def _snap(graph: nx.Graph, lat: float, lon: float) -> int:
            best_id, best_d = -1, float("inf")
            for nid in graph.nodes:
                nlat, nlon = osm_nodes[nid]
                phi1, phi2 = math.radians(lat), math.radians(nlat)
                dphi = math.radians(nlat - lat)
                dlam = math.radians(nlon - lon)
                hav = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
                d = 6371.0 * 2 * math.atan2(math.sqrt(hav), math.sqrt(1 - hav))
                if d < best_d:
                    best_d = d
                    best_id = nid
            return best_id

        if mode == "rail":
            # Snap sur le graphe COMPLET d'abord (CodeItineraireTrain.py) :
            # trouve le rail physiquement le plus proche, même sur une ligne isolée.
            snap_a = _snap(G, ca.lat, ca.lon)
            snap_b = _snap(G, cb.lat, cb.lon)
            if not nx.has_path(G, snap_a, snap_b):
                # Rupture topologique : repli sur la composante connexe principale
                largest_cc = max(nx.connected_components(G), key=len)
                G = G.subgraph(largest_cc).copy()
                snap_a = _snap(G, ca.lat, ca.lon)
                snap_b = _snap(G, cb.lat, cb.lon)
        else:
            # River : réduction CC directe (CodeItineraireFluvial.py)
            if not nx.is_connected(G):
                largest_cc = max(nx.connected_components(G), key=len)
                G = G.subgraph(largest_cc).copy()
            snap_a = _snap(G, ca.lat, ca.lon)
            snap_b = _snap(G, cb.lat, cb.lon)

        try:
            path_ids = nx.shortest_path(G, snap_a, snap_b, weight="weight")
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return []

        return [G.nodes[nid]["pos"] for nid in path_ids]

    def materialize_truck_pairs(self) -> None:
        """Crée les connexions camion implicites pour toute paire de villes absente.

        L'algorithme route entre n'importe quelle paire de villes (available_modes
        retourne TRUCK partout via haversine). Sans cette étape, les paires hors
        template n'ont aucune connexion — donc aucune géométrie — et s'affichent en
        ligne droite. On n'ajoute que le sens canonique (from_id < to_id) à
        self.connections ; le sens inverse va dans self._index. Idempotent : les
        paires déjà présentes (template ou appel précédent) sont laissées intactes.
        """
        truck = TransportMode.TRUCK
        for ca in list(self.cities):
            for cb in list(self.cities):
                if ca.id >= cb.id:
                    continue
                if (ca.id, cb.id) in self._index:
                    continue
                d_km = round(self._haversine_km(ca, cb) * 1.25)
                fwd = Connection(ca.id, cb.id, {truck: d_km})
                rev = Connection(cb.id, ca.id, {truck: d_km})
                self.connections.append(fwd)
                self._index[(ca.id, cb.id)] = fwd
                self._index[(cb.id, ca.id)] = rev

    def fetch_route_geometries(
        self, timeout: float = 20.0,
        progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[str]:
        """Fetch geometry for all connections in parallel.

        TRUCK : OSRM road routing (tracé routier réel).
        RAIL  : Routeur sur graphe OSM (Overpass → NetworkX → Dijkstra).
                Fallback OSRM si Overpass indisponible ou graphe non connexe.
        RIVER : Même approche que RAIL avec filtre waterway~river|canal.
                Fallback OSRM si aucun chemin trouvé.
        Templates prédéfinis : waypoints artisanaux préservés (non écrasés).
        """
        import urllib.request
        import urllib.error
        import json
        import threading
        import time

        osrm = "https://router.project-osrm.org/route/v1/driving"
        # Limiter à 2 requêtes OSRM simultanées pour éviter le rate limiting du serveur public
        _osrm_sem = threading.Semaphore(2)

        def _truck(conn: Connection) -> Tuple[List[Tuple[float, float]], bool]:
            ca = self._city_by_id[conn.from_id]
            cb = self._city_by_id[conn.to_id]
            url = (
                f"{osrm}/{ca.lon:.6f},{ca.lat:.6f};{cb.lon:.6f},{cb.lat:.6f}"
                f"?overview=full&geometries=geojson"
            )
            for attempt in range(4):
                # Acquérir le sémaphore puis le relâcher avant de dormir :
                # sleep à l'intérieur du with bloquerait les autres workers.
                should_retry = False
                with _osrm_sem:
                    try:
                        req = urllib.request.Request(url, headers={"User-Agent": "VRP-UPHF/1.0"})
                        with urllib.request.urlopen(req, timeout=20.0) as resp:
                            data = json.loads(resp.read())
                        coords = data["routes"][0]["geometry"]["coordinates"]
                        return [(c[1], c[0]) for c in coords], False
                    except urllib.error.HTTPError as e:
                        should_retry = e.code in (429, 503)
                    except Exception:
                        should_retry = True  # timeout, connexion reset — on réessaie
                if not should_retry or attempt >= 3:
                    break
                time.sleep(2.0 ** attempt)  # backoff hors sémaphore : 1s, 2s, 4s
            return [(ca.lat, ca.lon), (cb.lat, cb.lon)], True

        def _rail(conn: Connection) -> List[Tuple[float, float]]:
            ca = self._city_by_id[conn.from_id]
            cb = self._city_by_id[conn.to_id]
            dist_km = self._haversine_km(ca, cb)
            # Marge min 20 km : nécessaire pour capturer les gares de jonction
            # (ex. Cambrai→Douai via Haveluy, hors de l'axe direct).
            margin = min(50.0, max(20.0, dist_km * 0.25))
            return self._osm_graph_route(
                ca, cb, '"railway"~"rail|light_rail"', timeout=timeout,
                bbox_margin_km=margin, mode="rail",
            )

        def _river(conn: Connection) -> List[Tuple[float, float]]:
            ca = self._city_by_id[conn.from_id]
            cb = self._city_by_id[conn.to_id]
            dist_km = self._haversine_km(ca, cb)
            # Marge bbox : 45 % de la distance pour couvrir les méandres,
            # min 5 km, max 60 km (Seine Rouen→Le Havre : méandres ~37 km).
            margin = min(60.0, max(5.0, dist_km * 0.45))
            return self._osm_graph_route(
                ca, cb, '"waterway"~"river|canal"', timeout=timeout,
                bbox_margin_km=margin, mode="river",
            )

        # Matérialiser les connexions camion implicites pour toute paire absente.
        self.materialize_truck_pairs()

        with ThreadPoolExecutor(max_workers=12) as exe:
            task_list = []
            for conn in self.connections:
                f_truck = exe.submit(_truck, conn)
                # Toujours router via le graphe OSM réel (Overpass → NetworkX → Dijkstra),
                # même si le template fournit des waypoints artisanaux : ceux-ci ne servent
                # plus que de filet de sécurité si le routeur réel échoue (voir plus bas).
                f_rail = (
                    exe.submit(_rail, conn)
                    if TransportMode.RAIL in conn.distances_km
                    else None
                )
                f_river = (
                    exe.submit(_river, conn)
                    if TransportMode.RIVER in conn.distances_km
                    else None
                )
                task_list.append((conn, f_truck, f_rail, f_river))

            fallback_conns: List[str] = []
            total = len(task_list)
            for idx, (conn, f_truck, f_rail, f_river) in enumerate(task_list):
                wpts, is_fallback = f_truck.result()
                conn.waypoints = wpts
                if is_fallback:
                    ca_city = self._city_by_id[conn.from_id]
                    cb_city = self._city_by_id[conn.to_id]
                    fallback_conns.append(f"{ca_city.name} -> {cb_city.name}")
                if f_rail is not None:
                    pts = f_rail.result()
                    if pts:
                        conn.rail_waypoints = pts
                if f_river is not None:
                    pts = f_river.result()
                    if pts:
                        conn.river_waypoints = pts
                # Fallback OSRM si le graphe OSM n'a retourné aucun chemin
                if TransportMode.RAIL in conn.distances_km and not conn.rail_waypoints:
                    conn.rail_waypoints = list(conn.waypoints)
                if TransportMode.RIVER in conn.distances_km and not conn.river_waypoints:
                    conn.river_waypoints = list(conn.waypoints)
                if progress is not None:
                    progress(idx + 1, total)

        for conn in self.connections:
            rev = self._index.get((conn.to_id, conn.from_id))
            if rev is not None:
                rev.waypoints = list(reversed(conn.waypoints))
                rev.rail_waypoints = list(reversed(conn.rail_waypoints))
                rev.river_waypoints = list(reversed(conn.river_waypoints))

        self._strip_unsupported_modes()
        return fallback_conns

    def fetch_solution_geometries(self, solution: "CitySolution", timeout: float = 20.0) -> None:
        """Trace routier réel (OSRM) global pour tous les tronçons routiers.
        
        Effectue une requête OSRM par séquence ininterrompue de tronçons camion,
        gère le découpage si > 100 points, et intègre un retry backoff pour le rate-limit OSRM.
        """
        import urllib.request
        import urllib.error
        import json
        import time

        osrm = "https://router.project-osrm.org/route/v1/driving"

        for route in solution.routes:
            truck_groups = []
            current_group = []
            for leg in route.legs:
                if leg.mode == TransportMode.TRUCK:
                    if not current_group:
                        current_group.append(leg)
                    elif current_group[-1].city_to.id == leg.city_from.id:
                        current_group.append(leg)
                    else:
                        truck_groups.append(current_group)
                        current_group = [leg]
                else:
                    if current_group:
                        truck_groups.append(current_group)
                        current_group = []
            if current_group:
                truck_groups.append(current_group)

            for group in truck_groups:
                if not group:
                    continue
                
                # S'il a déjà été fetch (ex: group de 1 leg avec waypoints), on saute
                if all(len(leg.waypoints) > 2 for leg in group):
                    continue

                all_coords = [(group[0].city_from.lat, group[0].city_from.lon)]
                for leg in group:
                    all_coords.append((leg.city_to.lat, leg.city_to.lon))
                
                full_geom = []
                # Découpage en morceaux de 100 points max (limite OSRM public)
                chunk_size = 90
                for i in range(0, len(all_coords) - 1, chunk_size):
                    chunk = all_coords[i:i + chunk_size + 1]
                    coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in chunk)
                    url = f"{osrm}/{coord_str}?overview=full&geometries=geojson"
                    
                    for attempt in range(4):
                        should_retry = False
                        try:
                            req = urllib.request.Request(url, headers={"User-Agent": "VRP-UPHF/1.0"})
                            with urllib.request.urlopen(req, timeout=timeout) as resp:
                                data = json.loads(resp.read())
                            part_geom = [(c[1], c[0]) for c in data["routes"][0]["geometry"]["coordinates"]]
                            if full_geom and part_geom:
                                full_geom.extend(part_geom[1:]) # éviter le doublon de raccordement
                            else:
                                full_geom.extend(part_geom)
                            break # success
                        except urllib.error.HTTPError as e:
                            should_retry = e.code in (429, 503)
                        except Exception as e:
                            should_retry = True
                        
                        if not should_retry or attempt >= 3:
                            break
                        time.sleep(1.0 + attempt * 1.5) # backoff pour rate limit

                if full_geom:
                    group[0].waypoints = full_geom
                    for leg in group[1:]:
                        leg.waypoints = [(leg.city_to.lat, leg.city_to.lon)]

    def _strip_unsupported_modes(self) -> None:
        """Retire RAIL/RIVER de distances_km quand aucune géométrie n'a été trouvée.

        Evite que l'algorithme sélectionne un mode pour lequel ni l'API Overpass
        ni les waypoints artisanaux du template ne confirment l'existence
        de l'infrastructure (voie ferrée, cours d'eau navigable).
        """
        for conn in self.connections:
            rev = self._index.get((conn.to_id, conn.from_id))
            if TransportMode.RAIL in conn.distances_km and not conn.rail_waypoints:
                del conn.distances_km[TransportMode.RAIL]
                if rev is not None and TransportMode.RAIL in rev.distances_km:
                    del rev.distances_km[TransportMode.RAIL]
            if TransportMode.RIVER in conn.distances_km and not conn.river_waypoints:
                del conn.distances_km[TransportMode.RIVER]
                if rev is not None and TransportMode.RIVER in rev.distances_km:
                    del rev.distances_km[TransportMode.RIVER]

    @property
    def depot(self) -> City:
        return next(c for c in self.cities if c.role == CityRole.DEPOT)

    @property
    def delivery_cities(self) -> List[City]:
        return [c for c in self.cities if c.clients]

    @property
    def all_clients(self) -> List[CityClient]:
        return [client for city in self.cities for client in city.clients]

    @property
    def total_demand(self) -> float:
        """Quantité totale à livrer depuis le dépôt (somme des demandes clients)."""
        return sum(c.demand for c in self.all_clients)

    def generate_clients(
        self,
        n_per_city: int,
        seed: int = 42,
        min_demand: float = 1.0,
        max_demand: float = 8.0,
        time_windows: bool = False,
    ) -> None:
        """Génère les clients de chaque ville (reproductible via seed).

        time_windows=True attribue une fenêtre de livraison à une partie des
        clients : ~50 % matin [0, 4 h], ~25 % après-midi [4, 9 h], ~25 % sans.
        Les fenêtres ont leur PROPRE générateur aléatoire : le flux principal
        (demandes, positions) reste identique avec ou sans option.
        """
        rng = random.Random(seed)
        rng_tw = random.Random(seed + 1)
        client_id = 0
        for city in self.cities:
            city.clients.clear()
            if city.role == CityRole.DEPOT:
                continue
            for i in range(n_per_city):
                demand = round(rng.uniform(min_demand, max_demand), 1)
                dlat = rng.uniform(-0.04, 0.04)
                dlon = rng.uniform(-0.05, 0.05)
                tw_start = tw_end = None
                if time_windows:
                    r = rng_tw.random()
                    if r < 0.50:
                        tw_start, tw_end = 0.0, 4.0    # matin
                    elif r < 0.75:
                        tw_start, tw_end = 4.0, 9.0    # après-midi
                city.clients.append(CityClient(
                    id=client_id,
                    name=f"{city.name} · Client {i + 1}",
                    demand=demand,
                    lat=city.lat + dlat,
                    lon=city.lon + dlon,
                    city_id=city.id,
                    tw_start=tw_start,
                    tw_end=tw_end,
                ))
                client_id += 1

    def fetch_osrm_matrix(self) -> None:
        """Fetch the distance matrix between all relevant points (Depot, Hubs, Clients) via OSRM Table."""
        import urllib.request
        import json
        import math
        
        self.distance_matrix = {}
        points = []
        point_ids = []
        
        # 1. Depot
        depot = self.depot
        points.append(f"{depot.lon:.6f},{depot.lat:.6f}")
        point_ids.append("depot")
        
        # 2. Hubs (rail & river)
        for c in self.cities:
            if c.rail_hub:
                points.append(f"{c.rail_hub[1]:.6f},{c.rail_hub[0]:.6f}")
                point_ids.append(f"railhub_{c.id}")
            if c.river_hub:
                points.append(f"{c.river_hub[1]:.6f},{c.river_hub[0]:.6f}")
                point_ids.append(f"riverhub_{c.id}")
        
        # 3. Clients
        for client in self.all_clients:
            points.append(f"{client.lon:.6f},{client.lat:.6f}")
            point_ids.append(f"client_{client.id}")
            
        if not points:
            return
            
        # OSRM limits requests to usually 100 coordinates.
        # For academic purposes, if > 100, we could chunk it, but for now we warn.
        if len(points) > 100:
            print("Warning: More than 100 points, OSRM public API might reject.")
            
        coords_str = ";".join(points)
        url = f"https://router.project-osrm.org/table/v1/driving/{coords_str}?annotations=distance"
        
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VRP-UPHF/1.0"})
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                data = json.loads(resp.read())
            
            distances = data.get("distances", [])
            for i, row in enumerate(distances):
                for j, dist in enumerate(row):
                    if dist is not None:
                        self.distance_matrix[(point_ids[i], point_ids[j])] = dist / 1000.0
                    else:
                        self.distance_matrix[(point_ids[i], point_ids[j])] = math.inf
        except Exception as e:
            print(f"[OSRM] Table API error: {e}")
            self.distance_matrix = {}

    def __repr__(self) -> str:
        return (
            f"CityNetwork({len(self.cities)} cities, "
            f"{len(self.connections)} connections, "
            f"{len(self.all_clients)} clients, "
            f"{len(self.vehicles)} vehicles)"
        )