import json
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from analyze_cell_data import (
    diagnose,
    load_export,
    load_inputs,
    DEFAULT_OCV_CURVE,
    endpoint_visits,
    plot_endpoint_cycles,
)


class CellDataAnalysisTests(unittest.TestCase):
    def write_export(self, path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "device": {
                        "id": "AA:BB:CC:DD:EE:FF",
                        "name": "Test battery",
                        "family": "b2500",
                    },
                    "samples": [
                        {
                            "timestamp": "2026-01-01T10:00:00Z",
                            "inputPowerWatts": 75,
                            "storedEnergyWh": 250,
                            "socPercent": 11,
                            "temperaturesC": [24, 25],
                            "cellVoltagesMv": [3325, 3326, 3260],
                        },
                        {
                            "timestamp": "2026-01-01T10:01:00Z",
                            "inputPowerWatts": 80,
                            "storedEnergyWh": 260,
                            "socPercent": 12,
                            "temperaturesC": [24.5, 25],
                            "cellVoltagesMv": [3324, 3325, 3262],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

    def test_loads_and_diagnoses_a_persistently_low_cell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "export.json"
            self.write_export(path)

            data = load_export(path)
            report = diagnose(data, DEFAULT_OCV_CURVE)

        self.assertEqual(report["cellCount"], 3)
        self.assertEqual(report["mostConsistentlyLowCell"]["cell"], 3)
        self.assertEqual(
            report["mostConsistentlyLowCell"]["lowestInSamples"], 2
        )
        self.assertEqual(report["spread"]["maximumMv"], 66)
        self.assertTrue(report["socCoverageWarning"])
        self.assertEqual(report["temperature"]["minimumC"], 24)
        self.assertEqual(report["temperature"]["maximumC"], 25)

    def test_merges_multiple_exports_and_deduplicates_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_export(root / "one.json")
            self.write_export(root / "two.json")

            data = load_inputs([root])

        self.assertEqual(len(data), 1)
        self.assertEqual(len(data[0].samples), 2)

    def test_endpoint_visit_survives_logging_gaps_until_soc_leaves_band(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "export.json"
            self.write_export(path)
            data = load_export(path)
            samples = (
                data.samples[0],
                replace(
                    data.samples[1],
                    timestamp=data.samples[0].timestamp + timedelta(hours=1),
                ),
            )
            data = replace(data, samples=samples)

            visits = endpoint_visits(data.samples, endpoint=11, tolerance=1)

        self.assertEqual(len(visits), 1)
        self.assertEqual(len(visits[0].samples), 2)

    def test_endpoint_plot_handles_dataset_without_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "export.json"
            self.write_export(path)
            data = load_export(path)
            report = diagnose(data, DEFAULT_OCV_CURVE)
            output = root / "endpoint.png"

            plot_endpoint_cycles(data, report, output)

            self.assertTrue(output.exists())


if __name__ == "__main__":
    unittest.main()
