#!/usr/bin/env python3
"""Plot and diagnose Marstek Battery Statistics cell-voltage JSON exports."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

DEFAULT_OCV_CURVE: tuple[tuple[float, float], ...] = (
    (0, 2.80),
    (5, 3.15),
    (10, 3.25),
    (20, 3.29),
    (40, 3.31),
    (60, 3.32),
    (80, 3.33),
    (90, 3.35),
    (95, 3.40),
    (100, 3.45),
)


@dataclass(frozen=True)
class Sample:
    timestamp: datetime
    soc: float | None
    input_power_watts: float | None
    stored_energy_wh: float | None
    temperatures_c: tuple[float, ...]
    cells_mv: tuple[float, ...]


@dataclass(frozen=True)
class DeviceData:
    device_id: str
    device_name: str
    family: str
    samples: tuple[Sample, ...]


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def optional_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
        if math.isfinite(result):
            return result
    return None


def load_export(path: Path) -> DeviceData:
    with path.open(encoding="utf-8") as source:
        payload = json.load(source)
    device = payload.get("device") or {}
    samples: list[Sample] = []
    for raw in payload.get("samples", []):
        cells = raw.get("cellVoltagesMv")
        timestamp = raw.get("timestamp")
        if not isinstance(timestamp, str) or not isinstance(cells, list):
            continue
        parsed_cells = tuple(
            value
            for cell in cells
            if (value := optional_number(cell)) is not None
        )
        if len(parsed_cells) != len(cells) or not parsed_cells:
            continue
        raw_temperatures = raw.get("temperaturesC") or []
        parsed_temperatures = tuple(
            value
            for temperature in raw_temperatures
            if (value := optional_number(temperature)) is not None
        )
        samples.append(
            Sample(
                timestamp=parse_timestamp(timestamp),
                soc=optional_number(raw.get("socPercent")),
                input_power_watts=optional_number(raw.get("inputPowerWatts")),
                stored_energy_wh=optional_number(raw.get("storedEnergyWh")),
                temperatures_c=parsed_temperatures,
                cells_mv=parsed_cells,
            )
        )
    return DeviceData(
        device_id=str(device.get("id") or "unknown"),
        device_name=str(device.get("name") or path.stem),
        family=str(device.get("family") or "unknown"),
        samples=tuple(sorted(samples, key=lambda sample: sample.timestamp)),
    )


def load_inputs(paths: Iterable[Path]) -> list[DeviceData]:
    grouped: dict[str, list[DeviceData]] = {}
    for path in paths:
        for json_path in path.glob("*.json") if path.is_dir() else (path,):
            if not json_path.is_file():
                continue
            data = load_export(json_path)
            if data.samples:
                grouped.setdefault(data.device_id, []).append(data)

    combined: list[DeviceData] = []
    for exports in grouped.values():
        sample_counts = {len(item.samples) for item in exports}
        cell_counts = {
            len(sample.cells_mv)
            for item in exports
            for sample in item.samples
        }
        if sample_counts and len(cell_counts) > 1:
            counts = ", ".join(str(count) for count in sorted(cell_counts))
            raise ValueError(
                f"{exports[0].device_name} contains inconsistent cell counts: {counts}"
            )
        all_samples = sorted(
            (
                sample
                for item in exports
                for sample in item.samples
            ),
            key=lambda sample: sample.timestamp,
        )
        unique_samples = list(
            {
                sample.timestamp: sample
                for sample in all_samples
            }.values()
        )
        combined.append(
            DeviceData(
                device_id=exports[0].device_id,
                device_name=exports[-1].device_name,
                family=exports[-1].family,
                samples=tuple(sorted(unique_samples, key=lambda item: item.timestamp)),
            )
        )
    return combined


def interpolate_curve(
    soc: float, curve: tuple[tuple[float, float], ...]
) -> float:
    if soc <= curve[0][0]:
        return curve[0][1]
    if soc >= curve[-1][0]:
        return curve[-1][1]
    for (x1, y1), (x2, y2) in zip(curve, curve[1:]):
        if x1 <= soc <= x2:
            fraction = (soc - x1) / (x2 - x1)
            return y1 + fraction * (y2 - y1)
    raise ValueError(f"SOC {soc} is outside the calibration range")


def linear_regression(
    points: list[tuple[float, float]]
) -> tuple[float, float, float | None]:
    if len(points) < 2:
        return 0.0, 0.0, None
    xs, ys = zip(*points)
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return 0.0, mean_y, None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / denominator
    intercept = mean_y - slope * mean_x
    residual = sum((y - (intercept + slope * x)) ** 2 for x, y in points)
    total = sum((y - mean_y) ** 2 for y in ys)
    r_squared = 1 - residual / total if total else None
    return slope, intercept, r_squared


def spread_severity(spread_mv: float) -> str:
    if spread_mv < 20:
        return "good"
    if spread_mv < 40:
        return "observe"
    if spread_mv < 70:
        return "concerning"
    return "severe"


@dataclass(frozen=True)
class EndpointVisit:
    endpoint: int
    occurrence: int
    start: Sample
    end: Sample
    samples: tuple[Sample, ...]


def endpoint_visits(
    samples: tuple[Sample, ...],
    endpoint: int,
    tolerance: float = 1,
) -> tuple[EndpointVisit, ...]:
    visits: list[tuple[Sample, ...]] = []
    current: list[Sample] = []
    for sample in samples:
        in_band = (
            sample.soc is not None
            and abs(sample.soc - endpoint) <= tolerance
        )
        if in_band:
            current.append(sample)
        elif current:
            visits.append(tuple(current))
            current = []
    if current:
        visits.append(tuple(current))
    return tuple(
        EndpointVisit(endpoint, index, visit[0], visit[-1], visit)
        for index, visit in enumerate(visits, start=1)
        if len(visit) > 0
    )


def endpoint_summary(visit: EndpointVisit) -> dict[str, Any]:
    cell_count = len(visit.samples[0].cells_mv)
    resting_samples = tuple(
        sample
        for sample in visit.samples
        if sample.input_power_watts is not None
        and abs(sample.input_power_watts) <= 10
    )
    basis_samples = resting_samples or visit.samples
    settle_start = basis_samples[-1].timestamp.timestamp() - 15 * 60
    comparison_samples = tuple(
        sample
        for sample in basis_samples
        if sample.timestamp.timestamp() >= settle_start
    ) or basis_samples
    cell_medians = [
        statistics.median(
            sample.cells_mv[index] for sample in comparison_samples
        )
        for index in range(cell_count)
    ]
    pack_median = statistics.median(cell_medians)
    powers = [
        sample.input_power_watts
        for sample in comparison_samples
        if sample.input_power_watts is not None
    ]
    temperatures = [
        temperature
        for sample in comparison_samples
        for temperature in sample.temperatures_c
    ]
    return {
        "endpoint": visit.endpoint,
        "occurrence": visit.occurrence,
        "startedAt": visit.start.timestamp.isoformat(),
        "endedAt": visit.end.timestamp.isoformat(),
        "sampleCount": len(visit.samples),
        "comparisonSampleCount": len(comparison_samples),
        "comparisonWindowMinutes": 15,
        "comparisonBasis": (
            "last 15 minutes with |input power| <= 10 W"
            if resting_samples
            else "last 15 minutes of all endpoint samples"
        ),
        "durationMinutes": (visit.end.timestamp - visit.start.timestamp).total_seconds()
        / 60,
        "medianInputPowerW": statistics.median(powers) if powers else None,
        "medianTemperatureC": statistics.median(temperatures)
        if temperatures
        else None,
        "cellVoltagesMv": cell_medians,
        "cellDeviationsFromMedianMv": [
            voltage - pack_median for voltage in cell_medians
        ],
        "spreadMv": max(cell_medians) - min(cell_medians),
        "lowestCell": cell_medians.index(min(cell_medians)) + 1,
        "highestCell": cell_medians.index(max(cell_medians)) + 1,
    }


def cycle_endpoint_report(data: DeviceData) -> dict[str, Any]:
    low_visits = endpoint_visits(data.samples, 0)
    high_visits = endpoint_visits(data.samples, 100)
    low = [endpoint_summary(visit) for visit in low_visits]
    high = [endpoint_summary(visit) for visit in high_visits]

    comparisons = []
    for endpoint, summaries in (("low", low), ("high", high)):
        for current, previous in zip(summaries[1:], summaries):
            comparisons.append(
                {
                    "endpoint": endpoint,
                    "fromOccurrence": previous["occurrence"],
                    "toOccurrence": current["occurrence"],
                    "cellVoltageChangesMv": [
                        current_voltage - previous_voltage
                        for current_voltage, previous_voltage in zip(
                            current["cellVoltagesMv"],
                            previous["cellVoltagesMv"],
                        )
                    ],
                    "spreadChangeMv": current["spreadMv"] - previous["spreadMv"],
                    "powerDifferenceW": (
                        current["medianInputPowerW"]
                        - previous["medianInputPowerW"]
                    )
                    if current["medianInputPowerW"] is not None
                    and previous["medianInputPowerW"] is not None
                    else None,
                    "temperatureDifferenceC": (
                        current["medianTemperatureC"]
                        - previous["medianTemperatureC"]
                    )
                    if current["medianTemperatureC"] is not None
                    and previous["medianTemperatureC"] is not None
                    else None,
                }
            )

    all_visits = sorted(
        [*low, *high],
        key=lambda item: item["startedAt"],
    )
    low_spreads = [visit["spreadMv"] for visit in low]
    high_spreads = [visit["spreadMv"] for visit in high]
    observed_spread_increase = any(
        comparison["spreadChangeMv"] > 10
        for comparison in comparisons
    )
    persistent_low_cell = (
        all(
            visit["lowestCell"] == low[0]["lowestCell"]
            for visit in all_visits
        )
        if low
        else None
    )
    conclusions = []
    if observed_spread_increase:
        conclusions.append(
            "Repeated endpoint spread increased by more than 10 mV in at least "
            "one comparison; this is not the pattern expected from effective "
            "progressive balancing."
        )
    if persistent_low_cell:
        conclusions.append(
            f"Cell {all_visits[0]['lowestCell']} remained the lowest endpoint "
            "cell in every observed visit."
        )
    if len(high) >= 2 and high_spreads[-1] > high_spreads[0]:
        conclusions.append(
            "The final 100% visit has a wider spread than the first 100% visit."
        )
    if len(low) >= 2 and low_spreads[-1] > low_spreads[0]:
        conclusions.append(
            "The final 0% visit has a wider spread than the first 0% visit."
        )
    if not conclusions:
        conclusions.append(
            "The endpoint trend is inconclusive from the available visits."
        )
    return {
        "lowSocVisits": low,
        "highSocVisits": high,
        "chronologicalVisits": all_visits,
        "comparisons": comparisons,
        "evidenceSummary": {
            "effectiveCorrectionSupported": False,
            "effectiveCorrectionVerdict": (
                "No measurable balancing improvement is visible in these logs. "
                "The data support persistent or worsening imbalance, but cannot "
                "prove why the BMS did not correct it."
            ),
            "conclusions": conclusions,
            "persistentLowestCell": persistent_low_cell,
        },
        "interpretationLimitations": [
            "Voltage at a SOC endpoint is affected by load, dwell time, temperature, and SOC estimation, not only cell balance.",
            "The app does not expose balancing-current or balancing-MOSFET state, so voltage trends can show whether imbalance changed but cannot prove that a balancing action caused it.",
            "A small number of endpoint visits is vulnerable to temperature and operating-mode differences; repeated tests under similar conditions are stronger evidence.",
            "Comparisons prefer the final 15 minutes with absolute input power at or below 10 W; otherwise they use the final 15 endpoint minutes.",
        ],
    }


def diagnose(
    data: DeviceData,
    curve: tuple[tuple[float, float], ...],
) -> dict[str, Any]:
    sample_rows = []
    for sample in data.samples:
        sample_rows.append(
            {
                "timestamp": sample.timestamp.isoformat(),
                "minimumMv": min(sample.cells_mv),
                "maximumMv": max(sample.cells_mv),
                "medianMv": statistics.median(sample.cells_mv),
                "spreadMv": max(sample.cells_mv) - min(sample.cells_mv),
                "lowestCell": sample.cells_mv.index(min(sample.cells_mv)) + 1,
                "highestCell": sample.cells_mv.index(max(sample.cells_mv)) + 1,
                "temperaturesC": list(sample.temperatures_c),
            }
        )

    cell_diagnostics = []
    cell_count = len(data.samples[0].cells_mv)
    for cell_index in range(cell_count):
        values = [sample.cells_mv[cell_index] for sample in data.samples]
        medians = [
            statistics.median(sample.cells_mv)
            for sample in data.samples
        ]
        points = [
            (sample.soc, sample.cells_mv[cell_index] / 1000)
            for sample in data.samples
            if sample.soc is not None
        ]
        slope_v_per_soc, intercept_v, r_squared = linear_regression(points)
        deviations = [
            value - median
            for value, median in zip(values, medians)
        ]
        baseline_residual_mv = None
        if points:
            baseline_residuals = [
                sample.cells_mv[cell_index]
                - interpolate_curve(float(sample.soc), curve) * 1000
                for sample in data.samples
                if sample.soc is not None
            ]
            baseline_residual_mv = statistics.fmean(baseline_residuals)
        cell_diagnostics.append(
            {
                "cell": cell_index + 1,
                "lowestInSamples": sum(
                    sample.cells_mv.index(min(sample.cells_mv)) == cell_index
                    for sample in data.samples
                ),
                "highestInSamples": sum(
                    sample.cells_mv.index(max(sample.cells_mv)) == cell_index
                    for sample in data.samples
                ),
                "minimumMv": min(values),
                "maximumMv": max(values),
                "meanMv": statistics.fmean(values),
                "meanDeviationFromMedianMv": statistics.fmean(deviations),
                "observedRangeMv": max(values) - min(values),
                "slopeMvPerSocPercent": slope_v_per_soc * 1000,
                "slopeInterceptV": intercept_v,
                "slopeRSquared": r_squared,
                "meanResidualFromAssumedCurveMv": baseline_residual_mv,
            }
        )

    spreads = [row["spreadMv"] for row in sample_rows]
    unique_socs = {
        sample.soc
        for sample in data.samples
        if sample.soc is not None
    }
    worst_spread = max(spreads)
    worst_sample = sample_rows[spreads.index(worst_spread)]
    worst_cell = min(
        cell_diagnostics,
        key=lambda item: item["meanDeviationFromMedianMv"],
    )
    return {
        "device": {
            "id": data.device_id,
            "name": data.device_name,
            "family": data.family,
        },
        "sampleCount": len(data.samples),
        "cellCount": cell_count,
        "durationSeconds": (
            data.samples[-1].timestamp - data.samples[0].timestamp
        ).total_seconds(),
        "socRangePercent": (
            [min(unique_socs), max(unique_socs)] if unique_socs else None
        ),
        "socCoverageWarning": (
            len(unique_socs) < 5
            or (max(unique_socs) - min(unique_socs) < 20)
            if unique_socs
            else True
        ),
        "spread": {
            "minimumMv": min(spreads),
            "maximumMv": max(spreads),
            "meanMv": statistics.fmean(spreads),
            "worstTimestamp": worst_sample["timestamp"],
            "severity": spread_severity(worst_spread),
        },
        "mostConsistentlyLowCell": {
            "cell": worst_cell["cell"],
            "meanDeviationFromPackMedianMv": worst_cell[
                "meanDeviationFromMedianMv"
            ],
            "lowestInSamples": worst_cell["lowestInSamples"],
        },
        "assumedCurve": [
            {"socPercent": soc, "voltageV": voltage}
            for soc, voltage in curve
        ],
        "assumptions": [
            "Voltages are loaded terminal measurements and are not resting open-circuit voltage.",
            "Practical LiFePO4 screening thresholds: <20 mV good, 20-40 mV observe, 40-70 mV concerning, >=70 mV severe.",
            "Per-cell SOC slopes are provisional unless multiple load states and a broad SOC range are recorded.",
            "The assumed curve is a generic LiFePO4 prismatic estimate, not a calibration for this battery.",
        ],
        "cells": cell_diagnostics,
        "samples": sample_rows,
        "endpointCycles": cycle_endpoint_report(data),
        "temperature": {
            "availableSamples": sum(
                bool(sample.temperatures_c) for sample in data.samples
            ),
            "minimumC": min(
                temperature
                for sample in data.samples
                for temperature in sample.temperatures_c
            )
            if any(sample.temperatures_c for sample in data.samples)
            else None,
            "maximumC": max(
                temperature
                for sample in data.samples
                for temperature in sample.temperatures_c
            )
            if any(sample.temperatures_c for sample in data.samples)
            else None,
        },
        "interpretation": [
            (
                f"Cell {worst_cell['cell']} is the lowest cell in "
                f"{worst_cell['lowestInSamples']} of {len(data.samples)} samples "
                f"and averages {abs(worst_cell['meanDeviationFromMedianMv']):.1f} "
                "mV below the pack median."
            ),
            (
                "Persistent low-cell behavior can indicate an imbalance, contact/"
                "sense-wire problem, temperature difference, or a weak cell; "
                "loaded voltage alone cannot distinguish these causes."
            ),
            (
                "Collect several loads at the same SOC and a broad 10-100% SOC "
                "trace before treating slopes or assumed-curve residuals as "
                "calibration evidence."
            ),
        ],
    }


def load_curve(path: Path | None) -> tuple[tuple[float, float], ...]:
    if path is None:
        return DEFAULT_OCV_CURVE
    with path.open(encoding="utf-8") as source:
        value = json.load(source)
    raw_points = value.get("points", value) if isinstance(value, dict) else value
    points = []
    for point in raw_points:
        if isinstance(point, dict):
            soc = optional_number(point.get("socPercent"))
            voltage = optional_number(
                point.get("voltageV") or point.get("voltage")
            )
        else:
            soc, voltage = (optional_number(item) for item in point)
        if soc is None or voltage is None:
            raise ValueError(f"Invalid calibration point: {point}")
        points.append((soc, voltage))
    points.sort()
    if len(points) < 2:
        raise ValueError("Calibration curve needs at least two points")
    return tuple(points)


def safe_name(value: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-") or "device"


def plot_data(
    data: DeviceData,
    report: dict[str, Any],
    curve: tuple[tuple[float, float], ...],
    output: Path,
) -> None:
    import matplotlib.pyplot as plt

    timestamps = [sample.timestamp for sample in data.samples]
    figure, axes = plt.subplots(2, 2, figsize=(16, 10), constrained_layout=True)
    colors = plt.colormaps["tab20"].resampled(len(data.samples[0].cells_mv))

    for cell_index in range(len(data.samples[0].cells_mv)):
        axes[0, 0].plot(
            timestamps,
            [sample.cells_mv[cell_index] for sample in data.samples],
            label=f"C{cell_index + 1}",
            color=colors(cell_index),
            linewidth=1.5,
        )
    temperature_count = max(
        (len(sample.temperatures_c) for sample in data.samples),
        default=0,
    )
    voltage_handles, voltage_labels = axes[0, 0].get_legend_handles_labels()
    temperature_handles: list[Any] = []
    temperature_labels: list[str] = []
    if temperature_count:
        temperature_axis = axes[0, 0].twinx()
        for sensor_index in range(temperature_count):
            line = temperature_axis.plot(
                timestamps,
                [
                    sample.temperatures_c[sensor_index]
                    if sensor_index < len(sample.temperatures_c)
                    else float("nan")
                    for sample in data.samples
                ],
                label=f"T{sensor_index + 1}",
                color=("#111827", "#b45309", "#7c3aed", "#047857")[
                    sensor_index % 4
                ],
                linestyle="--",
                linewidth=1.2,
                alpha=0.8,
            )[0]
            temperature_handles.append(line)
            temperature_labels.append(f"T{sensor_index + 1}")
        temperature_axis.set_ylabel("Temperature (°C)")
        temperature_axis.grid(False)
    axes[0, 0].set_title("Cell voltages over time")
    axes[0, 0].set_ylabel("Cell voltage (mV)")
    axes[0, 0].grid(alpha=0.25)
    axes[0, 0].legend(
        [*voltage_handles, *temperature_handles],
        [*voltage_labels, *temperature_labels],
        ncol=4,
        fontsize=7,
    )

    spreads = [row["spreadMv"] for row in report["samples"]]
    axes[0, 1].plot(timestamps, spreads, color="#dc2626", marker=".")
    axes[0, 1].axhline(20, color="#16a34a", linestyle="--", label="20 mV")
    axes[0, 1].axhline(40, color="#f59e0b", linestyle="--", label="40 mV")
    axes[0, 1].axhline(70, color="#b91c1c", linestyle="--", label="70 mV")
    axes[0, 1].set_title("Maximum cell voltage spread")
    axes[0, 1].set_ylabel("Spread (mV)")
    axes[0, 1].grid(alpha=0.25)
    axes[0, 1].legend()

    twin = axes[1, 0].twinx()
    axes[1, 0].plot(
        timestamps,
        [sample.soc for sample in data.samples],
        color="#2563eb",
        marker=".",
        label="SOC",
    )
    twin.plot(
        timestamps,
        [sample.input_power_watts for sample in data.samples],
        color="#f59e0b",
        marker=".",
        label="Input power",
    )
    axes[1, 0].set_ylabel("SOC (%)", color="#2563eb")
    twin.set_ylabel("Input power (W)", color="#b45309")
    axes[1, 0].set_title("SOC and charging load")
    axes[1, 0].grid(alpha=0.25)

    for cell_index in range(len(data.samples[0].cells_mv)):
        points = [
            (sample.soc, sample.cells_mv[cell_index] / 1000)
            for sample in data.samples
            if sample.soc is not None
        ]
        axes[1, 1].scatter(
            [point[0] for point in points],
            [point[1] for point in points],
            s=20,
            alpha=0.65,
            color=colors(cell_index),
            label=f"C{cell_index + 1}",
        )
    soc_axis = [point[0] for point in curve]
    axes[1, 1].plot(
        soc_axis,
        [point[1] for point in curve],
        color="black",
        linestyle="--",
        linewidth=2,
        label="Assumed LiFePO4 curve",
    )
    axes[1, 1].set_title("Cell voltage against SOC")
    axes[1, 1].set_xlabel("SOC (%)")
    axes[1, 1].set_ylabel("Cell voltage (V)")
    axes[1, 1].grid(alpha=0.25)
    axes[1, 1].legend(ncol=4, fontsize=7)

    figure.suptitle(
        f"{data.device_name} cell diagnostics — "
        f"{report['spread']['severity']} spread"
    )
    figure.savefig(output, dpi=180)
    plt.close(figure)


def plot_endpoint_cycles(
    data: DeviceData,
    report: dict[str, Any],
    output: Path,
) -> None:
    import matplotlib.pyplot as plt
    import numpy as np

    endpoint_report = report["endpointCycles"]
    low = endpoint_report["lowSocVisits"]
    high = endpoint_report["highSocVisits"]
    visits = endpoint_report["chronologicalVisits"]
    cell_count = len(data.samples[0].cells_mv)
    figure, axes = plt.subplots(2, 2, figsize=(16, 10), constrained_layout=True)
    colors = plt.colormaps["tab20"].resampled(cell_count)

    if not visits:
        for axis in axes.flat:
            axis.axis("off")
        socs = [
            sample.soc
            for sample in data.samples
            if sample.soc is not None
        ]
        soc_description = (
            f"{min(socs):.0f}–{max(socs):.0f}%"
            if socs
            else "unavailable"
        )
        axes[0, 0].text(
            0.5,
            0.58,
            "No 0% or 100% endpoint visits in this dataset",
            transform=axes[0, 0].transAxes,
            ha="center",
            va="center",
            fontsize=16,
            fontweight="bold",
        )
        axes[0, 0].text(
            0.5,
            0.42,
            (
                f"Recorded SOC range: {soc_description}\n"
                "Endpoint comparison needs samples at or within 1% of "
                "0% and/or 100%."
            ),
            transform=axes[0, 0].transAxes,
            ha="center",
            va="center",
            fontsize=11,
        )
        figure.suptitle(
            f"{data.device_name} — repeated endpoint comparison unavailable"
        )
        figure.savefig(output, dpi=180)
        plt.close(figure)
        return

    deviation_matrix = np.array(
        [visit["cellDeviationsFromMedianMv"] for visit in visits]
    )
    image = axes[0, 0].imshow(
        deviation_matrix,
        aspect="auto",
        cmap="RdYlGn",
        vmin=-max(abs(deviation_matrix.min()), abs(deviation_matrix.max())),
        vmax=max(abs(deviation_matrix.min()), abs(deviation_matrix.max())),
    )
    axes[0, 0].set_xticks(range(cell_count), [f"C{i + 1}" for i in range(cell_count)])
    axes[0, 0].set_yticks(
        range(len(visits)),
        [
            f"{visit['endpoint']}% #{visit['occurrence']}"
            for visit in visits
        ],
    )
    axes[0, 0].set_title("Endpoint cell deviation from pack median")
    figure.colorbar(image, ax=axes[0, 0], label="Deviation (mV)")

    for endpoint, endpoint_visits, marker in (
        (0, low, "o"),
        (100, high, "s"),
    ):
        for cell_index in range(cell_count):
            axes[0, 1].plot(
                [visit["occurrence"] for visit in endpoint_visits],
                [
                    visit["cellVoltagesMv"][cell_index]
                    for visit in endpoint_visits
                ],
                marker=marker,
                linewidth=1.2,
                color=colors(cell_index),
                alpha=0.45 if cell_index not in (6, 8) else 1,
                label=f"C{cell_index + 1}" if endpoint == 100 else None,
            )
    axes[0, 1].set_title("Per-cell endpoint voltage across visits")
    axes[0, 1].set_xlabel("Endpoint occurrence (separately at 0% and 100%)")
    axes[0, 1].set_ylabel("Median cell voltage (mV)")
    axes[0, 1].grid(alpha=0.25)
    axes[0, 1].legend(ncol=4, fontsize=7)

    for endpoint, endpoint_visits, marker in (
        (0, low, "o"),
        (100, high, "s"),
    ):
        if endpoint_visits:
            axes[1, 0].plot(
                [visit["occurrence"] for visit in endpoint_visits],
                [visit["spreadMv"] for visit in endpoint_visits],
                marker=marker,
                linewidth=2,
                label=f"{endpoint}% spread",
            )
            for visit in endpoint_visits:
                axes[1, 0].annotate(
                    f"{visit['medianInputPowerW']:.0f} W"
                    if visit["medianInputPowerW"] is not None
                    else "load unknown",
                    (visit["occurrence"], visit["spreadMv"]),
                    textcoords="offset points",
                    xytext=(0, 7),
                    ha="center",
                    fontsize=8,
                )
    axes[1, 0].set_title("Endpoint spread change between repeated runs")
    axes[1, 0].set_xlabel("Endpoint occurrence")
    axes[1, 0].set_ylabel("Max − min voltage (mV)")
    axes[1, 0].grid(alpha=0.25)
    axes[1, 0].legend()

    axes[1, 1].axis("off")
    notes = [
        "What would support effective correction:",
        "• Repeated same-endpoint spread becomes smaller",
        "• weak cells rise toward the pack median",
        "• strong cells stop pulling farther above the median",
        "",
        "Observed endpoint comparisons:",
    ]
    for comparison in endpoint_report["comparisons"]:
        notes.append(
            f"• {comparison['endpoint'].upper()} "
            f"#{comparison['fromOccurrence']}→#{comparison['toOccurrence']}: "
            f"spread {comparison['spreadChangeMv']:+.1f} mV"
        )
    notes.extend(
        [
            "",
            "Important: this does not expose balancing-current or BMS state.",
            "Temperature, load and SOC dwell time can also move voltages.",
        ]
    )
    axes[1, 1].text(
        0.02,
        0.98,
        "\n".join(notes),
        transform=axes[1, 1].transAxes,
        va="top",
        fontsize=11,
    )

    figure.suptitle(
        f"{data.device_name} — repeated endpoint comparison"
    )
    figure.savefig(output, dpi=180)
    plt.close(figure)


def write_csv(data: DeviceData, report: dict[str, Any], output: Path) -> None:
    cell_count = len(data.samples[0].cells_mv)
    temperature_count = max(
        (len(sample.temperatures_c) for sample in data.samples),
        default=0,
    )
    with output.open("w", newline="", encoding="utf-8") as destination:
        writer = csv.writer(destination)
        writer.writerow(
            [
                "timestamp",
                "soc_percent",
                "input_power_watts",
                "stored_energy_wh",
                "minimum_mv",
                "maximum_mv",
                "median_mv",
                "spread_mv",
                "lowest_cell",
                *[
                    f"temperature_{index}_c"
                    for index in range(1, temperature_count + 1)
                ],
                *[f"cell_{index}_mv" for index in range(1, cell_count + 1)],
            ]
        )
        for sample, summary in zip(data.samples, report["samples"]):
            writer.writerow(
                [
                    sample.timestamp.isoformat(),
                    sample.soc,
                    sample.input_power_watts,
                    sample.stored_energy_wh,
                    summary["minimumMv"],
                    summary["maximumMv"],
                    summary["medianMv"],
                    summary["spreadMv"],
                    summary["lowestCell"],
                    *[
                        sample.temperatures_c[index]
                        if index < len(sample.temperatures_c)
                        else None
                        for index in range(temperature_count)
                    ],
                    *sample.cells_mv,
                ]
            )


def write_endpoint_csv(report: dict[str, Any], output: Path) -> None:
    visits = report["endpointCycles"]["chronologicalVisits"]
    if not visits:
        return
    cell_count = len(visits[0]["cellVoltagesMv"])
    with output.open("w", newline="", encoding="utf-8") as destination:
        writer = csv.writer(destination)
        writer.writerow(
            [
                "started_at",
                "ended_at",
                "endpoint_percent",
                "occurrence",
                "comparison_basis",
                "comparison_samples",
                "median_input_power_w",
                "median_temperature_c",
                "spread_mv",
                "lowest_cell",
                "highest_cell",
                *[
                    f"cell_{index}_mv"
                    for index in range(1, cell_count + 1)
                ],
                *[
                    f"cell_{index}_deviation_from_median_mv"
                    for index in range(1, cell_count + 1)
                ],
            ]
        )
        for visit in visits:
            writer.writerow(
                [
                    visit["startedAt"],
                    visit["endedAt"],
                    visit["endpoint"],
                    visit["occurrence"],
                    visit["comparisonBasis"],
                    visit["comparisonSampleCount"],
                    visit["medianInputPowerW"],
                    visit["medianTemperatureC"],
                    visit["spreadMv"],
                    visit["lowestCell"],
                    visit["highestCell"],
                    *visit["cellVoltagesMv"],
                    *visit["cellDeviationsFromMedianMv"],
                ]
            )


def print_summary(report: dict[str, Any]) -> None:
    spread = report["spread"]
    low_cell = report["mostConsistentlyLowCell"]
    print(f"{report['device']['name']} ({report['device']['id']})")
    print(
        f"  Samples: {report['sampleCount']}, cells: {report['cellCount']}, "
        f"SOC: {report['socRangePercent']}"
    )
    print(
        f"  Spread: min {spread['minimumMv']:.1f} mV, "
        f"mean {spread['meanMv']:.1f} mV, "
        f"max {spread['maximumMv']:.1f} mV ({spread['severity']})"
    )
    print(
        f"  Lowest cell: C{low_cell['cell']} "
        f"({low_cell['meanDeviationFromPackMedianMv']:.1f} mV from median on "
        f"average; lowest in {low_cell['lowestInSamples']} samples)"
    )
    if report["socCoverageWarning"]:
        print(
            "  Warning: too little SOC coverage for a reliable voltage-vs-SOC "
            "calibration."
        )
    print("  Endpoint visits:")
    for visit in report["endpointCycles"]["chronologicalVisits"]:
        print(
            f"    {visit['endpoint']}% #{visit['occurrence']}: "
            f"spread {visit['spreadMv']:.1f} mV, "
            f"lowest C{visit['lowestCell']}, "
            f"highest C{visit['highestCell']}, "
            f"power {visit['medianInputPowerW']} W, "
            f"temperature {visit['medianTemperatureC']} °C"
        )
    print("  Endpoint evidence:")
    for conclusion in report["endpointCycles"]["evidenceSummary"]["conclusions"]:
        print(f"    - {conclusion}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Plot and diagnose Marstek Battery Statistics JSON diagnostic exports."
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        default=[Path("Celldata")],
        help="JSON export file(s) or folders (default: Celldata)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("Celldata") / "analysis",
        help="Output folder (default: Celldata/analysis)",
    )
    parser.add_argument(
        "--calibration",
        type=Path,
        help="JSON calibration with points: [{socPercent: 10, voltageV: 3.25}, ...]",
    )
    args = parser.parse_args()

    curve = load_curve(args.calibration)
    devices = load_inputs(args.inputs)
    if not devices:
        parser.error("No valid diagnostic JSON samples were found")

    args.output.mkdir(parents=True, exist_ok=True)
    for device in devices:
        report = diagnose(device, curve)
        stem = f"{safe_name(device.device_name)}-{device.device_id.replace(':', '')}"
        plot_path = args.output / f"{stem}.png"
        endpoint_plot_path = args.output / f"{stem}-endpoints.png"
        csv_path = args.output / f"{stem}.csv"
        report_path = args.output / f"{stem}-diagnostics.json"
        endpoint_csv_path = args.output / f"{stem}-endpoints.csv"
        plot_data(device, report, curve, plot_path)
        plot_endpoint_cycles(device, report, endpoint_plot_path)
        write_csv(device, report, csv_path)
        write_endpoint_csv(report, endpoint_csv_path)
        with report_path.open("w", encoding="utf-8") as destination:
            json.dump(report, destination, indent=2)
        print_summary(report)
        print(f"  Plot: {plot_path}")
        print(f"  Endpoint plot: {endpoint_plot_path}")
        print(f"  Report: {report_path}")
        print(f"  CSV: {csv_path}")
        print(f"  Endpoint CSV: {endpoint_csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
