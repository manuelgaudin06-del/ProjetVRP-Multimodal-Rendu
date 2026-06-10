"""Tests du recuit simulé incrémental : cohérence du calcul Δ, validité des
solutions (capacité + couverture), reproductibilité, et monotonie de la descente
locale. Instances CVRP synthétiques (multi-routes), sans réseau ni OSRM.
"""
import random

import pytest

from src.algorithms.methods import clarke_wright, hybrid
from src.algorithms.methods import simulated_annealing as sa
from src.algorithms.methods.base import (VRPInstance, nearest_neighbor_routes,
                                          route_distance, routes_distance)


def make_cvrp(n, seed=0, cap=20, asym=False):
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
    return VRPInstance(None, nodes, demands, M, capacity=cap, n_trucks=99)


def assert_valid(inst, routes):
    served = sorted(c for r in routes for c in r)
    assert served == list(range(1, inst.n_cities + 1)), "couverture incorrecte"
    for r in routes:
        load = sum(inst.demands[c] for c in r)
        assert load <= inst.capacity + 1e-9, "capacité dépassée"


@pytest.mark.parametrize("asym", [False, True])
def test_incremental_delta_matches_full_recompute(asym):
    """Le coût accumulé par Δ doit rester égal au recalcul complet (garde-fou clé)."""
    inst = make_cvrp(40, seed=1, cap=25, asym=asym)
    M = inst.matrix
    rng = random.Random(123)
    routes = [r[:] for r in nearest_neighbor_routes(inst)]
    rc = [route_distance(M, r) for r in routes]
    rl = [sa._load(inst, r) for r in routes]
    cur = sum(rc)
    for _ in range(20000):
        prop = sa._propose(inst, routes, rc, rl, rng)
        if prop is None:
            continue
        delta, apply = prop
        apply()
        cur += delta
    assert cur == pytest.approx(routes_distance(M, routes), abs=1e-6)
    # Les coûts par route doivent aussi rester exacts (sinon les Δ intra-route dérivent).
    for r, c in zip(routes, rc):
        assert c == pytest.approx(route_distance(M, r), abs=1e-6)


@pytest.mark.parametrize("asym", [False, True])
def test_solution_is_valid(asym):
    inst = make_cvrp(30, seed=7, cap=22, asym=asym)
    routes, ok, _ = sa.solve(inst)
    assert ok
    assert_valid(inst, routes)


def test_reproducible_with_fixed_seed():
    inst = make_cvrp(30, seed=9, cap=25)
    d1 = routes_distance(inst.matrix, sa.solve(inst)[0])
    d2 = routes_distance(inst.matrix, sa.solve(inst)[0])
    assert d1 == pytest.approx(d2, abs=1e-9)


def test_local_search_never_worsens():
    inst = make_cvrp(35, seed=11, cap=25)
    start = nearest_neighbor_routes(inst)
    before = routes_distance(inst.matrix, start)
    after = routes_distance(inst.matrix, sa.local_search(inst, start))
    assert after <= before + 1e-9


@pytest.mark.parametrize("solver", [sa.solve, hybrid.solve])
def test_not_worse_than_clarke_wright(solver):
    """Recuit et hybride partent d'une base ≥ CW et ne doivent jamais la dégrader."""
    inst = make_cvrp(40, seed=13, cap=30)
    cw, _, _ = clarke_wright.solve(inst)
    cw_d = routes_distance(inst.matrix, cw)
    routes, ok, _ = solver(inst)
    assert ok
    assert_valid(inst, routes)
    assert routes_distance(inst.matrix, routes) <= cw_d + 1e-6
