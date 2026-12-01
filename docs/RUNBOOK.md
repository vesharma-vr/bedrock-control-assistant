# Runbook: execute M1 end to end

Every command runs from the repo root (`~/bedrockimpl`). Each step lists the expected result. Do not start the next step until the current one matches it.

| Part | Steps | Time |
|---|---|---|
| A. Session setup | 1–3 | 5 min |
| B. Comparison evidence | 4–6 | 30 min |
| C. Tool-call evidence | 7 | 10 min |
| D. Debrief rehearsal | 8–9 | 20 min |
| E. Finish and submit | 10–12 | 20 min |

**Already done:** the repo and lockfile exist, and both models are verified callable. Claude Sonnet 4.5 and Nova 2 Lite run through `us.` inference profiles in us-east-1. Nova Pro is blocked by an org SCP; see LEARNING_LOG.md.

---

## A. Session setup

### Step 1: Sign in (every new terminal)

```bash
cd ~/bedrockimpl
export AWS_PROFILE=vr-aws-lab
export AWS_REGION=us-east-1
aws sso login --profile "$AWS_PROFILE"
aws sts get-caller-identity --query Arn --output text
```
✅ Prints `...assumed-role/AWSReservedSSO_AdministratorAccess_.../<you>`.
❌ `Token has expired` means you need to run `aws sso login` again.

### Step 2: Dependencies and offline tests

```bash
uv sync
uv run pytest -q
```
✅ `32 passed`. These tests make no AWS calls.

### Step 3: Check the resolved config

```bash
uv run control-assistant config
```
✅ All of the following:
- `region: us-east-1`, `region_source: env:AWS_REGION`
- `comparison_models: ["claude_sonnet", "nova_2_lite"]`
- Prices: Sonnet 3.30 / 16.50, Nova 2 Lite 0.33 / 2.75

❌ `Config file not found` means you need to run `cp config.example.toml config.toml`.

---

## B. Comparison evidence

### Step 4: One call per model (smoke test)

```bash
uv run control-assistant ask "In one sentence, what is SSE-KMS?" --model claude_sonnet --trace
uv run control-assistant ask "In one sentence, what is SSE-KMS?" --model nova_2_lite
```
✅ An answer, then `[model-id] stop=end_turn in=.. out=.. client_ms=.. server_ms=.. est_cost=$..`.

Keep the `--trace` output from the first command. It is your "one API request" walkthrough: the `bedrock.request` event shows `modelId`, `system`, `messages` and `inferenceConfig`; the `bedrock.response` event shows `stopReason`, `usage` and `metrics.latencyMs`.

### Step 5: Run the five-prompt comparison

```bash
uv run control-assistant compare --repeats 3
```
That makes 30 calls (5 prompts × 2 models × 3 repeats), taking about 2 minutes and costing a few cents.

✅ The command prints three paths:
- `Report: results/comparison-<timestamp>.md`
- `Raw:    results/comparison-<timestamp>.json`
- `Trace:  runs/<timestamp>-compare.jsonl`

❌ Any `ERROR` line means read the hint, fix the cause, and re-run. Do not use a report that contains errors.

### Step 6: Score quality and choose the default

1. Open the `results/comparison-<timestamp>.md` file from step 5.
2. Read every output under **Outputs**. Automatic checks only catch gross failures.
3. Fill the **Manual quality (1–5)** column for each row in the per-prompt table:
   - 5: correct, follows every instruction, ready to use
   - 3: mostly right, with one miss (length, format, a vague step)
   - 1: wrong or invented facts

   Weight P2 (JSON), P3 (classification) and P5 (refusing to invent a status) most heavily. They test correctness; the others test style.
4. Fill in [MODEL_COMPARISON.md](MODEL_COMPARISON.md):
   - **Results table:** one row per model, copied from the report's Summary (auto checks, tokens, median latency, cost per call) plus your mean manual score.
   - **Notable differences:** one line per prompt, e.g. "P1: Nova exceeded 60 words; Sonnet did not".
   - **Decision:** apply the decision rule written there. The report prints the rule's automatic suggestion; agree with it or explain why you overrode it.
   - **Tradeoff:** one or two sentences with numbers, e.g. "Nova 2 Lite costs ~N× less per call and is ~X ms faster, but scored lower on P2/P5…".
5. Set the default in **both** `config.toml` and `config.example.toml`:
   ```toml
   [app]
   default_model = "<your choice>"   # delete the "PROVISIONAL" comment above it
   ```

---

## C. Tool-call evidence

### Step 7: Run the agent on both models

```bash
uv run control-assistant agent "What is the status of S3-002?" --trace          # walkthrough trace
uv run control-assistant agent "Compare S3-002, KMS-004 and NET-005" --model claude_sonnet
uv run control-assistant agent "Compare S3-002, KMS-004 and NET-005" --model nova_2_lite
uv run control-assistant agent "What is the status of DB-006?"                  # not in catalog
uv run control-assistant tool '{"control_id": "s3-002", "force": true}'          # no model: validator only
```
✅ Each agent run ends with `stop=end_turn`, followed by one line per tool call with its outcome. The `tool` command prints `INVALID_ARGUMENTS` with two problems.

For the `--trace` run, point at this sequence. It is your "one tool call" walkthrough:
1. **`bedrock.response`:** `stopReason: tool_use` plus a `toolUse` block. This is only a **proposal** from the model.
2. **`tool.proposed`**, then **`tool.result`** (`outcome: executed`): the app checked the limit, the tool name and the arguments, then ran the tool.
3. **Next `bedrock.request`:** the conversation now ends with a `toolResult` carrying the same `toolUseId`.
4. **Final `bedrock.response`:** `stopReason: end_turn`.

Add a line to LEARNING_LOG.md about which model used the tool more cleanly. If that's a different model from your step 6 choice, set `[agent].model` accordingly and say why in MODEL_COMPARISON.md.

---

## D. Debrief rehearsal

Back up the local config once, before any experiments:
```bash
cp config.toml config.toml.bak
```
Undo a change with `cp config.toml.bak config.toml` for the config, or `git checkout -- <file>` for tracked files.

### Step 8: Error demos (rehearse all, present one)

| Error | How | Expected |
|---|---|---|
| **Org SCP deny** (recommended: it's real) | `uv run control-assistant ask hi --model nova_pro_blocked` | `AccessDeniedException ... explicit deny in a service control policy`, with an SCP hint |
| Bare model ID | In `config.toml`, change Sonnet's `model_id` to `anthropic.claude-sonnet-4-5-20250929-v1:0` (no `us.`), then run `ask hi --model claude_sonnet`. Restore afterwards. | `ValidationException` and an "use an inference profile" hint (exact text may vary) |
| Tool timeout | `[tool] simulated_delay_seconds = 3`, then run `agent "status of S3-002?" --trace`. Restore afterwards. | `outcome: timeout`; the model reports the status as unavailable |
| Bad tool arguments | `uv run control-assistant tool '{"control_id": "s3-002", "force": true}'` | Rejected; the tool never runs |
| Expired SSO | `AWS_PROFILE=<a-profile-with-an-expired-sso-session> uv run control-assistant ask hi` | SSO token error, with a "run `aws sso login`" hint |

What to say for the SCP error: *"Access passes three layers: model access, IAM, and the Organizations SCP. An explicit SCP deny beats AdministratorAccess. That's why the second model is Nova 2 Lite, not Nova Pro."*

### Step 9: Live changes (rehearse, then pick one)

Before running each change, say out loud what you expect to happen, then run it and compare.

1. **Schema vs validator**
   - Change: in `prompts/tool_control_status.json`, set the `control_id` description to `"lowercase control id, e.g. s3-002"`.
   - Run: `uv run control-assistant agent "status of S3-002?" --trace`
   - Expected: the model sends `s3-002`, which comes back `rejected_invalid_args` without running the tool. The model then retries with `S3-002` and that call is `executed`.
   - Lesson: the schema guides the model; the code enforces the rules.
   - Undo: `git checkout -- prompts/tool_control_status.json`
2. **Tool budget**
   - Change: in `config.toml`, set `[agent] max_tool_calls = 1`.
   - Run: `agent "Compare S3-002, KMS-004 and NET-005"`
   - Expected: one call is `executed` and the rest are `limit_reached`. The model either gives a partial answer or the run ends with `stop=tool_call_limit`.
   - Undo: restore `config.toml` from the backup.
3. **Prompt format**
   - Change: in `prompts/comparison_prompts.json`, delete `No prose, no code fences.` from P2.
   - Run: `uv run control-assistant compare --only P2-extract-json`
   - Expected: a ```json fence or a lead-in sentence appears, so `no_code_fence` fails, for one model or both.
   - Lesson: format compliance depends on the instructions and differs by model.
   - Undo: `git checkout -- prompts/comparison_prompts.json`, then delete the extra report from `results/`.

When you're done: `cp config.toml.bak config.toml && rm config.toml.bak && git status` should show only intended changes.

---

## E. Finish and submit

### Step 10: Complete the documents

- [ ] **MODEL_COMPARISON.md:** results, differences, decision and tradeoff (step 6).
- [ ] **LEARNING_LOG.md:** fill in "First live comparison run": surprises, errors and fixes.
- [ ] **BACKLOG.md:** mark items 1–2 done and re-prioritize the rest.
- [ ] **ARCHITECTURE.md:** re-read it; you must be able to explain the table and the boundary diagram without notes.
- [ ] **ATTRIBUTION.md:** once you've reviewed each file, change `Pending` to `Reviewed by <name>, <date>`. Add a row for anything you changed substantially.
- [ ] **config.example.toml:** `default_model` matches your decision.

### Step 11: Final check and commit

```bash
uv run pytest -q                     # 32 passed
git status --short                   # config.toml, config.toml.bak and runs/ must NOT be listed
git add -A
git commit -m "Add live model comparison results, default model decision and debrief evidence"
```
Make sure `results/comparison-<timestamp>.md` and `.json` are in the commit (`git show --stat HEAD`).

### Step 12: Push and submit

Push to the remote your program uses, for example on GitHub:
```bash
gh repo create <repo-name> --private --source . --push
```
Or, if you already have an empty remote:
```bash
git remote add origin <url> && git push -u origin main
```
Submit the repo link for M1-D01. The required items are all in the repo:

| Required | Where |
|---|---|
| Repository: app, lockfile, config example, README, attribution log | root |
| Five-prompt comparison | `results/comparison-*.md` + `docs/MODEL_COMPARISON.md` |
| Initial architecture | `docs/ARCHITECTURE.md` |
| Learning log, backlog | `LEARNING_LOG.md`, `BACKLOG.md` |

---

## Debrief day (10 minutes)

Before you start:
- Run step 1 (sign in) and `uv run pytest -q`.
- Open the comparison report, ARCHITECTURE.md and [DEBRIEF.md](DEBRIEF.md) in tabs.
- Set the terminal font large.

| Time | Show |
|---|---|
| 0:00–1:00 | Repo tour: README map; config with credentials absent; `uv.lock`; attribution log |
| 1:00–3:00 | Comparison report: exact IDs, tokens, latency, cost, quality; the default model and tradeoff |
| 3:00–5:00 | ARCHITECTURE.md: fixed workflow vs retrieval assistant vs agent, and the recommendation |
| 5:00–6:00 | `ask ... --trace`: one API request |
| 6:00–7:30 | `agent "What is the status of S3-002?" --trace`: one tool call, "the model proposes, code executes" |
| 7:30–8:30 | `ask hi --model nova_pro_blocked`: one error (org SCP) |
| 8:30–10:00 | Live change 1 (schema vs validator): predict, run, explain |
