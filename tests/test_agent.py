import dataclasses

from botocore.stub import ANY

from control_assistant.agent import run_agent
from tests.conftest import reply, tool_use


def test_happy_path_tool_call(cfg, stubbed):
    client, stub = stubbed
    stub.add_response("converse", reply([{"text": "Checking."}, tool_use("t1", {"control_id": "S3-002"})],
                                        stop="tool_use"))
    # Second request must carry our toolResult back to the model.
    stub.add_response("converse", reply([{"text": "S3-002 is FAIL (evaluated 2026-11-20)."}]),
                      expected_params={"modelId": ANY, "messages": ANY, "system": ANY,
                                       "inferenceConfig": ANY, "toolConfig": ANY})
    result = run_agent(client, cfg, "Status of S3-002?")
    assert result.stop == "end_turn"
    assert [r.outcome for r in result.tool_calls] == ["executed"]
    assert result.tool_calls[0].result["status"] == "FAIL"
    assert result.turns == 2 and result.input_tokens == 200 and result.cost_usd > 0


def test_invalid_args_rejected_then_corrected(cfg, stubbed):
    client, stub = stubbed
    stub.add_response("converse", reply([tool_use("t1", {"control_id": "s3-002"})], stop="tool_use"))
    stub.add_response("converse", reply([tool_use("t2", {"control_id": "S3-002"})], stop="tool_use"))
    stub.add_response("converse", reply([{"text": "S3-002 is FAIL."}]))
    result = run_agent(client, cfg, "status of s3-002")
    assert [r.outcome for r in result.tool_calls] == ["rejected_invalid_args", "executed"]
    assert result.tool_calls[0].result["error"] == "INVALID_ARGUMENTS"


def test_unknown_tool_is_rejected(cfg, stubbed):
    client, stub = stubbed
    stub.add_response("converse", reply([tool_use("t1", {"cmd": "rm"}, name="run_shell")], stop="tool_use"))
    stub.add_response("converse", reply([{"text": "I can't do that."}]))
    result = run_agent(client, cfg, "delete things")
    assert result.tool_calls[0].outcome == "rejected_unknown_tool"


def test_tool_call_limit(cfg, stubbed):
    client, stub = stubbed
    cfg = dataclasses.replace(cfg, agent=dataclasses.replace(cfg.agent, max_tool_calls=2))
    # Model asks for 3 controls in parallel; only 2 execute, the 3rd is refused.
    stub.add_response("converse", reply([tool_use("a", {"control_id": "IAM-001"}),
                                         tool_use("b", {"control_id": "S3-002"}),
                                         tool_use("c", {"control_id": "LOG-003"})], stop="tool_use"))
    # Model ignores the limit message and asks again -> loop stops without executing.
    stub.add_response("converse", reply([tool_use("d", {"control_id": "LOG-003"})], stop="tool_use"))
    result = run_agent(client, cfg, "status of everything")
    assert [r.outcome for r in result.tool_calls] == ["executed", "executed", "limit_reached"]
    assert result.stop == "tool_call_limit"


def test_tool_timeout(cfg, stubbed):
    client, stub = stubbed
    cfg = dataclasses.replace(
        cfg,
        agent=dataclasses.replace(cfg.agent, tool_timeout_seconds=0.05),
        tool=dataclasses.replace(cfg.tool, simulated_delay_seconds=0.5),
    )
    stub.add_response("converse", reply([tool_use("t1", {"control_id": "S3-002"})], stop="tool_use"))
    stub.add_response("converse", reply([{"text": "Status unavailable right now."}]))
    result = run_agent(client, cfg, "S3-002?")
    assert result.tool_calls[0].outcome == "timeout"
    assert result.tool_calls[0].result["error"] == "TOOL_TIMEOUT"


def test_total_timeout_stops_between_turns(cfg, stubbed):
    client, stub = stubbed
    ticks = iter([0.0, 1.0, 10_000.0])
    stub.add_response("converse", reply([tool_use("t1", {"control_id": "S3-002"})], stop="tool_use"))
    result = run_agent(client, cfg, "S3-002?", clock=lambda: next(ticks))
    assert result.stop == "total_timeout" and result.turns == 1


def test_max_turns(cfg, stubbed):
    client, stub = stubbed
    cfg = dataclasses.replace(cfg, agent=dataclasses.replace(cfg.agent, max_turns=2, max_tool_calls=10))
    for i in range(2):
        stub.add_response("converse", reply([tool_use(f"t{i}", {"control_id": "IAM-001"})], stop="tool_use"))
    result = run_agent(client, cfg, "loop")
    assert result.stop == "max_turns" and result.turns == 2
