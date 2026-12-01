# M1-D01 debrief: ten-minute run sheet

Before the session: `aws sso login`, export `AWS_PROFILE` / `AWS_REGION`, run `uv run pytest`, and have `results/comparison-*.md` open. Use a large terminal font.

| Time | Segment | What to show |
|---|---|---|
| 0:00–1:00 | Repo tour | README map, `config.example.toml` (Region/model IDs/limits outside code; credentials absent and rejected), `uv.lock`, ATTRIBUTION.md |
| 1:00–3:00 | Model comparison | `results/comparison-*.md`: exact IDs, settings, tokens, latency, cost, check results. State the default and the tradeoff (docs/MODEL_COMPARISON.md) |
| 3:00–5:00 | Fixed workflow vs retrieval vs agent | Table and recommendation in docs/ARCHITECTURE.md |
| 5:00–6:00 | One API request | `uv run control-assistant ask "In one sentence, what is SSE-KMS?" --trace` |
| 6:00–7:30 | One tool call | `uv run control-assistant agent "What is the status of S3-002?" --trace` |
| 7:30–8:30 | One error | See options below |
| 8:30–10:00 | Live change | See options below |

## One API request: what to point at

In the `bedrock.request` event: `modelId` (an inference profile ID), `system`, `messages`, `inferenceConfig`. In `bedrock.response`: `stopReason: end_turn`, `usage.inputTokens` and `usage.outputTokens`, `metrics.latencyMs` (server) next to `latency_ms_client` (client, which includes network time), and `cost_usd`, computed from config prices.

## One tool call: what to point at

1. First `bedrock.request` includes `toolConfig` with the schema from `prompts/tool_control_status.json`.
2. `bedrock.response` has `stopReason: tool_use` and a `toolUse` block `{toolUseId, name, input}`. **This is only a proposal.**
3. `tool.proposed` → our code checks the limit, the tool name and the arguments (`control_status.validate_arguments`).
4. `tool.result` with `outcome: executed`. The deterministic result from `controls.json`.
5. Second `bedrock.request`: the conversation now ends with a `user` message holding a `toolResult` with the same `toolUseId`.
6. Final `bedrock.response`: `stopReason: end_turn` and an answer that cites status and `last_evaluated`.

Key sentence: *"The model chose the tool and wrote the arguments. Our code decided whether they were acceptable and ran the tool. The model never executes anything."*

## One error: choose one

- **Org SCP deny (real, recommended):** `uv run control-assistant ask hi --model nova_pro_blocked`. Expected: `AccessDeniedException` with an explicit SCP deny; the hint explains that no in-account IAM change can override it.
- **Bedrock API error:** set `model_id` of one model in `config.toml` to the bare foundation-model ID without the `us.` prefix (e.g. `anthropic.claude-sonnet-4-5-20250929-v1:0`) and run `ask --model claude_sonnet`. Expected: `ValidationException` about on-demand throughput, plus the hint to use an inference profile. Or use a nonexistent ID to get the "invalid model identifier" message.
- **Tool argument error (no AWS needed):** `uv run control-assistant tool '{"control_id": "s3-002", "force": true}'` lists every problem, and the tool does not run.
- **Tool timeout:** set `[tool] simulated_delay_seconds = 3` (greater than `tool_timeout_seconds = 2`) and run the agent. Expected: `outcome: timeout`, a `TOOL_TIMEOUT` error result, and the model telling the user the status is unavailable.
- **Credentials:** `AWS_PROFILE=nonexistent uv run control-assistant ask hi`. The error is mapped to an actionable hint.

## Live change: choose one and predict the behavior first

1. **Schema says one thing, validator another.** In `prompts/tool_control_status.json`, change the `control_id` description to *"lowercase control id, e.g. s3-002"*. Run `agent "status of S3-002?" --trace`.
   *Expected:* the model follows the schema and sends `s3-002`. The validator rejects it (`rejected_invalid_args`, tool not run). The model reads the error and retries with `S3-002`, using 2 of the 4 allowed tool calls. **Lesson:** the schema guides the model; code enforces the contract.
2. **Lower the tool budget.** Set `[agent] max_tool_calls = 1` and ask `"Compare S3-002, KMS-004 and NET-005"`.
   *Expected:* one call executes and the rest return `TOOL_CALL_LIMIT`. The model either answers partially or asks again, in which case the loop stops with `stop=tool_call_limit`.
3. **Change a prompt.** In `prompts/comparison_prompts.json`, remove "No prose, no code fences" from P2 and run `compare --only P2-extract-json`.
   *Expected:* one or both models wrap the JSON in a ```json fence or add a lead-in sentence, and the `no_code_fence` check fails. **Lesson:** format compliance depends on the instructions and differs by model. Use structured output or validation in code where it matters.
4. **Remove the grounding instruction.** Delete "Never guess or infer a status" from `prompts/agent_system.txt` and ask about `DB-006`. Watch whether the model still calls the tool (it gets `CONTROL_NOT_FOUND`) or answers without it.
