# Initial architecture

## Components

```mermaid
flowchart LR
  U[User / CLI] --> CFG[config.py<br/>TOML + env]
  U --> AG[agent.py<br/>bounded loop]
  U --> CMP[compare.py<br/>5 prompts x 2 models]
  AG --> BR[bedrock.py<br/>Converse wrapper]
  CMP --> BR
  BR -->|boto3 bedrock-runtime<br/>default credential chain| BED[(Amazon Bedrock<br/>Converse API)]
  BED --> M1[Model A]
  BED --> M2[Model B]
  AG -->|validated args only| TOOL[control_status.py<br/>validator + deterministic executor]
  TOOL --> DATA[(controls.json<br/>mock catalog)]
  BR --> TR[trace.py<br/>runs/*.jsonl]
  AG --> TR
```

| Concern | Where it is handled |
|---|---|
| Region, model IDs/profiles, prices, limits, resource IDs | `config.toml` / env (never in code) |
| Credentials | boto3 default chain (`AWS_PROFILE` + `aws sso login`); never read or stored by the app |
| Network timeouts and retries | botocore `Config` (connect/read timeout, `standard` retries) |
| Error translation | `BedrockCallError`, which carries code, message, hint and retryable flag |
| Tool authorization and validation | `agent.ToolRunner` + `control_status.validate_arguments` |
| Evidence | `runs/*.jsonl` traces, `results/comparison-*.{md,json}` |

## One API request (Converse)

```json
{
  "modelId": "us.amazon.nova-2-lite-v1:0",
  "system": [{"text": "You are a control-status assistant..."}],
  "messages": [{"role": "user", "content": [{"text": "What is the status of S3-002?"}]}],
  "inferenceConfig": {"maxTokens": 1024, "temperature": 0.0},
  "toolConfig": {"tools": [{"toolSpec": {"name": "get_control_status", "inputSchema": {"json": {"...": "..."}}}}]}
}
```

The response carries `output.message` (text and/or `toolUse` blocks), `stopReason` (`end_turn`, `tool_use`, `max_tokens`, `guardrail_intervened`, ...), `usage.inputTokens` and `usage.outputTokens`, and `metrics.latencyMs`. The app also measures client-side wall-clock latency, which includes network time and any SDK retries.

## The boundary: the model proposes, code executes

```
Model                          | Application code (trusted)
-------------------------------+---------------------------------------------------------
emits toolUse {name, input} -> | 1. limit check     (max_tool_calls; every proposal counts)
                               | 2. tool allow-list (unknown name  -> error result)
                               | 3. validate input  (type/format/unknown keys -> error result, tool NOT run)
                               | 4. execute w/ timeout (TOOL_TIMEOUT -> error result)
reads toolResult            <- | 5. toolResult {status: success|error, json: ...}
```

- The **tool schema** (`prompts/tool_control_status.json`) is advice to the model. Models usually follow it, but nothing forces them to. It is not a security control.
- The **validator** (`control_status.validate_arguments`) is the control. It never coerces types. It rejects anything outside the contract and explains why, so the model can correct itself.
- The model **never executes anything** and never sees credentials. It only sees tool results that code chose to return.
- **Limits live in code.** Tool-call count, turns, per-tool timeout and total timeout are enforced by the loop, whatever the model "wants". If the model asks for a tool again after it has been told the limit is reached, the loop stops instead of paying for more turns.
- This mock tool is read-only. A tool that *changes* something would add an authorization check against the end user's identity and a human approval step between steps 3 and 4.

## Fixed workflow vs retrieval assistant vs agent for the combined control-status journey

The journey combines two needs: (a) **live status** of one or more controls, and (b) **guidance** on what the control means and how to fix it.

| | Fixed workflow | Retrieval assistant (RAG) | Agent (tool use) |
|---|---|---|---|
| Shape | Code extracts the control ID, calls the status API, then makes **one** model call to explain | Retrieve policy/runbook passages (e.g. Bedrock Knowledge Base) and answer with citations | Model decides which tools to call (status, retrieval) and in what order, within limits |
| Live status | Yes, deterministic | No, only as fresh as the index | Yes, via tool |
| Guidance quality | Limited to what the prompt contains | Strong and citable | Strong if a retrieval tool is added |
| Handles "compare these 3 controls" or vague questions | Poorly (code must anticipate each shape) | Partly | Well |
| Cost / latency | Lowest and predictable (1 call) | Low (retrieval + 1 call) | Highest and variable (N calls, larger context) |
| Auditability | Highest | High (citations) | Needs traces; path differs per run |
| Failure mode | Rigid; misses intents it wasn't built for | Stale or irrelevant passages; cannot see status | Loops, wrong tool arguments, cost spikes, all mitigated by the controls above |

**Recommendation.** Use a **fixed workflow for the core path** ("status of control X"): it is deterministic, cheap and easy to audit. Add **retrieval** for "what does this mean / how do I fix it", with citations. Use the **agent only for open-ended, multi-control investigation**, bounded as described above. This repo implements the agent path first because it exercises the tool boundary the module is about. The fixed-workflow and retrieval paths are in the [backlog](../BACKLOG.md).
