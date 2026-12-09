# Port simulation

## Layout

- `data/maps/` — area maps (`0` water, `1` earth, `2` entry/exit).
- `data/ports/` — port configurations (`0` empty, `5` artificial land,
  `6` deposit, `7` fuel). Files are named `<map_name>_<port_config_name>.json`
  and each configuration references its map.
- `commands/` — launcher scripts.
- `src/main.py` — the simulation dashboard.
- `src/port_editor_tk.py` — the desktop port-configuration editor.

At start-up the model fuses the selected area map with the selected port
configuration, then builds the terrain grid.

## Fish unloading times

Each boat samples an unloading target duration when it first reaches a deposit:
15–35 minutes for size 1, 45–120 minutes for size 2, and 5–10 hours for size 3.
At the default unload-speed setting (0.04), the expected duration is within
that range; agitation can make the actual time vary. The sidebar slider scales
these targets relative to the default.

## Port arrivals

Arrival profiles are stored in each area map's `arrival_profile` object. When
you load the selected map and port configuration, the model automatically reads
that port's daily vessel ranges and arrival timing. Profiles may define peak
windows and hourly-rate ranges separately for each vessel size; these rates
weight the arrival-time distribution (they are not strict hourly caps), while
the daily count is sampled from the configured range. The simulation sidebar
shows the loaded profile; there is no separate vessel-frequency selector.

The simulator samples each vessel class's daily count within the selected
port's range and randomizes arrival times around that class's landing peaks.
The simulation day runs from 00:00 to 00:00 (24 hours). Per-port ranges are
scenario estimates, not official daily vessel counts. Arrivals wait if the
entrance is temporarily blocked.

The `port_en_bessin` map is a 20×20 schematic based on the harbor layout shown
in [OpenStreetMap](https://www.openstreetmap.org/#map=16/49.3455/-0.7553);
© OpenStreetMap contributors, ODbL. Its two fish-landing zones and one fuel
point are modeling assumptions, not a claim about the official number or exact
location of port facilities. Its class-specific arrival ranges and time
windows come from the user-provided table.

The existing Matosinhos map is resized to 40×40 while retaining its port
configuration (six fish-deposit points and four fuel points). Its arrival
ranges and size-specific peak windows use the user-provided table. The
size-3 off-peak range of 0–1 arrivals per four hours is used as a low timing
weight outside the peak windows, not as a guaranteed quota.

The `vigo_fishing_port` map models the O Berbés fishing harbour at 70×70.
The [Port Authority of Vigo](https://www.apvigo.es/en/paginas/presentacion_puerto_pesquero)
describes four basins and four quays. The shoreline is rasterized from
OpenStreetMap coastline data within the map bounds, and mapped piers are
included as built land. See the [OpenStreetMap view](https://www.openstreetmap.org/#map=15/42.237/-8.733)
and [OSM map data](https://api.openstreetmap.org/api/0.6/map?bbox=-8.741,42.234,-8.725,42.246);
© OpenStreetMap contributors, ODbL. The four fish-deposit cells are schematic
service areas, not surveyed facility coordinates. The two fuel points are
simulation assumptions, not an official facility count or exact survey.
Vessel counts and time windows come from the user-provided table.

## Run

Double-click `commands\start.bat` to launch the simulation, or
`commands\editor.bat` to edit a port configuration.

Or from the project root:

```bat
solara run src\main.py
python src\port_editor_tk.py
```
