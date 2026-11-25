from __future__ import annotations

from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

from control_assistant.config import load_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cfg():
    return load_config(ROOT / "config.example.toml", environ={"AWS_REGION": "us-west-2"})


@pytest.fixture
def stubbed():
    # Dummy credentials exist only so botocore can build the client; Stubber
    # intercepts every call before it leaves the process.
    client = boto3.client("bedrock-runtime", region_name="us-east-1",
                          aws_access_key_id="testing", aws_secret_access_key="testing")
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def reply(content, stop="end_turn", in_tok=100, out_tok=20, latency=300):
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop,
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok},
        "metrics": {"latencyMs": latency},
    }


def tool_use(tool_id, input_, name="get_control_status"):
    return {"toolUse": {"toolUseId": tool_id, "name": name, "input": input_}}
