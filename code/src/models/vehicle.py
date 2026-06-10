from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum


class TransportMode(Enum):
    TRUCK = "truck"
    RAIL = "rail"
    RIVER = "river"


# Default operational parameters per transport mode
_CO2_PER_KM: dict[TransportMode, float] = {
    TransportMode.TRUCK: 0.250,   # kg CO2/km
    TransportMode.RAIL: 0.050,
    TransportMode.RIVER: 0.060,
}

_COST_PER_KM: dict[TransportMode, float] = {
    TransportMode.TRUCK: 1.20,    # €/km
    TransportMode.RAIL: 0.60,
    TransportMode.RIVER: 0.40,
}

_SPEED_KMH: dict[TransportMode, float] = {
    TransportMode.TRUCK: 80.0,
    TransportMode.RAIL: 120.0,
    TransportMode.RIVER: 15.0,
}


@dataclass
class Vehicle:
    """A vehicle or transport asset with mode-specific operational parameters."""
    id: int
    name: str
    mode: TransportMode
    capacity: float
    # ⚠ Obsolètes : le temps/coût de transbordement sont modélisés par couple de
    # modes dans city_graph.py (_TRANSFER_TIME_H / _TRANSFER_COST_EUR), pas par
    # véhicule. Conservés pour compatibilité d'appels existants.
    transfer_time: float = 0.0    # hours — time penalty for mode change at a platform
    transfer_cost: float = 0.0    # € — fixed cost for mode change at a platform
    speed: float = field(init=False)
    cost_per_km: float = field(init=False)
    co2_per_km: float = field(init=False)

    def __post_init__(self) -> None:
        self.speed = _SPEED_KMH[self.mode]
        self.cost_per_km = _COST_PER_KM[self.mode]
        self.co2_per_km = _CO2_PER_KM[self.mode]

    def __repr__(self) -> str:
        return f"Vehicle({self.id}, {self.name!r}, {self.mode.value}, cap={self.capacity})"
