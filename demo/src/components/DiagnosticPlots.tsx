import React, { useEffect, useRef, useState } from "react";
import type { DiagnosticSession } from "./DiagnosticsTab.js";

interface DiagnosticPlotsProps {
  session: DiagnosticSession;
}

const WIDTH = 720;
const HEIGHT = 240;
const PADDING = { left: 48, right: 18, top: 22, bottom: 32 };
const COLORS = [
  "#2563eb",
  "#dc2626",
  "#16a34a",
  "#9333ea",
  "#ea580c",
  "#0891b2",
  "#4f46e5",
  "#db2777",
  "#65a30d",
  "#0f766e",
  "#ca8a04",
  "#7c3aed",
  "#be123c",
  "#0284c7",
];

const finite = (values: Array<number | null | undefined>): number[] =>
  values.filter(
    (value): value is number =>
      typeof value === "number" && Number.isFinite(value),
  );

const linePath = (
  values: Array<number | null>,
  minimum: number,
  maximum: number,
  xForIndex: (index: number) => number,
): string =>
  values
    .map((value, index) => {
      if (value === null) return "";
      const x = xForIndex(index);
      const y =
        PADDING.top +
        ((maximum - value) / Math.max(maximum - minimum, 1)) *
          (HEIGHT - PADDING.top - PADDING.bottom);
      return `${index === 0 || values[index - 1] === null ? "M" : "L"}${x},${y}`;
    })
    .join(" ");

const Chart = ({
  title,
  children,
  minimum,
  maximum,
  minimumLabel = String(Math.round(minimum)),
  maximumLabel = String(Math.round(maximum)),
}: {
  title: string;
  children: React.ReactNode;
  minimum: number;
  maximum: number;
  minimumLabel?: string;
  maximumLabel?: string;
}) => {
  const [expanded, setExpanded] = useState(false);
  const [zoom, setZoom] = useState(1);
  const viewportRef = useRef<HTMLDivElement>(null);
  const fullscreenRef = useRef<HTMLDivElement>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const pinchDistance = useRef<number | null>(null);
  const dragStart = useRef<{
    x: number;
    y: number;
    scrollLeft: number;
    scrollTop: number;
  } | null>(null);

  useEffect(() => {
    if (!expanded) return;
    const oldOverflow = document.body.style.overflow;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.body.style.overflow = oldOverflow;
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [expanded]);

  const open = () => {
    setZoom(1);
    setExpanded(true);
  };
  const close = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    setExpanded(false);
  };

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!expanded) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    });
    if (pointers.current.size === 1 && viewportRef.current) {
      dragStart.current = {
        x: event.clientX,
        y: event.clientY,
        scrollLeft: viewportRef.current.scrollLeft,
        scrollTop: viewportRef.current.scrollTop,
      };
    } else if (pointers.current.size === 2) {
      const [first, second] = [...pointers.current.values()];
      pinchDistance.current = Math.hypot(
        second.x - first.x,
        second.y - first.y,
      );
      dragStart.current = null;
    }
  };

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!pointers.current.has(event.pointerId) || !viewportRef.current) return;
    pointers.current.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    });
    if (pointers.current.size === 2 && pinchDistance.current) {
      const [first, second] = [...pointers.current.values()];
      const distance = Math.hypot(second.x - first.x, second.y - first.y);
      setZoom((current) =>
        Math.min(
          8,
          Math.max(
            1,
            current * (distance / (pinchDistance.current ?? distance)),
          ),
        ),
      );
      pinchDistance.current = distance;
    } else if (dragStart.current) {
      viewportRef.current.scrollLeft =
        dragStart.current.scrollLeft - (event.clientX - dragStart.current.x);
      viewportRef.current.scrollTop =
        dragStart.current.scrollTop - (event.clientY - dragStart.current.y);
    }
  };

  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(event.pointerId);
    pinchDistance.current = null;
    if (pointers.current.size === 1 && viewportRef.current) {
      const [remaining] = [...pointers.current.values()];
      dragStart.current = {
        x: remaining.x,
        y: remaining.y,
        scrollLeft: viewportRef.current.scrollLeft,
        scrollTop: viewportRef.current.scrollTop,
      };
    } else {
      dragStart.current = null;
    }
  };

  const plot = (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label={title}
      className={expanded ? "expanded-chart-svg" : undefined}
      style={expanded ? { width: `${zoom * 100}%` } : undefined}
    >
      <line
        x1={PADDING.left}
        y1={PADDING.top}
        x2={PADDING.left}
        y2={HEIGHT - PADDING.bottom}
        className="chart-axis"
      />
      <line
        x1={PADDING.left}
        y1={HEIGHT - PADDING.bottom}
        x2={WIDTH - PADDING.right}
        y2={HEIGHT - PADDING.bottom}
        className="chart-axis"
      />
      <text x={PADDING.left - 7} y={PADDING.top + 4} textAnchor="end">
        {maximumLabel}
      </text>
      <text
        x={PADDING.left - 7}
        y={HEIGHT - PADDING.bottom + 4}
        textAnchor="end"
      >
        {minimumLabel}
      </text>
      <text x={PADDING.left} y={HEIGHT - 8}>
        first
      </text>
      <text x={WIDTH - PADDING.right} y={HEIGHT - 8} textAnchor="end">
        latest
      </text>
      {children}
    </svg>
  );

  return (
    <>
      <section
        className="diagnostic-chart"
        onClick={open}
        role="button"
        tabIndex={0}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") open();
        }}
        aria-label={`Open ${title} full screen`}
      >
        <div className="diagnostic-chart-heading">
          <h3>{title}</h3>
          <span>Tap to enlarge</span>
        </div>
        {plot}
      </section>
      {expanded && (
        <div className="diagnostic-chart-modal" ref={fullscreenRef}>
          <div className="diagnostic-chart-toolbar">
            <strong>{title}</strong>
            <div>
              <button
                type="button"
                onClick={() => setZoom((value) => Math.max(1, value - 0.5))}
                disabled={zoom <= 1}
                aria-label="Zoom out"
              >
                −
              </button>
              <button
                type="button"
                onClick={() => setZoom((value) => Math.min(8, value + 0.5))}
                aria-label="Zoom in"
              >
                +
              </button>
              <button
                type="button"
                onClick={() => setZoom(1)}
                disabled={zoom === 1}
              >
                Reset
              </button>
              <button
                type="button"
                onClick={() => fullscreenRef.current?.requestFullscreen?.()}
              >
                Fullscreen
              </button>
              <button type="button" onClick={close}>
                Close
              </button>
            </div>
          </div>
          <p className="diagnostic-chart-help">
            Pinch to zoom. Drag to pan. Zoom: {zoom.toFixed(1)}×
          </p>
          <div
            className="diagnostic-chart-viewport"
            ref={viewportRef}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onWheel={(event) => {
              if (event.ctrlKey) {
                event.preventDefault();
                setZoom((value) =>
                  Math.min(
                    8,
                    Math.max(1, value + (event.deltaY < 0 ? 0.25 : -0.25)),
                  ),
                );
              }
            }}
          >
            {plot}
          </div>
        </div>
      )}
    </>
  );
};

const DiagnosticPlots: React.FC<DiagnosticPlotsProps> = ({ session }) => {
  const samples = session.samples;
  const cellCount = Math.max(
    0,
    ...samples.map((sample) => sample.cellVoltagesMv?.length ?? 0),
  );
  const xForIndex = (index: number) =>
    PADDING.left +
    (index / Math.max(samples.length - 1, 1)) *
      (WIDTH - PADDING.left - PADDING.right);
  const cellValues = samples.flatMap((sample) => sample.cellVoltagesMv ?? []);
  const cellMin = Math.floor((Math.min(...cellValues) - 5) / 5) * 5;
  const cellMax = Math.ceil((Math.max(...cellValues) + 5) / 5) * 5;
  const spreads = samples.map((sample) =>
    sample.cellVoltagesMv?.length
      ? Math.max(...sample.cellVoltagesMv) - Math.min(...sample.cellVoltagesMv)
      : null,
  );
  const spreadValues = finite(spreads);
  const spreadMax = Math.max(10, ...spreadValues) + 5;
  const powerValues = finite(samples.map((sample) => sample.inputPowerWatts));
  const powerMinimum = Math.min(0, ...powerValues);
  const powerMaximum = Math.max(100, ...powerValues);
  const normalizedPower = samples.map((sample) =>
    sample.inputPowerWatts === null
      ? null
      : ((sample.inputPowerWatts - powerMinimum) /
          Math.max(powerMaximum - powerMinimum, 1)) *
        100,
  );
  const temperatureValues = samples.flatMap(
    (sample) => sample.temperaturesC ?? [],
  );
  const temperatureMinimum =
    temperatureValues.length > 0
      ? Math.floor(Math.min(...temperatureValues) - 2)
      : 0;
  const temperatureMaximum =
    temperatureValues.length > 0
      ? Math.ceil(Math.max(...temperatureValues) + 2)
      : 60;
  const temperatureCount = Math.max(
    0,
    ...samples.map((sample) => sample.temperaturesC?.length ?? 0),
  );
  const latestCells = samples.at(-1)?.cellVoltagesMv ?? [];

  return (
    <div className="diagnostic-plots">
      {cellCount > 0 && (
        <Chart
          title="Cell voltages over time"
          minimum={cellMin}
          maximum={cellMax}
          minimumLabel={`${cellMin} mV`}
          maximumLabel={`${cellMax} mV`}
        >
          {Array.from({ length: cellCount }, (_, cellIndex) => (
            <path
              key={cellIndex}
              d={linePath(
                samples.map(
                  (sample) => sample.cellVoltagesMv?.[cellIndex] ?? null,
                ),
                cellMin,
                cellMax,
                xForIndex,
              )}
              stroke={COLORS[cellIndex % COLORS.length]}
              className="chart-line"
            />
          ))}
        </Chart>
      )}
      <Chart
        title="Cell voltage spread"
        minimum={0}
        maximum={spreadMax}
        minimumLabel="0 mV"
        maximumLabel={`${Math.round(spreadMax)} mV`}
      >
        <line
          x1={PADDING.left}
          y1={
            PADDING.top +
            ((spreadMax - 40) / Math.max(spreadMax, 1)) *
              (HEIGHT - PADDING.top - PADDING.bottom)
          }
          x2={WIDTH - PADDING.right}
          y2={
            PADDING.top +
            ((spreadMax - 40) / Math.max(spreadMax, 1)) *
              (HEIGHT - PADDING.top - PADDING.bottom)
          }
          className="chart-threshold"
        />
        <path
          d={linePath(spreads, 0, spreadMax, xForIndex)}
          stroke="#dc2626"
          className="chart-line"
        />
      </Chart>
      <Chart
        title="SOC and input power"
        minimum={0}
        maximum={100}
        minimumLabel="0"
        maximumLabel="100%"
      >
        <path
          d={linePath(
            samples.map((sample) => sample.socPercent),
            0,
            100,
            xForIndex,
          )}
          stroke="#2563eb"
          className="chart-line"
        />
        <path
          d={linePath(normalizedPower, 0, 100, xForIndex)}
          stroke="#f59e0b"
          className="chart-line"
        />
        <text x={PADDING.left + 8} y={PADDING.top + 12} fill="#2563eb">
          SOC
        </text>
        <text x={PADDING.left + 8} y={PADDING.top + 28} fill="#b45309">
          Power ({Math.round(powerMinimum)}–{Math.round(powerMaximum)} W)
        </text>
      </Chart>
      {temperatureCount > 0 && (
        <Chart
          title="Battery temperature"
          minimum={temperatureMinimum}
          maximum={temperatureMaximum}
          minimumLabel={`${temperatureMinimum} °C`}
          maximumLabel={`${temperatureMaximum} °C`}
        >
          {Array.from({ length: temperatureCount }, (_, sensorIndex) => (
            <path
              key={sensorIndex}
              d={linePath(
                samples.map(
                  (sample) => sample.temperaturesC?.[sensorIndex] ?? null,
                ),
                temperatureMinimum,
                temperatureMaximum,
                xForIndex,
              )}
              stroke={COLORS[sensorIndex % COLORS.length]}
              className="chart-line"
            />
          ))}
        </Chart>
      )}
      {cellCount > 0 && samples.length > 1 && (
        <section className="diagnostic-chart">
          <h3>Latest cell balance</h3>
          <div className="cell-bars">
            {latestCells.map((voltage, index) => (
              <div key={index}>
                <span>C{index + 1}</span>
                <div className="cell-bar-track">
                  <div
                    className="cell-bar"
                    style={{
                      width: `${Math.max(
                        5,
                        ((voltage - Math.min(...latestCells)) /
                          Math.max(
                            Math.max(...latestCells) - Math.min(...latestCells),
                            1,
                          )) *
                          100,
                      )}%`,
                    }}
                  />
                </div>
                <strong>{voltage} mV</strong>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};

export default DiagnosticPlots;
