# control-assistant

A small Python application on **Amazon Bedrock** for a compliance team's *control-status journey*: "What is the status of control X, and what should we do about it?"

It does three things:

1. **Calls Bedrock** through the model-agnostic [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), with Region, model IDs and inference profiles, prices, limits and resource IDs all in configuration.
2. **Compares two models** on the same five prompts. For each call it records the exact model ID, settings, output, automatic quality checks, input/output tokens, measured latency and estimated cost.
3. **Runs a bounded tool loop.** The model can *propose* a call to a deterministic mock `get_control_status` tool. Application code validates the arguments, executes the tool under a timeout and a call limit, and returns the result to the model.

## Repository map

| Path | What it is |
|---|---|
| [control_assistant/](control_assistant/) | Application package |
| [control_assistant/config.py](control_assistant/config.py) | Loads TOML + env; rejects credentials in config |
| [control_assistant/bedrock.py](control_assistant/bedrock.py) | Converse wrapper: client, timing, usage, cost, error hints |
| [control_assistant/control_status.py](control_assistant/control_status.py) | Mock tool: argument validator + deterministic executor |
| [control_assistant/agent.py](control_assistant/agent.py) | Bounded tool-use loop (limit, timeouts, error results) |
| [control_assistant/compare.py](control_assistant/compare.py) | Five-prompt comparison, checks, reports |
| [prompts/](prompts/) | Comparison prompts, agent system prompt, tool schema the model sees |
| [config.example.toml](config.example.toml) | Configuration template (copy to `config.toml`, which is git-ignored) |
| [uv.lock](uv.lock) | Dependency lockfile |
| [tests/](tests/) | Offline tests (botocore Stubber validates real Converse request/response shapes) |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Initial architecture; fixed workflow vs retrieval assistant vs agent |
| [docs/MODEL_COMPARISON.md](docs/MODEL_COMPARISON.md) | Comparison method, results and the default-model decision |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | **Start here:** step-by-step execution, from sign-in to submission |
| [docs/DEBRIEF.md](docs/DEBRIEF.md) | Ten-minute review run sheet (M1-D01) |
| [LEARNING_LOG.md](LEARNING_LOG.md), [BACKLOG.md](BACKLOG.md), [ATTRIBUTION.md](ATTRIBUTION.md) | Learning log, backlog, attribution log |

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- An AWS account with Bedrock **model access** granted for both comparison models in your Region
- IAM permission `bedrock:InvokeModel` on the foundation models **and** the inference profiles you use (Converse is authorized by `InvokeModel`). Cross-Region profiles also need the foundation-model ARNs in each destination Region.

## Setup

```bash
uv sync                                   # installs exactly what uv.lock pins
cp config.example.toml config.toml        # edit model IDs, prices, limits

# Credentials stay outside the repo: AWS CLI SSO profile + default credential chain
export AWS_PROFILE=<your-profile>
export AWS_REGION=us-east-1               # overrides [aws].region in config.toml
aws sso login --profile "$AWS_PROFILE"

# Confirm the model IDs / inference profiles your account can call
aws bedrock list-inference-profiles --query 'inferenceProfileSummaries[].inferenceProfileId'
```

## Usage

```bash
uv run control-assistant config                                   # resolved config, no secrets
uv run control-assistant ask "What does SSE-KMS protect against?" --trace
uv run control-assistant compare --repeats 3                      # writes results/comparison-*.md|json
uv run control-assistant agent "What is the status of S3-002 and KMS-004?" --trace
uv run control-assistant tool '{"control_id": "S3-002", "include_evidence": true}'   # no model involved
uv run pytest                                                     # offline; no AWS calls
```

`--trace` echoes every Bedrock request/response and tool step to stderr. Every run also writes a JSON-lines trace to `runs/` (git-ignored).

## Configuration

Everything environment-specific lives in `config.toml` or environment variables:

| Setting | Where |
|---|---|
| Region | `$AWS_REGION` → `$AWS_DEFAULT_REGION` → `[aws].region` |
| Credentials | **Not configurable here.** boto3 default chain (`AWS_PROFILE` + SSO, role, etc.). The loader rejects credential-like keys. |
| Model IDs / inference profiles, max tokens, temperature, prices | `[models.<key>]` |
| Default model | `[app].default_model` |
| Models and prompts to compare | `[comparison]` |
| Tool-call limit, turn limit, tool timeout, total timeout | `[agent]` |
| Tool schema file, simulated tool latency | `[tool]` |
| Guardrail ID/version (optional resource IDs) | `[guardrail]` |
| Config file location | `--config` or `$CONTROL_ASSISTANT_CONFIG` |

Prices in the example are on-demand USD per 1M tokens. **Verify them on the [Bedrock pricing page](https://aws.amazon.com/bedrock/pricing/) for your Region before reporting costs.** Costs in reports are estimates computed from token counts; they are not billing data.

## Why Converse rather than a provider SDK

The comparison must call two models from different providers with identical code and an identical tool schema. Converse gives one request and response shape, one tool format (`toolSpec` / `toolUse` / `toolResult`) and uniform `usage` and `metrics` for every Bedrock model. That makes it a fair, like-for-like harness.
