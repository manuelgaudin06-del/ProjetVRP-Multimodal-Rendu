"""Constructeur de réseau dynamique à partir de villes choisies par l'utilisateur.

Chaque paire de villes reçoit une connexion TRUCK (haversine × 1.25).
Les modes RAIL et RIVER sont ajoutés uniquement si l'infrastructure OSM
est confirmée par Overpass — ce qui évite le bug de sélection de mode fantôme.
"""
from __future__ import annotations
import math
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from ..models.city_graph import City, CityNetwork, CityRole, Connection
from ..models.vehicle import TransportMode, Vehicle
from .geocoding import check_rail_between, check_waterway_between

_RAIL_SPEED_FACTOR = 1.10   # voie ferrée ≈ 10 % plus long que vol d'oiseau
_RIVER_SPEED_FACTOR = 1.40  # cours d'eau ≈ 40 % plus long que vol d'oiseau


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def build_network_from_cities(
    selected_cities: list[dict],
    depot_index: int = 0,
    capacity: float = 30.0,
    n_trucks: int = 4,
    check_infra: bool = True,
    overpass_timeout: float = 12.0,
) -> CityNetwork:
    """Construit un CityNetwork à partir de villes sélectionnées manuellement.

    Args:
        selected_cities: liste de dicts {name, lat, lon} — au moins 2 éléments.
        depot_index: index de la ville dépôt dans selected_cities.
        capacity: capacité des camions.
        n_trucks: nombre de camions.
        check_infra: si True, interroge Overpass pour vérifier rail/fluvial.
                     Mettre False pour tests hors-ligne.
        overpass_timeout: timeout des requêtes Overpass (secondes).

    Returns:
        CityNetwork prêt pour generate_clients() puis fetch_route_geometries().
    """
    if len(selected_cities) < 2:
        raise ValueError("Il faut au moins 2 villes pour construire un réseau.")

    cities: list[City] = []
    for i, c in enumerate(selected_cities):
        role = CityRole.DEPOT if i == depot_index else CityRole.HUB
        cities.append(City(id=i, name=c["name"], lat=c["lat"], lon=c["lon"], role=role))

    # Générer toutes les paires canoniques (i < j)
    pairs = [(cities[i], cities[j]) for i in range(len(cities)) for j in range(i + 1, len(cities))]

    def _build_connection(ca: City, cb: City) -> Connection:
        d_straight = _haversine_km(ca.lat, ca.lon, cb.lat, cb.lon)
        distances: dict[TransportMode, float] = {
            TransportMode.TRUCK: round(d_straight * 1.25),
        }
        if check_infra:
            has_rail = check_rail_between(ca.lat, ca.lon, cb.lat, cb.lon, overpass_timeout)
            has_river = check_waterway_between(ca.lat, ca.lon, cb.lat, cb.lon, overpass_timeout)
        else:
            has_rail = has_river = False

        if has_rail:
            distances[TransportMode.RAIL] = round(d_straight * _RAIL_SPEED_FACTOR)
        if has_river:
            distances[TransportMode.RIVER] = round(d_straight * _RIVER_SPEED_FACTOR)

        return Connection(from_id=ca.id, to_id=cb.id, distances_km=distances)

    # Vérification Overpass en parallèle pour toutes les paires
    connections: list[Connection] = []
    with ThreadPoolExecutor(max_workers=8) as exe:
        futures = {exe.submit(_build_connection, ca, cb): (ca, cb) for ca, cb in pairs}
        for fut in futures:
            connections.append(fut.result())

    # Flotte : camions + trains/barges si des modes correspondants existent
    has_rail = any(TransportMode.RAIL in c.distances_km for c in connections)
    has_river = any(TransportMode.RIVER in c.distances_km for c in connections)
    vehicles = _build_fleet(n_trucks, capacity, has_rail, has_river)

    return CityNetwork(cities=cities, connections=connections, vehicles=vehicles)


def _build_fleet(
    n_trucks: int, capacity: float, has_rail: bool, has_river: bool
) -> list[Vehicle]:
    vehicles: list[Vehicle] = []
    for i in range(n_trucks):
        vehicles.append(Vehicle(id=i, name=f"Camion_{i+1:02d}",
                                mode=TransportMode.TRUCK, capacity=capacity))
    idx = n_trucks
    if has_rail:
        for i in range(2):
            vehicles.append(Vehicle(id=idx + i, name=f"Train_{i+1:02d}",
                                    mode=TransportMode.RAIL, capacity=capacity * 2))
        idx += 2
    if has_river:
        for i in range(2):
            vehicles.append(Vehicle(id=idx + i, name=f"Barge_{i+1:02d}",
                                    mode=TransportMode.RIVER, capacity=capacity * 2))
    return vehicles
