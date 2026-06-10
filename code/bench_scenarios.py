"""Bench des scénarios multimodaux pour le tableau du rapport (§9.4).

Deux sorties complémentaires :

1. Routier vs Multimodal sur les quatre réseaux de référence régionaux et
   national (tableau principal du rapport) : montre l'arbitrage du multimodal
   (gain CO2 systématique, surcoût amorti seulement sur le long-courrier).

2. Les cinq scénarios sur un même réseau (France Multimodale), qui
   convergent vers la même solution rail : le rail domine le fluvial (Pareto)
   une fois le transbordement fixe et le détour fluvial comptés.

Conventions identiques au serveur : seed 42, méthode plus proche voisin,
distances = repli haversine x1,25 (fetch_osrm_matrix jamais appelé).

Usage :  python bench_scenarios.py
"""
import sys

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # console Windows cp1252

from src.algorithms.city_vrp import CityVRPAlgorithm
from src.models.vehicle import TransportMode, Vehicle
from src.utils.city_templates import CITY_TEMPLATES

N_CLIENTS = 6
CAPACITY = 320.0   # 1 camion suffit : isole l'effet "trunk multimodal"
N_TRUCKS = 4
SEED = 42

# Réseaux de référence (hors grande instance 30 villes dédiée au §9.5).
# Clés lues depuis le dict pour éviter tout souci d'encodage (Rhône-Alpes…).
NETWORKS = [k for k in CITY_TEMPLATES if "30" not in k]

SCENARIOS = {
    "routier": "Routier seul",
    "cout": "Optimisation coût",
    "eco": "Optimisation CO₂",
    "multimodal": "Multimodal",
    "hybride": "Hybride coût + CO₂",
}


def build_network(tpl):
    net = CITY_TEMPLATES[tpl](vehicle_capacity=CAPACITY, n_trucks=N_TRUCKS)
    net.generate_clients(N_CLIENTS, seed=SEED)
    net.vehicles = [Vehicle(id=i, name=f"Camion_{i + 1:02d}",
                            mode=TransportMode.TRUCK, capacity=CAPACITY)
                    for i in range(N_TRUCKS)]
    return net


def solve(tpl, scen):
    return CityVRPAlgorithm(build_network(tpl), scen).solve()


def rail_km(sol):
    return sum(leg.distance_km for r in sol.routes for leg in r.legs
               if leg.mode in (TransportMode.RAIL, TransportMode.RIVER))


def table_routier_vs_multimodal():
    print("\n=== Routier vs Multimodal sur les réseaux de référence "
          f"({N_CLIENTS} clients/ville · cap {CAPACITY:.0f} · PPN · seed {SEED}) ===")
    head = (f"{'Réseau':<22}{'Scénario':<13}{'Dist':>8}{'Coût €':>9}"
            f"{'CO₂ kg':>9}{'Durée h':>9}{'Rail km':>9}{'Transb.':>8}")
    print(head)
    latex = []
    for tpl in NETWORKS:
        ref = solve(tpl, "routier")
        mm = solve(tpl, "multimodal")
        for tag, sol in (("Routier", ref), ("Multimodal", mm)):
            print(f"{tpl if tag == 'Routier' else '':<22}{tag:<13}"
                  f"{sol.total_distance:>8.0f}{sol.total_cost:>9.0f}"
                  f"{sol.total_co2:>9.0f}{sol.total_time:>9.1f}"
                  f"{rail_km(sol):>9.0f}{sol.num_transfers:>8}")
        dco2 = (mm.total_co2 / ref.total_co2 - 1) * 100
        dcost = (mm.total_cost / ref.total_cost - 1) * 100
        # Ligne LaTeX condensée : un réseau par ligne (routier -> multimodal).
        latex.append(
            f"{tpl} & {ref.total_distance:.0f} / {mm.total_distance:.0f} "
            f"& {ref.total_cost:.0f} / {mm.total_cost:.0f} "
            f"& {ref.total_co2:.0f} / {mm.total_co2:.0f} "
            f"& {ref.total_time:.1f} / {mm.total_time:.1f} "
            f"& ${dco2:+.1f}\\,\\%$ & ${dcost:+.1f}\\,\\%$ \\\\")
    print("\n--- lignes LaTeX (Réseau & Dist R/M & Coût R/M & CO2 R/M & "
          "Durée R/M & ΔCO2 & ΔCoût) ---")
    print("\n".join(latex))


def table_convergence():
    tpl = next(k for k in CITY_TEMPLATES if k.startswith("France Multimodale"))
    print(f"\n=== Convergence des objectifs sur « {tpl} » "
          "(cout = éco = multimodal = hybride) ===")
    print(f"{'Scénario':<22}{'Dist':>8}{'Coût €':>9}{'CO₂ kg':>9}"
          f"{'Durée h':>9}{'Rail km':>9}{'Transb.':>8}")
    for scen, label in SCENARIOS.items():
        sol = solve(tpl, scen)
        print(f"{label:<22}{sol.total_distance:>8.0f}{sol.total_cost:>9.0f}"
              f"{sol.total_co2:>9.0f}{sol.total_time:>9.1f}"
              f"{rail_km(sol):>9.0f}{sol.num_transfers:>8}")


if __name__ == "__main__":
    table_routier_vs_multimodal()
    table_convergence()
