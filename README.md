# VRP Multimodal Durable

Application Python d'**optimisation de tournées de véhicules (TSP / VRP)** sur une
chaîne logistique **multimodale durable** (camion, rail, voie fluviale), avec
calcul du coût (€), du temps, des émissions de CO₂ et des transbordements.
Tracés et distances issus de données géographiques réelles (OpenStreetMap /
Overpass pour le rail et le fluvial, OSRM pour la route).

**Master E-logistique — UPHF · INSA Hauts-de-France**
Manuel Gaudin · Quentin Mielzarek · Elliot Kerr — encadrant : Abdessamad Ait El Cadi

---

## 🚀 Lancer le site en 3 étapes

1. **Installer les dépendances** (depuis le dossier `code/`) :
   ```bash
   pip install -r requirements.txt
   ```
2. **Démarrer le serveur** :
   - Windows : double-cliquer sur `code/lancer_site.bat`
   - ou en ligne de commande : `python server.py`
3. **Ouvrir le site** : http://127.0.0.1:5000
   (`Ctrl+C` dans le terminal pour arrêter)

> 💡 Le cache cartographique (`code/data/geo_cache.json`) est **inclus** : les
> réseaux prédéfinis s'affichent immédiatement, sans attendre les appels aux
> services en ligne. Une connexion Internet reste utile pour le mode « réseau
> manuel » (nouvelles villes).

Puis se laisser guider : **(1)** choisir un réseau, **(2)** régler la flotte et
le scénario, **(3)** lancer la résolution, et consulter le comparatif et la
comparaison des méthodes.

---

## Structure

```
code/        Code Python actif + interface web Flask/Leaflet
  server.py              Serveur Flask (API REST) + sert le SPA
  vrp-multimodal-spa.html  Interface (carte interactive, tableau de bord)
  lancer_site.bat       Lanceur 1 clic (Windows)
  src/                  Logique métier (modèles, algorithmes, données)
  data/geo_cache.json   Cache OpenStreetMap/OSRM (inclus)
  tests/                Tests unitaires (pytest)
  bench_rapport.py      Reproduit les tableaux §9.5 du rapport
  bench_scenarios.py    Reproduit le tableau §9.4 (routier vs multimodal)
rapport/     rapport.pdf — rapport final
soutenance/  soutenance-VRPMultimodal.pptx — support de soutenance
```

## Méthodes de tournée comparées

- **Heuristiques** : plus proche voisin (baseline), Clarke-Wright (savings)
- **Métaheuristique** : recuit simulé (45 000 itérations, T₀ auto-calibrée,
  descente locale)
- **Exacte** : Held-Karp (n ≤ 16) puis PLNE / DFJ via CBC (n ≲ 40) — optimum
  prouvé, avec élimination paresseuse des sous-tours
- **Hybride** : Clarke-Wright + recuit court (meilleur compromis qualité / temps)

## Scénarios

| Scénario | Objectif |
|---|---|
| `routier` | Camion seul — référence |
| `cout` | Coût € minimal (hub-and-spoke multimodal) |
| `eco` | Émissions CO₂ minimales |
| `multimodal` | Multimodalité forcée (tronc non routier) |
| `hybride` | Multi-objectif 50/50 coût + CO₂ |

Deux axes indépendants : le **scénario** fixe la stratégie de modes, la
**méthode** fixe l'algorithme de la tournée camion.

## Contraintes modélisées

- Capacité des camions (CVRP)
- Temps maximal de tournée (défaut 9 h, désactivable)
- Transbordement : temps (1–3 h) **et** coût fixe (50–100 €) par couple de modes
- Fenêtres de livraison clients (option, respectées par le plus proche voisin)

## Reproduire les chiffres du rapport

```bash
cd code
python bench_rapport.py      # §9.5 — comparaison des 4 familles
python bench_scenarios.py    # §9.4 — routier vs multimodal
```

Résultats déterministes (graine fixée à 42).
