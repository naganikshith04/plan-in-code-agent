import assert from "node:assert/strict";
import { test } from "node:test";

import { applyEvent, initialLane, replay } from "./events.ts";
import type { ApiEvent } from "./events.ts";

const started: ApiEvent = {
  seq: 0, type: "run_started", arm: "code", task: "t", plan: [{ id: "s1", tool: "kv_set" }, { id: "s2", tool: "kv_get" }],
};

const retryRun: ApiEvent[] = [
  started,
  { seq: 1, type: "step_started", step: "s1", idx: 0, tool: "kv_set", schema: { type: "object" } },
  { seq: 2, type: "attempt", step: "s1", attempt: 1, max_attempts: 3, raw_output: '{"key":"a"}', parsed_args: { key: "a" }, result: null, latency_ms: 4 },
  { seq: 3, type: "validation_error", step: "s1", attempt: 1, message: "`value` is required", errors: [{ path: "value" }] },
  { seq: 4, type: "attempt", step: "s1", attempt: 2, max_attempts: 3, raw_output: '{"key":"a","value":"1"}', parsed_args: { key: "a", value: "1" }, result: { value: "1" }, latency_ms: 5 },
  { seq: 5, type: "step_done", step: "s1", tool: "kv_set", attempts: 2, args: { key: "a", value: "1" }, result: { value: "1" } },
  { seq: 6, type: "step_started", step: "s2", idx: 1, tool: "kv_get", schema: {} },
  { seq: 7, type: "step_failed", step: "s2", kind: "tool_error", detail: "key not found", attempts: 1 },
  { seq: 8, type: "run_done", status: "failed", answer: null, error: null },
];

test("run_started lays out fixed slots from the plan", () => {
  const s = applyEvent(initialLane, started);
  assert.equal(s.status, "running");
  assert.deepEqual(s.cells.map((c) => [c.id, c.status]), [["s1", "pending"], ["s2", "pending"]]);
});

test("step start marks the cell running and keeps its schema", () => {
  const s = replay(retryRun, 2);
  assert.equal(s.cells[0].status, "running");
  assert.deepEqual(s.cells[0].schema, { type: "object" });
});

test("model-owned lane appends cells as the loop chooses steps", () => {
  let s = applyEvent(initialLane, { seq: 0, type: "run_started", arm: "model", task: "t", plan: null });
  assert.equal(s.cells.length, 0);
  s = applyEvent(s, { seq: 1, type: "step_started", step: "c1", idx: 0, tool: "calc", schema: {} });
  assert.deepEqual(s.cells.map((c) => c.tool), ["calc"]);
});

test("validation error turns the cell into a retry with the validator message and counter", () => {
  const s = replay(retryRun, 4);
  const cell = s.cells[0];
  assert.equal(cell.status, "retry");
  assert.equal(cell.message, "`value` is required");
  assert.equal(`${cell.attempt}/${cell.maxAttempts}`, "1/3");
  assert.equal(s.retries, 1);
  assert.equal(cell.lamp, true);
});

test("a retried step that succeeds ends done on its final attempt", () => {
  const cell = replay(retryRun, 6).cells[0];
  assert.equal(cell.status, "done");
  assert.equal(cell.attempt, 2);
});

test("failure marks the cell failed and counts it", () => {
  const s = replay(retryRun);
  assert.equal(s.cells[1].status, "failed");
  assert.equal(s.cells[1].kind, "tool_error");
  assert.equal(s.failures, 1);
});

test("run_done records status and answer", () => {
  const s = applyEvent(replay(retryRun, 8), { seq: 8, type: "run_done", status: "ok", answer: "42", error: null });
  assert.equal(s.status, "ok");
  assert.equal(s.answer, "42");
});

test("heartbeats are ignored and the reducer does not mutate its input", () => {
  const before = replay(retryRun, 3);
  const snapshot = JSON.stringify(before);
  const after = applyEvent(before, { seq: 99, type: "heartbeat" });
  assert.equal(after, before);
  applyEvent(before, retryRun[3]);
  assert.equal(JSON.stringify(before), snapshot);
});

test("replay equals folding the live events one by one", () => {
  let live = initialLane;
  for (const ev of retryRun) live = applyEvent(live, ev);
  assert.deepEqual(replay(retryRun), live);
  assert.deepEqual(replay(retryRun, 0), initialLane);
});
