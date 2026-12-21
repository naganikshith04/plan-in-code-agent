import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

import { honestReading, intervalsOverlap, kindSegments, summaryToRows, tileState } from "./results.ts";
import type { ArmSummary, Comparison, ResultsFile } from "./results.ts";

function summary(k: number, n: number, ci: [number, number]): ArmSummary {
  return {
    n_tasks: n, n_excluded_tasks: 0, valid_runs: n, excluded_runs: 0,
    task_success: { k, n, rate: k / n, ci }, pass_k: { k: 1, n: 2, required_runs: 5 }, temp0: { k, n },
    errors: { invalid_json: 1, schema_violation: 2, wrong_tool: 0, wrong_value: 1, tool_error: 0, loop: 0 },
    error_total: 4, error_rate: 0.5, retries_mean: 0, steps_mean: 2, latency_ms_mean: 10,
  };
}

const file = {
  timestamp: "t", fake: true, git_sha: "x", config: { runs_per_task: 5 }, models: {},
  arms: {
    A: { label: "alpha", tag: "m", splits: { all: summary(3, 10, [0.1, 0.6]), dev: summary(3, 10, [0.1, 0.6]), held_out: summary(3, 10, [0.1, 0.6]) } },
    B: { label: "beta", tag: "m", splits: { all: summary(8, 10, [0.5, 0.9]), dev: summary(8, 10, [0.5, 0.9]), held_out: summary(8, 10, [0.5, 0.9]) } },
  },
  comparisons: { all: [], dev: [], held_out: [] },
  per_task: {},
} as unknown as ResultsFile;

const comp = (overlap: boolean): Comparison => ({
  pair: "B_vs_A", x: "B", y: "A", n_paired: 10, x_only: 5, y_only: 0, p_value: 0.0625, effect_points: 50, intervals_overlap: overlap,
});

test("summaryToRows maps every arm and keeps figures from the file", () => {
  const rows = summaryToRows(file, "all");
  assert.deepEqual(rows.map((r) => r.arm), ["A", "B"]);
  assert.equal(rows[1].k, 8);
  assert.deepEqual(rows[0].ci, [0.1, 0.6]);
  assert.equal(rows[0].errorTotal, 4);
});

test("interval overlap logic", () => {
  assert.equal(intervalsOverlap([0.1, 0.6], [0.5, 0.9]), true);
  assert.equal(intervalsOverlap([0.1, 0.3], [0.5, 0.9]), false);
});

test("the honest-reading sentence is cautious when intervals overlap", () => {
  assert.match(honestReading([comp(true)]), /^Intervals overlap/);
  assert.match(honestReading([comp(true)]), /noise/);
  assert.match(honestReading([comp(false)]), /^Intervals do not overlap/);
  assert.match(honestReading([]), /No paired comparison/);
  assert.match(honestReading([{ ...comp(true), n_paired: 0, effect_points: null }]), /no paired tasks/);
});

test("tile state mapping", () => {
  assert.equal(tileState("success"), "success");
  assert.equal(tileState("fail"), "fail");
  assert.equal(tileState("excluded"), "excluded");
  assert.equal(tileState("anything else"), "fail");
});

test("failure-kind segments sum to one, or zero when there are no errors", () => {
  const segs = kindSegments(summary(1, 1, [0, 1]).errors);
  assert.ok(Math.abs(segs.reduce((s, x) => s + x.share, 0) - 1) < 1e-9);
  const none = kindSegments({ invalid_json: 0, schema_violation: 0, wrong_tool: 0, wrong_value: 0, tool_error: 0, loop: 0 });
  assert.equal(none.reduce((s, x) => s + x.share, 0), 0);
});

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (name === "node_modules" || name === ".next") return [];
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return sources(full);
    return /\.(ts|tsx)$/.test(name) && !name.endsWith(".test.ts") && !name.endsWith(".d.ts") ? [full] : [];
  });
}

test("no hard-coded result figures in web source", () => {
  for (const path of sources(new URL("..", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"))) {
    const text = readFileSync(path, "utf8");
    assert.doesNotMatch(text, /\d\s?%/, `${path} contains a literal percentage`);
    assert.doesNotMatch(text, /p\s*=\s*0\.\d/, `${path} contains a literal p-value`);
  }
});
