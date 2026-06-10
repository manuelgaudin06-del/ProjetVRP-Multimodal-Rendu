"""Géocodage Nominatim et vérification d'infrastructure OSM via Overpass."""
from __future__ import annotations
import json
import math
import time
import urllib.parse
import urllib.request
from typing import Optional


def search_cities(query: str, country: str = "fr", limit: int = 6) -> list[dict]:
    """Recherche des villes via Nominatim.

    Retourne une liste de dicts {name, display_name, lat, lon}.
    Retourne [] en cas d'erreur réseau.
    """
    params = urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "limit": limit,
        "countrycodes": country,
        "featuretype": "city,town,village",
        "addressdetails": 0,
    })
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "VRP-UPHF/1.0 (manuel.gaudin@uphf.fr)"},
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = json.loads(resp.read())
        results = []
        for item in data:
            display = item.get("display_name", "")
            name = item.get("name") or display.split(",")[0].strip()
            results.append({
                "name": name,
                "display_name": display,
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
            })
        return results
    except Exception:
        return []


def geocode_city(name: str, country: str = "fr") -> Optional[dict]:
    """Retourne le premier résultat Nominatim pour une ville, ou None."""
    results = search_cities(name, country=country, limit=1)
    return results[0] if results else None


def geocode_address(query: str, country: str = "fr", limit: int = 5) -> list[dict]:
    """Géocode une adresse complète (numéro, rue, ville) via Nominatim.

    Contrairement à search_cities(), aucun filtre de type de lieu n'est appliqué,
    ce qui permet de trouver des adresses précises au niveau de la rue.
    """
    params = urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "limit": limit,
        "countrycodes": country,
        "addressdetails": 0,
    })
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "VRP-UPHF/1.0 (manuel.gaudin@uphf.fr)"},
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = json.loads(resp.read())
        results = []
        for item in data:
            display = item.get("display_name", "")
            name = display.split(",")[0].strip()
            results.append({
                "name": name,
                "display_name": display,
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
            })
        return results
    except Exception:
        return []


def _overpass_query(query: str, timeout: float = 15.0) -> list[dict]:
    """Exécute une requête Overpass et retourne les éléments, [] en cas d'erreur."""
    try:
        encoded = urllib.parse.urlencode({"data": query}).encode("utf-8")
        req = urllib.request.Request(
            "https://overpass-api.de/api/interpreter",
            data=encoded,
            headers={
                "User-Agent": "VRP-UPHF/1.0",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = json.loads(resp.read())
        return result.get("elements", [])
    except Exception:
        return []


def _corridor_bbox(lat1: float, lon1: float, lat2: float, lon2: float, buf: float = 0.4) -> str:
    """Bounding box (south,west,north,east) avec marge `buf` degrés."""
    return (
        f"{min(lat1, lat2) - buf:.4f},{min(lon1, lon2) - buf:.4f},"
        f"{max(lat1, lat2) + buf:.4f},{max(lon1, lon2) + buf:.4f}"
    )


def _has_infrastructure(
    lat1: float, lon1: float, lat2: float, lon2: float,
    tag_filter: str,
    max_dev_km: float = 10.0,
    timeout: float = 12.0,
) -> bool:
    """Vérifie qu'une infrastructure (tag_filter) existe dans le corridor A→B.

    Retourne True si au moins un way OSM est trouvé dans le corridor.
    """
    bbox = _corridor_bbox(lat1, lon1, lat2, lon2)
    query = (
        f"[out:json][timeout:{int(timeout)}];\n"
        f"way[{tag_filter}]({bbox});\n"
        f"out geom;"
    )
    elements = _overpass_query(query, timeout=timeout)

    if not elements:
        return False

    cos_lat = math.cos(math.radians((lat1 + lat2) / 2.0))
    ab_lat = (lat2 - lat1) * 111.32
    ab_lon = (lon2 - lon1) * 111.32 * cos_lat
    ab_len = math.hypot(ab_lat, ab_lon)
    if ab_len < 1.0:
        return True

    for el in elements:
        if el.get("type") != "way" or "geometry" not in el:
            continue
        for node in el["geometry"]:
            pt_lat = (node["lat"] - lat1) * 111.32
            pt_lon = (node["lon"] - lon1) * 111.32 * cos_lat
            perp = abs(pt_lat * ab_lon - pt_lon * ab_lat) / ab_len
            if perp <= max_dev_km:
                return True
    return False


def check_rail_between(
    lat1: float, lon1: float, lat2: float, lon2: float, timeout: float = 12.0
) -> bool:
    """Retourne True si une voie ferrée (railway=rail) existe dans le corridor A→B."""
    return _has_infrastructure(lat1, lon1, lat2, lon2, '"railway"="rail"',
                               max_dev_km=5.0, timeout=timeout)


def check_waterway_between(
    lat1: float, lon1: float, lat2: float, lon2: float, timeout: float = 12.0
) -> bool:
    """Retourne True si un cours d'eau navigable nommé existe dans le corridor A→B."""
    return _has_infrastructure(
        lat1, lon1, lat2, lon2,
        '"waterway"~"^(river|canal)$"]["name"',
        max_dev_km=40.0, timeout=timeout,
    )
