from dataclasses import dataclass

DEFAULT_FISH_UNLOAD_FACTOR = 0.04
DEFAULT_FUEL_REFILL_FACTOR = 0.02
DEFAULT_FISH_UNLOAD_DURATION_MINUTES_BY_SIZE = {
    1: (15, 35),
    2: (45, 120),
    3: (300, 600),
}


@dataclass(frozen=True)
class Scenario:
    """Simulation parameters.

    By default the terrain is loaded from the named map and port configuration
    in ``data/``. When ``port_type`` is ``None``, the arrival profile defined
    for ``map_name`` is used automatically (falling back to the regional
    preset). Tests can pass ``area_tiles`` and ``port_tiles`` directly.
    """

    map_name: str = "matosinhos"
    port_config_name: str = "default"
    area_tiles: tuple[tuple[int, ...], ...] | None = None
    port_tiles: tuple[tuple[int, ...], ...] | None = None
    scale: int = 3
    torus: bool = False
    port_type: str | None = None
    fish_amount: int = 50
    fish_standard_deviation: float = 5.0
    fish_price: float = 5.0
    fuel_price: float = 1.5
    fish_unload_factor: float = DEFAULT_FISH_UNLOAD_FACTOR
    fuel_refill_factor: float = DEFAULT_FUEL_REFILL_FACTOR
    initial_fuel_min_ratio: float = 0.1
    initial_fuel_max_ratio: float = 0.9
    fuel_station_construction_cost: int = 10_000_000
    deposit_station_construction_cost: int = 20_000_000
    artificial_land_construction_cost: int = 1_000_000
    boat_scale: float = 1.0
    seed: int | None = None
