# Backlog

Priority: P1 = next, P2 = soon, P3 = later.

| # | Pri | Item | Why / acceptance |
|---|---|---|---|
| 1 | P1 | Run the live five-prompt comparison (`--repeats 3`), score outputs manually, record the decision in docs/MODEL_COMPARISON.md | Required evidence for M1-D01 |
| 2 | P1 | Verify per-Region prices on the Bedrock pricing page and record the date in config | Cost estimates are only as good as the prices |
| 3 | P1 | Fixed-workflow path: regex-extract control IDs → call the tool in code → one model call to explain | Recommended default for the core journey (cheapest, most auditable) |
| 4 | P2 | Retrieval path: Bedrock Knowledge Base over control narratives and runbooks; add `knowledge_base_id` to config; citations in answers | Guidance half of the combined journey |
| 5 | P2 | Expose retrieval to the agent as a second tool, under the same validation and limits | Multi-control investigations |
| 6 | P2 | Bedrock Guardrail (denied topics, PII) via the existing `[guardrail]` config; handle `guardrail_intervened` explicitly | Safety controls in configuration |
| 7 | P2 | Agent eval: 10–20 tool-use questions with expected tool calls and arguments; run per model | Default-model choice for the agent path can differ from single-shot |
| 8 | P2 | Structured output for P2-style extraction (tool-as-schema or native structured output, if the chosen model supports it) | Removes code-fence and format failures |
| 9 | P3 | Prompt caching for the system prompt and tool schema, where supported | Cost/latency for multi-turn agent runs |
| 10 | P3 | Emit CloudWatch metrics (tokens, latency, tool outcomes) and enable model invocation logging | Production observability |
| 11 | P3 | Replace the mock with a real read-only source (AWS Config / Security Hub) under an IAM role scoped to read-only | Real data; keep the same validator boundary |
| 12 | P3 | CI: `uv sync --locked && pytest` on every push | Keeps lockfile and tests honest |
