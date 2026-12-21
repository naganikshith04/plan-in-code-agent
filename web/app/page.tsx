"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import { API, ApiFailure, apiPort, getJson, postRun } from "../lib/api.ts";
import { replay } from "../lib/events.ts";
import type { ApiEvent, Cell, LaneState } from "../lib/events.ts";

type LaneKey = "code" | "model";
type Logs = Record<LaneKey, ApiEvent[]>;
type Action =
  | { t: "reset" }
  | { t: "event"; lane: LaneKey; ev: ApiEvent }
  | { t: "load"; lane: LaneKey; events: ApiEvent[] };

interface TaskRow { id: string; text: string; split: string; kind_label: string }

const TYPES = ["run_started", "step_started", "attempt", "validation_error", "step_done", "step_failed", "run_done", "heartbeat"];
const MIN_SLOTS = 4;
const LANES: { key: LaneKey; title: string; sub: string }[] = [
  { key: "code", title: "Code-owned", sub: "plan fixed in code" },
  { key: "model", title: "Model-owned", sub: "model picks each step" },
];

function logsReducer(state: Logs, action: Action): Logs {
  switch (action.t) {
    case "reset":
      return { code: [], model: [] };
    case "event":
      return action.ev.type === "heartbeat" ? state : { ...state, [action.lane]: [...state[action.lane], action.ev] };
    case "load":
      return { ...state, [action.lane]: action.events };
  }
}

function openStream(runId: number, replayMode: boolean, onEvent: (ev: ApiEvent) => void, onEnd: () => void): () => void {
  const es = new EventSource(`${API}/runs/${runId}/events${replayMode ? "?replay=1" : ""}`);
  for (const type of TYPES) {
    es.addEventListener(type, (m) => {
      onEvent(JSON.parse((m as MessageEvent).data) as ApiEvent);
      if (type === "run_done") {
        es.close();
        onEnd();
      }
    });
  }
  es.onerror = () => {
    es.close();
    onEnd();
  };
  return () => es.close();
}

function collect(runId: number): Promise<ApiEvent[]> {
  return new Promise((resolve) => {
    const events: ApiEvent[] = [];
    openStream(runId, true, (ev) => { if (ev.type !== "heartbeat") events.push(ev); }, () => resolve(events));
  });
}

function CellView({ cell, selected, current, onSelect }: { cell: Cell; selected: boolean; current: boolean; onSelect: () => void }) {
  const label =
    cell.status === "retry" ? `retry ${cell.attempt}/${cell.maxAttempts}`
    : cell.status === "failed" ? "failed"
    : cell.status === "done" ? "done"
    : cell.status === "running" ? "running" : "waiting";
  return (
    <div className="slot">
      <button
        type="button"
        className={`cell ${cell.status}${current ? " current" : ""}`}
        aria-pressed={selected}
        aria-label={`${cell.tool}, ${label}. Open details`}
        onClick={onSelect}
      >
        <span className="tool">{cell.tool}</span>
        <span className="meta">
          <span>{cell.id} · {label}</span>
          <span className={`lamp${cell.lamp ? " on" : ""}`} title={cell.lamp ? "arguments filled by the model" : "no model-filled arguments"} />
        </span>
      </button>
      {cell.status === "retry" && (
        <div className="tray" role="status">
          <span className="counter">{cell.attempt}/{cell.maxAttempts}</span>{cell.message}
        </div>
      )}
      {cell.status === "failed" && cell.message && <div className="tray" style={{ borderColor: "var(--violet)", color: "var(--violet)" }}>{cell.kind}: {cell.message}</div>}
    </div>
  );
}

export default function ScorePage() {
  const [tasks, setTasks] = useState<TaskRow[]>([]);
  const [models, setModels] = useState<string[]>([]);
  const [taskId, setTaskId] = useState("");
  const [text, setText] = useState("");
  const [model, setModel] = useState("");
  const [logs, dispatch] = useReducer(logsReducer, { code: [], model: [] });
  const [cursor, setCursor] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [offline, setOffline] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [selected, setSelected] = useState<{ lane: LaneKey; id: string } | null>(null);
  const runIds = useRef<Partial<Record<LaneKey, number>>>({});
  const closers = useRef<(() => void)[]>([]);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  const boot = useCallback(async () => {
    try {
      const [t, m] = await Promise.all([getJson<TaskRow[]>("/tasks"), getJson<{ models: string[] }>("/models")]);
      setTasks(t);
      setModels(m.models);
      setModel((cur) => cur || m.models[0] || "");
      setOffline(false);
    } catch {
      setOffline(true);
    }
  }, []);

  useEffect(() => {
    void boot();
    return () => { closers.current.forEach((c) => c()); if (timer.current) clearInterval(timer.current); };
  }, [boot]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setSelected(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const maxLen = Math.max(logs.code.length, logs.model.length);
  const lanes: Record<LaneKey, LaneState> = useMemo(
    () => ({
      code: replay(logs.code, cursor === null ? undefined : Math.min(cursor, logs.code.length)),
      model: replay(logs.model, cursor === null ? undefined : Math.min(cursor, logs.model.length)),
    }),
    [logs, cursor],
  );

  const chosen = tasks.find((t) => t.id === taskId);
  const taskText = chosen ? chosen.text : text;
  const slots = Math.max(MIN_SLOTS, lanes.code.cells.length, lanes.model.cells.length);
  const playIdx = Math.max(0, ...LANES.map((l) => lanes[l.key].cells.reduce((acc, c, i) => (c.status === "pending" ? acc : i), 0)));

  async function start() {
    closers.current.forEach((c) => c());
    closers.current = [];
    setBusy(true);
    setMessage(null);
    setSelected(null);
    setCursor(null);
    dispatch({ t: "reset" });
    const base = chosen ? { task_id: chosen.id, model } : { task: text, model };
    try {
      const [code, mdl] = await Promise.all([postRun({ ...base, arm: "code" }), postRun({ ...base, arm: "model" })]);
      runIds.current = { code, model: mdl };
      let open = 2;
      const done = () => { open -= 1; if (open === 0) setBusy(false); };
      for (const lane of ["code", "model"] as LaneKey[]) {
        closers.current.push(openStream(runIds.current[lane]!, false, (ev) => dispatch({ t: "event", lane, ev }), done));
      }
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiFailure) setMessage(err.message);
      else setOffline(true);
    }
  }

  async function replayRuns() {
    const ids = runIds.current;
    if (ids.code === undefined || ids.model === undefined) return;
    setBusy(true);
    const [code, mdl] = await Promise.all([collect(ids.code), collect(ids.model)]);
    dispatch({ t: "load", lane: "code", events: code });
    dispatch({ t: "load", lane: "model", events: mdl });
    const total = Math.max(code.length, mdl.length);
    let pos = 0;
    setCursor(0);
    if (timer.current) clearInterval(timer.current);
    timer.current = setInterval(() => {
      pos += 1;
      if (pos >= total) {
        if (timer.current) clearInterval(timer.current);
        setCursor(null);
        setBusy(false);
      } else setCursor(pos);
    }, 350);
  }

  const idle = maxLen === 0;
  const picked = selected ? lanes[selected.lane].cells.find((c) => c.id === selected.id) ?? null : null;

  return (
    <>
      <h1>Score: who owns the plan?</h1>
      <p className="lede">
        The same task, tools and limits run twice. In the top lane code fixes the steps and the model only fills the arguments.
        In the bottom lane the model chooses every step. Sample sizes are small; the evaluated numbers live on the <Link href="/results">Results</Link> page.
      </p>

      {offline && (
        <div className="notice error" role="alert">
          Can&apos;t reach the runner on :{apiPort()}. Start it with <code>python -m pica.api</code>.
          <button type="button" onClick={() => void boot()}>Retry</button>
        </div>
      )}
      {message && <div className="notice error" role="alert">{message}</div>}

      <form className="controls" onSubmit={(e) => { e.preventDefault(); void start(); }}>
        <label>Task
          <select value={taskId} onChange={(e) => setTaskId(e.target.value)}>
            <option value="">Write my own task</option>
            {tasks.map((t) => <option key={t.id} value={t.id}>{t.id} · {t.kind_label}</option>)}
          </select>
        </label>
        <label>Task text
          <input value={taskText} readOnly={Boolean(chosen)} maxLength={2000} onChange={(e) => setText(e.target.value)} placeholder="Store the value 42 under the key 'answer' and then read it back." />
        </label>
        <label>Model
          <select value={model} onChange={(e) => setModel(e.target.value)}>
            {models.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
        <button type="submit" className="primary" disabled={busy || offline || taskText.trim().length < 3 || !model}>
          {busy ? "Running" : "Run both lanes"}
        </button>
      </form>

      <section className="score" aria-label="Step score">
        {idle && <p className="empty-state">No score yet. Pick a task and press Run.</p>}
        {LANES.map(({ key, title, sub }) => (
          <div className="lane" key={key}>
            <div className="lane-label"><strong>{title}</strong>{sub}</div>
            <div className="slots">
              {Array.from({ length: slots }, (_, i) => {
                const cell = lanes[key].cells[i];
                return cell ? (
                  <CellView key={cell.id} cell={cell} current={i === playIdx && lanes[key].status === "running"}
                    selected={selected?.lane === key && selected.id === cell.id} onSelect={() => setSelected({ lane: key, id: cell.id })} />
                ) : <div className="slot empty" key={`e${i}`} aria-hidden="true" />;
              })}
              <div className="playhead" style={{ transform: `translateX(calc(${playIdx} * (var(--slot-w) + var(--slot-gap)) - 5px))` }} aria-hidden="true" />
            </div>
          </div>
        ))}
      </section>

      <div className="scrub">
        <button type="button" onClick={() => void replayRuns()} disabled={busy || runIds.current.code === undefined || maxLen === 0}>Replay logged run</button>
        <label style={{ flex: 1 }}>
          <span>Scrub the trace</span>
          <input type="range" min={0} max={maxLen} value={cursor ?? maxLen} disabled={maxLen === 0}
            onChange={(e) => { if (timer.current) clearInterval(timer.current); setCursor(Number(e.target.value)); }} />
        </label>
        <button type="button" onClick={() => setCursor(null)} disabled={cursor === null}>Back to live</button>
      </div>

      <div className="strip" aria-label="Live numbers">
        {LANES.map(({ key, title }) => (
          <span key={key}>
            {title}: <b>{lanes[key].cells.filter((c) => c.status === "done").length}</b> steps done,{" "}
            <b>{lanes[key].retries}</b> retries, <b>{lanes[key].failures}</b> failed, run {lanes[key].status}
            {lanes[key].answer !== null && <> · answer <b className="mono">{lanes[key].answer}</b></>}
          </span>
        ))}
        <span className="small-sample">n={tasks.length || "…"}, small sample</span>
      </div>

      {picked && selected && (
        <aside className="drawer" aria-label="Step details">
          <button type="button" onClick={() => setSelected(null)} autoFocus>Close</button>
          <h2>{picked.tool} <span className="mono">{picked.id}</span></h2>
          <p>Status: {picked.status}. Attempt {picked.attempt} of {picked.maxAttempts || "n/a"}.</p>
          <h3>Schema</h3><pre>{JSON.stringify(picked.schema, null, 2) ?? "none"}</pre>
          <h3>Raw model output</h3><pre>{picked.raw === null || picked.raw === "" ? "none (no model call for this step)" : picked.raw}</pre>
          <h3>Validation error</h3><pre>{picked.message ?? "none"}{picked.errors.length > 0 ? "\n" + JSON.stringify(picked.errors, null, 2) : ""}</pre>
          <h3>Arguments</h3><pre>{JSON.stringify(picked.args, null, 2) ?? "none"}</pre>
          <h3>Result</h3><pre>{JSON.stringify(picked.result, null, 2) ?? "none"}</pre>
        </aside>
      )}
    </>
  );
}
