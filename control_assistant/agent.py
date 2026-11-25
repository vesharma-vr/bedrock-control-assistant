"""Bounded tool-use loop.

The model can only *propose* a tool call (a toolUse block with a name and
JSON input). This module decides whether anything actually runs:

    model proposes  ->  code checks limit  ->  code checks tool name
                    ->  code validates args ->  code executes with timeout
                    ->  code returns a toolResult (success or error) to the model

Limits enforced here, not by the model:
  * max_tool_calls   - every proposed call counts, including rejected ones
  * max_turns        - number of Converse round-trips
  * tool_timeout     - per-execution wall-clock limit
  * total_timeout    - whole-run wall-clock limit (checked between turns)
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable

from control_assistant import control_status
from control_assistant.bedrock import converse
from control_assistant.config import AppConfig
from control_assistant.trace import NULL_TRACER, Tracer


@dataclass
class ToolCallRecord:
    tool_use_id: str
    name: str
    proposed_input: Any
    outcome: str  # executed | rejected_invalid_args | rejected_unknown_tool | not_found | timeout | limit_reached
    result: dict[str, Any]
    duration_ms: float


@dataclass
class AgentResult:
    answer: str
    stop: str  # end_turn | max_tokens | tool_call_limit | max_turns | total_timeout | guardrail_intervened | ...
    turns: int
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model_id: str = ""


class ToolRunner:
    """Validates and executes model-proposed tool calls."""

    def __init__(self, timeout_seconds: float, simulated_delay_seconds: float = 0.0):
        self.timeout_seconds = timeout_seconds
        self.simulated_delay_seconds = simulated_delay_seconds
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tool")

    def close(self) -> None:
        # A timed-out worker thread cannot be killed in Python; we stop waiting
        # for it and discard its result. Real tools must also enforce their own
        # timeouts (e.g. HTTP client timeouts).
        self._pool.shutdown(wait=False, cancel_futures=True)

    def run(self, tool_use: dict[str, Any]) -> ToolCallRecord:
        started = time.perf_counter()
        name = tool_use.get("name")
        raw_input = tool_use.get("input")

        def record(outcome: str, result: dict[str, Any]) -> ToolCallRecord:
            return ToolCallRecord(
                tool_use_id=tool_use["toolUseId"], name=str(name), proposed_input=raw_input,
                outcome=outcome, result=result,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        if name != control_status.TOOL_NAME:
            return record("rejected_unknown_tool", {
                "error": "UNKNOWN_TOOL",
                "message": f"No tool named {name!r}. Available: {control_status.TOOL_NAME}.",
            })
        try:
            args = control_status.validate_arguments(raw_input)
        except control_status.ToolArgumentError as exc:
            return record("rejected_invalid_args", {
                "error": "INVALID_ARGUMENTS",
                "problems": exc.problems,
                "message": "Arguments were rejected by application code and the tool did not run. "
                           "Fix the arguments and call again, or answer without this data.",
            })

        future = self._pool.submit(control_status.execute, args, self.simulated_delay_seconds)
        try:
            payload = future.result(timeout=self.timeout_seconds)
        except FutureTimeout:
            future.cancel()
            return record("timeout", {
                "error": "TOOL_TIMEOUT",
                "message": f"Tool did not finish within {self.timeout_seconds}s. Do not retry; "
                           "tell the user the status is currently unavailable.",
            })
        except control_status.ControlNotFoundError:
            return record("not_found", {
                "error": "CONTROL_NOT_FOUND",
                "message": f"No control {args.control_id} in the catalog.",
                "known_control_ids": control_status.known_control_ids(),
            })
        return record("executed", payload)


def _tool_result_block(rec: ToolCallRecord) -> dict[str, Any]:
    return {
        "toolResult": {
            "toolUseId": rec.tool_use_id,
            "content": [{"json": rec.result}],
            "status": "success" if rec.outcome == "executed" else "error",
        }
    }


def run_agent(
    client: Any,
    config: AppConfig,
    question: str,
    *,
    model_key: str | None = None,
    system_prompt: str | None = None,
    tracer: Tracer = NULL_TRACER,
    clock: Callable[[], float] = time.monotonic,
) -> AgentResult:
    settings = config.agent
    model = config.model(model_key or settings.model)
    if system_prompt is None:
        system_prompt = settings.system_prompt_file.read_text(encoding="utf-8").strip()
    tool_spec = control_status.load_tool_spec(config.tool.control_status_spec_file)
    tool_config = {"tools": [tool_spec]}

    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": question}]}]
    result = AgentResult(answer="", stop="max_turns", turns=0, model_id=model.model_id)
    runner = ToolRunner(settings.tool_timeout_seconds, config.tool.simulated_delay_seconds)
    deadline = clock() + settings.total_timeout_seconds
    limit_reported = False

    try:
        for turn in range(1, settings.max_turns + 1):
            if clock() >= deadline:
                result.stop = "total_timeout"
                break
            response = converse(client, model, messages, system=system_prompt,
                                tool_config=tool_config, guardrail=config.guardrail, tracer=tracer)
            result.turns = turn
            result.input_tokens += response.input_tokens
            result.output_tokens += response.output_tokens
            result.cost_usd += response.cost_usd
            result.answer = response.text or result.answer
            messages.append(response.message)

            if response.stop_reason != "tool_use":
                result.stop = response.stop_reason
                break

            if limit_reported:
                # We already told the model the budget is spent; it asked again.
                # Stop here rather than paying for more turns.
                result.stop = "tool_call_limit"
                tracer.event("agent.stop", reason="model requested tools after limit was reported")
                break

            blocks = []
            for tool_use in response.tool_uses:
                tracer.event("tool.proposed", name=tool_use.get("name"), input=tool_use.get("input"),
                             tool_use_id=tool_use.get("toolUseId"))
                if len(result.tool_calls) >= settings.max_tool_calls:
                    rec = ToolCallRecord(
                        tool_use_id=tool_use["toolUseId"], name=str(tool_use.get("name")),
                        proposed_input=tool_use.get("input"), outcome="limit_reached",
                        result={"error": "TOOL_CALL_LIMIT",
                                "message": f"Tool-call limit of {settings.max_tool_calls} reached; the "
                                           "tool did not run. Answer now with the data you already have."},
                        duration_ms=0.0,
                    )
                    limit_reported = True
                else:
                    rec = runner.run(tool_use)
                result.tool_calls.append(rec)
                tracer.event("tool.result", tool_use_id=rec.tool_use_id, outcome=rec.outcome,
                             result=rec.result, duration_ms=rec.duration_ms)
                blocks.append(_tool_result_block(rec))
            # All results for one assistant turn go back in a single user message.
            messages.append({"role": "user", "content": blocks})
        else:
            result.stop = "max_turns"
    finally:
        runner.close()

    tracer.event("agent.done", stop=result.stop, turns=result.turns,
                 tool_calls=len(result.tool_calls), cost_usd=round(result.cost_usd, 6))
    return result
