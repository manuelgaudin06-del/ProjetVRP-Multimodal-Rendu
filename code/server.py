"""Serveur web léger qui branche l'interface Apple (vrp-multimodal-spa.html) sur
le moteur VRP multimodal existant.

Aucune ligne de la logique métier n'est modifiée : ce module ne fait qu'appeler
`CITY_TEMPLATES`, `CityNetwork.generate_clients` et `CityVRPAlgorithm.solve`,
puis sérialise la `CitySolution` en JSON pour le front-end.

Lancer :  python server.py    →    http://127.0.0.1:5000

Tracés en mode « instantané » (hors-ligne) : on utilise les waypoints
ferroviaires/fluviaux déjà présents dans les templates et une ligne droite pour
la route. Pour activer les vrais tracés OSRM/Overpass (plus lents), appeler
`network.fetch_route_geometries()` avant `solve()` — voir le commentaire plus bas.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import sys
import threading
import time

from flask import Flask, Response, jsonify, request, send_from_directory

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from src.algorithms.city_vrp import CityVRPAlgorithm           # noqa: E402
from src.algorithms.methods.compare import compare_methods     # noqa: E402
from src.models.city_graph import (                            # noqa: E402
    _COST_PER_KM, transfer_time_h, transfer_cost_eur, CityClient, CityRole,
)
from src.models.vehicle import TransportMode, Vehicle          # noqa: E402
from src.utils.city_templates import CITY_TEMPLATES, TEMPLATE_DESCRIPTIONS  # noqa: E402
from src.utils.geocoding import search_cities                  # noqa: E402
from src.utils.network_builder import build_network_from_cities  # noqa: E402

# Au-delà de ce nombre de villes, on n'effectue PAS la récupération de géométrie
# OSRM/Overpass (trop de paires : O(n²) requêtes). La comparaison de méthodes
# n'a besoin que des distances (haversine), pas de la géométrie.
LARGE_TEMPLATE_CITIES = 12

app = Flask(__name__)

# ── Cache géométrie ──────────────────────────────────────────────────────────
# La géométrie réelle des liaisons (OSRM route + Overpass rail/fluvial) ne dépend
# que du template (villes + connexions). On la calcule UNE fois par template puis
# on réutilise le réseau ; seuls les clients et la flotte sont réinitialisés à
# chaque requête. Le dernier kilomètre (OSRM) est mis en cache par (template, n).
_NET_CACHE: dict = {}          # template -> CityNetwork (géométrie déjà récupérée)
_LM_CACHE: dict = {}           # (template, n_clients) -> {hub_id: (waypoints, distances)}
_LOCK = threading.Lock()       # le réseau caché est mutable : on sérialise les solves

# ── Cache disque ───────────────────────────────────────────────────────────────
# Les appels OSRM/Overpass sont lents (1-2 min au premier chargement) et exigent
# une connexion. On persiste la géométrie calculée dans data/geo_cache.json : les
# relances sont alors instantanées et fonctionnent même hors-ligne.
_CACHE_FILE = os.path.join(BASE, "data", "geo_cache.json")


def _load_disk_cache() -> dict:
    try:
        with open(_CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"templates": {}, "lastmile": {}}


_DISK = _load_disk_cache()


def _save_disk_cache() -> None:
    os.makedirs(os.path.dirname(_CACHE_FILE), exist_ok=True)
    tmp = _CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_DISK, f)
    os.replace(tmp, _CACHE_FILE)  # écriture atomique


def _conn_state(conn) -> dict:
    """État sérialisable d'une connexion : distances par mode + géométries."""
    kind = {TransportMode.TRUCK: "road", TransportMode.RAIL: "rail", TransportMode.RIVER: "river"}
    return {
        "dist": {kind[m]: km for m, km in conn.distances_km.items()},
        "road": [list(p) for p in conn.waypoints],
        "rail": [list(p) for p in conn.rail_waypoints],
        "river": [list(p) for p in conn.river_waypoints],
    }


def _apply_geometry_only(conn, st: dict) -> None:
    """Superpose la géométrie en cache SANS toucher distances_km/modes.

    Le template reste la source de vérité pour les distances et les modes ; le
    cache ne fournit que les tracés (waypoints), coûteux à recalculer. Permet de
    réafficher la vraie géométrie hors-ligne même si le template a évolué."""
    conn.waypoints = [tuple(p) for p in st.get("road", [])]
    conn.rail_waypoints = [tuple(p) for p in st.get("rail", [])]
    conn.river_waypoints = [tuple(p) for p in st.get("river", [])]


def _template_signature(name: str) -> str:
    """Empreinte de la définition LOGIQUE d'un template (villes + connexions +
    modes + distances). Sert à détecter un cache périmé après modification d'un
    template. La géométrie (waypoints) n'entre pas dans la signature."""
    maker = CITY_TEMPLATES.get(name)
    if maker is None:
        return ""
    net = maker(vehicle_capacity=30, n_trucks=4)
    parts = [f"{c.id}:{c.lat:.4f},{c.lon:.4f}"
             for c in sorted(net.cities, key=lambda c: c.id)]
    for conn in sorted(net.connections, key=lambda c: (c.from_id, c.to_id)):
        modes = sorted(conn.distances_km.items(), key=lambda kv: kv[0].value)
        spec = ",".join(f"{m.value}={km:g}" for m, km in modes)
        parts.append(f"{conn.from_id}-{conn.to_id}:{spec}")
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


_MIN_REAL_PTS = 8  # un vrai tracé Overpass a des dizaines/centaines de points ;
#                    le repli artisanal en a 2 à 5 (≈ ligne droite).


def _geometry_complete(net) -> bool:
    """Vrai si chaque liaison rail/fluvial a une géométrie réelle (pas le repli droit).

    Overpass est parfois indisponible/limité : on ne fige en cache QUE les fetchs
    complets, sinon un échec passager bloquerait des tracés droits pour toujours.
    """
    for conn in net.connections:
        if TransportMode.RAIL in conn.distances_km and len(conn.rail_waypoints) <= _MIN_REAL_PTS:
            return False
        if TransportMode.RIVER in conn.distances_km and len(conn.river_waypoints) <= _MIN_REAL_PTS:
            return False
    return True


def _cache_complete(name: str) -> bool:
    """Complétude rail/fluvial estimée depuis le cache disque (sans réseau).

    Sert aux caches « hérités » dépourvus d'indicateur enregistré : une liaison
    qui déclare un mode rail/fluvial mais dont la géométrie est dégénérée
    (≤ repli droit) est considérée incomplète."""
    conns = _DISK.get("templates", {}).get(name, {})
    for st in conns.values():
        dist = st.get("dist", {})
        if "rail" in dist and len(st.get("rail", [])) <= _MIN_REAL_PTS:
            return False
        if "river" in dist and len(st.get("river", [])) <= _MIN_REAL_PTS:
            return False
    return True


def _persist_template(name: str, net) -> bool:
    """Fige la géométrie d'un template sur disque, en MEILLEUR EFFORT.

    On enregistre toujours ce qui a été récupéré (ne plus jeter une géométrie
    routière réussie à cause d'une seule liaison rail ratée), avec la signature du
    template et un indicateur de complétude pour piloter le statut. Retourne True
    si la géométrie rail/fluvial est complète."""
    complete = _geometry_complete(net)
    _DISK.setdefault("templates", {})[name] = {
        f"{c.from_id}-{c.to_id}": _conn_state(c) for c in net.connections
    }
    _DISK.setdefault("sig", {})[name] = _template_signature(name)
    _DISK.setdefault("complete", {})[name] = complete
    _save_disk_cache()
    return complete


def _geo_network(template: str):
    """Réseau du template avec sa géométrie réelle (calcul OSRM/Overpass une seule fois)."""
    net = _NET_CACHE.get(template)
    if net is not None:
        return net

    maker = CITY_TEMPLATES.get(template) or CITY_TEMPLATES["Nord Logistique"]
    net = maker(vehicle_capacity=30, n_trucks=4)
    disk = _DISK.get("templates", {}).get(template)

    if disk:
        # Géométrie déjà installée : on réinjecte TOUTES les paires en cache, dans
        # les DEUX sens. Le template reste la source de vérité pour modes/distances
        # (materialize_truck_pairs) ; le cache ne fournit que les tracés. Offline-safe :
        # le cache est utilisé même périmé — la fraîcheur ne pilote que le statut UI.
        net.materialize_truck_pairs()
        for conn in net.connections:
            st = disk.get(f"{conn.from_id}-{conn.to_id}")
            if not st:
                continue
            _apply_geometry_only(conn, st)
            rev = net._index.get((conn.to_id, conn.from_id))
            if rev is not None:
                rev.waypoints = list(reversed(conn.waypoints))
                rev.rail_waypoints = list(reversed(conn.rail_waypoints))
                rev.river_waypoints = list(reversed(conn.river_waypoints))
        _NET_CACHE[template] = net
        return net

    if len(net.cities) > LARGE_TEMPLATE_CITIES:
        # Grand template NON installé : pas de fetch automatique (trop de paires).
        # Tracés rail/fluvial artisanaux + legs camion en lignes droites (acceptable).
        # L'utilisateur peut l'installer explicitement via /api/templates/install.
        _NET_CACHE[template] = net
        return net

    # Premier calcul d'un petit template : vrais tracés OSRM + rail/fluvial Overpass.
    net.fetch_route_geometries()
    if not _persist_template(template, net):
        print("[geo] rail/fluvial incomplet (Overpass indisponible) — cache partiel "
              "conservé (tracés routiers OK), réinstallation possible plus tard.")
    _NET_CACHE[template] = net
    return net




# ── Installation des réseaux (téléchargement géométrie en arrière-plan) ──────────
# Un template « normal » (≤ LARGE_TEMPLATE_CITIES villes) est « installé » dès que sa
# géométrie réelle est en cache disque (_DISK["templates"]). Un grand template ne
# télécharge jamais de géométrie (cf. _geo_network) → il est « natif » (toujours prêt).
# La progression d'une installation en cours est suivie dans _INSTALL (template -> état).
_INSTALL: dict = {}                 # template -> {done, total, finished, ok, error}
_INSTALL_LOCK = threading.Lock()    # protège _INSTALL


def _template_meta(name: str) -> dict:
    """État d'installation d'un template (sans aucun fetch réseau : instantané).

    state ∈ {installed, stale, partial, none, native} :
      installed — en cache, signature à jour, géométrie complète
      stale     — en cache mais le template a changé depuis (mise à jour dispo)
      partial   — en cache mais rail/fluvial incomplet (réessayer)
      none      — petit template jamais installé
      native    — grand template jamais installé (fonctionne en lignes droites)
    Les caches « hérités » (sans signature/complétude enregistrées) sont supposés
    valides pour ne pas forcer de réinstallation inutile.
    """
    maker = CITY_TEMPLATES.get(name)
    net = maker(vehicle_capacity=30, n_trucks=4)
    n = len(net.cities)
    steps = n * (n - 1) // 2          # graphe complet matérialisé par fetch_route_geometries
    large = n > LARGE_TEMPLATE_CITIES  # gros réseau : installation longue (à la demande)
    has_disk = name in _DISK.get("templates", {})
    recorded_sig = _DISK.get("sig", {}).get(name)
    sig_ok = recorded_sig is None or recorded_sig == _template_signature(name)
    complete_rec = _DISK.get("complete", {}).get(name)
    complete = bool(complete_rec) if complete_rec is not None else _cache_complete(name)

    if not has_disk:
        state = "native" if large else "none"
    elif not sig_ok:
        state = "stale"
    elif not large and not complete:   # grands réseaux : best-effort accepté (435 liaisons)
        state = "partial"
    else:
        state = "installed"

    return {
        "name": name, "cities": n, "steps": steps, "large": large,
        "installed": state == "installed", "state": state,
        "stale": state == "stale", "complete": complete,
    }


def _install_worker(template: str) -> None:
    """Télécharge la géométrie réelle d'un template et la fige en cache (thread daemon)."""
    try:
        maker = CITY_TEMPLATES.get(template)
        net = maker(vehicle_capacity=30, n_trucks=4)

        def _cb(done: int, total: int) -> None:
            with _INSTALL_LOCK:
                _INSTALL[template].update(done=done, total=total)

        net.fetch_route_geometries(progress=_cb)
        # On fige TOUJOURS en « meilleur effort » (signature + complétude inclus) :
        # une géométrie routière réussie n'est plus jetée à cause d'une liaison rail
        # ratée. Grand réseau : succès accepté même si incomplet (435 liaisons : exiger
        # 100 % le bloquerait). Petit réseau : ok seulement si complet (sinon « partiel »).
        large = len(net.cities) > LARGE_TEMPLATE_CITIES
        with _LOCK:
            complete = _persist_template(template, net)
            _NET_CACHE[template] = net
        ok = large or complete
        with _INSTALL_LOCK:
            if ok:
                _INSTALL[template].update(finished=True, ok=True)
            else:
                _INSTALL[template].update(
                    finished=True, ok=False,
                    error="Rail/fluvial incomplet (Overpass indisponible) — réessayez.",
                )
    except Exception as e:  # noqa: BLE001 — on remonte l'erreur au front
        with _INSTALL_LOCK:
            _INSTALL.setdefault(template, {}).update(finished=True, ok=False, error=str(e))


HTML_FILE = "vrp-multimodal-spa.html"

MODE_KIND = {TransportMode.TRUCK: "road", TransportMode.RAIL: "rail", TransportMode.RIVER: "river"}
MODE_FR = {TransportMode.TRUCK: "Route", TransportMode.RAIL: "Rail", TransportMode.RIVER: "Fluvial"}
SCEN_LABEL = {
    "routier": "Routier",
    "cout": "Optimisation coût",
    "eco": "Optimisation CO₂",
    "multimodal": "Multimodal",
    "hybride": "Hybride coût + CO₂",
}


# ── helpers ──────────────────────────────────────────────────────────────────

def _fmt_h(h: float) -> str:
    m = round(h * 60)
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d}" if m % 60 else f"{m // 60} h"


def _fmt_eur_km(mode: TransportMode) -> str:
    return f"{_COST_PER_KM[mode]:.2f} €/km".replace(".", ",")


def _leg_coords(leg) -> list:
    """Tracé (lat, lon) du tronçon : géométrie du mode si dispo, sinon ligne droite."""
    if leg.waypoints:
        return [[p[0], p[1]] for p in leg.waypoints]
    return [[leg.city_from.lat, leg.city_from.lon], [leg.city_to.lat, leg.city_to.lon]]


def _build_manual_network(p: dict):
    """Réseau ad-hoc à partir des villes choisies à la main (mode « Manuel »).

    Réutilise build_network_from_cities() — la même fonction que l'app Streamlit —
    puis télécharge la géométrie réelle (pas de cache disque : le réseau est unique
    à chaque requête). Les points de livraison cliqués sur la carte sont rattachés à
    la ville non-dépôt la plus proche (calque de app.py).
    """
    raw = p.get("cities") or []
    if len(raw) < 2:
        raise ValueError("Mode manuel : au moins 2 villes sont requises.")
    capacity = float(p.get("capacity", 320))
    n_trucks = int(p.get("trucks", 4))
    depot_index = int(p.get("depot", 0))
    cities = [{"name": c["name"], "lat": float(c["lat"]), "lon": float(c["lon"])} for c in raw]

    net = build_network_from_cities(
        selected_cities=cities,
        depot_index=depot_index,
        capacity=capacity,
        n_trucks=n_trucks,
        check_infra=True,
    )
    net.fetch_route_geometries()

    manual_clients = p.get("manual_clients") or []
    if manual_clients:
        city_by_name = {c.name: c for c in net.cities}
        cid = 0
        for cl in manual_clients:
            lat, lon = float(cl["lat"]), float(cl["lon"])
            city = city_by_name.get(cl.get("city_name")) or min(
                net.cities, key=lambda c: math.hypot(c.lat - lat, c.lon - lon)
            )
            if city.role != CityRole.DEPOT:
                city.clients.append(CityClient(
                    id=cid,
                    name=f"{city.name} · Client {len(city.clients) + 1}",
                    demand=float(cl.get("demand", 3.0)),
                    lat=lat, lon=lon, city_id=city.id,
                ))
                cid += 1
    else:
        net.generate_clients(int(p.get("clients", 6)), seed=42)
    return net


def _build_network(p: dict):
    """Prépare le réseau (géométrie réelle) avec les clients et la flotte demandés."""
    if p.get("mode") == "manuel":
        return _build_manual_network(p)
    tpl = p.get("template", "Nord Logistique")
    capacity = float(p.get("capacity", 320))
    n_trucks = int(p.get("trucks", 4))
    n_clients = int(p.get("clients", 6))
    net = _geo_network(tpl)
    net.generate_clients(n_clients, seed=42, time_windows=bool(p.get("timeWindows")))
    # La flotte (capacité / nombre de camions) ne change pas la géométrie : on la
    # réinitialise simplement. L'algorithme n'utilise que les camions pour router.
    net.vehicles = [
        Vehicle(id=i, name=f"Camion_{i + 1:02d}", mode=TransportMode.TRUCK, capacity=capacity)
        for i in range(n_trucks)
    ]
    return net


def _route_arrivals(route) -> list:
    """Re-déroule une route leg par leg : heures d'arrivée cumulées.

    Cumule trajets + transbordements + attentes aux fenêtres clients (arrivée
    avant tw_start → l'heure saute à tw_start). Retourne, aligné sur
    route.legs : [(arrival_h, tw_start, tw_end, violated)].
    """
    t = 0.0
    prev = None
    out = []
    for leg in route.legs:
        if prev is not None and prev != leg.mode:
            t += transfer_time_h(prev, leg.mode)
        t += leg.time_h
        tw_s = getattr(leg.city_to, "tw_start", None)
        tw_e = getattr(leg.city_to, "tw_end", None)
        if tw_s is not None and t < tw_s:
            t = tw_s  # attente devant chez le client
        violated = tw_e is not None and t > tw_e
        out.append((t, tw_s, tw_e, violated))
        prev = leg.mode
    return out


def _tw_violations(sol) -> int:
    """Nombre d'arrivées hors fenêtre sur l'ensemble de la solution."""
    return sum(1 for r in sol.routes for (_, _, _, v) in _route_arrivals(r) if v)


# Heure de prise de service (08:00) : convertit les durées relatives (t₀, t+X)
# en horaires d'horloge lisibles, à la manière d'un plan de transport TMS.
SERVICE_START_MIN = 8 * 60


def _clock(minutes_from_midnight: float) -> str:
    """Formate des minutes depuis minuit en HH:MM (modulo 24 h)."""
    m = int(round(minutes_from_midnight))
    return f"{(m // 60) % 24:02d}:{m % 60:02d}"


def _fleet_stops(route, depot, platform_ids) -> list:
    """Manifeste ordonné d'une tournée (un arrêt par étape) pour le dashboard TMS.

    Reprend la chronologie de _route_arrivals (cumul trajets + transbordements
    + attentes aux fenêtres) en y rattachant, arrêt par arrêt : type d'arrêt,
    mode d'arrivée, distance du tronçon, charge livrée, heure d'arrivée (horloge
    + t+X) et fenêtre client. Le premier arrêt est le départ du dépôt à t₀.
    """
    arrivals = _route_arrivals(route)
    stops = [{
        "seq": 0, "kind": "depot", "name": depot.name, "role": "Départ — chargement",
        "mode": None, "modeLabel": None, "dist": 0,
        "clock": _clock(SERVICE_START_MIN), "eta": "t₀",
        "demand": round(route.total_demand), "tw": None,
        "violated": False, "transfer": None,
    }]
    prev = None
    seq = 0
    for i, leg in enumerate(route.legs):
        arr, tw_s, tw_e, violated = arrivals[i]
        to = leg.city_to
        # Classer par TYPE d'abord : les id des CityClient et des City sont dans
        # des espaces distincts (un client peut partager l'id du dépôt / d'un hub).
        is_client = isinstance(to, CityClient)
        is_depot = not is_client and to.id == depot.id
        is_platform = not is_client and to.id in platform_ids
        if is_client:
            kind, role = "client", "Client"
        elif is_depot:
            kind, role = "depot", "Retour dépôt"
        elif is_platform:
            kind, role = "platform", "Plateforme multimodale"
        else:
            kind, role = "city", "Ville de distribution"
        transfer = (f"{MODE_FR[prev]} → {MODE_FR[leg.mode]}"
                    if prev is not None and prev != leg.mode else None)
        # Charge livrée : uniquement aux clients (un hub/dépôt est un point de transit).
        demand = round(to.demand) if is_client else 0
        if not is_depot:
            seq += 1
        stops.append({
            "seq": seq, "kind": kind, "name": to.name, "role": role,
            "mode": MODE_KIND[leg.mode], "modeLabel": MODE_FR[leg.mode],
            "dist": round(leg.distance_km),
            "clock": _clock(SERVICE_START_MIN + arr * 60), "eta": "t+" + _fmt_h(arr),
            "demand": demand,
            "tw": ([_clock(SERVICE_START_MIN + (tw_s or 0) * 60),
                    _clock(SERVICE_START_MIN + (tw_e or 0) * 60)]
                   if tw_s is not None or tw_e is not None else None),
            "violated": violated, "transfer": transfer,
        })
        prev = leg.mode
    return stops


def _timeline(route, depot, platform_ids) -> list:
    """Déroulé pas-à-pas de la tournée représentative (dépôt → modes → dernier km)."""
    steps = [{
        "kind": "depot",
        "title": f"Dépôt — {depot.name}",
        "detail": "Chargement de la commande consolidée",
        "meta": f"{round(route.total_demand)} u · t₀",
    }]
    prev = None
    arrivals = _route_arrivals(route)
    for i, leg in enumerate(route.legs):
        if prev is not None and prev != leg.mode:
            t = transfer_time_h(prev, leg.mode)
            c = transfer_cost_eur(prev, leg.mode)
            steps.append({
                "kind": "transfer",
                "title": f"Transbordement {MODE_FR[prev].lower()} → {MODE_FR[leg.mode].lower()}",
                "detail": "Plateforme multimodale",
                "meta": f"+{_fmt_h(t)} · +{round(c)} € · rupture de charge",
            })
        if not isinstance(leg.city_to, CityClient) and leg.city_to.id == depot.id:
            detail = f"Retour au dépôt en {MODE_FR[leg.mode].lower()}"
        elif i == 0 and leg.mode != TransportMode.TRUCK:
            detail = "Tronc principal multimodal"
        elif leg.mode != TransportMode.TRUCK:
            detail = "Distribution inter-villes multimodale"
        else:
            detail = "Distribution inter-villes"
        arr, tw_s, tw_e, violated = arrivals[i]
        meta = (f"{round(leg.distance_km)} km · {_fmt_h(leg.time_h)} · "
                f"{_fmt_eur_km(leg.mode)} · t+{_fmt_h(arr)}")
        if tw_s is not None or tw_e is not None:
            meta += f" · fenêtre [{_fmt_h(tw_s or 0)}–{_fmt_h(tw_e or 0)}]"
            if violated:
                meta += " ⚠ hors délai"
        steps.append({
            "kind": MODE_KIND[leg.mode],
            "title": f"{MODE_FR[leg.mode]} → {leg.city_to.name}",
            "detail": detail,
            "meta": meta,
        })
        prev = leg.mode

    if route.last_mile:
        km = route.last_mile_distance
        n = sum(len(t.stops) for t in route.last_mile)
        steps.append({
            "kind": "lastmile",
            "title": "Dernier kilomètre",
            "detail": f"Livraison de {n} client(s) final(aux)",
            "meta": f"{round(km)} km · plus proche voisin",
        })
    return steps


# ── routes ───────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return send_from_directory(BASE, HTML_FILE)


@app.route("/api/network", methods=["GET", "POST"])
def api_network():
    """Aperçu du réseau (section 2) : villes + infrastructure rail/fluvial.

    GET ?template=… : région prédéfinie. POST {mode:"manuel", cities:[…], …} : réseau manuel.
    """
    if request.method == "POST":
        p = request.get_json(force=True) or {}
    else:
        p = {"template": request.args.get("template", "Nord Logistique")}
    with _LOCK:
        net = _build_network(p)
    depot = net.depot
    cities = [{
        "name": c.name, "lat": c.lat, "lon": c.lon,
        "role": c.role.value, "clients": len(c.clients),
    } for c in net.cities]

    links = []
    for conn in net.connections:
        a, b = net.get_city(conn.from_id), net.get_city(conn.to_id)
        for mode in (TransportMode.RAIL, TransportMode.RIVER):
            if mode in conn.distances_km:
                wpts = conn.get_waypoints(mode)
                coords = ([[p[0], p[1]] for p in wpts]
                          if wpts else [[a.lat, a.lon], [b.lat, b.lon]])
                links.append({"mode": MODE_KIND[mode], "coords": coords})
    return jsonify({
        "depot": {"name": depot.name, "lat": depot.lat, "lon": depot.lon},
        "cities": cities,
        "links": links,
    })


def _max_route_hours(p: dict):
    """Lit le paramètre « temps max de tournée » (h). None = contrainte désactivée."""
    try:
        v = float(p.get("maxRouteHours") or 0)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


@app.post("/api/solve")
def api_solve():
    p = request.get_json(force=True) or {}
    scen = p.get("scenario", "multimodal")
    if scen not in SCEN_LABEL:
        scen = "multimodal"

    n_clients = int(p.get("clients", 6))
    method = p.get("method", "ppv")
    tpl = p.get("template", "Nord Logistique")
    max_h = _max_route_hours(p)
    with _LOCK:
        net = _build_network(p)
        # Tournée résolue par la méthode choisie (chronométrée).
        t0 = time.perf_counter()
        sol = CityVRPAlgorithm(net, scen, method=method, max_route_hours=max_h).solve()
        solve_ms = (time.perf_counter() - t0) * 1000.0
        # Référence "routier pur" sur le même réseau (mêmes clients) pour le comparatif.
        if scen in ("routier", "cout"):
            net.fetch_solution_geometries(sol)
            routier = sol
        else:
            routier = CityVRPAlgorithm(net, "routier", method, max_route_hours=max_h).solve()
            net.fetch_solution_geometries(sol)
            net.fetch_solution_geometries(routier)

    method_label = CityVRPAlgorithm.METHOD_LABELS.get(method, "Plus proche voisin")
    depot = net.depot
    platform_ids = {c.id for c in sol.platforms_used}
    label = SCEN_LABEL[scen]

    # KPIs
    rail_km = sum(
        leg.distance_km for r in sol.routes for leg in r.legs
        if leg.mode in (TransportMode.RAIL, TransportMode.RIVER)
    )
    kpis = {
        "demand": round(net.total_demand),
        "distance": round(sol.total_distance),
        "cost": round(sol.total_cost),
        "co2": round(sol.total_co2),
        "time": round(sol.total_time, 1),
        "transfers": sol.num_transfers,
    }

    def _pct(cur, ref):
        if not ref:
            return "référence"
        d = (1 - cur / ref) * 100
        return f"−{round(d)} % vs routier" if d >= 0 else f"+{round(-d)} % vs routier"

    subs = {
        "demand": f"{sol.num_clients_served} clients · {sol.num_routes} camion(s)",
        "dist": f"dont {round(rail_km)} km rail/fluvial" if rail_km else "100 % routier",
        "cost": (("référence routière" if scen == "routier"
                  else _pct(sol.total_cost, routier.total_cost))
                 + (f" · dont {round(sol.total_transfer_cost)} € de transbordement"
                    if sol.total_transfer_cost else "")),
        "co2": "référence routière" if scen == "routier" else _pct(sol.total_co2, routier.total_co2),
        "time": (f"dont {sol.total_transfer_time:.0f} h de transbordement"
                 if sol.total_transfer_time else "sans transbordement"),
    }
    if p.get("timeWindows"):
        n_viol = _tw_violations(sol)
        subs["demand"] += (f" · ⚠ {n_viol} arrivée(s) hors fenêtre" if n_viol
                           else " · fenêtres respectées")

    # Géométrie carte
    segments = [
        {"mode": MODE_KIND[leg.mode], "coords": _leg_coords(leg)}
        for r in sol.routes for leg in r.legs
    ]
    lastmile = []
    markers = {
        "depot": {"name": depot.name, "lat": depot.lat, "lon": depot.lon},
        "hubs": [{
            "name": c.name, "lat": c.lat, "lon": c.lon,
            "platform": c.id in platform_ids,
        } for c in net.delivery_cities],
        "clients": [{
            "name": cl.name, "lat": cl.lat, "lon": cl.lon, "demand": cl.demand,
            "tw": ([cl.tw_start, cl.tw_end] if cl.tw_start is not None else None),
        } for cl in net.all_clients],
    }

    # Timeline de la tournée représentative (celle qui sert le plus de clients)
    rep = max(sol.routes, key=lambda r: r.num_clients) if sol.routes else None
    timeline = _timeline(rep, depot, platform_ids) if rep else []
    tl_sub = (f"{rep.vehicle.name} · charge {round(rep.total_demand)} / "
              f"{round(rep.vehicle.capacity)} u." if rep else "")

    # Comparatif
    comparison = [
        {"metric": "Coût", "routier": round(routier.total_cost), "current": round(sol.total_cost),
         "routierLabel": f"{round(routier.total_cost)} €", "currentLabel": f"{round(sol.total_cost)} €"},
        {"metric": "Temps", "routier": round(routier.total_time, 1), "current": round(sol.total_time, 1),
         "routierLabel": f"{routier.total_time:.1f} h".replace(".", ","),
         "currentLabel": f"{sol.total_time:.1f} h".replace(".", ",")},
        {"metric": "CO₂", "routier": round(routier.total_co2), "current": round(sol.total_co2),
         "routierLabel": f"{round(routier.total_co2)} kg", "currentLabel": f"{round(sol.total_co2)} kg"},
    ]
    # Récapitulatif de la flotte — un « plan de transport » par camion (TMS) :
    # en-tête (charge, modes, KPI) + manifeste ordonné des arrêts avec horaires.
    fleet = []
    for r in sol.routes:
        cap = r.vehicle.capacity
        load = r.total_demand
        viol = sum(1 for (_, _, _, v) in _route_arrivals(r) if v)
        fleet.append({
            "name": r.vehicle.name,
            "capacity": round(cap),
            "load": round(load),
            "fillRate": round(load / cap * 100) if cap else 0,
            "modes": sorted(m.value for m in r.modes_used),
            "clients": [c.name for c in r.cities_served if isinstance(c, CityClient)],
            "distance": round(r.total_distance),
            "cost": round(r.total_cost),
            "co2": round(r.total_co2),
            "duration": round(r.total_time, 1),
            "transfers": len(r.transfers),
            "start": _clock(SERVICE_START_MIN),
            "end": _clock(SERVICE_START_MIN + r.total_time * 60),
            "violations": viol,
            "stops": _fleet_stops(r, depot, platform_ids),
        })

    d_cost = round(routier.total_cost - sol.total_cost)
    d_co2 = round(routier.total_co2 - sol.total_co2)

    def _signed(v, unit):  # v>0 => gain (économie) ; v<0 => surcoût
        if v > 0:
            return f"−{v} {unit}"
        if v < 0:
            return f"+{-v} {unit}"
        return f"0 {unit}"

    better = scen != "routier" and d_cost >= 0 and d_co2 >= 0
    pill = f"{label} — recommandé" if better else label
    if scen == "routier":
        gain = "Scénario de référence (camion seul)"
    else:
        gain = (f"Écart vs routier : <strong>{_signed(d_cost, '€')} · "
                f"{_signed(d_co2, 'kg CO₂')}</strong>")

    hub_name = sol.platforms_used[0].name if sol.platforms_used else None
    if scen == "routier":
        lead = ("Scénario <strong>Routier</strong> — plus proche voisin, camion seul, "
                "dernier kilomètre inclus.")
    elif hub_name:
        lead = (f"Scénario <strong>{label}</strong> retenu — tronc multimodal vers "
                f"{hub_name}, distribution camion et dernier kilomètre inclus.")
    else:
        lead = (f"Scénario <strong>{label}</strong> — aucune infrastructure rail/fluvial "
                f"disponible, repli camion intégral.")

    if method != "ppv":
        lead = (f"Tournée camion résolue par <strong>{method_label}</strong> — "
                f"temps de résolution {solve_ms:.1f} ms, dernier kilomètre inclus.")

    return jsonify({
        "ok": True,
        "scenarioLabel": label,
        "methodLabel": method_label,
        "solveMs": round(solve_ms, 2),
        "lead": lead,
        "kpis": kpis,
        "subs": subs,
        "center": [depot.lat, depot.lon],
        "segments": segments,
        "lastmile": lastmile,
        "markers": markers,
        "timeline": timeline,
        "tlSub": tl_sub,
        "fleet": fleet,
        "comparison": comparison,
        "cmpHead": label,
        "cmpPill": pill,
        "cmpGain": gain,
    })


@app.post("/api/solve_stream")
def api_solve_stream():
    """Résolution en arrière-plan avec streaming SSE (Server-Sent Events) de la progression."""
    p = request.get_json(force=True) or {}
    scen = p.get("scenario", "multimodal")
    method = p.get("method", "ppv")
    
    q = queue.Queue()
    
    def worker():
        try:
            with _LOCK:
                net = _build_network(p)
                depot = net.depot
                
                def progress_cb(routes_cities, current_cost):
                    # Chaque route est une liste de villes/clients visités
                    routes_coords = []
                    for r in routes_cities:
                        # Départ du dépôt
                        coords = [[depot.lat, depot.lon]]
                        for node in r:
                            coords.append([node.lat, node.lon])
                        # Retour au dépôt
                        coords.append([depot.lat, depot.lon])
                        routes_coords.append(coords)
                        
                    q.put(json.dumps({
                        "type": "progress",
                        "routes": routes_coords,
                        "cost": current_cost
                    }))
                    
                # Lance l'algorithme (qui appellera progress_cb)
                algo = CityVRPAlgorithm(net, scen, method=method,
                                        max_route_hours=_max_route_hours(p))
                sol = algo.solve(progress_callback=progress_cb)
                
                # Indique la fin (le front-end appellera /api/solve pour les détails complets)
                q.put(json.dumps({"type": "done"}))
        except Exception as e:
            q.put(json.dumps({"type": "error", "message": str(e)}))

    threading.Thread(target=worker, daemon=True).start()
    
    def generate():
        while True:
            msg = q.get()
            yield f"data: {msg}\n\n"
            data = json.loads(msg)
            if data.get("type") in ("done", "error"):
                break
                
    return Response(generate(), mimetype="text/event-stream")


@app.post("/api/compare")
def api_compare():
    """Compare les 4 familles de méthodes sur la même instance (qualité vs temps)."""
    p = request.get_json(force=True) or {}
    capacity = float(p.get("capacity", 320))
    n_trucks = int(p.get("trucks", 4))
    include_exact = bool(p.get("includeExact", True))
    with _LOCK:
        net = _build_network(p)
        results, best_quality, fastest = compare_methods(
            net, capacity, n_trucks, include_exact=include_exact,
            max_route_hours=_max_route_hours(p))

    methods = [{
        "key": r.key,
        "label": r.label,
        "family": r.family,
        "feasible": r.feasible,
        "distance": r.distance,
        "cost": r.cost,
        "co2": r.co2,
        "timeMs": r.time_ms,
        "durationH": r.duration_h,
        "routes": r.n_routes,
        "note": r.note,
    } for r in results]
    return jsonify({
        "ok": True,
        "demand": round(net.total_demand),
        "cities": len(net.delivery_cities),
        "capacity": round(capacity),
        "trucks": n_trucks,
        "methods": methods,
        "bestQualityIdx": best_quality,
        "fastestIdx": fastest,
    })


@app.get("/api/templates")
def api_templates():
    """Liste des templates disponibles (pour info / UI)."""
    return jsonify([{"name": k, "desc": TEMPLATE_DESCRIPTIONS.get(k, "")}
                    for k in CITY_TEMPLATES])


@app.get("/api/templates/status")
def api_templates_status():
    """État d'installation de chaque région (installé / natif / nombre de liaisons)."""
    return jsonify([_template_meta(name) for name in CITY_TEMPLATES])


@app.post("/api/templates/install")
def api_templates_install():
    """Lance (en arrière-plan) le téléchargement de la géométrie réelle d'une région."""
    p = request.get_json(force=True) or {}
    template = p.get("template")
    if template not in CITY_TEMPLATES:
        return jsonify({"ok": False, "error": "Région inconnue."}), 400
    meta = _template_meta(template)
    if meta["installed"]:
        return jsonify({"finished": True, "ok": True, "total": meta["steps"],
                        "done": meta["steps"]})
    with _INSTALL_LOCK:
        cur = _INSTALL.get(template)
        if cur and not cur.get("finished"):
            # Installation déjà en cours : on ne relance pas.
            return jsonify({"started": True, "total": cur.get("total", meta["steps"]),
                            "done": cur.get("done", 0)})
        _INSTALL[template] = {"done": 0, "total": meta["steps"],
                              "finished": False, "ok": False, "error": None}
    threading.Thread(target=_install_worker, args=(template,), daemon=True).start()
    return jsonify({"started": True, "total": meta["steps"], "done": 0})


@app.get("/api/templates/install_progress")
def api_templates_install_progress():
    """Progression de l'installation en cours (polling depuis le front)."""
    template = request.args.get("template", "")
    with _INSTALL_LOCK:
        st = _INSTALL.get(template)
        if st is not None:
            return jsonify(dict(st))
    # Pas d'installation suivie : peut déjà être en cache (région installée).
    if template in CITY_TEMPLATES:
        meta = _template_meta(template)
        if meta["installed"]:
            return jsonify({"done": meta["steps"], "total": meta["steps"],
                            "finished": True, "ok": True, "error": None})
        return jsonify({"done": 0, "total": meta["steps"],
                        "finished": False, "ok": False, "error": None})
    return jsonify({"done": 0, "total": 0, "finished": False, "ok": False,
                    "error": "Région inconnue."}), 404


@app.get("/api/geocode")
def api_geocode():
    """Recherche de villes (Nominatim) pour le mode manuel — réutilise search_cities()."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    return jsonify(search_cities(q, country="fr"))


if __name__ == "__main__":
    print("VRP Multimodal Durable — http://127.0.0.1:5000  (Ctrl+C pour arrêter)")
    app.run(host="127.0.0.1", port=5000, debug=False)
