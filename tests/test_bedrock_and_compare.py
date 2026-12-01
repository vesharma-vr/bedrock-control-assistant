import json

import pytest

from control_assistant.bedrock import BedrockCallError, converse
from control_assistant.compare import evaluate, load_prompts, run_comparison, suggest_default, summarize, write_reports
from tests.conftest import reply


def test_converse_request_shape_and_metrics(cfg, stubbed):
    client, stub = stubbed
    m = cfg.model("nova_2_lite")
    stub.add_response("converse", reply([{"text": "hi"}], in_tok=10, out_tok=5, latency=123), expected_params={
        "modelId": m.model_id,
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
        "system": [{"text": "sys"}],
        "inferenceConfig": {"maxTokens": m.max_tokens, "temperature": 0.0},
    })
    res = converse(client, m, [{"role": "user", "content": [{"text": "hello"}]}], system="sys")
    assert res.text == "hi" and res.latency_ms_server == 123
    assert res.cost_usd == pytest.approx(m.estimate_cost(10, 5))


def test_inference_profile_error_hint(cfg, stubbed):
    client, stub = stubbed
    stub.add_client_error("converse", service_error_code="ValidationException", http_status_code=400,
                          service_message="Invocation of model ID anthropic.x with on-demand throughput "
                                          "isn't supported. Retry your request with the ID or ARN of an "
                                          "inference profile that contains this model.")
    with pytest.raises(BedrockCallError) as exc:
        converse(client, cfg.model("claude_sonnet"), [{"role": "user", "content": [{"text": "x"}]}])
    assert exc.value.code == "ValidationException" and "inference profile" in exc.value.hint
    assert not exc.value.retryable


def test_throttling_is_retryable(cfg, stubbed):
    client, stub = stubbed
    stub.add_client_error("converse", service_error_code="ThrottlingException", http_status_code=429)
    with pytest.raises(BedrockCallError) as exc:
        converse(client, cfg.model("nova_2_lite"), [{"role": "user", "content": [{"text": "x"}]}])
    assert exc.value.retryable


def test_checks():
    good_json = '{"control_id": "NET-005", "severity": "High", "owner": "network engineering", "due_date": "2026-12-15"}'
    checks = [{"type": "json_equals", "value": {"control_id": "NET-005", "severity": "HIGH"}},
              {"type": "json_keys", "value": ["owner"]}, {"type": "no_code_fence"}]
    assert all(c.passed for c in evaluate(good_json, checks))
    fenced = evaluate("```json\n" + good_json + "\n```", checks)
    assert [c.passed for c in fenced] == [True, True, False]
    assert not evaluate("PASS: all good", [{"type": "regex", "value": r"^\s*\**PARTIAL"}])[0].passed
    assert evaluate("one two three", [{"type": "max_words", "value": 3}])[0].passed


def test_prompts_file_has_five_cases(cfg):
    assert len(load_prompts(cfg.prompts_file)) == 5


def test_comparison_end_to_end(cfg, stubbed, tmp_path):
    client, stub = stubbed
    prompts = load_prompts(cfg.prompts_file)[:2]
    keys = cfg.comparison_models
    for _ in range(len(prompts) * len(keys) - 1):
        stub.add_response("converse", reply([{"text": "ok"}]))
    stub.add_client_error("converse", service_error_code="AccessDeniedException", http_status_code=403)
    records = run_comparison(client, cfg, prompts, keys)
    assert len(records) == 4 and sum(not r.ok for r in records) == 1
    summary = summarize(records, cfg, keys)
    pick, _ = suggest_default(summary)
    assert pick is not None and summary[pick]["errors"] == 0
    json_path, md_path = write_reports(records, cfg, prompts, keys, 1, tmp_path)
    assert json.loads(json_path.read_text())["meta"]["region"] == "us-west-2"
    md = md_path.read_text()
    assert "us.anthropic.claude-sonnet-4-5-20250929-v1:0" in md and "AccessDeniedException" in md


def test_scp_deny_hint(cfg, stubbed):
    client, stub = stubbed
    stub.add_client_error("converse", service_error_code="AccessDeniedException", http_status_code=403,
                          service_message="User: arn:aws:sts::111122223333:assumed-role/x is not authorized to "
                                          "perform: bedrock:InvokeModel with an explicit deny in a service "
                                          "control policy")
    with pytest.raises(BedrockCallError) as exc:
        converse(client, cfg.model("nova_2_lite"), [{"role": "user", "content": [{"text": "x"}]}])
    assert "SCP" in exc.value.hint
