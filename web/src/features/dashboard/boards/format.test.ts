import { describe, expect, it } from "vitest";
import type { Result } from "./api";
import { fileName, formatValue, latest, statusFor, toCsv } from "./format";

const result = (patch: Partial<Result>): Result => ({
  metric: "cpu_pct",
  unit: "percent",
  agg: "max",
  group_by: "device",
  interval_s: 60,
  resolution: "raw",
  series: [],
  totals: [],
  ...patch,
});

describe("formatValue", () => {
  it("formats each unit", () => {
    expect(formatValue("percent", 42.345)).toBe("42.3%");
    expect(formatValue("bps", 1_500_000)).toBe("1.5 Mbit/s");
    expect(formatValue("bps", 2_000_000_000)).toBe("2 Gbit/s");
    expect(formatValue("bps", 512)).toBe("512 bit/s");
    expect(formatValue("ms", 3.21)).toBe("3.21 ms");
    expect(formatValue("per_s", 0.5)).toBe("0.5/s");
    expect(formatValue("celsius", 41)).toBe("41 °C");
    expect(formatValue("seconds", 90061)).toBe("1d 1h");
    expect(formatValue("seconds", 3700)).toBe("1h 1m");
    expect(formatValue("count", 7)).toBe("7");
    expect(formatValue("bool", 1, { up: "Up", down: "Down" })).toBe("Up");
    expect(formatValue("bool", 0)).toBe("Down");
    expect(formatValue("percent", null)).toBe("–");
  });
});

describe("statusFor", () => {
  it("counts up by default and down when lower is worse", () => {
    expect(statusFor(95, { warn: 70, crit: 90 })).toBe("critical");
    expect(statusFor(75, { warn: 70, crit: 90 })).toBe("warning");
    expect(statusFor(10, { warn: 70, crit: 90 })).toBe("ok");
    expect(statusFor(0, { warn: 1, crit: 0.5, lower_is_worse: true })).toBe("critical");
    expect(statusFor(10, {})).toBe("info");
    expect(statusFor(null, { warn: 1 })).toBe("neutral");
  });
});

describe("latest", () => {
  it("takes the last value that isn't empty, or the first total", () => {
    const series = [
      {
        name: "a",
        group: "a",
        points: [
          { t: "1", v: 1 },
          { t: "2", v: 2 },
          { t: "3", v: null },
        ],
      },
    ];
    expect(latest(result({ series }))).toBe(2);
    expect(latest(result({ totals: [{ name: "x", group: "x", value: 9 }] }))).toBe(9);
    expect(latest(undefined)).toBeNull();
  });
});

describe("toCsv", () => {
  it("quotes cells and defuses formulas", () => {
    const csv = toCsv([
      result({
        series: [{ name: '=cmd|"x"', group: "g", points: [{ t: "2026-12-01T00:00:00Z", v: 1 }] }],
        totals: [{ name: "@sum", group: "s", value: null }],
      }),
    ]);
    const lines = csv.trim().split("\r\n");
    expect(lines[0]).toBe('"metric","series","time","value"');
    expect(lines[1]).toBe('"cpu_pct","\'=cmd|""x""","2026-12-01T00:00:00Z","1"');
    expect(lines[2]).toBe('"cpu_pct","\'@sum","",""');
  });

  it("makes safe file names", () => {
    expect(fileName("CPU / core: 1", "png")).toBe("CPU-core-1.png");
    expect(fileName("", "csv")).toBe("panel.csv");
  });
});
