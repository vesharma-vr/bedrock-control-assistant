# Learning log

Newest first. One entry per learning: what happened, why, and what changes as a result.

## 2026-11-25: Initial build

- **Converse gives one shape for every model.** A single `toolSpec` / `toolUse` / `toolResult` format and uniform `usage` / `metrics` made a like-for-like two-model harness possible without provider-specific code.
- **Many newer models must be called through an inference profile.** Calling a bare foundation-model ID on-demand returns `ValidationException` ("on-demand throughput isn't supported"). The fix is configuration only: use the `us.` / `global.` profile ID. IAM must allow the profile *and* the underlying model ARNs.
- **Tests caught a validator bug.** The first control-ID regex `[A-Z]{2,4}-\d{3}` rejected `S3-002` because the prefix contains a digit. A too-strict validator fails closed (the tool never runs) and the model would have retried in vain. *Change:* validator tests now cover every control in the catalog format.
- **The schema is not enforcement.** Keeping the schema the model sees (`prompts/tool_control_status.json`) separate from the validator in code makes it visible that the model's input is untrusted.
- **Count every proposed tool call against the limit, including rejected ones.** Otherwise a model that keeps sending invalid arguments loops until `max_turns`.
- **A timed-out Python thread keeps running.** `future.result(timeout=...)` stops *waiting*; it does not kill the work. Real tools also need their own I/O timeouts.
- **Client latency ≠ server latency.** `metrics.latencyMs` excludes network time and SDK retries. Report both.
- **botocore Stubber validates request and response shapes against the real service model,** so offline tests catch malformed Converse payloads without AWS calls.

## ____: First live comparison run

- (Fill in: surprises in quality, token counts, latency variance, any errors and their fixes.)
