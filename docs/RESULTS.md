# Results

> **Pipeline check only.** This file was produced with scripted FakeClient responses. It says nothing about model quality.

- Timestamp: 2026-12-21T19:22:18.196578+00:00
- Git SHA: `unknown`
- Task file SHA-256: `648ce0b6ff01ef95737179f69b966a03fae4598bddf6322b821c9bd2620567a1`
- Repeats per task at temperature 0.0: 1; temperatures run: 0.0
- Limits: num_ctx 8192, retry cap 3, loop threshold 3, max steps 12

## Models

| Role | Tag | Digest |
|---|---|---|
| subject | `llama3.2` | `fake-digest-llama3.2` |
| large | `llama3.2` | `fake-digest-llama3.2` |

Router accuracy against hand labels: 30/30 (100.0%).


## All tasks

| Arm | Model | Task success (majority) | 95% Wilson | pass^k | Run success | Temp 0 | invalid_json | schema_violation | wrong_tool | wrong_value | tool_error | loop | Error rate | Retries | Steps | Latency ms | Excluded runs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A Subject model, model-owned loop | `llama3.2` | 30/30 (100.0%) | 88.6% to 100.0% | 30/30 | 100.0% | 30/30 | 0 | 0 | 4 | 0 | 0 | 0 | 6.6% | 0.13 | 2.03 | 5 | 0 |
| B Subject model, code-owned plan | `llama3.2` | 30/30 (100.0%) | 88.6% to 100.0% | 30/30 | 100.0% | 30/30 | 4 | 0 | 0 | 0 | 0 | 0 | 6.6% | 0.13 | 1.90 | 3 | 0 |
| C Larger model, model-owned loop | `llama3.2` | 30/30 (100.0%) | 88.6% to 100.0% | 30/30 | 100.0% | 30/30 | 0 | 0 | 7 | 0 | 0 | 0 | 10.9% | 0.23 | 2.13 | 4 | 0 |
| D Subject model, code-owned plan, no validation/retries | `llama3.2` | 27/30 (90.0%) | 74.4% to 96.5% | 27/30 | 90.0% | 27/30 | 3 | 0 | 0 | 0 | 0 | 0 | 5.7% | 0.00 | 1.77 | 3 | 0 |

Paired comparisons (McNemar exact, per-task majority outcome):

- B_vs_A: effect +0.0 points over 30 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_C: effect +0.0 points over 30 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_D: effect +10.0 points over 30 paired tasks (McNemar exact p = 0.2500, p >= 0.05). Wilson intervals overlap. Treat this as noise.

## Dev split

| Arm | Model | Task success (majority) | 95% Wilson | pass^k | Run success | Temp 0 | invalid_json | schema_violation | wrong_tool | wrong_value | tool_error | loop | Error rate | Retries | Steps | Latency ms | Excluded runs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A Subject model, model-owned loop | `llama3.2` | 20/20 (100.0%) | 83.9% to 100.0% | 20/20 | 100.0% | 20/20 | 0 | 0 | 1 | 0 | 0 | 0 | 2.5% | 0.05 | 2.00 | 5 | 0 |
| B Subject model, code-owned plan | `llama3.2` | 20/20 (100.0%) | 83.9% to 100.0% | 20/20 | 100.0% | 20/20 | 3 | 0 | 0 | 0 | 0 | 0 | 7.1% | 0.15 | 1.95 | 4 | 0 |
| C Larger model, model-owned loop | `llama3.2` | 20/20 (100.0%) | 83.9% to 100.0% | 20/20 | 100.0% | 20/20 | 0 | 0 | 5 | 0 | 0 | 0 | 11.4% | 0.25 | 2.20 | 5 | 0 |
| D Subject model, code-owned plan, no validation/retries | `llama3.2` | 18/20 (90.0%) | 69.9% to 97.2% | 18/20 | 90.0% | 18/20 | 2 | 0 | 0 | 0 | 0 | 0 | 5.6% | 0.00 | 1.80 | 3 | 0 |

Paired comparisons (McNemar exact, per-task majority outcome):

- B_vs_A: effect +0.0 points over 20 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_C: effect +0.0 points over 20 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_D: effect +10.0 points over 20 paired tasks (McNemar exact p = 0.5000, p >= 0.05). Wilson intervals overlap. Treat this as noise.

## Held-out split

| Arm | Model | Task success (majority) | 95% Wilson | pass^k | Run success | Temp 0 | invalid_json | schema_violation | wrong_tool | wrong_value | tool_error | loop | Error rate | Retries | Steps | Latency ms | Excluded runs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A Subject model, model-owned loop | `llama3.2` | 10/10 (100.0%) | 72.2% to 100.0% | 10/10 | 100.0% | 10/10 | 0 | 0 | 3 | 0 | 0 | 0 | 14.3% | 0.30 | 2.10 | 4 | 0 |
| B Subject model, code-owned plan | `llama3.2` | 10/10 (100.0%) | 72.2% to 100.0% | 10/10 | 100.0% | 10/10 | 1 | 0 | 0 | 0 | 0 | 0 | 5.3% | 0.10 | 1.80 | 2 | 0 |
| C Larger model, model-owned loop | `llama3.2` | 10/10 (100.0%) | 72.2% to 100.0% | 10/10 | 100.0% | 10/10 | 0 | 0 | 2 | 0 | 0 | 0 | 10.0% | 0.20 | 2.00 | 2 | 0 |
| D Subject model, code-owned plan, no validation/retries | `llama3.2` | 9/10 (90.0%) | 59.6% to 98.2% | 9/10 | 90.0% | 9/10 | 1 | 0 | 0 | 0 | 0 | 0 | 5.9% | 0.00 | 1.70 | 2 | 0 |

Paired comparisons (McNemar exact, per-task majority outcome):

- B_vs_A: effect +0.0 points over 10 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_C: effect +0.0 points over 10 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.
- B_vs_D: effect +10.0 points over 10 paired tasks (McNemar exact p = 1.0000, p >= 0.05). Wilson intervals overlap. Treat this as noise.

## Excluded tasks

None.
