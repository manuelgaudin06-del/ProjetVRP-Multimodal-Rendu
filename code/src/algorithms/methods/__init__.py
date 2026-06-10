"""Familles de méthodes d'optimisation comparées sur le routage camion (CVRP).

- exacte         : Held-Karp (held_karp.py)
- heuristique    : Clarke-Wright savings (clarke_wright.py)
- métaheuristique: recuit simulé (simulated_annealing.py)
- hybride        : Clarke-Wright + recuit (hybrid.py)

`compare.py` exécute les quatre sur la même instance et mesure qualité + temps.
"""
