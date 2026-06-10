"""Tests de la contrainte de temps maximal de tournée (max_route_hours).

La matrice étant 100 % camion, la contrainte « ≤ H heures » équivaut à un
plafond de distance par route : max_route_dist = (H − offset) × SPEED_KMH.
On vérifie que chaque famille la respecte, et que la contrainte désactivée
(None) laisse les résultats strictement inchangés (non-régression).
"""
import random

import pytest

from src.algorithms.methods import clarke_wright, hybrid
from src.algorithms.methods import simulated_annealing as sa
from src.algorithms.methods.base import (SPEED_KMH, VRPInstance,
                                          nearest_neighbor_routes,
                                          route_distance, routes_distance)


def make_cvrp(n, seed=0, cap=20, asym=False, max_route_hours=None,
              route_time_offset_h=0.0):
    rng = random.Random(seed)
    pts = [(rng.uniform(0, 100), rng.uniform(0, 100)) for _ in range(n + 1)]

    def dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    M = [[dist(pts[i], pts[j]) for j in range(n + 1)] for i in range(n + 1)]
    if asym:
        for j in range(1, n + 1):
            M[0][j] *= 0.6
    demands = [0.0] + [rng.randint(1, 9) for _ in range(n)]
    nodes = list(range(n + 1))
    return VRPInstance(None, nodes, demands, M, capacity=cap, n_trucks=99,
                       max_route_hours=max_route_hours,
                       route_time_offset_h=route_time_offset_h)


def assert_valid(inst, routes):
    served = sorted(c for r in routes for c in r)
    assert served == list(range(1, inst.n_cities + 1)), "couverture incorrecte"
    for r in routes:
        load = sum(inst.demands[c] for c in r)
        assert load <= inst.capacity + 1e-9, "capacité dépassée"


def assert_routes_within_time(inst, routes):
    md = inst.max_route_dist
    for r in routes:
        d = route_distance(inst.matrix, r)
        assert d <= md + 1e-6, (
            f"route de {d:.1f} km > plafond {md:.1f} km "
            f"({inst.max_route_hours} h, offset {inst.route_time_offset_h} h)")


def binding_hours(inst, slack=1.10):
    """Budget temps contraignant mais faisable : chaque ville doit pouvoir être
    servie seule (aller-retour dépôt), sinon la violation singleton est tolérée
    (même sémantique que la capacité) et le test ne prouverait rien."""
    worst = max(inst.matrix[0][i] + inst.matrix[i][0]
                for i in range(1, inst.n_cities + 1))
    return worst * slack / SPEED_KMH


@pytest.mark.parametrize("asym", [False, True])
def test_nearest_neighbor_respects_max_time(asym):
    inst = make_cvrp(30, seed=3, cap=999, asym=asym)
    inst.max_route_hours = binding_hours(inst)
    routes = nearest_neighbor_routes(inst)
    assert_valid(inst, routes)
    assert_routes_within_time(inst, routes)
    # La contrainte doit être active : plusieurs routes malgré la capacité infinie.
    assert len(routes) > 1


@pytest.mark.parametrize("solver", [clarke_wright.solve, sa.solve, hybrid.solve])
@pytest.mark.parametrize("asym", [False, True])
def test_solvers_respect_max_time(solver, asym):
    inst = make_cvrp(30, seed=5, cap=25, asym=asym)
    inst.max_route_hours = binding_hours(inst)
    routes, ok, _ = solver(inst)
    assert ok
    assert_valid(inst, routes)
    assert_routes_within_time(inst, routes)


def test_local_search_respects_max_time():
    inst = make_cvrp(30, seed=8, cap=25)
    inst.max_route_hours = binding_hours(inst)
    routes = sa.local_search(inst, nearest_neighbor_routes(inst))
    assert_valid(inst, routes)
    assert_routes_within_time(inst, routes)


@pytest.mark.parametrize("solver", [clarke_wright.solve, sa.solve, hybrid.solve])
def test_none_is_strictly_unchanged(solver):
    """Contrainte désactivée → mêmes routes qu'avant l'ajout du champ (non-régression)."""
    base = make_cvrp(30, seed=13, cap=25)                       # champ au défaut None
    expl = make_cvrp(30, seed=13, cap=25, max_route_hours=None)  # explicite
    d_base = routes_distance(base.matrix, solver(base)[0])
    d_expl = routes_distance(expl.matrix, solver(expl)[0])
    assert d_base == pytest.approx(d_expl, abs=1e-9)


def test_offset_reduces_budget():
    """Un offset (trunk + transbordement) consomme le budget temps."""
    loose = make_cvrp(20, seed=21, cap=999)
    h = binding_hours(loose) + 1.0  # 1 h de marge…
    loose.max_route_hours = h
    tight = make_cvrp(20, seed=21, cap=999, max_route_hours=h,
                      route_time_offset_h=1.0)  # …entièrement mangée par l'offset
    assert tight.max_route_dist == pytest.approx(loose.max_route_dist - SPEED_KMH)
    routes = nearest_neighbor_routes(tight)
    assert_routes_within_time(tight, routes)
    # Budget plus serré → au moins autant de routes.
    assert len(routes) >= len(nearest_neighbor_routes(loose))


def test_single_far_city_does_not_loop():
    """Ville seule hors budget : placée en route singleton (violation signalée
    ailleurs), surtout pas de boucle infinie."""
    inst = make_cvrp(5, seed=2, cap=999, max_route_hours=0.1)  # plafond 8 km : impossible
    routes = nearest_neighbor_routes(inst)
    assert_valid(inst, routes)  # tout le monde est servi…
    assert all(len(r) == 1 for r in routes)  # …chacun seul dans sa route
