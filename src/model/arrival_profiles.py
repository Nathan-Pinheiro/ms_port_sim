from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from model import map_io

MAP_PROFILE_PORT_TYPE = "map"

PORT_TYPE_LABELS = {
    "local": "Petit port local / abri",
    "regional": "Port régional moyen",
    "structured": "Grand port de pêche structuré",
}

DEFAULT_PORT_TYPE = "regional"

BOAT_SIZE_LABELS = {
    1: "petits bateaux (côtier / artisanal, < 12–15 m)",
    2: "moyens bateaux (chalutier côtier / senneur, ~15–24 m)",
    3: "grands bateaux (hauturier / congélateur, 24 m+)",
}

PORT_DAILY_ARRIVALS: dict[str, dict[int, tuple[int, int]]] = {
    "local": {
        1: (5, 15),
        2: (0, 3),
        3: (0, 0),
    },
    "regional": {
        1: (15, 40),
        2: (5, 15),
        3: (1, 4),
    },
    "structured": {
        1: (30, 80),
        2: (15, 35),
        3: (4, 12),
    },
}

# Two broad landing peaks: early morning and mid-to-late afternoon.
HOURLY_ARRIVAL_WEIGHTS = (
    1, 1, 1, 1, 2, 4, 8, 10, 9, 6, 4, 3,
    3, 3, 4, 7, 9, 8, 5, 3, 2, 1, 1, 1,
)


@dataclass(frozen=True)
class ArrivalProfile:
    """Resolved daily vessel arrival profile for a port or preset."""

    port_type: str
    label: str
    daily_arrivals: dict[int, tuple[int, int]]
    hourly_weights: tuple[float, ...] = HOURLY_ARRIVAL_WEIGHTS
    minute_weights_by_size: dict[int, tuple[float, ...]] | None = None


def _rate_midpoint(bounds: object, label: str) -> float:
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError(f"{label} must be [minimum, maximum]")
    try:
        minimum, maximum = float(bounds[0]), float(bounds[1])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain numeric rates") from exc
    if (
        not math.isfinite(minimum)
        or not math.isfinite(maximum)
        or minimum < 0
        or maximum < minimum
    ):
        raise ValueError(f"Invalid rates for {label}: {minimum}..{maximum}")
    return (minimum + maximum) / 2


def _clock_minute(value: object, label: str, *, allow_24: bool = False) -> int:
    if not isinstance(value, str) or ":" not in value:
        raise ValueError(f"{label} must use HH:MM format")
    try:
        hours_text, minutes_text = value.split(":", maxsplit=1)
        hours, minutes = int(hours_text), int(minutes_text)
    except ValueError as exc:
        raise ValueError(f"{label} must use HH:MM format") from exc
    if (
        minutes < 0
        or minutes >= 60
        or hours < 0
        or hours > 24
        or (hours == 24 and (minutes != 0 or not allow_24))
    ):
        raise ValueError(f"Invalid clock time for {label}: {value!r}")
    return hours * 60 + minutes


def _parse_minute_weights_by_size(raw: object) -> dict[int, tuple[float, ...]]:
    if not isinstance(raw, dict):
        raise ValueError(
            "Map 'arrival_profile.arrival_timing_by_size' must be an object"
        )

    weights_by_size: dict[int, tuple[float, ...]] = {}
    for size in (1, 2, 3):
        timing = raw.get(str(size), raw.get(size))
        if not isinstance(timing, dict):
            raise ValueError(
                "Map 'arrival_profile.arrival_timing_by_size' must define "
                f"boat size {size}"
            )

        if "off_peak_count_per_interval" in timing:
            interval_hours = timing.get("off_peak_interval_hours")
            if (
                isinstance(interval_hours, bool)
                or not isinstance(interval_hours, (int, float))
                or not math.isfinite(interval_hours)
                or interval_hours <= 0
            ):
                raise ValueError(
                    f"Off-peak interval for boat size {size} must be "
                    "a positive number of hours"
                )
            off_peak_rate = _rate_midpoint(
                timing["off_peak_count_per_interval"],
                f"off-peak count for boat size {size}",
            ) / interval_hours
        else:
            off_peak_rate = _rate_midpoint(
                timing.get("off_peak_rate_per_hour"),
                f"off-peak rate for boat size {size}",
            )
        peak_rate = _rate_midpoint(
            timing.get("peak_rate_per_hour"),
            f"peak rate for boat size {size}",
        )
        raw_windows = timing.get("peak_windows")
        if not isinstance(raw_windows, (list, tuple)) or not raw_windows:
            raise ValueError(
                f"Peak windows for boat size {size} must be a non-empty list"
            )

        windows: list[tuple[int, int]] = []
        for window in raw_windows:
            if not isinstance(window, (list, tuple)) or len(window) != 2:
                raise ValueError(
                    f"Each peak window for boat size {size} must be "
                    "[start, end]"
                )
            start = _clock_minute(
                window[0], f"peak window start for boat size {size}"
            )
            end = _clock_minute(
                window[1],
                f"peak window end for boat size {size}",
                allow_24=True,
            )
            if start == end:
                raise ValueError(
                    f"Peak window for boat size {size} cannot be empty"
                )
            windows.append((start, end))

        minute_weights = []
        for minute in range(24 * 60):
            in_peak = any(
                start <= minute < end
                if start < end
                else minute >= start or minute < end
                for start, end in windows
            )
            minute_weights.append(peak_rate if in_peak else off_peak_rate)
        if sum(minute_weights) <= 0:
            raise ValueError(
                f"Arrival timing for boat size {size} must allow arrivals"
            )
        weights_by_size[size] = tuple(minute_weights)
    return weights_by_size


def parse_map_arrival_profile(map_payload: dict) -> ArrivalProfile | None:
    """Parse an optional ``arrival_profile`` section from a map payload."""
    raw = map_payload.get("arrival_profile")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Map 'arrival_profile' must be a JSON object")

    raw_daily = raw.get("daily_arrivals")
    if not isinstance(raw_daily, dict):
        raise ValueError("Map 'arrival_profile.daily_arrivals' is required")

    daily_arrivals: dict[int, tuple[int, int]] = {}
    for size in (1, 2, 3):
        bounds = raw_daily.get(str(size), raw_daily.get(size))
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError(
                f"Map 'arrival_profile.daily_arrivals[{size}]' must be [min, max]"
            )
        minimum, maximum = int(bounds[0]), int(bounds[1])
        if minimum < 0 or maximum < minimum:
            raise ValueError(
                f"Invalid daily arrival bounds for boat size {size}: "
                f"{minimum}..{maximum}"
            )
        daily_arrivals[size] = (minimum, maximum)

    raw_weights = raw.get("hourly_weights")
    if raw_weights is None:
        hourly_weights = HOURLY_ARRIVAL_WEIGHTS
    else:
        if not isinstance(raw_weights, (list, tuple)) or len(raw_weights) != len(
            HOURLY_ARRIVAL_WEIGHTS
        ):
            raise ValueError(
                "Map 'arrival_profile.hourly_weights' must have 24 entries"
            )
        hourly_weights = tuple(float(w) for w in raw_weights)
        if any(w < 0 for w in hourly_weights) or sum(hourly_weights) <= 0:
            raise ValueError(
                "Map 'arrival_profile.hourly_weights' must contain non-negative "
                "weights with a positive sum"
            )

    raw_timing = raw.get("arrival_timing_by_size")
    minute_weights_by_size = (
        None
        if raw_timing is None
        else _parse_minute_weights_by_size(raw_timing)
    )

    map_name = map_payload.get("name", "carte")
    label = str(raw.get("label") or f"Profil du port ({map_name})")
    return ArrivalProfile(
        port_type=MAP_PROFILE_PORT_TYPE,
        label=label,
        daily_arrivals=daily_arrivals,
        hourly_weights=hourly_weights,
        minute_weights_by_size=minute_weights_by_size,
    )


def resolve_arrival_profile(
    port_type: str | None = None,
    *,
    map_payload: dict | None = None,
    map_name: str | None = None,
) -> ArrivalProfile:
    """Resolve the arrival profile from an explicit type or map metadata."""
    if (
        map_payload is None
        and map_name is not None
        and port_type in (None, MAP_PROFILE_PORT_TYPE)
    ):
        map_payload = map_io.load_map(map_name)

    if port_type is None:
        if map_payload is not None:
            map_profile = parse_map_arrival_profile(map_payload)
            if map_profile is not None:
                return map_profile
            declared = map_payload.get("port_type")
            if isinstance(declared, str) and declared in PORT_DAILY_ARRIVALS:
                port_type = declared
        if port_type is None:
            port_type = DEFAULT_PORT_TYPE

    if port_type == MAP_PROFILE_PORT_TYPE:
        if map_payload is None:
            raise ValueError(
                "A map payload is required when port_type is 'map'"
            )
        map_profile = parse_map_arrival_profile(map_payload)
        if map_profile is None:
            raise ValueError(
                f"Map {map_payload.get('name', '?')!r} has no arrival_profile"
            )
        return map_profile

    if port_type not in PORT_DAILY_ARRIVALS:
        raise ValueError(f"Unknown port type: {port_type}")

    return ArrivalProfile(
        port_type=port_type,
        label=PORT_TYPE_LABELS[port_type],
        daily_arrivals=PORT_DAILY_ARRIVALS[port_type],
        hourly_weights=HOURLY_ARRIVAL_WEIGHTS,
    )


def format_arrival_summary(
    daily_arrivals: dict[int, tuple[int, int]],
) -> str:
    """Short human-readable summary of daily arrival counts by boat size."""
    labels = {1: "petits", 2: "moyens", 3: "grands"}
    parts = []
    for size in (1, 2, 3):
        minimum, maximum = daily_arrivals.get(size, (0, 0))
        bounds = str(minimum) if minimum == maximum else f"{minimum}–{maximum}"
        parts.append(f"{bounds} {labels[size]}")
    return ", ".join(parts) + " / jour"


def build_daily_arrival_schedule(
    port_type: str,
    rng: random.Random,
    *,
    steps_per_hour: int,
    simulation_start_hour: int,
    simulation_end_hour: int,
    daily_arrivals: dict[int, tuple[int, int]] | None = None,
    hourly_weights: Sequence[float] | None = None,
    minute_weights_by_size: dict[int, Sequence[float]] | None = None,
) -> dict[int, list[int]]:
    if daily_arrivals is None:
        if port_type not in PORT_DAILY_ARRIVALS:
            raise ValueError(f"Unknown port type: {port_type}")
        daily_arrivals = PORT_DAILY_ARRIVALS[port_type]

    weights_by_hour = (
        HOURLY_ARRIVAL_WEIGHTS if hourly_weights is None else hourly_weights
    )
    if steps_per_hour <= 0:
        raise ValueError("steps_per_hour must be positive")
    if not (
        0 <= simulation_start_hour < simulation_end_hour
        <= len(weights_by_hour)
    ):
        raise ValueError("Simulation window is outside the arrival profile")

    active_hours = range(simulation_start_hour, simulation_end_hour)
    active_weights = [weights_by_hour[hour] for hour in active_hours]
    schedule: dict[int, list[int]] = {}
    for size, (minimum, maximum) in daily_arrivals.items():
        count = rng.randint(minimum, maximum)
        minute_weights = (
            None
            if minute_weights_by_size is None
            else minute_weights_by_size.get(size)
        )
        if minute_weights is not None:
            if len(minute_weights) != 24 * 60 or any(
                weight < 0 or not math.isfinite(weight)
                for weight in minute_weights
            ):
                raise ValueError(
                    f"Minute arrival weights for boat size {size} must "
                    "contain 1440 finite, non-negative values"
                )
            active_minutes = range(
                simulation_start_hour * 60,
                simulation_end_hour * 60,
            )
            active_minute_weights = [
                minute_weights[minute] for minute in active_minutes
            ]
            if sum(active_minute_weights) <= 0:
                if count:
                    raise ValueError(
                        f"Arrival timing for boat size {size} has no weight "
                        "in the simulation window"
                    )
                continue
            for _ in range(count):
                minute = rng.choices(
                    active_minutes,
                    weights=active_minute_weights,
                    k=1,
                )[0]
                first_step = minute * steps_per_hour // 60
                next_step = (minute + 1) * steps_per_hour // 60
                step = rng.randrange(first_step, max(first_step + 1, next_step))
                step -= simulation_start_hour * steps_per_hour
                schedule.setdefault(step, []).append(size)
        else:
            for _ in range(count):
                hour = rng.choices(
                    active_hours,
                    weights=active_weights,
                    k=1,
                )[0]
                step = (
                    (hour - simulation_start_hour) * steps_per_hour
                    + rng.randrange(steps_per_hour)
                )
                schedule.setdefault(step, []).append(size)
    return schedule
