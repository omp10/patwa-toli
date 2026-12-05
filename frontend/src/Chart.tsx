import { useEffect, useRef, useState } from "react";
import { createChart, IChartApi, ISeriesApi, SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";
import { api } from "./api";

type Candle = { ts: string; open: number; high: number; low: number; close: number; volume: number };
type Snap = { ts: string; wma_fast: number | null; wma_slow: number | null; ema_trend: number | null; vwap: number | null;
  bos: number; sweep: number };
type View = { timeframe: string; trend: string; wma_cross: number; above_ema: boolean | null; above_vwap: boolean | null;
  rel_volume: number | null; bullish_candle: boolean; bearish_candle: boolean; bos: number; sweep: number; ts: string | null };
type MTF = { active: string; higher: string; aligned_direction: string; conflicts: string[]; views: Record<string, View> };

const TFS = ["1m", "3m", "5m", "10m", "15m"];
const IST = 19800; // chart has no timezone support: shift UTC -> IST for display
const t = (iso: string) => (Date.parse(iso) / 1000 + IST) as UTCTimestamp;
const card = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 } as const;
const color = (s: string) => (s === "BULLISH" ? "#4ade80" : s === "BEARISH" ? "#f87171" : s === "NEUTRAL" ? "#fbbf24" : "#888");
const yn = (b: boolean | null) => (b == null ? "–" : b ? "above" : "below");
const structure = (bos: number, sweep: number) =>
  bos ? (bos > 0 ? "BOS ↑" : "BOS ↓") : sweep ? (sweep > 0 ? "sweep ↑" : "sweep ↓") : "–";

export function NiftyChart() {
  const [tf, setTf] = useState("10m");
  const box = useRef<HTMLDivElement>(null);
  const refs = useRef<{ chart: IChartApi; c: ISeriesApi<"Candlestick">; lines: ISeriesApi<"Line">[] } | null>(null);

  useEffect(() => {
    const chart = createChart(box.current!, { height: 380, layout: { background: { color: "#171a21" }, textColor: "#ccc" },
      grid: { vertLines: { color: "#222" }, horzLines: { color: "#222" } }, timeScale: { timeVisible: true } });
    const c = chart.addCandlestickSeries();
    const lines = ["#60a5fa", "#f472b6", "#fbbf24"].map(col => chart.addLineSeries({ color: col, lineWidth: 1, priceLineVisible: false }));
    refs.current = { chart, c, lines };
    const ro = new ResizeObserver(() => chart.applyOptions({ width: box.current!.clientWidth }));
    ro.observe(box.current!);
    return () => { ro.disconnect(); chart.remove(); };
  }, []);

  useEffect(() => {
    const load = async () => {
      const [cs, snaps] = await Promise.all([
        api<Candle[]>(`/api/candles/nifty?tf=${tf}&limit=400`),
        api<Snap[]>(`/api/indicators/nifty/history?tf=${tf}&limit=400`),
      ]).catch(() => [[], []] as [Candle[], Snap[]]);
      const r = refs.current;
      if (!r) return;
      r.c.setData(cs.map(x => ({ time: t(x.ts), open: x.open, high: x.high, low: x.low, close: x.close })));
      const keys: (keyof Snap)[] = ["wma_fast", "wma_slow", "ema_trend"];
      keys.forEach((k, i) => r.lines[i].setData(snaps.filter(s => s[k] != null).map(s => ({ time: t(s.ts), value: s[k] as number }))));
      r.c.setMarkers(snaps.filter(s => s.bos || s.sweep).map((s): SeriesMarker<Time> => {
        const up = (s.bos || s.sweep) > 0;
        return {
          time: t(s.ts), position: up ? "belowBar" : "aboveBar", color: up ? "#4ade80" : "#f87171",
          shape: s.bos ? (up ? "arrowUp" : "arrowDown") : "circle", text: structure(s.bos, s.sweep),
        };
      }));
    };
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [tf]);

  return (
    <div style={card}>
      <b>NIFTY 50</b>{" "}
      {TFS.map(x => (
        <button key={x} onClick={() => setTf(x)} style={{ marginLeft: 4, fontWeight: x === tf ? 700 : 400 }}>{x}</button>
      ))}
      <span style={{ fontSize: 11, opacity: 0.6, marginLeft: 12 }}>
        <span style={{ color: "#60a5fa" }}>WMA3</span> · <span style={{ color: "#f472b6" }}>WMA10</span> ·{" "}
        <span style={{ color: "#fbbf24" }}>EMA50</span> · completed candles only, IST
      </span>
      <div ref={box} style={{ marginTop: 8 }} />
    </div>
  );
}

export function MtfTable() {
  const [m, setM] = useState<MTF | null>(null);
  useEffect(() => {
    const load = () => api<MTF>("/api/mtf").then(setM).catch(() => {});
    load();
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, []);
  if (!m) return <div style={card}>Multi-timeframe: waiting for candle worker…</div>;
  return (
    <div style={card}>
      <b>Multi-timeframe</b>{" "}
      <span style={{ color: color(m.aligned_direction) }}>{m.active} + {m.higher}: {m.aligned_direction}</span>
      {m.conflicts.length > 0 && <span style={{ color: "#fbbf24" }}> · conflicts: {m.conflicts.join(", ")}</span>}
      <table style={{ width: "100%", fontSize: 12, marginTop: 8, textAlign: "center" }}>
        <thead style={{ opacity: 0.6 }}><tr><th>TF</th><th>Trend</th><th>WMA3 vs 10</th><th>EMA50</th><th>VWAP (fut)</th>
          <th>Rel vol (fut)</th><th>Candle</th><th>Structure</th><th>Last close</th></tr></thead>
        <tbody>
          {TFS.map(tf => {
            const v = m.views[tf];
            if (!v) return null;
            return (
              <tr key={tf} style={{ fontWeight: tf === m.active ? 700 : 400 }}>
                <td>{tf}{tf === m.active ? " (active)" : ""}</td>
                <td style={{ color: color(v.trend) }}>{v.trend}</td>
                <td>{v.wma_cross > 0 ? "above" : v.wma_cross < 0 ? "below" : "–"}</td>
                <td>{yn(v.above_ema)}</td><td>{yn(v.above_vwap)}</td>
                <td>{v.rel_volume == null ? "–" : v.rel_volume.toFixed(2)}</td>
                <td>{v.bullish_candle ? "bullish" : v.bearish_candle ? "bearish" : "–"}</td>
                <td>{structure(v.bos, v.sweep)}</td>
                <td style={{ opacity: 0.6 }}>{v.ts ? new Date(v.ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" }) : "–"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
