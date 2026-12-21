// Pure helpers for the results ledger. Every figure shown comes from the results file.

export const KINDS = ["invalid_json", "schema_violation", "wrong_tool", "wrong_value", "tool_error", "loop"] as const;
export type Kind = (typeof KINDS)[number];
export type Split = "all" | "dev" | "held_out";

export interface ArmSummary {
  n_tasks: number;
  n_excluded_tasks: number;
  valid_runs: number;
  excluded_runs: number;
  task_success: { k: number; n: number; rate: number | null; ci: [number, number] };
  pass_k: { k: number; n: number; required_runs: number };
  temp0: { k: number; n: number };
  errors: Record<Kind, number>;
  error_total: number;
  error_rate: number | null;
  retries_mean: number | null;
  steps_mean: number | null;
  latency_ms_mean: number | null;
}

export interface Comparison {
  pair: string;
  x: string;
  y: string;
  n_paired: number;
  x_only: number;
  y_only: number;
  p_value: number;
  effect_points: number | null;
  intervals_overlap: boolean;
}

export interface TaskOutcome {
  split: string;
  outcome: "success" | "fail" | "excluded";
  successes: number;
  valid: number;
  kinds: Record<Kind, number>;
}

export interface ResultsFile {
  timestamp: string;
  fake: boolean;
  git_sha: string;
  config: { runs_per_task: number };
  models: Record<string, { tag: string; digest: string }>;
  arms: Record<string, { label: string; tag: string; splits: Record<Split, ArmSummary> }>;
  comparisons: Record<Split, Comparison[]>;
  per_task: Record<string, Record<string, TaskOutcome>>;
}

export interface Row {
  arm: string;
  label: string;
  tag: string;
  k: number;
  n: number;
  rate: number | null;
  ci: [number, number];
  passK: number;
  passN: number;
  errors: Record<Kind, number>;
  errorTotal: number;
  errorRate: number | null;
  excludedRuns: number;
}

export function summaryToRows(file: ResultsFile, split: Split): Row[] {
  return Object.entries(file.arms).map(([arm, info]) => {
    const s = info.splits[split];
    return {
      arm, label: info.label, tag: info.tag,
      k: s.task_success.k, n: s.task_success.n, rate: s.task_success.rate, ci: s.task_success.ci,
      passK: s.pass_k.k, passN: s.pass_k.n,
      errors: s.errors, errorTotal: s.error_total, errorRate: s.error_rate, excludedRuns: s.excluded_runs,
    };
  });
}

export function intervalsOverlap(a: [number, number], b: [number, number]): boolean {
  return a[0] <= b[1] && b[0] <= a[1];
}

export function honestReading(comparisons: Comparison[]): string {
  const main = comparisons.find((c) => c.pair === "B_vs_A") ?? comparisons[0];
  if (!main) return "No paired comparison is available for the arms in this file.";
  if (main.n_paired === 0 || main.effect_points === null) return `${main.pair}: no paired tasks survived exclusion.`;
  const effect = `${main.effect_points >= 0 ? "+" : ""}${main.effect_points.toFixed(1)} points`;
  const p = main.p_value.toFixed(4);
  if (main.intervals_overlap) {
    return `Intervals overlap: ${main.pair} differs by ${effect} (exact McNemar p = ${p}) on ${main.n_paired} paired tasks. At this sample size treat it as noise.`;
  }
  return `Intervals do not overlap: ${main.pair} differs by ${effect} (exact McNemar p = ${p}) on ${main.n_paired} paired tasks. This is a small sample, so read it cautiously.`;
}

export type TileState = "success" | "fail" | "excluded";

export function tileState(outcome: string): TileState {
  return outcome === "success" ? "success" : outcome === "excluded" ? "excluded" : "fail";
}

export function fmtPct(x: number | null): string {
  return x === null ? "n/a" : `${(x * 100).toFixed(1)}%`;
}

export function kindSegments(errors: Record<Kind, number>): { kind: Kind; share: number }[] {
  const total = KINDS.reduce((sum, k) => sum + errors[k], 0);
  return KINDS.map((kind) => ({ kind, share: total === 0 ? 0 : errors[kind] / total }));
}

export function taskIds(file: ResultsFile, split: Split): string[] {
  const first = Object.values(file.per_task)[0] ?? {};
  return Object.entries(first)
    .filter(([, o]) => split === "all" || o.split === split)
    .map(([id]) => id)
    .sort();
}
