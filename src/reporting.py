from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from datetime import datetime
from html import escape
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Image as ReportImage,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from model.arrival_profiles import (
    BOAT_SIZE_LABELS,
    PORT_TYPE_LABELS,
)
from model.model import StationStats, World
from model.scenario import Scenario

_OUTPUT_DIRECTORY = Path(__file__).resolve().parents[1] / "reports"

_WATER = "#1f77b4"
_EARTH = "#8fbc8f"
_ARTIFICIAL_LAND = "#9e9e6b"
_DEPOSIT = "#BFBFBF"
_FUEL = "#8F786D"
_ENTRY_EXIT = "#e07b00"


def _blend_colors(start: str, end: str, amount: float) -> str:
    start_rgb = tuple(int(start[i : i + 2], 16) for i in (1, 3, 5))
    end_rgb = tuple(int(end[i : i + 2], 16) for i in (1, 3, 5))
    blended = [
        round(start_val + (end_val - start_val) * amount)
        for start_val, end_val in zip(start_rgb, end_rgb)
    ]
    return "#{:02x}{:02x}{:02x}".format(*blended)


_AREA_COLORS = {
    0: _WATER,
    1: _EARTH,
    2: _ENTRY_EXIT,
}

_TERRAIN_COLORS = {
    0: _WATER,
    1: _EARTH,
    2: _DEPOSIT,
    3: _FUEL,
    4: _ENTRY_EXIT,
    5: _ARTIFICIAL_LAND,
    8: _blend_colors(_WATER, _DEPOSIT, 0.45),
    18: _blend_colors(_WATER, _FUEL, 0.45),
}


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    value = hex_color.lstrip("#")
    return tuple(
        int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4)
    )


def _tiles_to_rgb(tiles, palette: dict[int, str]) -> np.ndarray:
    height = len(tiles)
    width = len(tiles[0])
    rgb = np.zeros((height, width, 3), dtype=float)
    for row_index, row in enumerate(tiles):
        for column_index, value in enumerate(row):
            rgb[row_index, column_index] = _hex_to_rgb(
                palette.get(int(value), _WATER)
            )
    return rgb


def _fmt_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        text = f"{int(round(value)):,}"
    else:
        text = f"{value:,.2f}"
    return text.replace(",", " ")


def _fmt_money(value: float) -> str:
    return f"{_fmt_number(value)} €"


def _fmt_percent(value: float) -> str:
    return f"{_fmt_number(value)} %"


def _format_value_text(row: dict[str, str]) -> str:
    """Readable display value for a CSV-style report row."""
    raw = row["value"]
    unit = row["unit"].strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return raw
    if unit == "€":
        return _fmt_money(value)
    if unit == "%":
        return _fmt_percent(value)
    return _fmt_number(value)


def _money_tick(value: float, _position: int) -> str:
    if value >= 1_000_000:
        return f"{_fmt_number(value / 1_000_000)} M€"
    if value >= 1_000:
        return f"{_fmt_number(value / 1_000)} k€"
    return f"{_fmt_number(value)} €"


def _csv_value(value: object) -> str:
    if value is None:
        return "Not provided"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (tuple, list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ": "))
    return str(value)


def _append_row(
    rows: list[dict[str, str]],
    section: str,
    metric: str,
    value: object,
    unit: str = "",
) -> None:
    rows.append(
        {
            "section": section,
            "metric": metric,
            "value": _csv_value(value),
            "unit": unit,
        }
    )


def _simulation_rows(
    model: World,
    scenario: Scenario,
    generated_at: datetime,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    source_height = len(model.fused_tiles)
    source_width = len(model.fused_tiles[0])

    _append_row(rows, "Configuration", "Map", model.map_name)
    _append_row(
        rows,
        "Configuration",
        "Port configuration",
        model.port_config_name,
    )
    _append_row(
        rows,
        "Configuration",
        "Traffic profile",
        PORT_TYPE_LABELS.get(model.port_type, model.port_type),
    )
    _append_row(
        rows,
        "Configuration",
        "Map scale",
        f"{scenario.scale}× ({scenario.scale}×{scenario.scale} cells "
        "per source tile)",
        "factor",
    )
    _append_row(
        rows,
        "Configuration",
        "Map dimensions",
        f"{source_width}×{source_height} source tiles "
        f"({model.grid.width}×{model.grid.height} simulated cells)",
    )
    _append_row(
        rows,
        "Configuration",
        "Scale relative to a boat",
        "1 cell ≈ 1 small boat (< 12–15 m); medium boat: 2×1 "
        "cells; large boat: 3×2 cells.",
    )
    _append_row(
        rows,
        "Configuration",
        "Boat scale",
        model.boat_scale,
        "factor",
    )
    for size, label in BOAT_SIZE_LABELS.items():
        minimum, maximum = model.daily_arrival_ranges[size]
        _append_row(
            rows,
            "Configuration",
            f"Estimated traffic - {label}",
            f"{minimum} to {maximum}",
            "boats/day",
        )
    _append_row(
        rows,
        "Configuration",
        "Generated at",
        generated_at.isoformat(timespec="seconds"),
    )

    _append_row(
        rows,
        "Data",
        "Simulation interval",
        f"{model.SIMULATION_START_HOUR:02d}:00-"
        f"{model.SIMULATION_END_HOUR:02d}:00 "
        f"({model.SIMULATION_HOURS} h)",
    )
    _append_row(
        rows,
        "Data",
        "Simulation step",
        f"{model.STEPS_PER_HOUR} steps/hour "
        f"({model.MAX_STEPS} steps total)",
    )
    _append_row(
        rows,
        "Data",
        "Average fish per boat",
        model.fish_amount,
        "units",
    )
    _append_row(
        rows,
        "Data",
        "Fish quantity standard deviation",
        model.fish_standard_deviation,
        "units",
    )
    _append_row(
        rows, "Data", "Fish price", model.fish_price, "€/unit"
    )
    _append_row(
        rows, "Data", "Fuel price", model.fuel_price, "€/unit"
    )
    _append_row(
        rows,
        "Data",
        "Fish unloading speed",
        model.fish_unload_factor,
        "fraction per step",
    )
    _append_row(
        rows,
        "Data",
        "Refuel speed",
        model.fuel_refill_factor,
        "fraction per step",
    )
    _append_row(
        rows,
        "Data",
        "Initial fuel",
        f"{model.initial_fuel_min_ratio * 100:.0f}% to "
        f"{model.initial_fuel_max_ratio * 100:.0f}% of capacity",
    )
    _append_row(
        rows,
        "Data",
        "Refuel threshold",
        f"{model.fuel_threshold * 100:.0f}% of capacity",
    )
    _append_row(rows, "Data", "Random seed", scenario.seed)

    _append_row(
        rows,
        "Infrastructure",
        "Fuel stations",
        model.fuel_station_count,
        "units",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Deposit stations",
        model.deposit_station_count,
        "units",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Artificial land cells",
        model.artificial_land_count,
        "cells",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Unit cost of a fuel station",
        model.fuel_station_construction_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Total cost of fuel stations",
        model.fuel_station_total_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Unit cost of a deposit station",
        model.deposit_station_construction_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Total cost of deposit stations",
        model.deposit_station_total_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Unit cost of artificial land",
        model.artificial_land_construction_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Total cost of artificial land",
        model.artificial_land_total_cost,
        "€",
    )
    _append_row(
        rows,
        "Infrastructure",
        "Total port investment",
        model.total_cost,
        "€",
    )

    for record in model.station_stats:
        kind_label = (
            "deposit" if record.kind == "deposit" else "fuel"
        )
        unit_label = (
            "fish" if record.kind == "deposit" else "fuel"
        )
        _append_row(
            rows,
            "Assets",
            f"{record.station_id} ({kind_label}, "
            f"{record.tile_label})",
            f"{_fmt_number(record.units)} units of {unit_label}; "
            f"{_fmt_money(record.revenue)} revenue; "
            f"{record.boat_count} boats; "
            f"{record.service_events} service events",
        )

    for size, label in BOAT_SIZE_LABELS.items():
        _append_row(
            rows,
            "Results",
            f"Planned arrivals - {label}",
            model.scheduled_arrivals_by_size[size],
            "boats",
        )
    _append_row(
        rows, "Results", "Fish deposited", model.total_fish_deposited, "units"
    )
    _append_row(
        rows,
        "Results",
        "Fuel dispensed",
        model.total_fuel_refilled,
        "units",
    )
    _append_row(
        rows, "Results", "Fish revenue", model.deposit_revenue, "€"
    )
    _append_row(
        rows,
        "Results",
        "Fuel revenue",
        model.fuel_station_revenue,
        "€",
    )
    _append_row(
        rows, "Results", "Total gross revenue", model.total_revenue, "€"
    )
    _append_row(
        rows,
        "Results",
        "Amount paid for deposited fish",
        model.total_reimbursed_price,
        "€",
    )
    _append_row(
        rows,
        "Results",
        "Amount paid for dispensed fuel",
        model.total_fuel_paid,
        "€",
    )
    _append_row(
        rows, "Results", "Initial investment", model.total_cost, "€"
    )

    _append_row(
        rows,
        "Estimates",
        "Average observed revenue per hour",
        model.revenue_per_hour,
        "€/hour",
    )
    _append_row(
        rows,
        "Estimates",
        "Estimated daily revenue",
        model.estimated_daily_revenue,
        "€/day",
    )
    _append_row(
        rows,
        "Estimates",
        "Estimated annual revenue",
        model.estimated_annual_revenue,
        "€/year",
    )
    _append_row(
        rows,
        "Estimates",
        "Estimated time since opening (days)",
        model.estimated_break_even_days
        if model.estimated_break_even_days is not None
        else "Not calculable (no daily revenue)",
        "days",
    )
    _append_row(
        rows,
        "Estimates",
        "Estimated time since opening (years)",
        model.estimated_break_even_years
        if model.estimated_break_even_years is not None
        else "Not calculable (no daily revenue)",
        "years",
    )
    _append_row(
        rows,
        "Estimates",
        "Estimated time remaining after this day",
        model.estimated_days_remaining
        if model.estimated_days_remaining is not None
        else "Not calculable (no daily revenue)",
        "days",
    )
    annual_return = model.estimated_annual_roi
    _append_row(
        rows,
        "Estimates",
        "Annual revenue / initial investment",
        "Not calculable (zero investment or duration)"
        if annual_return is None
        else annual_return * 100,
        "%" if annual_return is not None else "",
    )
    _append_row(
        rows,
        "Estimates",
        "Profitability assumption",
        "Projection of observed revenue over a "
        f"{model.SIMULATION_HOURS}-hour day, repeated 365 days a year; "
        "excluding operating costs.",
    )

    interval_minutes = model.REVENUE_INTERVAL_MINUTES
    for index, revenue in enumerate(model.revenue_per_interval):
        start_minutes = (
            model.SIMULATION_START_HOUR * 60 + index * interval_minutes
        )
        end_minutes = start_minutes + interval_minutes
        start_hour, start_minute = divmod(start_minutes, 60)
        end_hour, end_minute = divmod(end_minutes, 60)
        interval = (
            f"{start_hour:02d}:{start_minute:02d}-"
            f"{end_hour:02d}:{end_minute:02d}"
        )
        _append_row(
            rows,
            "Revenue per interval",
            interval,
            revenue,
            "€",
        )
    return rows


def _render_map_png(
    tiles,
    palette: dict[int, str],
    stations: list[StationStats] | None = None,
) -> bytes:
    """Draw a source map (no boats, no simulation scaling) as a PNG."""
    height = len(tiles)
    width = len(tiles[0])
    # Draw close to the final print size: one tile is roughly 12 pt wide, so
    # the station labels stay comfortably inside their tile instead of being
    # scaled up with the image on the PDF page.
    fig = Figure(figsize=(width / 6, height / 6), dpi=120)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.imshow(
        _tiles_to_rgb(tiles, palette),
        origin="upper",
        interpolation="nearest",
    )
    ax.set_axis_off()
    if stations:
        # Sparse layouts (such as the large Vigo map) can use larger labels;
        # tightly packed stations must stay inside their source tile.
        closest = min(
            (
                max(
                    abs(first.row - second.row),
                    abs(first.column - second.column),
                )
                for index, first in enumerate(stations)
                for second in stations[index + 1 :]
            ),
            default=99,
        )
        font_size = 7 if closest <= 1 else 9
        for station in stations:
            ax.text(
                station.column,
                station.row,
                station.station_id,
                ha="center",
                va="center",
                fontsize=font_size,
                fontweight="bold",
                color="#102a3a",
                bbox=dict(
                    boxstyle="round,pad=0.08",
                    facecolor="white",
                    edgecolor="#174a6e",
                    linewidth=0.35,
                    alpha=0.92,
                ),
                zorder=5,
            )
    buffer = io.BytesIO()
    fig.savefig(
        buffer,
        format="png",
        dpi=120,
        bbox_inches=None,
        facecolor="white",
    )
    return buffer.getvalue()


def _figure_png(fig: Figure) -> bytes:
    FigureCanvasAgg(fig)
    buffer = io.BytesIO()
    fig.savefig(
        buffer,
        format="png",
        dpi=160,
        bbox_inches="tight",
        pad_inches=0.06,
        facecolor="white",
    )
    return buffer.getvalue()


def _png_image(
    png: bytes,
    width_mm: float,
    max_height_mm: float | None = None,
) -> ReportImage:
    reader = ImageReader(io.BytesIO(png))
    pixel_width, pixel_height = reader.getSize()
    height_mm = width_mm * pixel_height / pixel_width
    if max_height_mm is not None and height_mm > max_height_mm:
        height_mm = max_height_mm
        width_mm = height_mm * pixel_width / pixel_height
    return ReportImage(
        io.BytesIO(png),
        width=width_mm * mm,
        height=height_mm * mm,
    )


def _affluence_figure(model: World) -> Figure:
    counts = model.arrival_counts_per_interval()
    interval_hours = model.REVENUE_INTERVAL_MINUTES / 60
    xs = [
        interval_hours * index
        for index in range(1, len(counts[1]) + 1)
    ]
    labels = {1: "Small", 2: "Medium", 3: "Large"}
    colors_by_size = {1: "#a8c8e0", 2: "#174a6e", 3: "#e07b00"}
    series = [counts[size] for size in (1, 2, 3)]
    totals = [sum(values) for values in zip(*series)]

    fig = Figure(figsize=(6.4, 3.0), dpi=120)
    ax = fig.add_subplot(111)
    ax.stackplot(
        xs,
        *series,
        labels=[labels[size] for size in (1, 2, 3)],
        colors=[colors_by_size[size] for size in (1, 2, 3)],
        alpha=0.85,
    )
    ax.plot(
        xs,
        totals,
        color="#102a3a",
        linewidth=1.1,
        label="Total",
    )
    ax.set_xlim(0, model.SIMULATION_HOURS)
    ax.set_ylim(bottom=0)
    offsets = sorted(
        set(
            list(range(0, model.SIMULATION_HOURS + 1, 2))
            + [model.SIMULATION_HOURS]
        )
    )
    ax.set_xticks(offsets)
    ax.set_xticklabels(
        [
            f"{(model.SIMULATION_START_HOUR + offset) % 24:02d}:00"
            for offset in offsets
        ],
        rotation=45,
        ha="right",
        fontsize=7,
    )
    ax.set_ylabel("Boats / 30 min", fontsize=8)
    ax.set_title("Estimated traffic over time", fontsize=10, color="#174a6e")
    ax.legend(fontsize=7, frameon=False, ncol=4, loc="upper right")
    ax.grid(alpha=0.25)
    ax.tick_params(labelsize=7)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.tight_layout()
    return fig


def build_station_figure(
    model: World,
    kind: str,
    *,
    selected: tuple[str, int, int] | None = None,
    figsize: tuple[float, float] = (6.2, 3.0),
) -> Figure:
    """Revenue time series per station, or one series for a selected station."""
    records = model.station_records(kind)
    interval_minutes = model.REVENUE_INTERVAL_MINUTES
    interval_hours = interval_minutes / 60
    count = len(model.revenue_per_interval)
    if count == 0:
        count = max(1, model.steps // model.STEPS_PER_REVENUE_INTERVAL)
    xs = [interval_hours * index for index in range(1, count + 1)]
    base_color = "#2a9d8f" if kind == "deposit" else "#8f5b3d"

    def series(record: StationStats) -> list[float]:
        values = list(record.revenue_per_interval[:count])
        return values + [0.0] * (count - len(values))

    def draw_series(ax, record: StationStats, color: str) -> None:
        values = series(record)
        ax.fill_between(xs, values, color=color, alpha=0.28)
        ax.plot(xs, values, color=color, linewidth=1.4)
        points = [(x, value) for x, value in zip(xs, values) if value > 0]
        if points:
            ax.plot(
                [point[0] for point in points],
                [point[1] for point in points],
                color=color,
                linestyle="none",
                marker="o",
                markersize=2.5,
            )
        ax.set_xlim(0, model.SIMULATION_HOURS)
        ax.set_ylim(bottom=0)
        if max(values, default=0.0) <= 0:
            ax.set_ylim(0, 1)
            ax.set_yticks([0])
        ax.yaxis.set_major_formatter(FuncFormatter(_money_tick))
        ax.grid(alpha=0.22)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)

    if not records:
        fig = Figure(figsize=figsize, dpi=120)
        ax = fig.add_subplot(111)
        ax.text(
            0.5,
            0.5,
            "No asset of this type.",
            ha="center",
            va="center",
            transform=ax.transAxes,
            fontsize=9,
        )
        ax.set_axis_off()
        fig.tight_layout()
        return fig

    if selected is not None:
        record = model.station_record(*selected)
        fig = Figure(figsize=figsize, dpi=120)
        ax = fig.add_subplot(111)
        if record is None:
            ax.text(
                0.5,
                0.5,
                "Station not found.",
                ha="center",
                va="center",
                transform=ax.transAxes,
                fontsize=9,
            )
            ax.set_axis_off()
        else:
            draw_series(ax, record, "#e07b00")
            ax.set_title(
                f"{record.station_id} revenue per {interval_minutes} min",
                fontsize=10,
                color="#174a6e",
            )
            ax.set_ylabel("Revenue (€)", fontsize=8)
            ax.tick_params(labelsize=7)
        fig.tight_layout()
        return fig

    columns = min(4, len(records))
    rows = (len(records) + columns - 1) // columns
    fig = Figure(
        figsize=(figsize[0], max(figsize[1], 1.25 * rows)),
        dpi=120,
    )
    for index, record in enumerate(records, start=1):
        ax = fig.add_subplot(rows, columns, index)
        draw_series(ax, record, base_color)
        ax.set_title(record.station_id, fontsize=8, color="#174a6e")
        ax.tick_params(labelsize=5)
    title = (
        "Fish revenue per station over time"
        if kind == "deposit"
        else "Fuel revenue per station over time"
    )
    fig.suptitle(title, fontsize=10, color="#174a6e")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    return fig


def _station_series(
    model: World,
    record: StationStats,
    count: int,
) -> list[float]:
    values = list(record.revenue_per_interval[:count])
    return values + [0.0] * (count - len(values))


def revenue_time_ticks(
    start_hour: int,
    duration_hours: int,
    *,
    step_hours: int = 4,
) -> tuple[list[int], list[str]]:
    """Return x offsets and clock labels for a simulation time axis."""
    offsets = list(range(0, duration_hours + 1, step_hours))
    if offsets[-1] != duration_hours:
        offsets.append(duration_hours)
    labels = [f"{(start_hour + offset) % 24:02d}:00" for offset in offsets]
    return offsets, labels


def _time_axis(ax, model: World, *, step_hours: int = 4) -> None:
    offsets, labels = revenue_time_ticks(
        model.SIMULATION_START_HOUR,
        model.SIMULATION_HOURS,
        step_hours=step_hours,
    )
    ax.set_xlim(0, model.SIMULATION_HOURS)
    ax.set_xticks(offsets)
    ax.set_xticklabels(
        labels,
        rotation=45,
        ha="right",
        fontsize=6,
    )


def build_station_timeline_figure(
    model: World,
    *,
    selected: tuple[str, int, int] | None = None,
    figsize: tuple[float, float] = (3.6, 2.2),
) -> Figure:
    """Revenue timeline for every station (total) or one selected station."""
    interval_hours = model.REVENUE_INTERVAL_MINUTES / 60
    count = len(model.revenue_per_interval)
    if count == 0:
        count = max(1, model.steps // model.STEPS_PER_REVENUE_INTERVAL)
    xs = [interval_hours * index for index in range(1, count + 1)]

    fig = Figure(figsize=figsize, dpi=120)
    ax = fig.add_subplot(111)

    if selected is None:
        records = model.station_records()
        values = [
            sum(_station_series(model, record, count)[index] for record in records)
            for index in range(count)
        ]
        color = "#2a9d8f"
    else:
        record = model.station_record(*selected)
        if record is None:
            ax.text(
                0.5,
                0.5,
                "Station not found.",
                ha="center",
                va="center",
                transform=ax.transAxes,
                fontsize=9,
            )
            ax.set_axis_off()
            fig.tight_layout()
            return fig
        values = _station_series(model, record, count)
        color = "#e07b00"

    ax.fill_between(xs, values, color=color, alpha=0.28)
    ax.plot(xs, values, color=color, linewidth=1.4)
    points = [(x, value) for x, value in zip(xs, values) if value > 0]
    if points:
        ax.plot(
            [point[0] for point in points],
            [point[1] for point in points],
            color=color,
            linestyle="none",
            marker="o",
            markersize=2.5,
        )
    ax.set_ylim(bottom=0)
    if max(values, default=0.0) <= 0:
        ax.set_ylim(0, 1)
        ax.set_yticks([0])
    ax.yaxis.set_major_formatter(FuncFormatter(_money_tick))
    ax.grid(alpha=0.22)
    _time_axis(ax, model)
    ax.set_ylabel("Revenue (€)", fontsize=7)
    ax.tick_params(axis="y", labelsize=6)
    ax.set_title("Revenue per 30 min", fontsize=8, color="#174a6e")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.tight_layout()
    return fig


_ARRIVAL_COLORS = {1: "#4c9be8", 2: "#f4a261", 3: "#2a9d8f"}
_ARRIVAL_LABELS = {1: "Small", 2: "Medium", 3: "Large"}


def build_arrivals_figure(
    model: World,
    *,
    figsize: tuple[float, float] = (3.6, 2.2),
) -> Figure:
    """Stacked bars of the boats that actually arrived in each 30 min."""
    counts = model.actual_arrival_counts_per_interval()
    interval_hours = model.REVENUE_INTERVAL_MINUTES / 60
    count = len(counts[1]) if counts else 0
    fig = Figure(figsize=figsize, dpi=120)
    ax = fig.add_subplot(111)

    total = sum(sum(values) for values in counts.values())
    if count and total > 0:
        xs = [(index + 0.5) * interval_hours for index in range(count)]
        bottom = np.zeros(count)
        for size in (1, 2, 3):
            values = np.asarray(counts[size], dtype=float)
            ax.bar(
                xs,
                values,
                width=interval_hours * 0.82,
                bottom=bottom,
                color=_ARRIVAL_COLORS[size],
                label=_ARRIVAL_LABELS[size],
                edgecolor="white",
                linewidth=0.3,
            )
            bottom += values
        ax.legend(
            fontsize=6,
            loc="upper right",
            frameon=False,
            ncol=3,
            handlelength=1.0,
            columnspacing=0.8,
        )
    else:
        ax.text(
            0.5,
            0.5,
            "No arrivals yet",
            ha="center",
            va="center",
            transform=ax.transAxes,
            fontsize=9,
            color="#666666",
        )

    ax.set_ylim(bottom=0)
    if total <= 0:
        ax.set_yticks([0])
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    _time_axis(ax, model)
    ax.set_ylabel("Boats", fontsize=7)
    ax.tick_params(axis="y", labelsize=6)
    ax.grid(axis="y", alpha=0.22)
    ax.set_title("Actual arrivals per 30 min", fontsize=8, color="#174a6e")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.tight_layout()
    return fig


def _revenue_pie_figure(model: World) -> Figure:
    fig = Figure(figsize=(4.4, 3.2), dpi=120)
    ax = fig.add_subplot(111)
    fish = model.deposit_revenue
    fuel = model.fuel_station_revenue
    total = fish + fuel
    if total <= 0:
        ax.text(
            0.5,
            0.5,
            "No observed revenue",
            ha="center",
            va="center",
            transform=ax.transAxes,
            fontsize=9,
        )
        ax.set_axis_off()
        fig.tight_layout()
        return fig

    labels = [
        f"Fish\n{_fmt_money(fish)} ({fish / total * 100:.1f} %)",
        f"Fuel\n{_fmt_money(fuel)} ({fuel / total * 100:.1f} %)",
    ]
    ax.pie(
        [fish, fuel],
        labels=labels,
        colors=["#2a9d8f", "#8f5b3d"],
        startangle=90,
        textprops={"fontsize": 8},
        wedgeprops={"edgecolor": "white", "linewidth": 1.2},
    )
    ax.set_title("Revenue breakdown", fontsize=10, color="#174a6e")
    fig.tight_layout()
    return fig


def _revenue_vs_cost_figure(model: World) -> Figure:
    fig = Figure(figsize=(4.8, 3.2), dpi=120)
    ax = fig.add_subplot(111)
    labels = ["Amount invested", "Gross revenue"]
    values = [model.total_cost, model.total_revenue]
    bars = ax.bar(
        labels,
        values,
        color=["#b23a48", "#2a9d8f"],
        edgecolor="#174a6e",
        linewidth=0.5,
    )
    for bar in bars:
        ax.annotate(
            _fmt_money(bar.get_height()),
            (bar.get_x() + bar.get_width() / 2, bar.get_height()),
            textcoords="offset points",
            xytext=(0, 3),
            ha="center",
            va="bottom",
            fontsize=8,
        )
    maximum = max(values + [0])
    ax.set_ylim(0, maximum * 1.18 if maximum > 0 else 1)
    ax.yaxis.set_major_formatter(FuncFormatter(_money_tick))
    ax.set_title(
        "Gross revenue versus amount paid",
        fontsize=10,
        color="#174a6e",
    )
    ax.tick_params(labelsize=8)
    ax.grid(axis="y", alpha=0.25)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.tight_layout()
    return fig


def _interval_revenue_figure(model: World) -> Figure:
    fig = Figure(figsize=(8.6, 3.0), dpi=120)
    ax = fig.add_subplot(111)
    values = model.revenue_per_interval
    if not values:
        ax.text(
            0.5,
            0.5,
            "No revenue recorded per interval",
            ha="center",
            va="center",
            transform=ax.transAxes,
            fontsize=9,
        )
        ax.set_axis_off()
        fig.tight_layout()
        return fig

    fish = list(model.deposit_revenue_per_interval)
    fuel = list(model.fuel_revenue_per_interval)
    if len(fish) != len(values) or len(fuel) != len(values):
        fish = list(values)
        fuel = [0.0] * len(values)
    totals = [a + b for a, b in zip(fish, fuel)]

    interval_hours = model.REVENUE_INTERVAL_MINUTES / 60
    xs = [interval_hours * index for index in range(1, len(values) + 1)]
    ax.stackplot(
        xs,
        fish,
        fuel,
        labels=["Fish", "Fuel"],
        colors=["#2a9d8f", "#8f5b3d"],
        alpha=0.85,
    )
    ax.plot(xs, totals, color="#102a3a", linewidth=1.1, label="Total")
    ax.set_xlim(0, model.SIMULATION_HOURS)
    ax.set_ylim(bottom=0)
    offsets = sorted(
        set(
            list(range(0, model.SIMULATION_HOURS + 1, 2))
            + [model.SIMULATION_HOURS]
        )
    )
    ax.set_xticks(offsets)
    labels = [
        f"{(model.SIMULATION_START_HOUR + offset) % 24:02d}:00"
        for offset in offsets
    ]
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
    ax.set_ylabel("Revenue (€)", fontsize=8)
    ax.yaxis.set_major_formatter(FuncFormatter(_money_tick))
    ax.set_title(
        "Revenue by product per "
        f"{model.REVENUE_INTERVAL_MINUTES}-minute interval",
        fontsize=10,
        color="#174a6e",
    )
    ax.legend(fontsize=7, frameon=False, ncol=3, loc="upper right")
    ax.grid(True, alpha=0.25)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.tight_layout()
    return fig


def _write_pdf(
    model: World,
    scenario: Scenario,
    generated_at: datetime,
    pdf_path: Path,
) -> None:
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        alignment=TA_CENTER,
        textColor=colors.HexColor("#174a6e"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["BodyText"],
        fontSize=9.5,
        leading=13,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#33475b"),
        spaceAfter=8,
    )
    heading1_style = ParagraphStyle(
        "ReportHeading1",
        parent=styles["Heading1"],
        fontSize=16,
        leading=19,
        textColor=colors.HexColor("#174a6e"),
        spaceBefore=8,
        spaceAfter=6,
    )
    heading2_style = ParagraphStyle(
        "ReportHeading2",
        parent=styles["Heading2"],
        fontSize=11.5,
        leading=14,
        textColor=colors.HexColor("#1f5f8b"),
        spaceBefore=8,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "ReportBody",
        parent=styles["BodyText"],
        fontSize=8.5,
        leading=11,
    )
    caption_style = ParagraphStyle(
        "ReportCaption",
        parent=body_style,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#4a5a6a"),
        fontSize=8,
        leading=10,
    )
    cell_style = ParagraphStyle(
        "ReportCell",
        parent=styles["BodyText"],
        fontSize=7.5,
        leading=9,
    )
    header_style = ParagraphStyle(
        "ReportHeader",
        parent=cell_style,
        textColor=colors.white,
        fontName="Helvetica-Bold",
    )

    def section_table(
        section_rows: list[dict[str, str]],
        headers: tuple[str, str, str] = ("Item", "Value", "Unit"),
        widths: tuple[float, float, float] = (78, 142, 36),
    ) -> Table:
        data = [[Paragraph(header, header_style) for header in headers]]
        for row in section_rows:
            data.append(
                [
                    Paragraph(escape(row["metric"]), cell_style),
                    Paragraph(
                        escape(_format_value_text(row)),
                        cell_style,
                    ),
                    Paragraph(escape(row["unit"]), cell_style),
                ]
            )
        table = Table(
            data,
            colWidths=[width * mm for width in widths],
            repeatRows=1,
            hAlign="LEFT",
        )
        table.setStyle(
            TableStyle(
                [
                    (
                        "BACKGROUND",
                        (0, 0),
                        (-1, 0),
                        colors.HexColor("#174a6e"),
                    ),
                    (
                        "GRID",
                        (0, 0),
                        (-1, -1),
                        0.35,
                        colors.HexColor("#c8d2dc"),
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f2f6f9")],
                    ),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    def station_table(records: list[StationStats]) -> Table:
        headers = (
            "Station",
            "Type",
            "Tile",
            "Units",
            "Revenue",
            "Boats",
            "Service events",
        )
        widths = (18, 26, 40, 28, 38, 24, 30)
        data = [[Paragraph(header, header_style) for header in headers]]
        for record in records:
            data.append(
                [
                    Paragraph(escape(record.station_id), cell_style),
                    Paragraph(
                        "Deposit" if record.kind == "deposit" else "Fuel",
                        cell_style,
                    ),
                    Paragraph(
                        f"col. {record.column}, row {record.row}",
                        cell_style,
                    ),
                    Paragraph(_fmt_number(record.units), cell_style),
                    Paragraph(_fmt_money(record.revenue), cell_style),
                    Paragraph(str(record.boat_count), cell_style),
                    Paragraph(str(record.service_events), cell_style),
                ]
            )
        table = Table(
            data,
            colWidths=[width * mm for width in widths],
            repeatRows=1,
            hAlign="LEFT",
        )
        table.setStyle(
            TableStyle(
                [
                    (
                        "BACKGROUND",
                        (0, 0),
                        (-1, 0),
                        colors.HexColor("#174a6e"),
                    ),
                    (
                        "GRID",
                        (0, 0),
                        (-1, -1),
                        0.35,
                        colors.HexColor("#c8d2dc"),
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f2f6f9")],
                    ),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        return table

    def _configuration_layout() -> Table:
        config_table = section_table(
            sections["Configuration"],
            widths=(58, 82, 28),
        )
        affluence_image = _png_image(
            _figure_png(_affluence_figure(model)),
            96,
            max_height_mm=66,
        )
        layout = Table(
            [[config_table, affluence_image]],
            colWidths=[160 * mm, 106 * mm],
            hAlign="LEFT",
        )
        layout.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return layout

    rows = _simulation_rows(model, scenario, generated_at)
    sections: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        sections[row["section"]].append(row)

    document = SimpleDocTemplate(
        str(pdf_path),
        pagesize=landscape(A4),
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="Port simulation report",
        author="Simulation portuaire",
    )

    story: list = [
        Paragraph("Port simulation report", title_style),
        Paragraph(
            "This report describes the simulated port configuration, the "
            "day parameters and the observed activity. The simulation "
            "reproduces fishing boats arriving, unloading their "
            "fish, refuelling and then leaving the "
            "port. The maps below contrast the natural terrain with the "
            "developed configuration; stations are numbered so they can be "
            "found again in the results.",
            subtitle_style,
        ),
    ]

    empty_png = _render_map_png(model.area_tiles, _AREA_COLORS)
    full_png = _render_map_png(
        model.fused_tiles,
        _TERRAIN_COLORS,
        model.station_stats,
    )
    map_width = 124
    map_table = Table(
        [
            [
                _png_image(empty_png, map_width, max_height_mm=124),
                _png_image(full_png, map_width, max_height_mm=124),
            ],
            [
                Paragraph(
                    f"Empty map — {escape(model.map_name)} "
                    "(without assets)",
                    caption_style,
                ),
                Paragraph(
                    f"Developed map — {escape(model.map_name)} / "
                    f"{escape(model.port_config_name)} (with all "
                    "assets)",
                    caption_style,
                ),
            ],
        ],
        colWidths=[map_width * mm + 6 * mm, map_width * mm + 6 * mm],
        hAlign="CENTER",
    )
    map_table.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(map_table)
    story.append(
        Paragraph(
            "<font color='#1f77b4'>■</font> water &nbsp;&nbsp; "
            "<font color='#8fbc8f'>■</font> land &nbsp;&nbsp; "
            "<font color='#9e9e6b'>■</font> artificial land &nbsp;&nbsp; "
            "<font color='#BFBFBF'>■</font> deposit station &nbsp;&nbsp; "
            "<font color='#8F786D'>■</font> fuel station &nbsp;&nbsp; "
            "<font color='#e07b00'>■</font> entry / exit",
            caption_style,
        )
    )

    story.append(
        KeepTogether(
            [
                Paragraph("Inputs", heading1_style),
                Paragraph("Configuration", heading2_style),
                _configuration_layout(),
            ]
        )
    )

    story.append(
        KeepTogether(
            [
                Paragraph("Data", heading2_style),
                section_table(sections["Data"]),
            ]
        )
    )

    story.append(
        KeepTogether(
            [
                Paragraph("Infrastructure", heading2_style),
                section_table(sections["Infrastructure"]),
            ]
        )
    )

    station_charts = Table(
        [
            [
                _png_image(
                    _figure_png(build_station_figure(model, "deposit")),
                    118,
                    max_height_mm=48,
                ),
                _png_image(
                    _figure_png(build_station_figure(model, "fuel")),
                    118,
                    max_height_mm=48,
                ),
            ]
        ],
        colWidths=[127 * mm, 127 * mm],
        hAlign="CENTER",
    )
    station_charts.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(
        KeepTogether(
            [
                Paragraph(
                    "Internal asset data", heading2_style
                ),
                Paragraph(
                    "Each station is identified by its type letter and a number "
                    "assigned in reading order on the map. The charts detail the "
                    "units handled by each station and its revenue.",
                    body_style,
                ),
                station_charts,
                Spacer(1, 3),
                station_table(model.station_stats),
            ]
        )
    )

    story.append(PageBreak())
    story.append(Paragraph("Results", heading1_style))
    story.append(
        Paragraph(
            "The following tables and charts summarise the revenue "
            "observed during the simulated day. Amounts paid are the sums "
            "paid for fish and fuel. The charts show the revenue breakdown "
            "and the revenue earned over time.",
            body_style,
        )
    )
    story.extend((section_table(sections["Results"]), Spacer(1, 5)))

    result_charts = Table(
        [
            [
                _png_image(
                    _figure_png(_revenue_pie_figure(model)),
                    108,
                    max_height_mm=62,
                ),
                _png_image(
                    _figure_png(_interval_revenue_figure(model)),
                    118,
                    max_height_mm=62,
                ),
            ]
        ],
        colWidths=[121 * mm, 133 * mm],
        hAlign="CENTER",
    )
    result_charts.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.extend((result_charts, Spacer(1, 4)))

    estimation_lines = []
    for row in sections["Estimates"]:
        unit = f" {escape(row['unit'])}" if row["unit"] else ""
        estimation_lines.append(
            f"<b>{escape(row['metric'])} :</b> "
            f"{escape(_format_value_text(row))}{unit}"
        )
    estimation_box = Table(
        [[Paragraph("<br/>".join(estimation_lines), body_style)]],
        colWidths=[254 * mm],
        hAlign="LEFT",
    )
    estimation_box.setStyle(
        TableStyle(
            [
                (
                    "BACKGROUND",
                    (0, 0),
                    (-1, -1),
                    colors.HexColor("#eef5fa"),
                ),
                (
                    "BOX",
                    (0, 0),
                    (-1, -1),
                    0.8,
                    colors.HexColor("#174a6e"),
                ),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(
        KeepTogether(
            [Paragraph("Estimates", heading2_style), estimation_box]
        )
    )

    document.build(story)


def create_simulation_report(
    model: World,
    scenario: Scenario,
    output_directory: Path | None = None,
) -> tuple[Path, Path]:
    directory = output_directory or _OUTPUT_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().astimezone()
    safe_map = re.sub(r"[^A-Za-z0-9._-]+", "_", model.map_name)
    safe_config = re.sub(
        r"[^A-Za-z0-9._-]+", "_", model.port_config_name
    )
    filename = (
        f"rapport_port_{safe_map}_{safe_config}_"
        f"{timestamp.strftime('%Y%m%d_%H%M%S')}"
    )
    csv_path = directory / f"{filename}.csv"
    pdf_path = directory / f"{filename}.pdf"

    rows = _simulation_rows(model, scenario, timestamp)
    with csv_path.open("w", encoding="utf-8-sig", newline="") as report_file:
        writer = csv.DictWriter(
            report_file,
            fieldnames=("section", "metric", "value", "unit"),
            delimiter=";",
        )
        writer.writeheader()
        writer.writerows(rows)

    _write_pdf(model, scenario, timestamp, pdf_path)
    return csv_path, pdf_path
