"""Tests de la famille EXACTE : Held-Karp (DP) et PLNE/DFJ, + dispatcher.

On valide l'OPTIMALITÉ par recoupement : Held-Karp contre l'énumération de toutes
les permutations (force brute) sur de petites instances, puis la PLNE/DFJ contre
Held-Karp. Instances synthétiques (matrice de distances), sans réseau ni OSRM.
"""
import itertools
import random

import pytest

from src.algorithms.methods import exact, exact_milp, held_karp
from src.algorithms.methods.base import VRPInstance, route_distance


def make_instance(n, seed=0, asym=False, capacity=1e9):
    rng = random.Random(seed)
    pts = [(rng.uniform(0, 100), rng.uniform(0, 100)) for _ in range(n + 1)]

    def dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    M = [[dist(pts[i], pts[j]) for j in range(n + 1)] for i in range(n + 1)]
    if asym:  # casse la symétrie ligne/colonne du dépôt (cas « départ depuis un hub »)
        for j in range(1, n + 1):
            M[0][j] *= 0.5
    demands = [0.0] + [1.0] * n
    nodes = list(range(n + 1))
    return VRPInstance(None, nodes, demands, M, capacity=capacity, n_trucks=1)


def brute_force_cost(inst):
    n = inst.n_cities
    M = inst.matrix
    best = float("inf")
    for perm in itertools.permutations(range(1, n + 1)):
        d = (M[0][perm[0]]
             + sum(M[perm[i]][perm[i + 1]] for i in range(n - 1))
             + M[perm[-1]][0])
        best = min(best, d)
    return best


def tour_cost(inst, route):
    return route_distance(inst.matrix, route)


def valid_tour(route, n):
    return sorted(route) == list(range(1, n + 1))


@pytest.mark.parametrize("asym", [False, True])
@pytest.mark.parametrize("n", list(range(2, 9)))
def test_held_karp_is_optimal(n, asym):
    inst = make_instance(n, seed=n, asym=asym)
    routes, ok, _ = held_karp.solve(inst)
    assert ok and valid_tour(routes[0], n)
    assert tour_cost(inst, routes[0]) == pytest.approx(brute_force_cost(inst), abs=1e-6)


@pytest.mark.parametrize("asym", [False, True])
@pytest.mark.parametrize("n", [5, 8, 11])
def test_milp_matches_held_karp(n, asym):
    inst = make_instance(n, seed=100 + n, asym=asym)
    hk, ok_hk, _ = held_karp.solve(inst)
    mi, ok_mi, note = exact_milp.solve(inst, time_limit=20)
    assert ok_hk and ok_mi, note
    assert valid_tour(mi[0], n)
    assert tour_cost(inst, mi[0]) == pytest.approx(tour_cost(inst, hk[0]), abs=1e-6)


def test_dispatcher_uses_held_karp_then_milp():
    # n ≤ 16 → Held-Karp ; n ≥ 17 → PLNE. Les deux doivent rendre un tour valide.
    small = make_instance(12, seed=1)
    big = make_instance(20, seed=2)
    rs, ok_s, _ = exact.solve(small)
    rb, ok_b, note = exact.solve(big)
    assert ok_s and valid_tour(rs[0], 12)
    assert ok_b and valid_tour(rb[0], 20), note
    # Sur l'instance moyenne, l'optimum prouvé doit égaler une résolution MILP directe.
    direct, _, _ = exact_milp.solve(big, time_limit=20)
    assert tour_cost(big, rb[0]) == pytest.approx(tour_cost(big, direct[0]), abs=1e-6)


def test_exact_not_applicable_when_multi_truck():
    # Demande totale > capacité d'un camion ⇒ pas de TSP mono-camion : non applicable.
    inst = make_instance(8, seed=3, capacity=3.0)  # 8 villes × demande 1 = 8 > 3
    for mod in (held_karp, exact_milp, exact):
        routes, ok, note = mod.solve(inst)
        assert not ok and routes == [] and "non applicable" in note


def test_held_karp_respects_size_wall():
    inst = make_instance(held_karp.MAX_CITIES + 1, seed=4)
    routes, ok, note = held_karp.solve(inst)
    assert not ok and "mur combinatoire" in note
