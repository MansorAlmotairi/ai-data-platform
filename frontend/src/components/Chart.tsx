import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { useTranslation } from "react-i18next";
import { cssVar, seriesColors } from "../theme";

/** The platform's chart look, read from the design tokens at draw time (so light / dark both apply):
    validated categorical order, recessive hairline grid, quiet axes, text in text inks. */
function chartTheme() {
  const ink = cssVar("--text"), ink2 = cssVar("--ink-2"), grid = cssVar("--grid"), axis = cssVar("--axis");
  const font = cssVar("--font") || "system-ui";
  const axisCommon = {
    axisLine: { lineStyle: { color: axis } }, axisTick: { show: false },
    axisLabel: { color: ink2, fontSize: 11, fontFamily: font }, splitLine: { lineStyle: { color: grid, width: 1 } },
    nameTextStyle: { color: ink2 },
  };
  return {
    color: seriesColors(),
    backgroundColor: "transparent",
    textStyle: { fontFamily: font, color: ink },
    categoryAxis: { ...axisCommon, splitLine: { show: false } },
    valueAxis: { ...axisCommon, axisLine: { show: false } },
    legend: { textStyle: { color: ink2, fontSize: 12 }, icon: "roundRect", itemWidth: 12, itemHeight: 4 },
    tooltip: {
      backgroundColor: cssVar("--surface"), borderColor: cssVar("--border"), borderWidth: 1, padding: [8, 10],
      textStyle: { color: ink, fontSize: 12, fontFamily: font },
      extraCssText: "box-shadow: 0 8px 24px rgba(0,0,0,.14); border-radius: 10px;",
      axisPointer: { lineStyle: { color: axis }, crossStyle: { color: axis } },
    },
    line: { symbolSize: 6, lineStyle: { width: 2 } },
    bar: { barMaxWidth: 28 },
    visualMap: { textStyle: { color: ink2 } },
  };
}

/** Re-render when the theme switches. */
export function useThemeVersion() {
  const [v, setV] = useState(0);
  useEffect(() => {
    const h = () => setV((x) => x + 1);
    window.addEventListener("theme-changed", h);
    return () => window.removeEventListener("theme-changed", h);
  }, []);
  return v;
}

/** Replace the backend's "__compact__" formatter placeholders with real functions. */
function withFormatters(option: any, lang: string, tooltip: "axis" | "item" | "none" | "keep" = "axis"): any {
  const nf = new Intl.NumberFormat(lang === "ar" ? "ar-u-nu-latn" : "en", { notation: "compact", maximumFractionDigits: 1 });
  const full = new Intl.NumberFormat(lang === "ar" ? "ar-u-nu-latn" : "en", { maximumFractionDigits: 2 });
  const fix = (o: any): any => {
    if (Array.isArray(o)) return o.map(fix);
    if (o && typeof o === "object") {
      const out: any = {};
      for (const [k, v] of Object.entries(o)) {
        if (v === "__compact__") out[k] = (x: number) => nf.format(x);
        else if (v === "__compact_label__") out[k] = (p: any) => (p.value == null ? "" : nf.format(p.value));
        else out[k] = fix(v);
      }
      return out;
    }
    return o;
  };
  const opt = fix(option);
  const hidden = new Set(["lo", "band"]); // forecast band helper series
  if (tooltip === "keep") return opt;
  if (tooltip === "none") { opt.tooltip = { show: false }; return opt; }
  if (tooltip === "item") {
    opt.tooltip = { trigger: "item", confine: true, formatter: (p: any) => {
      const v = Array.isArray(p.value) ? p.value[p.value.length - 1] : p.value;
      return `${p.marker ?? ""}<b>${p.name ?? ""}</b><br/>${full.format(v)}`;
    } };
    return opt;
  }
  opt.tooltip = {
    trigger: "axis",
    confine: true,
    formatter: (params: any[]) => {
      const list = (Array.isArray(params) ? params : [params]).filter((p) => p.value != null && !hidden.has(p.seriesName));
      if (!list.length) return "";
      const head = `<b>${list[0].axisValueLabel ?? list[0].name}</b>`;
      return head + list.map((p) => `<br/>${p.marker}${list.length > 1 ? p.seriesName + ": " : ""}${full.format(p.value)}`).join("");
    },
  };
  return opt;
}

export default function Chart({ option, height = 300, onClick, onAxisClick, tooltip = "axis" }: {
  option: any; height?: number; onClick?: (p: any) => void; onAxisClick?: (category: string) => void;
  tooltip?: "axis" | "item" | "none" | "keep";
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { i18n } = useTranslation();
  const click = useRef(onClick);
  click.current = onClick;
  const axisClick = useRef(onAxisClick);
  axisClick.current = onAxisClick;
  const themeV = useThemeVersion();
  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current, chartTheme(), { renderer: "svg" });
    chart.setOption(withFormatters(option, i18n.language, tooltip));
    chart.on("click", (p: any) => click.current?.(p));
    // a click anywhere in a category column (not only on the dot) - for drilling into a period:
    // the axis pointer follows the mouse, so remember which category it points at
    let pointed: number | null = null;
    chart.on("updateAxisPointer", (e: any) => {
      const info = e.axesInfo?.find((a: any) => a.axisDim === "x");
      pointed = info ? Number(info.value) : null;
    });
    chart.getZr().on("click", () => {
      if (!axisClick.current || pointed == null || Number.isNaN(pointed)) return;
      const cats = (chart.getOption() as any).xAxis?.[0]?.data;
      if (cats && cats[pointed] != null) axisClick.current(String(cats[pointed]));
    });
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(ref.current);
    return () => { ro.disconnect(); chart.dispose(); };
  }, [option, i18n.language, tooltip, themeV]);
  return <div ref={ref} className={`chart${onClick || onAxisClick ? " clickable" : ""}`} style={{ height }} />;
}
