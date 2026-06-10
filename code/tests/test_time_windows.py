"""Tests des fenêtres temporelles clients (version light, périmètre PPV).

Mini-réseau synthétique hors-ligne (distances par repli haversine, pas d'OSRM).
Les fenêtres sont générées par generate_clients(time_windows=True) et respectées
par la construction plus proche voisin ; on les vérifie en re-déroulant chaque
route (cumul des durées de legs + attentes).
"""
import pytest

from src.algorithms.city_vrp import CityVRPAlgorithm, _TRUCK_SPEED
from src.models.city_graph import City, CityNetwork, CityRole, Connection
from src.models.vehicle import TransportMode, Vehicle


def make_network(n_trucks=4, capacity=50.0):
    """Dépôt (Lille) + 2 villes de livraison, liaisons camion uniquement."""
    cities = [
        City(0, "Depot", lat=50.63, lon=3.06, role=CityRole.DEPOT),
        City(1, "VilleA", lat=50.52, lon=2.88, role=CityRole.HUB),
        City(2, "VilleB", lat=50.72, lon=3.17, role=CityRole.HUB),
    ]
    conns = [
        Connection(0, 1, {TransportMode.TRUCK: 25.0}),
        Connection(0, 2, {TransportMode.TRUCK: 15.0}),
        Connection(1, 2, {TransportMode.TRUCK: 35.0}),
    ]
    vehicles = [Vehicle(id=i, name=f"Camion_{i}", mode=TransportMode.TRUCK,
                        capacity=capacity) for i in range(n_trucks)]
    return CityNetwork(cities, conns, vehicles)


def replay_route(net, route):
    """Re-déroule une route : [(client, arrivée_h, violée)] — attente incluse."""
    out = []
    t = 0.0
    for leg in route.legs:
        t += leg.time_h
        c = leg.city_to
        tw_s = getattr(c, "tw_start", None)
        tw_e = getattr(c, "tw_end", None)
        if tw_s is not None and t < tw_s:
            t = tw_s
        out.append((c, t, tw_e is not None and t > tw_e))
    return out


def test_generation_reproducible_et_proportions():
    net = make_network()
    net.generate_clients(40, seed=7, time_windows=True)
    tws = [(c.tw_start, c.tw_end) for c in net.all_clients]
    net.generate_clients(40, seed=7, time_windows=True)
    assert tws == [(c.tw_start, c.tw_end) for c in net.all_clients]  # même seed → mêmes fenêtres
    matin = sum(1 for s, e in tws if s == 0.0)
    aprem = sum(1 for s, e in tws if s == 4.0)
    sans = sum(1 for s, e in tws if s is None)
    total = len(tws)
    assert matin + aprem + sans == total
    # Proportions ~50/25/25 (tolérance large, 80 clients)
    assert 0.35 < matin / total < 0.65
    assert sans > 0 and aprem > 0


def test_option_ne_change_pas_les_demandes():
    """Le tirage des fenêtres ne doit pas décaler le flux rng des demandes."""
    net1, net2 = make_network(), make_network()
    net1.generate_clients(10, seed=11, time_windows=False)
    net2.generate_clients(10, seed=11, time_windows=True)
    d1 = [(c.demand, c.lat, c.lon) for c in net1.all_clients]
    d2 = [(c.demand, c.lat, c.lon) for c in net2.all_clients]
    assert d1 == d2
    assert all(c.tw_start is None for c in net1.all_clients)


def test_ppv_respecte_les_fenetres():
    net = make_network(n_trucks=8, capacity=30)
    net.generate_clients(6, seed=3, time_windows=True)
    sol = CityVRPAlgorithm(net, "routier", max_route_hours=9.0).solve()
    served = [c for r in sol.routes for (c, _, _) in replay_route(net, r)]
    for route in sol.routes:
        for c, arrival, violated in replay_route(net, route):
            assert not violated, (
                f"{getattr(c, 'name', c)} servi à t+{arrival:.2f} h hors fenêtre "
                f"[{getattr(c, 'tw_start', None)}–{getattr(c, 'tw_end', None)}]")


def test_sans_option_comportement_inchange():
    """Sans fenêtres, la solution est identique à l'historique (non-régression)."""
    net1, net2 = make_network(), make_network()
    net1.generate_clients(6, seed=5)                       # défaut
    net2.generate_clients(6, seed=5, time_windows=False)   # explicite
    s1 = CityVRPAlgorithm(net1, "routier").solve()
    s2 = CityVRPAlgorithm(net2, "routier").solve()
    assert s1.total_distance == pytest.approx(s2.total_distance)
    assert s1.num_routes == s2.num_routes


def test_attente_comptee_dans_le_budget_temps():
    """L'attente devant une fenêtre consomme le budget max_route_hours."""
    net = make_network(n_trucks=1, capacity=999)
    net.generate_clients(4, seed=2, time_windows=True)
    # Fenêtre artificielle très tardive sur tous les clients : l'attente seule
    # dépasse le budget → aucun client servi par la route (mais pas de crash).
    for c in net.all_clients:
        c.tw_start, c.tw_end = 8.5, 9.5
    sol = CityVRPAlgorithm(net, "routier", max_route_hours=2.0).solve()
    assert sol.num_clients_served == 0
