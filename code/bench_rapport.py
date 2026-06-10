"""Bench des 4 familles pour les tableaux comparatifs du rapport (§6 / §8).

Reproduit exactement l'instance de /api/compare (mêmes distances : repli
haversine ×1,25, fetch_osrm_matrix n'étant jamais appelé) sur le template
« Logistique Nord (30 villes) », une passe sans contrainte de temps et une
passe à 9 h. Sort un tableau texte + les lignes LaTeX prêtes à coller.

Usage :  python bench_rapport.py
"""
import sys

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # console Windows cp1252

from src.algorithms.methods.compare import compare_methods
from src.models.vehicle import TransportMode, Vehicle
from src.utils.city_templates import CITY_TEMPLATES

TEMPLATE = "Logistique Nord (30 villes)"
N_CLIENTS = 6
CAPACITY = 200.0   # instance du rapport §8(c) : 174 clients, ~5 tournées
N_TRUCKS = 8
SEED = 42  # même seed que le serveur


def build_network():
    net = CITY_TEMPLATES[TEMPLATE](vehicle_capacity=30, n_trucks=4)
    net.generate_clients(N_CLIENTS, seed=SEED)
    net.vehicles = [Vehicle(id=i, name=f"Camion_{i + 1:02d}",
                            mode=TransportMode.TRUCK, capacity=CAPACITY)
                    for i in range(N_TRUCKS)]
    return net


def run(max_route_hours):
    net = build_network()
    results, best, fastest = compare_methods(
        net, CAPACITY, N_TRUCKS, include_exact=True,
        max_route_hours=max_route_hours)
    label = "sans contrainte" if max_route_hours is None else f"{max_route_hours:.0f} h max"
    print(f"\n=== {TEMPLATE} · {N_CLIENTS} clients/ville · cap {CAPACITY:.0f} · "
          f"{N_TRUCKS} camions · {label} ===")
    print(f"{'Famille':<18}{'Méthode':<26}{'Dist (km)':>10}{'Coût (€)':>10}"
          f"{'CO₂ (kg)':>10}{'Durée (h)':>10}{'Calc (ms)':>10}{'Routes':>7}")
    for i, r in enumerate(results):
        tag = " ◀ meilleure" if i == best else (" ◀ + rapide" if i == fastest else "")
        if r.feasible and r.n_routes:
            print(f"{r.family:<18}{r.label:<26}{r.distance:>10.1f}{r.cost:>10.1f}"
                  f"{r.co2:>10.1f}{r.duration_h:>10.2f}{r.time_ms:>10.1f}{r.n_routes:>7}{tag}")
        else:
            print(f"{r.family:<18}{r.label:<26}  ⛔ {r.note}")
    print("\n--- lignes LaTeX (Famille & Distance & Coût & CO2 & Durée & Temps de calcul & Routes) ---")
    for r in results:
        if r.feasible and r.n_routes:
            print(f"{r.family} & {r.distance:.0f} & {r.cost:.0f} & {r.co2:.0f} & "
                  f"{r.duration_h:.1f} & {r.time_ms:.0f} & {r.n_routes} \\\\")
        else:
            print(f"{r.family} & \\multicolumn{{6}}{{l}}{{non applicable}} \\\\")
    return results


if __name__ == "__main__":
    run(None)
    run(9.0)
