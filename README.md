# pica: plan in code

A local agent runner where **code owns the plan** and a small Ollama model only fills in each step's arguments, plus the harness to measure how much that helps compared with letting the model run its own loop.

Built with AI assistance.

## What it does

- A Python planner turns a task into a typed step graph (`Step`, `Plan`, refs like `$s1.value`, `Unbound` arguments) using a small set of generic templates and a deterministic keyword router. Anything out of scope becomes a `refuse` plan with zero tool calls.
- An executor walks the graph in topological order. For each unbound argument it asks the model with a narrow prompt and Ollama structured output (`format=<schema>`), strips fences and trailing prose, validates against the tool's JSON Schema, and re-prompts with the specific error up to a retry cap.
- A tool registry (ten tools in eight families) returns structured effects (`value`, `changed`, `diff`), confines file tools to a per-run temp sandbox and caps output size and runtime.
- Every step, attempt, validation error and failure is written to SQLite and can be replayed event for event.
- A FastAPI service streams the live trace over SSE, and a Next.js page shows it as a two-lane "score": code-owned versus model-owned.
- An evaluation harness compares four arms on a frozen 30-task suite with Wilson intervals and exact McNemar tests.

## Quickstart

```bash
# Python 3.12
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e "backend[dev]"
python -m pytest                                        # fully offline, no Ollama needed

cp .env.example .env                                    # optional: model tags, ports
ollama pull qwen2.5:3b
ollama pull qwen2.5:14b                                 # or qwen2.5:7b if VRAM is short; say so in your notes

python -m pica.api                                      # API on 127.0.0.1:8000
cd web && npm install && npm run dev                    # UI on http://localhost:3000
```

Offline pipeline check (scripted fake client, results land in `results/fake/` and are labelled as such):

```bash
python -m pica.eval.run --fake
```

Real evaluation (needs the models above; prints digests it read from Ollama):

```bash
python -m pica.eval.freeze                              # once: writes tasks/FROZEN.sha256
python -m pica.eval.run --arms A,B,C,D --runs 5 --temps 0,0.7 --large qwen2.5:14b
python -m pica.eval.report results/latest.json > docs/RESULTS.md
python -m pica.eval.adversarial --model qwen2.5:3b      # optional live prompt-injection probe
```

Web checks: `npm run typecheck`, `npm test`, `npm run build` inside `web/`.

## Architecture

```
 task text
    |
    v
 route() --> template --> Plan (typed step graph, owned by code)
                              |
          +-------------------+--------------------+
          v                                        v
  CodeOwnedExecutor                         ModelOwnedLoop (control arm)
  resolve refs, fill Unbound args           native Ollama tool calling,
  with format=<schema>, validate,           same schemas, retry cap,
  targeted re-prompt, loop guard            step budget, num_ctx
          |                                        |
          +----------------+-----------------------+
                           v
                  Registry.call(tool)  --> sandbox temp dir + kv store
                           |
                  Recorder --> SQLite (runs, steps, tool_calls, failures, events)
                           |
          +----------------+-----------------+
          v                                  v
   FastAPI SSE /runs/{id}/events        eval harness -> results/<ts>.json
          |                                  |
   Next.js Score page                 docs/RESULTS.md, Results page
```

Both arms are built from one `ArmConfig`, and a test asserts the limits and tool descriptions are identical. Tool results are data only: nothing in the executor can add, remove or reorder a step based on what a tool returned, so text planted in a file cannot change the plan. A model-owned loop has no such guarantee, which is why the sandbox also rejects absolute, drive-letter, UNC, `..` and symlink paths.

## Beyond the original

The inspiration is the Show HN project "Make small local LLMs reliable agents by moving planning into code" ([local-ai-tool-engine](https://github.com/ikaushik817-art/local-ai-tool-engine)). It demonstrates the idea: let code decide the steps and the small model fill in arguments. L.A.T.E. and Forge explore the same direction, so this is not a claim of a new idea. What this project adds is a controlled measurement and the machinery to trust it:

- **A/B on identical terms.** The same model, tasks, tools, descriptions, retry cap, `num_ctx`, system-prompt length and step budget run in a model-owned loop and in the code-owned plan. A fourth arm removes validation and retries to show whether any lift comes from the plan or from the repair loop.
- **Failure attribution.** Every failure is classified (`invalid_json`, `schema_violation`, `wrong_tool`, `wrong_value`, `tool_error`, `loop`), so you see where a small model actually breaks.
- **Statistics, not anecdotes.** Repeats at temperature 0.7, Wilson intervals, paired exact McNemar tests, pass^k, a dev/held-out split and a SHA-256-frozen task file. Crashed runs are excluded and marked, never scored as zero.
- **Graded on real state.** Checkers compare final sandbox state and exact values; tools report actual effects, so a hallucinated "done" is caught.
- **An honest router.** Tasks go through a generic keyword router, never a per-task script, and router accuracy against hand labels is reported.
- **Replayable log and live trace.** SQLite stores the exact SSE stream; the UI scrubber replays it.

## Evaluation

Method (no results are claimed in this repository until a real run is committed):

- **Arms.** A: subject model, model-owned loop. B: subject model, code-owned plan. C: larger model, model-owned loop. D: subject model, code-owned plan without validation or retries. E (optional): larger model, code-owned plan.
- **Models.** Subject `qwen2.5:3b`. Larger: a 14B-class tool-capable tag chosen at run time, falling back to `qwen2.5:7b` if VRAM is short. Tags and digests read from Ollama are recorded in the results file.
- **Tasks.** `tasks/tasks.jsonl`: 30 tasks (20 dev, 10 held-out) on mock tools, checked by code against final sandbox state and exact values. Ten are hand-written in the style of BFCL Simple, Multiple and multi-turn-base items (BFCL is Apache-2.0; nothing is copied or committed, and `scripts/bfcl.py` downloads the raw files to a separate empty directory for inspection with `python -I`). Four are refusal tasks. The file is frozen by `tasks/FROZEN.sha256`; the harness aborts on a mismatch, and prompts are not tuned on held-out tasks.
- **Runs.** One run at temperature 0 with a fixed seed, five runs at temperature 0.7 with seeds from a fixed base.
- **Metrics.** Task success (majority of repeats, with 95 percent Wilson interval), pass^5, error counts by kind, retries, steps and latency, reported for all tasks and for the held-out split separately. Paired exact McNemar tests on per-task majority outcomes for B vs A, B vs C and B vs D, with the effect size in points.
- **Reproduce.** The commands under Quickstart. `docs/RESULTS.md` is generated from the results JSON and a test checks it byte for byte.

<!-- results:start -->
The real evaluation against the subject model and a larger model has not been run yet, so this section quotes no figures. The only committed results file, `results/latest.json`, comes from the scripted fake client (marked fake, the same tag for both models, a single run, git SHA unknown); it checks the pipeline only and says nothing about any model. A real run (`python -m pica.eval.run --arms A,B,C,D --runs 5 --temps 0,0.7`) reported 30 valid runs and 0 crashed for each of the four arms and wrote `results/20261221T193245Z.json`, but that file and the matching `results/latest.json` were not present in this working tree, so no real figures are quoted here. Once they are committed, regenerate `docs/RESULTS.md` with `python -m pica.eval.report results/latest.json > docs/RESULTS.md` and copy its table here.
<!-- results:end -->

## Limitations

- **Only 30 tasks.** Differences under about 15 points are noise at this sample size, and intervals are wide. Read the Wilson intervals, not the point estimates.
- **Hand-written templates and a keyword router.** The planner holds a few generic templates picked by a keyword router. That favours code-owned planning on in-distribution tasks; router accuracy is reported separately. Out-of-distribution phrasing is declined, not guessed.
- **Mock tools.** The tools are deterministic mock tools in a sandbox, not real-world services.
- **One hardware setup and runtime.** Results come from one machine and one Ollama version; other runtimes and quantizations differ.
- **Temperature-0 repeats are near-deterministic**, so the temperature-0 column adds little beyond a single sample.
- **Adapted BFCL items** are hand-written in the style of BFCL and are not comparable to the BFCL leaderboard.
- **A null result is reported as a null result.** If the lift is small, absent or negative, or the intervals overlap, the generated report says so.
- **Prompt-injection note.** Code-owned runs cannot be re-planned by tool output, but a model can still be fooled into emitting a bad argument; the sandbox and schema validation bound the damage. Baseline susceptibility has not been measured yet: no measurement is committed, and `python -m pica.eval.adversarial` is the optional probe that would produce one.
- `tasks/FROZEN.sha256` is committed and generated by `python -m pica.eval.freeze`; the harness and CI abort if `tasks/tasks.jsonl` no longer matches it.

## License

MIT, see `LICENSE`.
