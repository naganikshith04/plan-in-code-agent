// Pure reducer for the live trace. Nothing here touches the DOM or the network.

export type ApiEvent = { seq: number; type: string; [key: string]: unknown };

export type CellStatus = "pending" | "running" | "retry" | "done" | "failed";

export interface Cell {
  id: string;
  tool: string;
  status: CellStatus;
  attempt: number;
  maxAttempts: number;
  lamp: boolean;
  message: string | null;
  raw: string | null;
  args: Record<string, unknown> | null;
  result: unknown;
  errors: unknown[];
  kind: string | null;
  schema: unknown;
  latencyMs: number | null;
}

export type LaneStatus = "idle" | "running" | "ok" | "failed" | "crashed";

export interface LaneState {
  status: LaneStatus;
  arm: string | null;
  task: string;
  cells: Cell[];
  retries: number;
  failures: number;
  answer: string | null;
  error: string | null;
}

export const initialLane: LaneState = {
  status: "idle",
  arm: null,
  task: "",
  cells: [],
  retries: 0,
  failures: 0,
  answer: null,
  error: null,
};

export function blankCell(id: string, tool: string, status: CellStatus = "pending"): Cell {
  return {
    id, tool, status, attempt: 0, maxAttempts: 0, lamp: false, message: null, raw: null,
    args: null, result: null, errors: [], kind: null, schema: null, latencyMs: null,
  };
}

function patchCell(state: LaneState, id: string, patch: (c: Cell) => Cell, fallbackTool = "?"): LaneState {
  const exists = state.cells.some((c) => c.id === id);
  const cells = exists
    ? state.cells.map((c) => (c.id === id ? patch(c) : c))
    : [...state.cells, patch(blankCell(id, fallbackTool, "running"))];
  return { ...state, cells };
}

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : JSON.stringify(v));
const obj = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;

export function applyEvent(state: LaneState, ev: ApiEvent): LaneState {
  const step = str(ev.step);
  switch (ev.type) {
    case "run_started": {
      const plan = Array.isArray(ev.plan) ? (ev.plan as { id: string; tool: string }[]) : [];
      return {
        ...initialLane,
        status: "running",
        arm: str(ev.arm),
        task: str(ev.task),
        cells: plan.map((p) => blankCell(p.id, p.tool)),
      };
    }
    case "step_started":
      return patchCell(
        state, step,
        (c) => ({ ...c, tool: str(ev.tool), status: "running", schema: ev.schema ?? null }),
        str(ev.tool),
      );
    case "attempt":
      return patchCell(state, step, (c) => ({
        ...c,
        attempt: Number(ev.attempt),
        maxAttempts: Number(ev.max_attempts),
        raw: typeof ev.raw_output === "string" ? ev.raw_output : c.raw,
        args: obj(ev.parsed_args) ?? c.args,
        lamp: ev.parsed_args != null || c.lamp,
        result: ev.result ?? c.result,
        latencyMs: typeof ev.latency_ms === "number" ? ev.latency_ms : c.latencyMs,
      }));
    case "validation_error":
      return {
        ...patchCell(state, step, (c) => ({
          ...c,
          status: "retry",
          message: str(ev.message),
          errors: Array.isArray(ev.errors) ? ev.errors : [],
        })),
        retries: state.retries + 1,
      };
    case "step_done":
      return patchCell(state, step, (c) => ({
        ...c,
        status: "done",
        attempt: Number(ev.attempts),
        args: obj(ev.args) ?? c.args,
        result: ev.result ?? c.result,
      }));
    case "step_failed":
      return {
        ...patchCell(state, step, (c) => ({ ...c, status: "failed", kind: str(ev.kind), message: str(ev.detail) })),
        failures: state.failures + 1,
      };
    case "run_done": {
      const status = ev.status === "ok" || ev.status === "failed" || ev.status === "crashed" ? ev.status : "failed";
      return { ...state, status, answer: ev.answer == null ? null : str(ev.answer), error: ev.error == null ? null : str(ev.error) };
    }
    default:
      return state; // heartbeat and unknown events never change the lane
  }
}

export function replay(events: ApiEvent[], upTo: number = events.length): LaneState {
  return events.slice(0, upTo).reduce(applyEvent, initialLane);
}

export function doneCount(state: LaneState): number {
  return state.cells.filter((c) => c.status === "done").length;
}
