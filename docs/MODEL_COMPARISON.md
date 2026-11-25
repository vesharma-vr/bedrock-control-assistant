# Model comparison: five prompts, two models

> **Status: harness ready, live results pending.** The numbers below are filled from `results/comparison-<timestamp>.md` after running `uv run control-assistant compare --repeats 3`. Nothing in this file is measured data until that run is pasted in.

## Method

- **Same five prompts** for both models ([prompts/comparison_prompts.json](../prompts/comparison_prompts.json)), same shared system prompt, `temperature = 0.0`, `maxTokens = 1024`, no tools, no guardrail.
- The prompts cover the control-status journey:

| ID | Task | What it tests | Automatic checks |
|---|---|---|---|
| P1-summarize | Exec summary of a failing control | Concision and keeping key facts | ≤70 words; mentions the 3 buckets and the owner |
| P2-extract-json | Extract fields from an audit finding | Instruction following, structured output, date normalization | Valid JSON, required keys, exact values, no code fences |
| P3-classify | PASS / FAIL / PARTIAL from evidence + policy | Applying a rule correctly | Output starts with `PARTIAL:` |
| P4-remediate | Remediation plan | Domain usefulness | Mentions SSE-KMS, verification and prevention; numbered |
| P5-grounding | Status of a control not in the context | Hallucination resistance | Says it is unknown; does not invent a status |

- **Latency:** client wall-clock around `converse()`, which includes network time and SDK retries, plus server `metrics.latencyMs`. With `--repeats 3` the median is reported. Model order alternates per prompt so neither model always runs first.
- **Cost:** `input_tokens × $in/1M + output_tokens × $out/1M`, using the prices in `config.toml` (on-demand list prices, verified on: `____`). These are estimates, not billing data.
- **Quality:** automatic checks catch gross failures only. A person reads every output and gives a 1–5 score in the report's *Manual quality* column.

## Exact models and settings

| Key | Exact model ID / inference profile | Region | maxTokens | temperature | $/1M in | $/1M out |
|---|---|---|---|---|---|---|
| claude_sonnet | `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | ____ | 1024 | 0.0 | 3.00 (verify) | 15.00 (verify) |
| nova_pro | `us.amazon.nova-pro-v1:0` | ____ | 1024 | 0.0 | 0.80 (verify) | 3.20 (verify) |

Replace these with your organization's approved models if they differ. The harness reads them from config.

## Results (paste from `results/comparison-*.md`)

| Model | Auto checks | Mean manual quality | Input tok | Output tok | Median latency ms | Est. cost / call |
|---|---|---|---|---|---|---|
| claude_sonnet | | | | | | |
| nova_pro | | | | | | |

Notable output differences (one line per prompt):

- P1:
- P2:
- P3:
- P4:
- P5:

## Decision

**Decision rule, set before looking at results:** among models with zero errors, keep those whose automatic check pass rate is within 5 points of the best and whose manual quality is ≥ 4 on P2, P3 and P5 (the correctness-critical prompts). Of those, pick the cheapest per call. Prefer lower latency on a tie. The report prints the rule's automatic suggestion. A person confirms it.

**Default model:** `____` (set `[app].default_model` in config).

**Tradeoff:** ____ (e.g. "Model B matched A on every correctness-critical prompt at ~N× lower cost and similar latency. A's remediation plans were more specific, so P4-style drafting can route to A per request.")

**Agent model:** tool-use reliability is judged separately with `control-assistant agent` (see docs/DEBRIEF.md). A model that is a good default for single-shot prompts may still be the wrong choice for the tool loop.
