import type { BLEDeviceManager } from "@tomquist/hmjs-ble";
import {
  collectDiagnosticSample,
  listDiagnosticSessions,
  mergeDiagnosticSessions,
  parseDiagnosticSession,
} from "./DiagnosticsTab";

describe("collectDiagnosticSample", () => {
  beforeEach(() => localStorage.clear());

  it("combines B2500 input power and records cells, energy and SOC", async () => {
    const manager = {
      getRuntimeInfo: jest.fn().mockResolvedValue({
        in1Power: 400,
        in2Power: 125,
        remainingCapacity: 1775,
        soc: 711,
      }),
      getCellInfo: jest.fn().mockResolvedValue({
        soc: 71.1,
        temperature1: 24,
        temperature2: 25,
        cellVoltages: [3310, 3314, 3308],
      }),
    } as unknown as BLEDeviceManager;

    const sample = await collectDiagnosticSample(manager, "b2500");

    expect(sample).toEqual(
      expect.objectContaining({
        inputPowerWatts: 525,
        input1PowerWatts: 400,
        input2PowerWatts: 125,
        storedEnergyWh: 1775,
        socPercent: 71.1,
        temperaturesC: [24, 25],
        cellVoltagesMv: [3310, 3314, 3308],
      }),
    );
    expect(new Date(sample.timestamp).toISOString()).toBe(sample.timestamp);
  });

  it("uses the battery reply for newer device cell data", async () => {
    const manager = {
      getStatus: jest.fn().mockResolvedValue({
        acPower: -220,
        remainingEnergy: 2400,
        soc: 88,
      }),
      getBatteryInfo: jest.fn().mockResolvedValue({
        remainingEnergy: 2390,
        soc: 87.5,
        temperatures: [27.5, 28],
        cellVoltages: [3400, 3402],
      }),
    } as unknown as BLEDeviceManager;

    await expect(collectDiagnosticSample(manager, "venus3")).resolves.toEqual(
      expect.objectContaining({
        inputPowerWatts: -220,
        input1PowerWatts: -220,
        input2PowerWatts: null,
        storedEnergyWh: 2390,
        socPercent: 87.5,
        temperaturesC: [27.5, 28],
        cellVoltagesMv: [3400, 3402],
      }),
    );
  });

  it("discovers saved recordings without a device connection", () => {
    localStorage.setItem(
      "hmjs.diagnostics.AA:BB:CC:DD:EE:FF",
      JSON.stringify({
        schemaVersion: 1,
        device: {
          id: "AA:BB:CC:DD:EE:FF",
          name: "Faulty B2500",
          family: "b2500",
        },
        pollIntervalSeconds: 60,
        startedAt: "2026-01-01T10:00:00.000Z",
        active: false,
        samples: [
          {
            timestamp: "2026-01-01T10:01:00.000Z",
            inputPowerWatts: 500,
            input1PowerWatts: 500,
            input2PowerWatts: null,
            storedEnergyWh: 1500,
            socPercent: 75,
            cellVoltagesMv: [3300, 3301],
          },
        ],
      }),
    );

    expect(listDiagnosticSessions()).toEqual([
      expect.objectContaining({
        device: expect.objectContaining({
          id: "AA:BB:CC:DD:EE:FF",
          name: "Faulty B2500",
        }),
      }),
    ]);
  });

  it("validates and merges imported exports without duplicate timestamps", () => {
    const first = parseDiagnosticSession(
      JSON.stringify({
        schemaVersion: 1,
        device: {
          id: "AA:BB:CC:DD:EE:FF",
          name: "Garage",
          family: "b2500",
        },
        pollIntervalSeconds: 60,
        startedAt: "2026-01-01T10:00:00.000Z",
        active: false,
        samples: [
          {
            timestamp: "2026-01-01T10:01:00.000Z",
            inputPowerWatts: 500,
            input1PowerWatts: 500,
            input2PowerWatts: null,
            storedEnergyWh: 1500,
            socPercent: 75,
            cellVoltagesMv: [3300, 3301],
          },
        ],
      }),
    );
    const update = parseDiagnosticSession(
      JSON.stringify({
        ...first,
        samples: [
          first.samples[0],
          {
            timestamp: "2026-01-01T10:02:00.000Z",
            inputPowerWatts: 510,
            input1PowerWatts: 510,
            input2PowerWatts: null,
            storedEnergyWh: 1510,
            socPercent: 76,
            cellVoltagesMv: [3301, 3302],
          },
        ],
      }),
    );

    const merged = mergeDiagnosticSessions(first, update);

    expect(merged.samples).toHaveLength(2);
    expect(merged.samples[1].socPercent).toBe(76);
    expect(merged.active).toBe(false);
  });

  it("rejects unrelated JSON imports", () => {
    expect(() => parseDiagnosticSession('{"hello":"world"}')).toThrow(
      "Marstek Battery Statistics",
    );
  });

  it("keeps imported timestamps sorted for one-minute scheduling", () => {
    const imported = parseDiagnosticSession(
      JSON.stringify({
        schemaVersion: 1,
        device: {
          id: "AA:BB:CC:DD:EE:FF",
          name: "Garage",
          family: "b2500",
        },
        pollIntervalSeconds: 60,
        startedAt: "2026-01-01T10:00:00.000Z",
        active: true,
        samples: [
          {
            timestamp: "2026-01-01T10:02:00.000Z",
            inputPowerWatts: 500,
            input1PowerWatts: 500,
            input2PowerWatts: null,
            storedEnergyWh: 1500,
            socPercent: 75,
            cellVoltagesMv: [3300],
          },
          {
            timestamp: "2026-01-01T10:01:00.000Z",
            inputPowerWatts: 490,
            input1PowerWatts: 490,
            input2PowerWatts: null,
            storedEnergyWh: 1490,
            socPercent: 74,
            cellVoltagesMv: [3299],
          },
        ],
      }),
    );

    const merged = mergeDiagnosticSessions(null, imported);

    expect(merged.samples.map((sample) => sample.timestamp)).toEqual([
      "2026-01-01T10:01:00.000Z",
      "2026-01-01T10:02:00.000Z",
    ]);
  });
});
