import { useEffect, useRef, useState, type RefObject } from "react";
import { BarChart, GaugeChart, LineChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import type { PanelOptions, Result, Unit } from "./api";
import { CHART_TOKENS, formatValue, token } from "./format";

// Only the parts the panels use, so the bundle stays small (and nothing is fetched at runtime).
echarts.use([
  LineChart,
  BarChart,
  GaugeChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  CanvasRenderer,
]);

export type ChartKind = "timeseries" | "bar" | "gauge" | "sparkline";
export type ChartHandle = echarts.EChartsType;

/** Changes when the light / dark theme is switched, so charts re-read the tokens. */
function useThemeKey(): string {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme ?? "");
  useEffect(() => {
    const observer = new MutationObserver(() =>
      setTheme(document.documentElement.dataset.theme ?? ""),
    );
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    return () => observer.disconnect();
  }, []);
  return theme;
}

function thresholdLines(options: PanelOptions) {
  const lines = [
    { value: options.warn, color: token("--warning-strong") },
    { value: options.crit, color: token("--critical-strong") },
  ].filter((l) => l.value !== null && l.value !== undefined);
  if (!lines.length) return undefined;
  return {
    silent: true,
    symbol: "none",
    label: { show: false },
    data: lines.map((l) => ({ yAxis: l.value, lineStyle: { color: l.color, type: "dashed" } })),
  };
}

function build(
  kind: ChartKind,
  result: Result,
  options: PanelOptions,
  value: number | null,
  words: { up: string; down: string },
): echarts.EChartsCoreOption {
  const text = token("--text");
  const muted = token("--text-muted");
  const border = token("--border");
  const font = token("--font-sans");
  const colors = CHART_TOKENS.map(token);
  const unit: Unit = result.unit;
  const fmt = (v: number | null) => formatValue(unit, v, words);
  const base = {
    color: colors,
    animation: false,
    textStyle: { fontFamily: font, color: text },
  };

  if (kind === "gauge") {
    const min = options.min ?? 0;
    const max = options.max ?? (unit === "percent" ? 100 : Math.max((value ?? 0) * 1.5, 1));
    const stops: [number, string][] = [];
    const at = (limit: number) => Math.min(Math.max((limit - min) / (max - min || 1), 0), 1);
    const ok = token("--ok-strong");
    const warn = token("--warning-strong");
    const crit = token("--critical-strong");
    if (options.lower_is_worse) {
      if (options.crit != null) stops.push([at(options.crit), crit]);
      if (options.warn != null) stops.push([at(options.warn), warn]);
      stops.push([1, ok]);
    } else {
      if (options.warn != null) stops.push([at(options.warn), ok]);
      if (options.crit != null) stops.push([at(options.crit), options.warn != null ? warn : ok]);
      stops.push([1, options.warn != null || options.crit != null ? crit : colors[0]]);
    }
    return {
      ...base,
      series: [
        {
          type: "gauge",
          min,
          max,
          radius: "95%",
          progress: { show: false },
          axisLine: { lineStyle: { width: 12, color: stops } },
          axisTick: { show: false },
          splitLine: { show: false },
          axisLabel: { show: false },
          pointer: { width: 4, itemStyle: { color: text } },
          anchor: { show: true, size: 10, itemStyle: { color: text } },
          detail: {
            offsetCenter: [0, "70%"],
            valueAnimation: false,
            color: text,
            fontSize: parseFloat(token("--text-lg")),
            formatter: () => fmt(value),
          },
          data: [{ value: value ?? 0 }],
        },
      ],
    };
  }

  if (kind === "bar") {
    const totals = [...result.totals].reverse(); // the biggest on top
    return {
      ...base,
      grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
      tooltip: { trigger: "item", valueFormatter: (v: number) => fmt(v) },
      xAxis: {
        type: "value",
        axisLabel: { color: muted, formatter: (v: number) => fmt(v) },
        splitLine: { lineStyle: { color: border } },
      },
      yAxis: {
        type: "category",
        data: totals.map((t) => t.name),
        axisLabel: { color: text, width: 160, overflow: "truncate" },
        axisLine: { lineStyle: { color: border } },
      },
      series: [
        {
          type: "bar",
          data: totals.map((t) => ({ value: t.value, group: t.group })),
          itemStyle: { color: colors[0], borderRadius: [0, 4, 4, 0] },
          label: {
            show: true,
            position: "right",
            color: muted,
            formatter: (p: { value: number }) => fmt(p.value),
          },
          markLine: thresholdLines(options),
        },
      ],
    };
  }

  const sparkline = kind === "sparkline";
  return {
    ...base,
    grid: sparkline
      ? { left: 0, right: 0, top: 4, bottom: 0 }
      : {
          left: 8,
          right: 16,
          top: 16,
          bottom: result.series.length > 1 ? 40 : 8,
          containLabel: true,
        },
    tooltip: sparkline
      ? undefined
      : { trigger: "axis", valueFormatter: (v: number) => fmt(v), confine: true },
    legend:
      !sparkline && result.series.length > 1
        ? { bottom: 0, type: "scroll", textStyle: { color: muted }, icon: "roundRect" }
        : undefined,
    xAxis: {
      type: "time",
      show: !sparkline,
      axisLabel: { color: muted, hideOverlap: true },
      axisLine: { lineStyle: { color: border } },
    },
    yAxis: {
      type: "value",
      show: !sparkline,
      scale: unit !== "percent" && unit !== "bool",
      max: unit === "percent" ? 100 : unit === "bool" ? 1 : undefined,
      min: unit === "percent" || unit === "bool" ? 0 : undefined,
      axisLabel: { color: muted, formatter: (v: number) => fmt(v) },
      splitLine: { lineStyle: { color: border } },
    },
    series: result.series.map((s, i) => ({
      type: "line",
      name: s.name,
      showSymbol: false,
      connectNulls: false,
      step: unit === "bool" ? "end" : undefined,
      stack: options.stack && !sparkline ? "all" : undefined,
      areaStyle: options.area || sparkline ? { opacity: sparkline ? 0.15 : 0.25 } : undefined,
      lineStyle: { width: sparkline ? 1.5 : 2 },
      data: s.points.map((p) => [p.t, p.v]),
      // the "Other" group is drawn last and in a quiet color
      ...(s.group === "__other__" ? { color: muted } : {}),
      markLine: i === 0 && !sparkline ? thresholdLines(options) : undefined,
      group: s.group,
    })),
  };
}

export function Chart(props: {
  kind: ChartKind;
  result: Result;
  options: PanelOptions;
  value?: number | null;
  words: { up: string; down: string };
  label: string;
  onPick?: (group: string) => void;
  handle?: RefObject<ChartHandle | null>;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<ChartHandle | null>(null);
  const theme = useThemeKey();
  const { kind, result, options, value = null, words, onPick, handle } = props;
  const pick = useRef(onPick);
  pick.current = onPick;

  useEffect(() => {
    if (!box.current) return;
    const instance = echarts.init(box.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    if (handle) handle.current = instance;
    instance.on("click", (p) => {
      const group =
        (p.data as { group?: string } | undefined)?.group ??
        (p as unknown as { seriesIndex?: number }).seriesIndex;
      const series = instance.getOption().series as { group?: string }[] | undefined;
      const g = typeof group === "string" ? group : series?.[Number(group)]?.group;
      if (g && g !== "__other__") pick.current?.(g);
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(box.current);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
      if (handle) handle.current = null;
    };
  }, [handle]);

  useEffect(() => {
    chart.current?.setOption(build(kind, result, options, value, words), { notMerge: true });
  }, [kind, result, options, value, words, theme]);

  return <div ref={box} className="board-chart" role="img" aria-label={props.label} />;
}
