"use client";

import { useCallback, useEffect, useState } from "react";
import type { CSSProperties } from "react";

import { ApiFailure, apiPort, getJson } from "../../lib/api.ts";
import { KINDS, fmtPct, honestReading, kindSegments, summaryToRows, taskIds, tileState } from "../../lib/results.ts";
import type { ResultsFile, Split } from "../../lib/results.ts";

type Load = { state: "loading" } | { state: "empty" } | { state: "error"; message: string } | { state: "ready"; file: ResultsFile };
type Metric = "outcome" | "kinds";

const SPLITS: { key: Split; label: string }[] = [
  { key: "all", label: "All tasks" },
  { key: "dev", label: "Dev" },
  { key: "held_out", label: "Held-out" },
];

function TileIcon({ state }: { state: "success" | "fail" | "excluded" }) {
  if (state === "success") return <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M2 7.5l3 3 7-7" fill="none" stroke="currentColor" strokeWidth="2" /></svg>;
  if (state === "fail") return <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M3 3l8 8M11 3l-8 8" fill="none" stroke="currentColor" strokeWidth="2" /></svg>;
  return <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M2 12L12 2M2 7l5-5M7 12l5-5" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
}

export default function ResultsPage() {
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [split, setSplit] = useState<Split>("all");
  const [metric, setMetric] = useState<Metric>("outcome");

  const fetchSummary = useCallback(async () => {
    setLoad({ state: "loading" });
    try {
      setLoad({ state: "ready", file: await getJson<ResultsFile>("/eval/summary") });
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 404) setLoad({ state: "empty" });
      else setLoad({ state: "error", message: `Can't reach the runner on :${apiPort()}` });
    }
  }, []);

  useEffect(() => { void fetchSummary(); }, [fetchSummary]);

  if (load.state === "loading") return <><h1>Results ledger</h1><p className="empty-state" role="status">Loading results from the runner…</p></>;
  if (load.state === "empty") return <><h1>Results ledger</h1><p className="empty-state">No eval results. Run the eval.</p></>;
  if (load.state === "error") {
    return (
      <>
        <h1>Results ledger</h1>
        <div className="notice error" role="alert">{load.message}<button type="button" onClick={() => void fetchSummary()}>Retry</button></div>
      </>
    );
  }

  const { file } = load;
  const rows = summaryToRows(file, split);
  const ids = taskIds(file, split);
  const arms = Object.keys(file.arms);
  const comparisons = file.comparisons[split];

  return (
    <>
      <h1>Results ledger</h1>
      <p className="lede">
        Task success is the majority outcome over {file.config.runs_per_task} repeats per task, with 95 percent Wilson intervals.
        Crashed runs are excluded and hatched, never counted as a zero.
      </p>
      {file.fake && <div className="notice error" role="alert">This file comes from a scripted pipeline check, not from a model. Do not read it as a result.</div>}

      <div className="controls" style={{ gridTemplateColumns: "auto auto 1fr" }}>
        <div className="seg" role="group" aria-label="Task split">
          {SPLITS.map((s) => <button type="button" key={s.key} aria-pressed={split === s.key} onClick={() => setSplit(s.key)}>{s.label}</button>)}
        </div>
        <div className="seg" role="group" aria-label="Metric">
          <button type="button" aria-pressed={metric === "outcome"} onClick={() => setMetric("outcome")}>Task outcomes</button>
          <button type="button" aria-pressed={metric === "kinds"} onClick={() => setMetric("kinds")}>Failure kinds</button>
        </div>
      </div>

      <p className="reading" role="note">{honestReading(comparisons)}</p>

      <div className="table-wrap">
        <table>
          <caption className="legend">Arms, split: {split}</caption>
          <thead>
            <tr>
              <th>Arm</th><th className="num">Success</th><th>Wilson interval</th><th className="num">pass^k</th>
              <th className="num">Errors</th><th className="num">Error rate</th>
              {KINDS.map((k) => <th className="num" key={k}>{k}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.arm}>
                <td><b>{r.arm}</b> {r.label}<div className="mono" style={{ color: "var(--muted)" }}>{r.tag}</div></td>
                <td className="num">{r.k}/{r.n} ({fmtPct(r.rate)})</td>
                <td>
                  <div className="range" role="img" aria-label={`interval ${fmtPct(r.ci[0])} to ${fmtPct(r.ci[1])}`}>
                    <i style={{ left: `${r.ci[0] * 100}%`, width: `${(r.ci[1] - r.ci[0]) * 100}%` }} />
                  </div>
                  <span style={{ color: "var(--muted)", fontSize: 12 }}>{fmtPct(r.ci[0])} to {fmtPct(r.ci[1])}</span>
                </td>
                <td className="num">{r.passK}/{r.passN}</td>
                <td className="num">{r.errorTotal}</td>
                <td className="num">{fmtPct(r.errorRate)}</td>
                {KINDS.map((k) => <td className="num" key={k}>{r.errors[k]}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>Paired comparisons</h2>
      {comparisons.length === 0 ? <p className="empty-state">No paired comparison for these arms.</p> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Pair</th><th className="num">Paired tasks</th><th className="num">Only first wins</th><th className="num">Only second wins</th><th className="num">Effect (points)</th><th className="num">McNemar p</th><th>Intervals</th></tr></thead>
            <tbody>
              {comparisons.map((c) => (
                <tr key={c.pair}>
                  <td>{c.x} vs {c.y}</td><td className="num">{c.n_paired}</td><td className="num">{c.x_only}</td><td className="num">{c.y_only}</td>
                  <td className="num">{c.effect_points === null ? "n/a" : c.effect_points.toFixed(1)}</td>
                  <td className="num">{c.p_value.toFixed(4)}</td><td>{c.intervals_overlap ? "overlap" : "do not overlap"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2>{metric === "outcome" ? "Task by arm" : "Failure kinds by arm"}</h2>
      {metric === "outcome" ? (
        <>
          <div className="legend">
            <span><span className="tile success" style={{ display: "inline-grid", width: 22, height: 18 }}><TileIcon state="success" /></span> passed</span>
            <span><span className="tile fail" style={{ display: "inline-grid", width: 22, height: 18 }}><TileIcon state="fail" /></span> failed</span>
            <span><span className="tile excluded" style={{ display: "inline-grid", width: 22, height: 18 }}><TileIcon state="excluded" /></span> excluded (crashed)</span>
          </div>
          <div className="matrix" style={{ "--arms": arms.length } as CSSProperties}>
            <div className="matrix-row" aria-hidden="true"><span />{arms.map((a) => <b key={a} style={{ textAlign: "center" }}>{a}</b>)}</div>
            {ids.map((id) => (
              <div className="matrix-row" key={id}>
                <span className="mono" style={{ color: "var(--muted)" }}>{id}</span>
                {arms.map((a) => {
                  const o = file.per_task[a][id];
                  const st = tileState(o.outcome);
                  return (
                    <span key={a} className={`tile ${st}`} title={`${id}, arm ${a}: ${st === "excluded" ? "excluded" : st} (${o.successes}/${o.valid} runs)`}
                      role="img" aria-label={`${id} arm ${a} ${st}`}><TileIcon state={st} /></span>
                  );
                })}
              </div>
            ))}
          </div>
        </>
      ) : (
        <>
          <div className="legend">{KINDS.map((k, i) => <span key={k}><span className={`k${i}`} style={{ display: "inline-block", width: 12, height: 12, borderRadius: 2, marginRight: 6 }} />{k}</span>)}</div>
          <div className="bars">
            {rows.map((r) => (
              <div key={r.arm}>
                <div style={{ marginBottom: 4 }}>{r.arm} · {r.errorTotal} errors</div>
                <div className="bar" role="img" aria-label={`failure kinds for arm ${r.arm}`}>
                  {kindSegments(r.errors).map((s, i) => <span key={s.kind} className={`k${i}`} style={{ flexGrow: s.share }} title={`${s.kind}: ${r.errors[s.kind]}`} />)}
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </>
  );
}
