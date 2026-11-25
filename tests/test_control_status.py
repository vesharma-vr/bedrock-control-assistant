import pytest

from control_assistant.control_status import (
    ControlNotFoundError, ToolArgumentError, execute, known_control_ids, validate_arguments,
)


@pytest.mark.parametrize("raw, fragment", [
    ("S3-002", "must be a JSON object"),
    ({}, "control_id is required"),
    ({"control_id": 2}, "must be a string"),
    ({"control_id": "s3-002"}, "does not match"),
    ({"control_id": "S3-2"}, "does not match"),
    ({"control_id": "S3-002; DROP"}, "does not match"),
    ({"control_id": "S3-002", "include_evidence": "true"}, "must be a boolean"),
    ({"control_id": "S3-002", "account": "123"}, "unknown argument"),
])
def test_rejects_bad_arguments(raw, fragment):
    with pytest.raises(ToolArgumentError) as exc:
        validate_arguments(raw)
    assert fragment in str(exc.value)


def test_execute_is_deterministic():
    args = validate_arguments({"control_id": "S3-002", "include_evidence": True})
    first, second = execute(args), execute(args)
    assert first == second
    assert first["status"] == "FAIL" and first["open_findings"] == 3 and "evidence" in first


def test_evidence_only_when_requested():
    assert "evidence" not in execute(validate_arguments({"control_id": "IAM-001"}))


def test_not_found():
    with pytest.raises(ControlNotFoundError):
        execute(validate_arguments({"control_id": "DB-006"}))
    assert "DB-006" not in known_control_ids()
