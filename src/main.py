from __future__ import annotations

import base64
import csv
import io

import solara
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from mesa.visualization.components import PropertyLayerStyle
from mesa.visualization.mpl_space_drawing import draw_property_layers
from mesa.visualization.solara_viz import ModelController
from mesa.visualization.utils import update_counter

from model import map_io
from model.arrival_profiles import (
    DEFAULT_PORT_TYPE,
    PORT_TYPE_LABELS,
)
from model.model import World
from model.scenario import (
    DEFAULT_FISH_UNLOAD_FACTOR,
    DEFAULT_FUEL_REFILL_FACTOR,
    Scenario,
)
from model.visualization.boat_portrayal import draw_boats
from reporting import build_station_figure, create_simulation_report

water_color = "#1f77b4"
earth_color = "#8fbc8f"
artificial_land_color = "#9e9e6b"
deposit_color = "#BFBFBF"
fuel_color = "#8F786D"
entry_exit_color = "#1f77b4"


def blend_colors(start: str, end: str, amount: float) -> str:
    start_rgb = tuple(int(start[i : i + 2], 16) for i in (1, 3, 5))
    end_rgb = tuple(int(end[i : i + 2], 16) for i in (1, 3, 5))
    blended = [
        round(start_val + (end_val - start_val) * amount)
        for start_val, end_val in zip(start_rgb, end_rgb)
    ]
    return "#{:02x}{:02x}{:02x}".format(*blended)


# Indexed by terrain value: 0 water, 1 earth, 2 deposit, 3 fuel, 4 entry/exit,
# 5 artificial land, 8 deposit access and 18 fuel access.
colors = [
    water_color,
    earth_color,
    deposit_color,
    fuel_color,
    entry_exit_color,
    artificial_land_color,
    water_color,
    water_color,
    blend_colors(water_color, deposit_color, 0.45),
]
colors += [water_color] * 9
colors.append(blend_colors(water_color, fuel_color, 0.45))
colors += [water_color] * 6

agitation_colors = ["#1f77b4", "#0B66AC"]


def propertylayer_portrayal(layer):
    if layer.name == "terrain":
        return PropertyLayerStyle(
            colormap=colors,
            alpha=0.8,
            vmin=0,
            vmax=24,
            colorbar=False,
        )
    if layer.name == "agitation":
        # vmin > 0 keeps NaN cells (land and stations) transparent.
        return PropertyLayerStyle(
            colormap=agitation_colors,
            alpha=0.85,
            vmin=0.001,
            vmax=1.0,
            colorbar=False,
        )
    return None


@solara.component
def space_component(model, selected_station=None, on_select_station=None):
    """Terrain, vector boats, and clickable numbered station tiles."""
    update_counter.get()

    space = model.grid
    # The Figure and its axes fill the whole canvas, so the PNG maps 1:1 onto
    # the grid. The HTML overlay below can then position station buttons by
    # simple percentages.
    fig = Figure(
        figsize=(space.width * 0.12, space.height * 0.12),
        dpi=100,
    )
    ax = fig.add_axes([0, 0, 1, 1])

    draw_property_layers(space, propertylayer_portrayal, ax=ax)
    ax.set_xlim(-0.5, space.width - 0.5)
    ax.set_ylim(-0.5, space.height - 0.5)
    ax.set_aspect("equal")
    ax.set_axis_off()

    draw_boats(ax, model)

    FigureCanvasAgg(fig)
    buffer = io.BytesIO()
    fig.savefig(
        buffer,
        format="png",
        dpi=100,
        bbox_inches=None,
        facecolor="white",
    )
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

    scale = model.map_scale
    with solara.Column(
        style={
            "position": "relative",
            "width": "100%",
            "maxWidth": "860px",
            "alignSelf": "flex-start",
        }
    ):
        solara.HTML(
            tag="div",
            style="width:100%;line-height:0",
            unsafe_innerHTML=(
                "<img src='data:image/png;base64,"
                f"{encoded}' alt='Port map' "
                "style='width:100%;height:auto;display:block;' />"
            ),
        )
        if on_select_station is None:
            return
        for record in model.station_stats:
            key = (record.kind, record.row, record.column)
            selected = selected_station == key
            left = record.column * scale / space.width
            top = record.row * scale / space.height
            width = scale / space.width
            height = scale / space.height

            def select_station(key=key, selected=selected):
                on_select_station(None if selected else key)

            solara.Button(
                record.station_id,
                on_click=select_station,
                style={
                    "position": "absolute",
                    "left": f"{left * 100:.4f}%",
                    "top": f"{top * 100:.4f}%",
                    "width": f"{width * 100:.4f}%",
                    "height": f"{height * 100:.4f}%",
                    "minWidth": "0",
                    "padding": "0",
                    "margin": "0",
                    "borderRadius": "3px",
                    "backgroundColor": (
                        deposit_color
                        if record.kind == "deposit"
                        else fuel_color
                    ),
                    "border": (
                        "2px solid #e07b00"
                        if selected
                        else "1px solid rgba(23, 74, 110, 0.45)"
                    ),
                    "color": (
                        "#12324a"
                        if record.kind == "deposit"
                        else "#ffffff"
                    ),
                    "fontSize": "clamp(7px, 0.9vw, 12px)",
                    "fontWeight": "700",
                    "lineHeight": "1",
                    "letterSpacing": "0",
                    "textTransform": "none",
                    "boxShadow": "0 0 0 2px rgba(224, 123, 0, 0.35)"
                    if selected
                    else "none",
                    "zIndex": "6",
                },
            )


@solara.component
def time_component(model):
    update_counter.get()
    solara.Markdown(f"**Simulated time:** {model.simulation_time}")


def _revenue_time_ticks(
    start_hour: int,
    duration_hours: int,
) -> tuple[list[int], list[str]]:
    offsets = list(range(0, duration_hours + 1, 2))
    if offsets[-1] != duration_hours:
        offsets.append(duration_hours)
    labels = [f"{(start_hour + offset) % 24:02d}:00" for offset in offsets]
    return offsets, labels


@solara.component
def revenue_curve_component(model):
    """Line chart of the money earned during each 30-minute interval."""
    update_counter.get()

    values = model.revenue_per_interval
    fig = Figure(figsize=(3.6, 2.6))
    ax = fig.add_subplot()

    if values:
        interval_hours = model.REVENUE_INTERVAL_MINUTES / 60
        xs = [
            interval_hours * index
            for index in range(1, len(values) + 1)
        ]
        ax.plot(xs, values, marker="o", color="#1f77b4", linewidth=1.5)
        ticks, labels = _revenue_time_ticks(
            model.SIMULATION_START_HOUR,
            model.SIMULATION_HOURS,
        )
        ax.set_xlim(0, model.SIMULATION_HOURS)
        ax.set_xticks(ticks)
        ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
        ax.set_ylabel("Revenue (€)")
        ax.grid(True, alpha=0.3)
    else:
        ax.text(
            0.5,
            0.5,
            "Waiting for the first\n30-minute interval",
            ha="center",
            va="center",
            transform=ax.transAxes,
            fontsize=9,
        )
        ax.set_xticks([])
        ax.set_yticks([])

    solara.FigureMatplotlib(fig, format="png", bbox_inches="tight")


def _format_days(days: float | None) -> str:
    return "—" if days is None else f"{days:,.1f} days"


@solara.component
def estimates_component(model):
    """Revenue estimates and estimated time to break even."""
    update_counter.get()

    def percent_of_cost(value: float) -> str:
        if model.total_cost <= 0:
            return "—"
        percent = value / model.total_cost * 100
        if percent <= 0:
            return "0.00% of the port cost"
        if percent < 0.01:
            return f"{percent:.5f}% of the port cost"
        if percent < 1:
            return f"{percent:.3f}% of the port cost"
        return f"{percent:,.2f}% of the port cost"

    with solara.Column():
        solara.Markdown(
            "**Estimated revenues:**\n\n"
            f"- {model.revenue_per_hour:,.2f} €/h "
            f"({percent_of_cost(model.revenue_per_hour)})\n"
            f"- {model.estimated_daily_revenue:,.2f} €/day "
            f"({percent_of_cost(model.estimated_daily_revenue)})\n"
            f"- {model.estimated_annual_revenue:,.2f} €/year "
            f"({percent_of_cost(model.estimated_annual_revenue)})\n\n"
            "**Estimated days to break even the port:** "
            f"{_format_days(model.estimated_break_even_days)}"
        )


@solara.component
def costs_component(model):
    """Fixed prices of the paid tiles."""
    update_counter.get()
    solara.Markdown(
        "| Item | Count | Unit | Total |\n"
        "|---|---:|---:|---:|\n"
        f"| Fuel station | {model.fuel_station_count} | "
        f"{model.fuel_station_construction_cost:,} € | "
        f"{model.fuel_station_total_cost:,} € |\n"
        f"| Deposit station | {model.deposit_station_count} | "
        f"{model.deposit_station_construction_cost:,} € | "
        f"{model.deposit_station_total_cost:,} € |\n"
        f"| Artificial land | {model.artificial_land_count} | "
        f"{model.artificial_land_construction_cost:,} € | "
        f"{model.artificial_land_total_cost:,} € |\n"
        f"| **Port total** | — | — | **{model.total_cost:,} €** |"
    )


@solara.component
def revenues_component(model):
    """Revenue detail by product, based on unit prices."""
    update_counter.get()
    solara.Markdown(
        "| Product | Qty sold | Unit price | Revenue |\n"
        "|---|---:|---:|---:|\n"
        f"| Fuel | {model.total_fuel_refilled:.2f} | "
        f"{model.fuel_price:.2f} € | {model.fuel_station_revenue:.2f} € |\n"
        f"| Fish | {model.total_fish_deposited} | "
        f"{model.fish_price:.2f} € | {model.deposit_revenue:.2f} € |\n"
        f"| **Total** | — | — | **{model.total_revenue:.2f} €** |"
    )


@solara.component
def prices_component(model):
    """Collapsible costs and revenues sections."""
    update_counter.get()
    with solara.Card("Prices"):
        with solara.Details(summary="Costs", expand=True):
            costs_component(model)
        with solara.Details(summary="Revenues", expand=True):
            revenues_component(model)


@solara.component
def station_panel_component(model, selection):
    """Real-time internal data of the station selected on the map."""
    update_counter.get()
    with solara.Card("Asset"):
        if selection is None:
            solara.Markdown(
                "Click a **D…** (deposit) or **F…** (fuel) station on the map "
                "to display its internal data in real time."
            )
            return
        kind, row, column = selection
        record = model.station_record(kind, row, column)
        if record is None:
            solara.Markdown(
                "This station does not exist in the current simulation."
            )
            return
        kind_label = (
            "Fish deposit"
            if kind == "deposit"
            else "Fuel station"
        )
        unit_label = (
            "Fish deposited"
            if kind == "deposit"
            else "Fuel dispensed"
        )
        solara.Markdown(
            f"**{record.station_id} — {kind_label}**\n\n"
            f"- Tile: {record.tile_label}\n"
            f"- {unit_label}: {record.units:.2f} units\n"
            f"- Revenue: {record.revenue:,.2f} €\n"
            f"- Boats served: {record.boat_count}\n"
            f"- Service events: {record.service_events}"
        )
        solara.FigureMatplotlib(
            build_station_figure(
                model,
                kind,
                selected=(kind, row, column),
                figsize=(3.2, 2.2),
            ),
            format="png",
            bbox_inches="tight",
        )


@solara.component
def completion_report_component(model, scenario):
    update_counter.get()
    report_model_id = solara.use_reactive(id(model))
    report_files = solara.use_reactive(None)
    report_error = solara.use_reactive("")

    def generate_report() -> None:
        if report_model_id.value != id(model):
            report_model_id.set(id(model))
            report_files.set(None)
            report_error.set("")
            return
        if (
            model.steps < model.MAX_STEPS
            or report_files.value is not None
            or report_error.value
        ):
            return
        try:
            csv_path, pdf_path = create_simulation_report(model, scenario)
            report_files.set(
                (
                    csv_path.name,
                    csv_path.read_bytes(),
                    pdf_path.name,
                    pdf_path.read_bytes(),
                )
            )
        except (OSError, ValueError, csv.Error) as exc:
            report_error.set(str(exc) or type(exc).__name__)

    solara.use_effect(generate_report, [id(model), model.steps])

    if model.steps < model.MAX_STEPS:
        return

    with solara.Card("End-of-day report"):
        if report_error.value:
            solara.Markdown(
                f"Report generation failed: {report_error.value}"
            )
        elif report_files.value is None:
            solara.Markdown("Generating CSV and PDF files...")
        else:
            csv_name, csv_data, pdf_name, pdf_data = report_files.value
            solara.FileDownload(
                data=csv_data,
                filename=csv_name,
                label="Download CSV",
                mime_type="text/csv",
            )
            solara.FileDownload(
                data=pdf_data,
                filename=pdf_name,
                label="Download PDF",
                mime_type="application/pdf",
            )


def build_model(scenario: Scenario) -> World:
    """Create a world with no boats; arrivals come from the daily schedule."""
    return World(scenario, demo_boat_fish=None)


def make_scenario(
    map_name: str,
    config_name: str,
    port_type: str = DEFAULT_PORT_TYPE,
    fish_unload_factor: float = DEFAULT_FISH_UNLOAD_FACTOR,
    fuel_refill_factor: float = DEFAULT_FUEL_REFILL_FACTOR,
    fish_price: float = 5.0,
    fuel_price: float = 1.5,
    fuel_station_construction_cost: int = 10_000_000,
    deposit_station_construction_cost: int = 20_000_000,
    artificial_land_construction_cost: int = 1_000_000,
) -> Scenario:
    return Scenario(
        map_name=map_name,
        port_config_name=config_name,
        port_type=port_type,
        fish_amount=50,
        fish_standard_deviation=5.0,
        fish_price=fish_price,
        fuel_price=fuel_price,
        fish_unload_factor=fish_unload_factor,
        fuel_refill_factor=fuel_refill_factor,
        fuel_station_construction_cost=fuel_station_construction_cost,
        deposit_station_construction_cost=deposit_station_construction_cost,
        artificial_land_construction_cost=artificial_land_construction_cost,
        seed=42,
    )


_available_maps = map_io.list_maps()
_initial_map = _available_maps[0] if _available_maps else "matosinhos"
_available_configs = map_io.list_port_configs(_initial_map)
_initial_config = _available_configs[0] if _available_configs else "default"
initial_scenario = make_scenario(_initial_map, _initial_config)
initial_model = build_model(initial_scenario)


@solara.component
def Section(title: str, children: list):
    """Collapsible top-level chapter with a card body."""
    with solara.Details(summary=title, expand=True):
        solara.Column(children=children)


@solara.component
def Page():
    model = solara.use_reactive(initial_model)
    model_parameters = solara.use_reactive({"scenario": initial_scenario})
    play_interval = solara.use_reactive(100)
    render_interval = solara.use_reactive(1)
    use_threads = solara.use_reactive(False)
    fish_unload_factor = solara.use_reactive(initial_model.fish_unload_factor)
    fuel_refill_factor = solara.use_reactive(initial_model.fuel_refill_factor)
    fish_price = solara.use_reactive(initial_model.fish_price)
    fuel_price = solara.use_reactive(initial_model.fuel_price)
    fuel_station_cost = solara.use_reactive(
        initial_model.fuel_station_construction_cost
    )
    deposit_station_cost = solara.use_reactive(
        initial_model.deposit_station_construction_cost
    )
    artificial_land_cost = solara.use_reactive(
        initial_model.artificial_land_construction_cost
    )
    update_counter.get()
    locked = model.value.steps > 0

    maps = map_io.list_maps()
    selected_map = solara.use_reactive(model.value.map_name)
    selected_config = solara.use_reactive(model.value.port_config_name)
    selected_port_type = solara.use_reactive(model.value.port_type)
    configs = map_io.list_port_configs(selected_map.value)
    port_message = solara.use_reactive("")
    selected_station = solara.use_reactive(None)

    def on_map_change(name: str) -> None:
        selected_map.set(name)
        available = map_io.list_port_configs(name)
        selected_config.set(available[0] if available else "")

    def set_fish_unload_factor(value: float) -> None:
        fish_unload_factor.set(value)
        model.value.fish_unload_factor = value

    def set_fuel_refill_factor(value: float) -> None:
        fuel_refill_factor.set(value)
        model.value.fuel_refill_factor = value

    def set_price(reactive, attribute: str, value, cast=float) -> None:
        if value is None:
            return
        converted = cast(value)
        reactive.set(converted)
        setattr(model.value, attribute, converted)

    def set_fish_price(value: float) -> None:
        set_price(fish_price, "fish_price", value)

    def set_fuel_price(value: float) -> None:
        set_price(fuel_price, "fuel_price", value)

    def set_fuel_station_cost(value: int) -> None:
        set_price(
            fuel_station_cost,
            "fuel_station_construction_cost",
            value,
            int,
        )

    def set_deposit_station_cost(value: int) -> None:
        set_price(
            deposit_station_cost,
            "deposit_station_construction_cost",
            value,
            int,
        )

    def set_artificial_land_cost(value: int) -> None:
        set_price(
            artificial_land_cost,
            "artificial_land_construction_cost",
            value,
            int,
        )

    def on_port_type_change(label: str) -> None:
        selected_port_type.set(
            next(
                key for key, value in PORT_TYPE_LABELS.items()
                if value == label
            )
        )

    def load_selected() -> None:
        if not selected_map.value or not selected_config.value:
            port_message.set("Choose a map and a port configuration first.")
            return
        scenario = make_scenario(
            selected_map.value,
            selected_config.value,
            port_type=selected_port_type.value,
            fish_unload_factor=fish_unload_factor.value,
            fuel_refill_factor=fuel_refill_factor.value,
            fish_price=fish_price.value,
            fuel_price=fuel_price.value,
            fuel_station_construction_cost=fuel_station_cost.value,
            deposit_station_construction_cost=deposit_station_cost.value,
            artificial_land_construction_cost=artificial_land_cost.value,
        )
        try:
            new_model = build_model(scenario)
        except (map_io.MapError, ValueError) as exc:
            port_message.set(str(exc))
            return
        model_parameters.set({"scenario": scenario})
        model.set(new_model)
        selected_station.set(None)
        port_message.set("")

    with solara.AppBar():
        solara.AppBarTitle("Port Simulation")
        solara.lab.ThemeToggle()

    # Controls stay accessible; inputs lock once the first step has run.
    with solara.Sidebar(), solara.Column(
        style={"width": "330px", "overflowX": "auto"}
    ):
        with Section("Controls"):
            solara.SliderInt(
                label="Play Interval (ms)",
                value=play_interval,
                on_value=play_interval.set,
                min=1,
                max=500,
                step=10,
            )
            ModelController(
                model,
                model_parameters=model_parameters,
                play_interval=play_interval,
                render_interval=render_interval,
                use_threads=use_threads,
            )

        with Section("Inputs"):
            with solara.Column(
                style={
                    "opacity": "0.55" if locked else "1",
                    "transition": "opacity 0.2s ease",
                }
            ):
                with solara.Column(style={"margin-bottom": "10px"}):
                    with solara.Details(summary="Port", expand=True):
                        solara.Select(
                            label="Area map",
                            values=maps,
                            value=selected_map.value,
                            on_value=on_map_change,
                            disabled=locked,
                        )
                        solara.Select(
                            label="Port configuration",
                            values=configs,
                            value=(
                                selected_config.value
                                if selected_config.value in configs
                                else None
                            ),
                            on_value=selected_config.set,
                            disabled=locked,
                        )
                        solara.Select(
                            label="Port type",
                            values=list(PORT_TYPE_LABELS.values()),
                            value=PORT_TYPE_LABELS[selected_port_type.value],
                            on_value=on_port_type_change,
                            disabled=locked,
                        )
                        solara.Button(
                            "Load map / configuration",
                            on_click=load_selected,
                            disabled=locked,
                        )
                        if port_message.value:
                            solara.Markdown(f"_{port_message.value}_")

                with solara.Column(style={"margin-bottom": "10px"}):
                    with solara.Details(summary="Price", expand=True):
                        solara.InputFloat(
                            label="Fish price",
                            value=fish_price.value,
                            on_value=set_fish_price,
                            suffix=" €/unit",
                            disabled=locked,
                        )
                        solara.InputFloat(
                            label="Fuel price",
                            value=fuel_price.value,
                            on_value=set_fuel_price,
                            suffix=" €/unit",
                            disabled=locked,
                        )
                        solara.InputInt(
                            label="Fuel station cost",
                            value=fuel_station_cost.value,
                            on_value=set_fuel_station_cost,
                            suffix=" €",
                            disabled=locked,
                        )
                        solara.InputInt(
                            label="Deposit station cost",
                            value=deposit_station_cost.value,
                            on_value=set_deposit_station_cost,
                            suffix=" €",
                            disabled=locked,
                        )
                        solara.InputInt(
                            label="Artificial land cost",
                            value=artificial_land_cost.value,
                            on_value=set_artificial_land_cost,
                            suffix=" €",
                            disabled=locked,
                        )

                with solara.Details(summary="Speed", expand=True):
                    solara.Markdown(
                        "Fraction of a boat's capacity handled per service step."
                    )
                    solara.SliderFloat(
                        label="Fish unload speed",
                        value=fish_unload_factor.value,
                        on_value=set_fish_unload_factor,
                        min=0.01,
                        max=1.0,
                        step=0.01,
                        disabled=locked,
                    )
                    solara.SliderFloat(
                        label="Fuel refill speed",
                        value=fuel_refill_factor.value,
                        on_value=set_fuel_refill_factor,
                        min=0.01,
                        max=1.0,
                        step=0.01,
                        disabled=locked,
                    )

        with Section("Outputs"):
            with solara.Details(summary="Estimations", expand=True):
                estimates_component(model.value)

        completion_report_component(
            model.value,
            model_parameters.value["scenario"],
        )

    # Map area: map on the left, time and revenue curve on the right.
    with solara.Row(
        style={
            "width": "100%",
            "alignItems": "flex-start",
            "flexWrap": "nowrap",
        }
    ):
        with solara.Column(style={"flex": "1", "minWidth": "0"}):
            space_component(
                model.value,
                selected_station.value,
                selected_station.set,
            )
        with solara.Column(
            style={
                "width": "300px",
                "flexShrink": "0",
                "padding": "8px",
            }
        ):
            time_component(model.value)
            station_panel_component(model.value, selected_station.value)
            solara.Markdown("#### Revenue per 30 min")
            revenue_curve_component(model.value)


page = Page