import random
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from main import build_model  # noqa: E402
from reporting import revenue_time_ticks  # noqa: E402
from model.arrival_profiles import (  # noqa: E402
    HOURLY_ARRIVAL_WEIGHTS,
    PORT_DAILY_ARRIVALS,
    build_daily_arrival_schedule,
)
from model.entities.boat import Boat  # noqa: E402
from model.map_io import load_map  # noqa: E402
from model.scenario import (  # noqa: E402
    DEFAULT_FISH_UNLOAD_DURATION_MINUTES_BY_SIZE,
    Scenario,
)


class ArrivalProfileTests(unittest.TestCase):
    def test_new_simulation_starts_without_a_boat(self):
        world = build_model(Scenario(seed=42))

        self.assertEqual(world.boats, [])
        self.assertEqual(world.boats_spawned, 0)

    def test_map_selects_its_arrival_profile_automatically(self):
        matosinhos = build_model(Scenario(map_name="matosinhos", seed=42))
        vigo = build_model(
            Scenario(
                map_name="vigo_fishing_port",
                port_config_name="default",
                seed=42,
            )
        )

        self.assertEqual(
            matosinhos.daily_arrival_ranges,
            {1: (32, 45), 2: (14, 20), 3: (4, 6)},
        )
        self.assertEqual(
            vigo.daily_arrival_ranges,
            {1: (55, 75), 2: (28, 40), 3: (10, 16)},
        )
        self.assertNotEqual(
            matosinhos.port_type_label,
            vigo.port_type_label,
        )

    def test_unloading_duration_matches_each_boat_size_range(self):
        for size, (minimum, maximum) in (
            DEFAULT_FISH_UNLOAD_DURATION_MINUTES_BY_SIZE.items()
        ):
            with self.subTest(size=size):
                world = build_model(
                    Scenario(
                        map_name="vigo_fishing_port",
                        port_config_name="default",
                        fish_amount=50,
                        fish_standard_deviation=0,
                        seed=100 + size,
                    )
                )
                boat = Boat(
                    size=size,
                    name=f"Size {size}",
                    speed=1,
                    capacity=50,
                    fish=50,
                    model=world,
                )
                position = world.deposit_access_positions[0]
                world.grid.place_agent(boat, position)

                max_steps = maximum * world.STEPS_PER_HOUR // 60 + 2
                for elapsed_steps in range(1, max_steps + 1):
                    world.service_boat(boat)
                    if boat.fish == 0:
                        break

                self.assertEqual(boat.fish, 0)
                self.assertGreaterEqual(
                    boat.unload_duration_minutes, minimum
                )
                self.assertLessEqual(
                    boat.unload_duration_minutes, maximum
                )
                elapsed_minutes = (
                    elapsed_steps * 60 / world.STEPS_PER_HOUR
                )
                self.assertGreaterEqual(elapsed_minutes, minimum)
                self.assertLessEqual(
                    elapsed_minutes,
                    maximum + 60 / world.STEPS_PER_HOUR,
                )

    def test_matosinhos_map_and_timing_match_the_table(self):
        area = load_map("matosinhos")
        world = build_model(Scenario(map_name="matosinhos", seed=42))

        self.assertEqual((area["width"], area["height"]), (40, 40))
        self.assertTrue(all(len(row) == 40 for row in area["tiles"]))
        self.assertEqual(world.deposit_station_count, 6)
        self.assertEqual(world.fuel_station_count, 4)
        self.assertTrue(world.deposit_stations)
        self.assertTrue(world.fuel_access_positions)
        self.assertEqual(
            world.daily_arrival_ranges,
            {1: (32, 45), 2: (14, 20), 3: (4, 6)},
        )
        counts = Counter(
            size
            for arrivals in world._arrival_schedule.values()
            for size in arrivals
        )
        for size, (minimum, maximum) in world.daily_arrival_ranges.items():
            self.assertGreaterEqual(counts[size], minimum)
            self.assertLessEqual(counts[size], maximum)

        weights = world.minute_arrival_weights_by_size
        self.assertEqual(weights[1][3 * 60 + 29], 1.5)
        self.assertEqual(weights[1][3 * 60 + 30], 5)
        self.assertEqual(weights[1][7 * 60 + 30], 1.5)
        self.assertEqual(weights[1][15 * 60 + 30], 5)
        self.assertEqual(weights[1][18 * 60], 1.5)
        self.assertEqual(weights[2][2 * 60 + 30], 2.5)
        self.assertEqual(weights[2][6 * 60 + 30], 0.5)
        self.assertEqual(weights[2][17 * 60], 2.5)
        self.assertEqual(weights[2][19 * 60 + 30], 0.5)
        self.assertEqual(weights[3][1 * 60 + 30], 1)
        self.assertEqual(weights[3][5 * 60], 0.125)
        self.assertEqual(weights[3][20 * 60 + 30], 1)
        self.assertEqual(weights[3][23 * 60], 0.125)

    def test_vigo_map_shape_and_arrival_profile_match_the_table(self):
        area = load_map("vigo_fishing_port")
        world = build_model(
            Scenario(
                map_name="vigo_fishing_port",
                port_config_name="default",
                seed=42,
            )
        )

        self.assertEqual((area["width"], area["height"]), (70, 70))
        self.assertTrue(all(len(row) == 70 for row in area["tiles"]))
        coastline_transitions = sum(
            sum(left != right for left, right in zip(row, row[1:]))
            for row in area["tiles"]
        )
        self.assertGreater(coastline_transitions, 70)
        self.assertEqual(world.deposit_station_count, 4)
        self.assertEqual(world.fuel_station_count, 2)
        self.assertTrue(world.deposit_access_positions)
        self.assertTrue(world.fuel_access_positions)
        self.assertEqual(
            world.daily_arrival_ranges,
            {1: (55, 75), 2: (28, 40), 3: (10, 16)},
        )

        counts = Counter(
            size
            for arrivals in world._arrival_schedule.values()
            for size in arrivals
        )
        for size, (minimum, maximum) in world.daily_arrival_ranges.items():
            self.assertGreaterEqual(counts[size], minimum)
            self.assertLessEqual(counts[size], maximum)

        weights = world.minute_arrival_weights_by_size
        self.assertEqual(weights[1][3 * 60], 7.5)
        self.assertEqual(weights[1][7 * 60], 2)
        self.assertEqual(weights[1][15 * 60 + 30], 7.5)
        self.assertEqual(weights[1][18 * 60 + 30], 2)
        self.assertEqual(weights[2][30], 4)
        self.assertEqual(weights[2][5 * 60 + 30], 1)
        self.assertEqual(weights[2][17 * 60], 4)
        self.assertEqual(weights[2][20 * 60], 1)
        self.assertEqual(weights[3][22 * 60], 1.5)
        self.assertEqual(weights[3][4 * 60 + 59], 1.5)
        self.assertEqual(weights[3][5 * 60], 0.25)
        self.assertEqual(weights[3][18 * 60], 1.5)
        self.assertEqual(weights[3][20 * 60], 0.25)

    def test_port_en_bessin_map_and_arrivals_match_the_table(self):
        area = load_map("port_en_bessin")
        world = build_model(
            Scenario(map_name="port_en_bessin", seed=42)
        )

        self.assertEqual((area["width"], area["height"]), (20, 20))
        self.assertEqual(len(area["tiles"]), 20)
        self.assertTrue(all(len(row) == 20 for row in area["tiles"]))
        self.assertEqual(world.deposit_station_count, 2)
        self.assertEqual(world.fuel_station_count, 1)

        counts = Counter(
            size
            for arrivals in world._arrival_schedule.values()
            for size in arrivals
        )
        self.assertEqual(set(world.daily_arrival_ranges), {1, 2, 3})
        for size, (minimum, maximum) in world.daily_arrival_ranges.items():
            self.assertGreaterEqual(counts[size], minimum)
            self.assertLessEqual(counts[size], maximum)

        allowed_windows = {
            2: ((180, 390), (1050, 1170)),
            3: ((180, 330), (1260, 1410)),
        }
        for step, arrivals in world._arrival_schedule.items():
            minute_of_day = step * 60 // world.STEPS_PER_HOUR
            for size in arrivals:
                if size in allowed_windows:
                    self.assertTrue(
                        any(
                            start <= minute_of_day < end
                            for start, end in allowed_windows[size]
                        ),
                        f"Boat size {size} scheduled outside its peak windows",
                    )

        size_weights = world.minute_arrival_weights_by_size
        self.assertIsNotNone(size_weights)
        self.assertEqual(size_weights[1][0], 0.5)
        self.assertEqual(size_weights[1][4 * 60], 2.5)
        self.assertEqual(size_weights[1][7 * 60 + 29], 2.5)
        self.assertEqual(size_weights[1][7 * 60 + 30], 0.5)
        self.assertEqual(size_weights[2][0], 0)
        self.assertEqual(size_weights[2][3 * 60], 1.5)
        self.assertEqual(size_weights[2][6 * 60 + 29], 1.5)
        self.assertEqual(size_weights[2][6 * 60 + 30], 0)
        self.assertEqual(size_weights[3][23 * 60 + 29], 1)
        self.assertEqual(size_weights[3][23 * 60 + 30], 0)

    def test_daily_counts_follow_selected_port_ranges(self):
        for port_type, expected_ranges in PORT_DAILY_ARRIVALS.items():
            with self.subTest(port_type=port_type):
                schedule = build_daily_arrival_schedule(
                    port_type,
                    random.Random(42),
                    steps_per_hour=300,
                    simulation_start_hour=0,
                    simulation_end_hour=24,
                )
                counts = Counter(
                    size
                    for arrivals in schedule.values()
                    for size in arrivals
                )

                for size, (minimum, maximum) in expected_ranges.items():
                    self.assertGreaterEqual(counts[size], minimum)
                    self.assertLessEqual(counts[size], maximum)

    def test_arrivals_cluster_around_the_two_daily_peaks(self):
        arrivals_by_hour = [0] * 24
        for seed in range(250):
            schedule = build_daily_arrival_schedule(
                "regional",
                random.Random(seed),
                steps_per_hour=300,
                simulation_start_hour=0,
                simulation_end_hour=24,
            )
            for step, arrivals in schedule.items():
                hour = step // 300
                arrivals_by_hour[hour] += len(arrivals)

        total = sum(arrivals_by_hour)
        peak_hours = {6, 7, 8, 9, 14, 15, 16, 17, 18}
        peak_arrivals = sum(
            arrivals_by_hour[hour] for hour in peak_hours
        )
        self.assertGreater(peak_arrivals / total, 0.5)
        self.assertEqual(len(HOURLY_ARRIVAL_WEIGHTS), 24)
        self.assertGreater(sum(arrivals_by_hour[:6]), 0)
        self.assertGreater(sum(arrivals_by_hour[21:]), 0)

    def test_simulation_clock_uses_operating_window(self):
        world = build_model(Scenario(seed=42))

        self.assertEqual(world.simulation_time, "12:00am")
        world.steps = world.STEPS_PER_HOUR
        self.assertEqual(world.simulation_time, "1:00am")
        world.steps = world.MAX_STEPS
        self.assertEqual(world.simulation_time, "12:00am")
        self.assertEqual(world.SIMULATION_HOURS, 24)

    def test_revenue_axis_uses_clock_times(self):
        ticks, labels = revenue_time_ticks(0, 24)

        self.assertEqual(ticks, list(range(0, 25, 4)))
        self.assertEqual(
            labels,
            [
                "00:00",
                "04:00",
                "08:00",
                "12:00",
                "16:00",
                "20:00",
                "00:00",
            ],
        )

    def test_deposit_stations_credit_their_statistics(self):
        world = build_model(Scenario(seed=42))
        for _ in range(2100):
            world.step()

        deposit_revenue = sum(
            record.revenue
            for record in world.station_records("deposit")
        )
        self.assertGreater(deposit_revenue, 0)
        self.assertAlmostEqual(
            deposit_revenue,
            world.deposit_revenue,
        )
        station_intervals = sum(
            sum(record.revenue_per_interval)
            for record in world.station_stats
        )
        self.assertAlmostEqual(station_intervals, sum(world.revenue_per_interval))
        self.assertAlmostEqual(
            sum(world.revenue_per_interval),
            world.total_revenue,
        )


if __name__ == "__main__":
    unittest.main()
