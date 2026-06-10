"""Geo map visualization for the city-graph VRP.

Uses Plotly Scattermapbox with OpenStreetMap tiles (no API key required).
Infrastructure layer shows rail (dark gray) and waterway (blue) networks.
Solution routes overlay with thick colored lines per transport mode.
"""
from __future__ import annotations

import math

import plotly.graph_objects as go

from ..models.city_graph import CityNetwork, CityRole, CitySolution
from ..models.vehicle import TransportMode

_MODE_COLOR = {
    TransportMode.TRUCK: "#f97316",   # orange
    TransportMode.RAIL:  "#1f2937",   # near-black
    TransportMode.RIVER: "#3b82f6",   # blue
}
_MODE_LABEL = {
    TransportMode.TRUCK: "Camion",
    TransportMode.RAIL:  "Ferroviaire",
    TransportMode.RIVER: "Fluvial",
}
_MODE_WIDTH = {
    TransportMode.TRUCK: 4,
    TransportMode.RAIL:  5,
    TransportMode.RIVER: 4,
}
# Thin background infrastructure lines (rail + waterway only — roads are on OSM basemap)
_INFRA_COLOR = {
    TransportMode.RAIL:  "#6b7280",   # muted gray for railway
    TransportMode.RIVER: "#93c5fd",   # light blue for waterway
}
_CITY_COLOR = {
    CityRole.DEPOT: "#facc15",   # yellow
    CityRole.HUB:   "#a855f7",   # purple
}
_CITY_SIZE = {
    CityRole.DEPOT: 22,
    CityRole.HUB:   16,
}


def _wpts_or_straight(wpts, lat_a, lon_a, lat_b, lon_b):
    """Return (lats, lons) from waypoints if available, else straight line."""
    if wpts:
        return [w[0] for w in wpts], [w[1] for w in wpts]
    return [lat_a, lat_b], [lon_a, lon_b]


def plot_geo_map(
    network: CityNetwork,
    solution: CitySolution | None,
    title: str = "Solution VRP",
    selected_route_idx: int | None = None,
    route_palette: list[str] | None = None,
) -> go.Figure:
    """Return a Plotly Scattermapbox figure with OSM background and solution overlay.

    selected_route_idx : si défini, n'affiche que la tournée de ce camion (et ses
                         clients), pour isoler visuellement une seule route.
    route_palette      : couleurs par index de route (cohérence avec l'onglet
                         Résultats) ; sert à colorer les clients du camion filtré.
    """
    fig = go.Figure()

    def _route_color(idx: int) -> str:
        if route_palette:
            return route_palette[idx % len(route_palette)]
        return "#60a5fa"

    # Ville → route (camion) qui la sert, pour relier les clients à leur tournée.
    routes_by_city = solution.routes_by_city() if solution else {}

    lats = [c.lat for c in network.cities]
    lons = [c.lon for c in network.cities]
    center_lat = sum(lats) / len(lats)
    center_lon = sum(lons) / len(lons)

    # ── Infrastructure: rail and river only (roads visible on OSM basemap) ────
    drawn: set = set()
    for conn in network.connections:
        key = tuple(sorted((conn.from_id, conn.to_id)))
        if key in drawn:
            continue
        drawn.add(key)
        ca = network.get_city(conn.from_id)
        cb = network.get_city(conn.to_id)
        for mode in (TransportMode.RAIL, TransportMode.RIVER):
            if mode not in conn.distances_km:
                continue
            wpts = conn.get_waypoints(mode)
            rlats, rlons = _wpts_or_straight(wpts, ca.lat, ca.lon, cb.lat, cb.lon)
            fig.add_trace(go.Scattermapbox(
                lat=rlats, lon=rlons,
                mode="lines",
                line=dict(color=_INFRA_COLOR[mode], width=2),
                opacity=0.45,
                showlegend=False,
                hoverinfo="skip",
            ))

    # ── Liaisons inter-zones (indicatives, légères) ──────────────────────────
    # Le centre d'une ville n'est pas un client : le trajet pour l'atteindre n'est
    # qu'indicatif. Lignes fines et estompées montrant le flux entre zones (tronçon
    # principal rail/fluvial + passage d'une ville à l'autre). Le tracé détaillé et
    # prominent est réservé aux livraisons clients (dernier kilomètre, plus bas).
    if solution:
        seen_modes: set = set()
        for r_idx, route in enumerate(solution.routes):
            if selected_route_idx is not None and r_idx != selected_route_idx:
                continue
            for leg in route.legs:
                mode = leg.mode
                show_legend = mode not in seen_modes
                seen_modes.add(mode)

                # Géométrie réelle (routes OSRM camion, voie rail/fluvial Dijkstra),
                # rendue fine et estompée pour rester indicative sans être rigide.
                rlats, rlons = _wpts_or_straight(
                    leg.waypoints,
                    leg.city_from.lat, leg.city_from.lon,
                    leg.city_to.lat,   leg.city_to.lon,
                )
                fig.add_trace(go.Scattermapbox(
                    lat=rlats, lon=rlons,
                    mode="lines",
                    line=dict(color=_MODE_COLOR[mode], width=5),
                    opacity=0.8,
                    name=_MODE_LABEL[mode],
                    legendgroup=_MODE_LABEL[mode],
                    showlegend=show_legend,
                    hoverinfo="skip",
                ))

    # ── Livraison des clients : dernier kilomètre (tracé détaillé, prominent) ──
    # C'est LE trajet utile : le camion dessert les vrais clients (routes OSRM).
    # Rendu épais et net, par opposition aux liaisons inter-zones estompées.
    if solution:
        lm_shown = False
        for r_idx, route in enumerate(solution.routes):
            if selected_route_idx is not None and r_idx != selected_route_idx:
                continue
            lm_color = (_route_color(r_idx) if selected_route_idx is not None
                        else _MODE_COLOR[TransportMode.TRUCK])
            for tour in route.last_mile:
                pts = tour.polyline
                if len(pts) < 2:
                    continue
                fig.add_trace(go.Scattermapbox(
                    lat=[p[0] for p in pts], lon=[p[1] for p in pts],
                    mode="lines",
                    line=dict(color=lm_color, width=4),
                    opacity=0.95,
                    name="Livraison clients (camion)",
                    legendgroup="lastmile",
                    showlegend=not lm_shown,
                    hoverinfo="skip",
                ))
                lm_shown = True

    # ── Client dots ───────────────────────────────────────────────────────────
    # Sans filtre : tous les clients en gris. Avec filtre camion : seuls les clients
    # des villes servies par ce camion, colorés à la couleur de la tournée.
    selected_city_ids: set | None = None
    client_color = "#475569"
    if solution and selected_route_idx is not None and selected_route_idx < len(solution.routes):
        sel_route = solution.routes[selected_route_idx]
        selected_city_ids = {c.id for c in sel_route.cities_served}
        client_color = _route_color(selected_route_idx)

    c_lats, c_lons, c_hover = [], [], []
    for client in network.all_clients:
        if selected_city_ids is not None and client.city_id not in selected_city_ids:
            continue
        c_lats.append(client.lat)
        c_lons.append(client.lon)
        city = network.get_city(client.city_id)
        route = routes_by_city.get(client.city_id)
        truck_line = f"<br>Camion : {route.vehicle.name}" if route else ""
        c_hover.append(
            f"<b>{client.name}</b><br>Ville : {city.name}"
            f"<br>Demande : {client.demand:.1f} u{truck_line}"
        )
    if c_lats:
        fig.add_trace(go.Scattermapbox(
            lat=c_lats, lon=c_lons,
            mode="markers",
            marker=dict(size=9, color=client_color),
            name="Client",
            customdata=c_hover,
            hovertemplate="%{customdata}<extra></extra>",
        ))

    # ── City markers ──────────────────────────────────────────────────────────
    # Villes hubs réelles de la solution : celles qui reçoivent un tronçon rail/fluvial
    # (transbordement). Les autres sont de simples villes desservies en camion.
    n_routes = solution.num_routes if solution else 0
    hub_ids: set = set()
    if solution:
        for route in solution.routes:
            for leg in route.legs:
                if leg.mode != TransportMode.TRUCK:
                    hub_ids.add(leg.city_to.id)

    for role, label in [(CityRole.DEPOT, "Dépôt"), (CityRole.HUB, "Ville desservie")]:
        cities = [c for c in network.cities if c.role == role]
        if not cities:
            continue
        hover = []
        texts = []
        for c in cities:
            if c.role == CityRole.DEPOT:
                hover.append(
                    f"<b>🏭 {c.name}</b><br>Dépôt"
                    f"<br>📦 {network.total_demand:.1f} u à livrer"
                    f"<br>{len(network.all_clients)} clients · {n_routes} camions"
                )
                texts.append(f"{c.name} · 📦{network.total_demand:.0f} u")
            else:
                texts.append(f"{c.name} · {len(c.clients)} livr.")
                if c.id in hub_ids:
                    # Mode du tronçon principal reçu par ce hub
                    trunk = next(
                        (leg for route in solution.routes for leg in route.legs
                         if leg.city_to.id == c.id and leg.mode != TransportMode.TRUCK),
                        None,
                    )
                    trunk_lbl = _MODE_LABEL[trunk.mode] if trunk else "—"
                    role_line = f"<br>🏭 Hub multimodal · arrivée par {trunk_lbl}"
                else:
                    role_line = "<br>🚛 Desservie en camion"
                hover.append(
                    f"<b>{c.name}</b><br>{len(c.clients)} clients · "
                    f"{c.total_demand:.1f} u{role_line}"
                )
        fig.add_trace(go.Scattermapbox(
            lat=[c.lat for c in cities],
            lon=[c.lon for c in cities],
            mode="markers+text",
            marker=dict(size=_CITY_SIZE[role], color=_CITY_COLOR[role]),
            text=texts,
            textposition="top right",
            name=label,
            customdata=hover,
            hovertemplate="%{customdata}<extra></extra>",
        ))

    # ── Plateformes multimodales actives (transbordement) ─────────────────────
    # Rendu après les villes pour rester au premier plan. Agrège les transbordements
    # par ville (une plateforme peut servir plusieurs routes).
    if solution:
        platform_info: dict = {}
        for r_idx, route in enumerate(solution.routes):
            if selected_route_idx is not None and r_idx != selected_route_idx:
                continue
            for city, m_from, m_to, t in route.transfers:
                platform_info.setdefault(city.id, (city, []))[1].append((m_from, m_to, t))
        if platform_info:
            plats = list(platform_info.values())
            p_hover = []
            for city, transfers in plats:
                lines = [f"<b>🏭 {city.name}</b>", "Plateforme multimodale"]
                for m_from, m_to, t in transfers:
                    lines.append(
                        f"Transbordement {_MODE_LABEL[m_from]} → {_MODE_LABEL[m_to]}"
                        f" · +{t:.0f} h"
                    )
                p_hover.append("<br>".join(lines))
            fig.add_trace(go.Scattermapbox(
                lat=[c.lat for c, _ in plats],
                lon=[c.lon for c, _ in plats],
                mode="markers+text",
                marker=dict(size=26, color="#dc2626"),
                text=["🏭" for _ in plats],
                textposition="middle center",
                name="Plateforme multimodale",
                customdata=p_hover,
                hovertemplate="%{customdata}<extra></extra>",
            ))

    # ── Layout ────────────────────────────────────────────────────────────────
    fig.update_layout(
        mapbox=dict(
            style="open-street-map",
            center=dict(lat=center_lat, lon=center_lon),
            zoom=7,
        ),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=0, r=0, t=50, b=0),
        height=760,
        title=dict(text=title, font=dict(color="#FFFFFF", size=14,
                                         family="Space Grotesk, sans-serif")),
        font=dict(color="#E2E8F0", family="DM Sans, sans-serif"),
        legend=dict(
            bgcolor="rgba(15,23,42,0.75)",
            bordercolor="rgba(255,255,255,0.15)",
            borderwidth=1,
            font=dict(color="#E2E8F0"),
        ),
    )

    return fig