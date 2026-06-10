"""Predefined French regional logistics network templates.

Rail and river connections include hand-crafted intermediate waypoints (lat, lon)
that trace the actual railway corridors and waterways visible on OpenStreetMap.
Truck waypoints are populated automatically via OSRM in fetch_route_geometries().
"""
from __future__ import annotations
from typing import Callable, Dict

from ..models.city_graph import City, CityNetwork, CityRole, Connection
from ..models.vehicle import TransportMode, Vehicle

T = TransportMode


def _build_fleet(n_trucks: int, capacity: float, has_rail: bool, has_river: bool) -> list:
    vehicles = []
    for i in range(n_trucks):
        vehicles.append(Vehicle(id=i, name=f"Camion_{i+1:02d}", mode=T.TRUCK, capacity=capacity))
    idx = n_trucks
    if has_rail:
        for i in range(2):
            vehicles.append(Vehicle(id=idx + i, name=f"Train_{i+1:02d}", mode=T.RAIL, capacity=capacity * 2))
        idx += 2
    if has_river:
        for i in range(2):
            vehicles.append(Vehicle(id=idx + i, name=f"Barge_{i+1:02d}", mode=T.RIVER, capacity=capacity * 2))
    return vehicles


# ── Template 1 : Axe Seine — Normandie ───────────────────────────────────────
# Rail : Ligne Paris-Cherbourg (via Bernay/Lisieux pour Caen, via Bayeux pour Cherbourg)
# Fleuve : La Seine (Rouen -> Le Havre, boucles caracteristiques)

_SEINE_ROUEN_LEHAVRE = [
    (49.443, 1.099),  # Rouen
    (49.481, 0.878),  # Duclair
    (49.527, 0.731),  # Rives-en-Seine / Caudebec
    (49.506, 0.639),  # Villequier
    (49.455, 0.356),  # Tancarville
    (49.494, 0.108),  # Le Havre
]

_RAIL_ROUEN_CAEN = [
    (49.443, 1.099),  # Rouen
    (49.283, 0.978),  # Serquigny
    (49.089, 0.598),  # Bernay
    (49.145, 0.231),  # Lisieux
    (49.183, -0.371), # Caen
]

_RAIL_CAEN_CHERBOURG = [
    (49.183, -0.371), # Caen
    (49.274, -0.703), # Bayeux
    (49.508, -1.468), # Valognes
    (49.639, -1.623), # Cherbourg
]


def make_axe_seine(vehicle_capacity: float = 30.0, n_trucks: int = 4) -> CityNetwork:
    """Rouen (depot) - Seine navigable - Rail Normandie - 6 villes."""
    cities = [
        City(0, "Rouen",     lat=49.443, lon=1.099,  role=CityRole.DEPOT),
        City(1, "Le Havre",  lat=49.494, lon=0.108,  role=CityRole.HUB),
        City(2, "Caen",      lat=49.183, lon=-0.371, role=CityRole.HUB),
        City(3, "Evreux",    lat=49.024, lon=1.151,  role=CityRole.HUB),
        City(4, "Dieppe",    lat=49.924, lon=1.078,  role=CityRole.HUB),
        City(5, "Cherbourg", lat=49.639, lon=-1.623, role=CityRole.HUB),
    ]
    connections = [
        Connection(0, 1, {T.TRUCK: 90,  T.RIVER: 130},
                   river_waypoints=_SEINE_ROUEN_LEHAVRE),
        Connection(0, 2, {T.TRUCK: 130, T.RAIL: 145},
                   rail_waypoints=_RAIL_ROUEN_CAEN),
        Connection(0, 3, {T.TRUCK: 55, T.RAIL: 62}),   # Rouen-Evreux (ligne existante)
        Connection(0, 4, {T.TRUCK: 65, T.RAIL: 75}),   # Rouen-Dieppe (ligne existante)
        Connection(2, 5, {T.TRUCK: 120, T.RAIL: 135},
                   rail_waypoints=_RAIL_CAEN_CHERBOURG),
        Connection(1, 5, {T.TRUCK: 200}),
        Connection(2, 3, {T.TRUCK: 155}),
        Connection(2, 4, {T.TRUCK: 195}),
    ]
    return CityNetwork(
        cities=cities,
        connections=connections,
        vehicles=_build_fleet(n_trucks, vehicle_capacity, has_rail=True, has_river=True),
    )


# ── Template 2 : Rhone-Alpes ─────────────────────────────────────────────────
# Rail : Ligne Lyon-Grenoble (via Bourgoin), Lyon-Chambery-Annecy, Lyon-Valence TGV
# Fleuve : Le Rhone (Lyon -> Valence, couloir rhodanien)

_RHONE_LYON_VALENCE = [
    (45.748, 4.847),  # Lyon
    (45.524, 4.872),  # Vienne
    (45.371, 4.822),  # Roussillon
    (45.201, 4.845),  # Loriol-sur-Drome
    (44.934, 4.892),  # Valence
]

_RAIL_LYON_GRENOBLE = [
    (45.748, 4.847),  # Lyon
    (45.588, 5.275),  # Bourgoin-Jallieu
    (45.350, 5.513),  # Rives
    (45.188, 5.724),  # Grenoble
]

_RAIL_LYON_VALENCE = [
    (45.748, 4.847),  # Lyon
    (45.524, 4.870),  # Vienne
    (44.934, 4.892),  # Valence
]

_RAIL_LYON_BOURG = [
    (45.748, 4.847),  # Lyon
    (45.958, 5.007),  # Villars-les-Dombes area
    (46.204, 5.225),  # Bourg-en-Bresse
]

_RAIL_GRENOBLE_CHAMBERY = [
    (45.188, 5.724),  # Grenoble
    (45.415, 6.006),  # Pontcharra
    (45.567, 5.920),  # Chambery
]

_RAIL_GRENOBLE_ANNECY = [
    (45.188, 5.724),  # Grenoble
    (45.415, 6.006),  # Pontcharra
    (45.567, 5.920),  # Chambery
    (45.735, 6.025),  # Albens area
    (45.900, 6.116),  # Annecy
]

_RAIL_CHAMBERY_ANNECY = [
    (45.567, 5.920),  # Chambery
    (45.735, 6.025),  # Albens area
    (45.900, 6.116),  # Annecy
]


def make_rhone_alpes(vehicle_capacity: float = 30.0, n_trucks: int = 4) -> CityNetwork:
    """Lyon (depot) - Rhone navigable - TER Alpes - 6 villes."""
    cities = [
        City(0, "Lyon",        lat=45.748, lon=4.847,  role=CityRole.DEPOT),
        City(1, "Grenoble",    lat=45.188, lon=5.724,  role=CityRole.HUB),
        City(2, "Valence",     lat=44.934, lon=4.892,  role=CityRole.HUB),
        City(3, "Chambery",    lat=45.567, lon=5.920,  role=CityRole.HUB),
        City(4, "Annecy",      lat=45.900, lon=6.116,  role=CityRole.HUB),
        City(5, "Bourg-en-B.", lat=46.204, lon=5.225,  role=CityRole.HUB),
    ]
    connections = [
        Connection(0, 1, {T.TRUCK: 105, T.RAIL: 115},
                   rail_waypoints=_RAIL_LYON_GRENOBLE),
        Connection(0, 2, {T.TRUCK: 100, T.RAIL: 110, T.RIVER: 145},
                   rail_waypoints=_RAIL_LYON_VALENCE,
                   river_waypoints=_RHONE_LYON_VALENCE),
        Connection(0, 5, {T.TRUCK: 80, T.RAIL: 90},
                   rail_waypoints=_RAIL_LYON_BOURG),
        Connection(1, 3, {T.TRUCK: 55, T.RAIL: 65},
                   rail_waypoints=_RAIL_GRENOBLE_CHAMBERY),
        Connection(1, 4, {T.TRUCK: 110, T.RAIL: 125},
                   rail_waypoints=_RAIL_GRENOBLE_ANNECY),
        Connection(1, 2, {T.TRUCK: 90, T.RAIL: 100}),   # Grenoble-Valence (via Romans)
        Connection(3, 4, {T.TRUCK: 50, T.RAIL: 58},
                   rail_waypoints=_RAIL_CHAMBERY_ANNECY),
        Connection(3, 5, {T.TRUCK: 120, T.RAIL: 135}),   # Chambery-Bourg (via Culoz/Amberieu)
    ]
    return CityNetwork(
        cities=cities,
        connections=connections,
        vehicles=_build_fleet(n_trucks, vehicle_capacity, has_rail=True, has_river=True),
    )


# ── Template 3 : Nord Logistique ─────────────────────────────────────────────
# Rail : Lille-Dunkerque (via Hazebrouck), Lille-Calais (via Bethune/Saint-Omer)
# Canaux : Canal de Dunkerque, Canal cot-ier, Canal de l'Escaut

_CANAL_LILLE_DUNKERQUE = [
    (50.633, 3.067),  # Lille
    (50.688, 2.879),  # Armentieres
    (50.724, 2.540),  # Hazebrouck
    (50.835, 2.209),  # Watten
    (51.034, 2.377),  # Dunkerque
]

_CANAL_DUNKERQUE_CALAIS = [
    (51.034, 2.377),  # Dunkerque
    (50.987, 2.126),  # Gravelines
    (50.952, 1.858),  # Calais
]

_CANAL_VALENCIENNES_DOUAI = [
    (50.358, 3.523),  # Valenciennes
    (50.281, 3.312),  # Bouchain
    (50.371, 3.079),  # Douai
]

_RAIL_LILLE_DUNKERQUE = [
    (50.633, 3.067),  # Lille
    (50.724, 2.540),  # Hazebrouck
    (51.034, 2.377),  # Dunkerque
]

_RAIL_LILLE_CALAIS = [
    (50.633, 3.067),  # Lille
    (50.531, 2.638),  # Bethune
    (50.749, 2.251),  # Saint-Omer
    (50.952, 1.858),  # Calais
]

_RAIL_LILLE_VALENCIENNES = [
    (50.633, 3.067),  # Lille
    (50.490, 3.118),  # Douai area
    (50.358, 3.523),  # Valenciennes
]

_RAIL_LILLE_DOUAI = [
    (50.633, 3.067),  # Lille
    (50.548, 3.033),  # Seclin
    (50.371, 3.079),  # Douai
]


def make_nord_logistique(vehicle_capacity: float = 30.0, n_trucks: int = 4) -> CityNetwork:
    """Lille (depot) - Canaux du Nord - Rail transfrontalier - 6 villes."""
    cities = [
        City(0, "Lille",        lat=50.633, lon=3.067,  role=CityRole.DEPOT),
        City(1, "Dunkerque",    lat=51.034, lon=2.377,  role=CityRole.HUB),
        City(2, "Valenciennes", lat=50.358, lon=3.523,  role=CityRole.HUB),
        City(3, "Calais",       lat=50.952, lon=1.858,  role=CityRole.HUB),
        City(4, "Lens",         lat=50.432, lon=2.832,  role=CityRole.HUB),
        City(5, "Douai",        lat=50.371, lon=3.079,  role=CityRole.HUB),
    ]
    connections = [
        Connection(0, 1, {T.TRUCK: 75, T.RAIL: 85, T.RIVER: 110},
                   rail_waypoints=_RAIL_LILLE_DUNKERQUE,
                   river_waypoints=_CANAL_LILLE_DUNKERQUE),
        Connection(0, 2, {T.TRUCK: 50, T.RAIL: 58},
                   rail_waypoints=_RAIL_LILLE_VALENCIENNES),
        Connection(0, 3, {T.TRUCK: 110, T.RAIL: 125},
                   rail_waypoints=_RAIL_LILLE_CALAIS),
        Connection(0, 4, {T.TRUCK: 35, T.RAIL: 42}),    # Lille-Lens (via Don-Sainghin)
        Connection(0, 5, {T.TRUCK: 40, T.RAIL: 48},
                   rail_waypoints=_RAIL_LILLE_DOUAI),
        Connection(1, 3, {T.TRUCK: 45, T.RIVER: 60},
                   river_waypoints=_CANAL_DUNKERQUE_CALAIS),
        Connection(2, 5, {T.TRUCK: 25, T.RAIL: 30, T.RIVER: 38},
                   river_waypoints=_CANAL_VALENCIENNES_DOUAI),  # + rail Valenciennes-Douai
        Connection(4, 5, {T.TRUCK: 20, T.RAIL: 24}),    # Lens-Douai (ligne existante)
    ]
    return CityNetwork(
        cities=cities,
        connections=connections,
        vehicles=_build_fleet(n_trucks, vehicle_capacity, has_rail=True, has_river=True),
    )


# ── Template 4 : France Multimodale ─────────────────────────────────────────
# Démontre les 3 modes à l'échelle nationale (7 villes, 2 corridors fluviaux).
# Voies d'eau : Seine (Paris→Rouen→Le Havre) et Rhône (Lyon→Marseille).
# Rail       : TGV Paris↔Lyon, LGV Atlantique Paris↔Bordeaux,
#              LGV Est Paris↔Strasbourg, TGV Lyon↔Marseille,
#              Intercités Paris↔Rouen.
# Camion     : desserte locale et transversales ; toutes paires couvertes.

_SEINE_PARIS_ROUEN = [
    (48.857, 2.352),  # Paris
    (48.929, 2.044),  # Poissy
    (48.989, 1.717),  # Mantes-la-Jolie
    (49.093, 1.485),  # Vernon
    (49.245, 1.413),  # Les Andelys
    (49.296, 1.016),  # Elbeuf
    (49.443, 1.099),  # Rouen
]

_RAIL_PARIS_ROUEN = [
    (48.876, 2.325),  # Paris Saint-Lazare
    (48.989, 1.717),  # Mantes-la-Jolie
    (49.093, 1.485),  # Vernon
    (49.443, 1.099),  # Rouen
]

_RAIL_PARIS_LYON = [
    (48.857, 2.352),  # Paris Gare de Lyon
    (48.664, 2.564),  # Combs-la-Ville (départ LGV Sud-Est)
    (48.198, 3.282),  # Sens (corridor LGV)
    (46.793, 4.464),  # Le Creusot-Montceau TGV
    (46.307, 4.830),  # Mâcon TGV
    (45.748, 4.847),  # Lyon Part-Dieu
]

_RAIL_PARIS_BORDEAUX = [
    (48.857, 2.352),  # Paris Montparnasse
    (47.978, 1.756),  # Le Mans (corridor LGV Atlantique)
    (47.386, 0.691),  # Tours Saint-Pierre-des-Corps
    (46.581, 0.340),  # Poitiers
    (45.649, 0.157),  # Angoulême
    (44.838, -0.579), # Bordeaux Saint-Jean
]

_RAIL_PARIS_STRASBOURG = [
    (48.857, 2.352),  # Paris Est
    (49.012, 4.246),  # Champagne-Ardenne TGV
    (48.936, 6.078),  # Lorraine TGV
    (48.573, 7.752),  # Strasbourg
]

_RHONE_LYON_MARSEILLE = [
    (45.748, 4.847),  # Lyon
    (45.524, 4.872),  # Vienne
    (44.934, 4.892),  # Valence
    (44.558, 4.752),  # Montélimar
    (44.138, 4.807),  # Orange
    (43.949, 4.806),  # Avignon
    (43.677, 4.629),  # Arles (delta du Rhône)
    (43.399, 4.824),  # Port-Saint-Louis-du-Rhône
    (43.297, 5.370),  # Marseille
]

_RAIL_LYON_MARSEILLE = [
    (45.748, 4.847),  # Lyon Part-Dieu
    (44.916, 4.929),  # Valence TGV
    (43.919, 4.817),  # Avignon TGV
    (43.297, 5.370),  # Marseille Saint-Charles
]


def make_france_multimodale(vehicle_capacity: float = 30.0, n_trucks: int = 4) -> CityNetwork:
    """Paris (depot) - Seine + Rhône navigables - Réseau TGV national - 7 villes."""
    cities = [
        City(0, "Paris",      lat=48.857, lon=2.352,  role=CityRole.DEPOT),
        City(1, "Rouen",      lat=49.443, lon=1.099,  role=CityRole.HUB),
        City(2, "Le Havre",   lat=49.494, lon=0.108,  role=CityRole.HUB),
        City(3, "Lyon",       lat=45.748, lon=4.847,  role=CityRole.HUB),
        City(4, "Marseille",  lat=43.297, lon=5.370,  role=CityRole.HUB),
        City(5, "Bordeaux",   lat=44.838, lon=-0.579, role=CityRole.HUB),
        City(6, "Strasbourg", lat=48.573, lon=7.752,  role=CityRole.HUB),
    ]
    connections = [
        # Seine : Paris → Rouen → Le Havre
        Connection(0, 1, {T.TRUCK: 140, T.RAIL: 129, T.RIVER: 174},
                   rail_waypoints=_RAIL_PARIS_ROUEN,
                   river_waypoints=_SEINE_PARIS_ROUEN),
        Connection(1, 2, {T.TRUCK: 91, T.RAIL: 100, T.RIVER: 116},
                   river_waypoints=_SEINE_ROUEN_LEHAVRE),  # + rail Rouen-Le Havre (Breaute)
        # TGV Sud-Est : Paris → Lyon → Marseille
        Connection(0, 3, {T.TRUCK: 490, T.RAIL: 416},
                   rail_waypoints=_RAIL_PARIS_LYON),
        Connection(3, 4, {T.TRUCK: 315, T.RAIL: 317, T.RIVER: 360},
                   rail_waypoints=_RAIL_LYON_MARSEILLE,
                   river_waypoints=_RHONE_LYON_MARSEILLE),
        # LGV Atlantique : Paris → Bordeaux
        Connection(0, 5, {T.TRUCK: 625, T.RAIL: 575},
                   rail_waypoints=_RAIL_PARIS_BORDEAUX),
        # LGV Est : Paris → Strasbourg
        Connection(0, 6, {T.TRUCK: 498, T.RAIL: 447},
                   rail_waypoints=_RAIL_PARIS_STRASBOURG),
        # Transversale Sud : Marseille → Bordeaux (via Toulouse) — distribution rail inter-hub
        Connection(4, 5, {T.TRUCK: 645, T.RAIL: 655}),
    ]
    return CityNetwork(
        cities=cities,
        connections=connections,
        vehicles=_build_fleet(n_trucks, vehicle_capacity, has_rail=True, has_river=True),
    )


# ── Template 5 : Logistique Nord (30 villes) ─────────────────────────────────
# Grand réseau Hauts-de-France pour observer la différence entre méthodes
# d'optimisation (exacte vs heuristiques) : à cette échelle, l'exacte (Held-Karp)
# atteint son « mur » combinatoire tandis que les heuristiques/métaheuristiques
# se distinguent en qualité et en temps. Quelques axes rail/fluvial près du dépôt
# pour conserver la saveur multimodale ; les autres distances camion sont
# calculées à la volée (haversine) — pas de géométrie OSRM (trop de paires).

def make_grand_nord(vehicle_capacity: float = 200.0, n_trucks: int = 8) -> CityNetwork:
    """Lille (depot) - 30 villes des Hauts-de-France - comparaison de méthodes."""
    coords = [
        ("Lille",            50.633, 3.067, CityRole.DEPOT),
        ("Dunkerque",        51.034, 2.377, CityRole.HUB),
        ("Calais",           50.952, 1.858, CityRole.HUB),
        ("Boulogne-sur-Mer", 50.726, 1.614, CityRole.HUB),
        ("Valenciennes",     50.358, 3.523, CityRole.HUB),
        ("Douai",            50.371, 3.079, CityRole.HUB),
        ("Lens",             50.432, 2.832, CityRole.HUB),
        ("Arras",            50.291, 2.777, CityRole.HUB),
        ("Bethune",          50.531, 2.638, CityRole.HUB),
        ("Cambrai",          50.176, 3.235, CityRole.HUB),
        ("Maubeuge",         50.279, 3.973, CityRole.HUB),
        ("Saint-Omer",       50.749, 2.251, CityRole.HUB),
        ("Hazebrouck",       50.724, 2.540, CityRole.HUB),
        ("Armentieres",      50.688, 2.879, CityRole.HUB),
        ("Roubaix",          50.691, 3.174, CityRole.HUB),
        ("Tourcoing",        50.724, 3.161, CityRole.HUB),
        ("Amiens",           49.894, 2.296, CityRole.HUB),
        ("Abbeville",        50.106, 1.836, CityRole.HUB),
        ("Compiegne",        49.418, 2.826, CityRole.HUB),
        ("Beauvais",         49.430, 2.081, CityRole.HUB),
        ("Saint-Quentin",    49.848, 3.287, CityRole.HUB),
        ("Laon",             49.564, 3.624, CityRole.HUB),
        ("Soissons",         49.382, 3.323, CityRole.HUB),
        ("Creil",            49.260, 2.476, CityRole.HUB),
        ("Peronne",          49.929, 2.933, CityRole.HUB),
        ("Montreuil",        50.464, 1.764, CityRole.HUB),
        ("Berck",            50.404, 1.580, CityRole.HUB),
        ("Le Touquet",       50.524, 1.586, CityRole.HUB),
        ("Lillers",          50.564, 2.484, CityRole.HUB),
        ("Denain",           50.330, 3.392, CityRole.HUB),
    ]
    cities = [City(i, name, lat=lat, lon=lon, role=role)
              for i, (name, lat, lon, role) in enumerate(coords)]

    # Axes multimodaux près du dépôt (réutilisent les tracés artisanaux du Nord).
    connections = [
        Connection(0, 1, {T.TRUCK: 75, T.RAIL: 85, T.RIVER: 110},
                   rail_waypoints=_RAIL_LILLE_DUNKERQUE,
                   river_waypoints=_CANAL_LILLE_DUNKERQUE),
        Connection(0, 2, {T.TRUCK: 110, T.RAIL: 125},
                   rail_waypoints=_RAIL_LILLE_CALAIS),
        Connection(0, 4, {T.TRUCK: 50, T.RAIL: 58},
                   rail_waypoints=_RAIL_LILLE_VALENCIENNES),
        Connection(0, 5, {T.TRUCK: 40, T.RAIL: 48},
                   rail_waypoints=_RAIL_LILLE_DOUAI),
        Connection(1, 2, {T.TRUCK: 45, T.RIVER: 60},
                   river_waypoints=_CANAL_DUNKERQUE_CALAIS),
        Connection(4, 5, {T.TRUCK: 25, T.RAIL: 30, T.RIVER: 38},
                   river_waypoints=_CANAL_VALENCIENNES_DOUAI),  # + rail Valenciennes-Douai
        # Axes ferroviaires inter-villes (bassin minier / littoral) : la distribution
        # multimodale peut désormais les emprunter hors du tronçon principal.
        Connection(2, 3, {T.TRUCK: 35, T.RAIL: 38}),   # Calais-Boulogne
        Connection(5, 6, {T.TRUCK: 22, T.RAIL: 24}),   # Douai-Lens
        Connection(5, 7, {T.TRUCK: 28, T.RAIL: 30}),   # Douai-Arras
        Connection(6, 7, {T.TRUCK: 20, T.RAIL: 22}),   # Lens-Arras
    ]
    return CityNetwork(
        cities=cities,
        connections=connections,
        vehicles=_build_fleet(n_trucks, vehicle_capacity, has_rail=True, has_river=True),
    )


# ── Registry ─────────────────────────────────────────────────────────────────

CITY_TEMPLATES: Dict[str, Callable[..., CityNetwork]] = {
    "Axe Seine - Normandie":  make_axe_seine,
    "Rhone-Alpes":            make_rhone_alpes,
    "Nord Logistique":        make_nord_logistique,
    "France Multimodale":     make_france_multimodale,
    "Logistique Nord (30 villes)": make_grand_nord,
}

TEMPLATE_DESCRIPTIONS: Dict[str, str] = {
    "Axe Seine - Normandie":  "Rouen (depot) - Seine navigable - Rail Normandie - 6 villes",
    "Rhone-Alpes":            "Lyon (depot) - Rhone navigable - TER Alpes - 6 villes",
    "Nord Logistique":        "Lille (depot) - Canaux du Nord - Rail transfrontalier - 6 villes",
    "France Multimodale":     "Paris (depot) - Seine + Rhône + TGV national - 7 villes",
    "Logistique Nord (30 villes)": "Lille (depot) - 30 villes Hauts-de-France - comparaison de methodes",
}
