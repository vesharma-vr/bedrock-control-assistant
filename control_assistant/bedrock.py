"""Thin wrapper over the Bedrock Runtime Converse API.

Responsibilities: build the client from config (Region, timeouts, retries --
never credentials), build a Converse request, time it, and turn the response
into a small result object with token usage and an estimated cost. Errors are
mapped to BedrockCallError with an actionable hint.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)

from control_assistant import __version__
from control_assistant.config import AwsSettings, GuardrailSettings, ModelSettings
from control_assistant.trace import NULL_TRACER, Tracer


def make_runtime_client(aws: AwsSettings):
    """Create a bedrock-runtime client.

    Credentials come from boto3's default chain (AWS_PROFILE after
    `aws sso login`, env vars, instance/role credentials). Nothing here reads
    or stores them.
    """
    session = boto3.Session(region_name=aws.region)
    return session.client(
        "bedrock-runtime",
        config=Config(
            connect_timeout=aws.connect_timeout_seconds,
            read_timeout=aws.read_timeout_seconds,
            retries={"max_attempts": aws.max_attempts, "mode": "standard"},
            user_agent_extra=f"control-assistant/{__version__}",
        ),
    )


_HINTS = {
    "AccessDeniedException": "Model access not granted in this account/Region, or the IAM role lacks "
    "bedrock:InvokeModel on this model/inference profile.",
    "ResourceNotFoundException": "Model ID or inference profile not found in this Region. Check "
    "`aws bedrock list-inference-profiles` / `list-foundation-models`.",
    "ThrottlingException": "Throttled after the client's automatic retries. Slow down, or request a quota increase.",
    "ServiceQuotaExceededException": "Account quota exceeded for this model.",
    "ModelTimeoutException": "The model took too long. Reduce max_tokens or prompt size and retry.",
    "ModelNotReadyException": "Model is not ready yet; retry shortly.",
    "ModelErrorException": "The model returned an error while processing the request.",
    "ServiceUnavailableException": "Bedrock is temporarily unavailable; retry with backoff.",
    "InternalServerException": "Bedrock internal error; retry with backoff.",
}
_RETRYABLE = {
    "ThrottlingException",
    "ModelTimeoutException",
    "ModelNotReadyException",
    "ServiceUnavailableException",
    "InternalServerException",
}


class BedrockCallError(RuntimeError):
    def __init__(self, code: str, message: str, hint: str, retryable: bool, model_id: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable
        self.model_id = model_id

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
            "retryable": self.retryable,
            "model_id": self.model_id,
        }

    @classmethod
    def from_exception(cls, exc: Exception, model_id: str) -> "BedrockCallError":
        if isinstance(exc, ClientError):
            err = exc.response.get("Error", {})
            code = err.get("Code", "ClientError")
            message = err.get("Message", str(exc))
            hint = _HINTS.get(code, "")
            if code == "AccessDeniedException" and "service control policy" in message.lower():
                hint = (
                    "Explicit deny in an AWS Organizations SCP. No IAM change inside this account can "
                    "override it; pick a model the org allows or ask the policy owner."
                )
            elif code == "ValidationException":
                lowered = message.lower()
                if "on-demand throughput" in lowered or "inference profile" in lowered:
                    hint = (
                        "This model must be invoked through an inference profile. Use the profile ID "
                        "(e.g. a 'us.' or 'global.' prefixed ID) as model_id."
                    )
                elif "model identifier is invalid" in lowered:
                    hint = "model_id is malformed or not offered in this Region."
                else:
                    hint = "The request was rejected as invalid (parameters, schema, or model ID)."
            return cls(code, message, hint, code in _RETRYABLE, model_id)
        if isinstance(exc, NoCredentialsError):
            return cls("NoCredentials", str(exc),
                       "Export AWS_PROFILE and run `aws sso login --profile $AWS_PROFILE`.", False, model_id)
        if isinstance(exc, (ReadTimeoutError, ConnectTimeoutError)):
            return cls("ClientTimeout", str(exc),
                       "Client-side timeout hit; see [aws] read_timeout_seconds/connect_timeout_seconds.",
                       True, model_id)
        if isinstance(exc, EndpointConnectionError):
            return cls("EndpointConnectionError", str(exc),
                       "Cannot reach the Bedrock endpoint; check network/VPC endpoint and Region.", True, model_id)
        if isinstance(exc, BotoCoreError):
            code = type(exc).__name__
            if "SSO" in code or "Token" in code:
                hint = "SSO session missing or expired: run `aws sso login --profile $AWS_PROFILE`."
            else:
                hint = "botocore client error before the request reached Bedrock."
            return cls(code, str(exc), hint, False, model_id)
        raise exc


@dataclass
class ConverseResult:
    model_key: str
    model_id: str
    text: str
    stop_reason: str
    input_tokens: int
    output_tokens: int
    latency_ms_client: float
    latency_ms_server: int | None
    cost_usd: float
    message: dict[str, Any]  # assistant message, to append back to the conversation
    request: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b["toolUse"] for b in self.message.get("content", []) if "toolUse" in b]


def build_request(
    model: ModelSettings,
    messages: list[dict[str, Any]],
    *,
    system: str | None = None,
    tool_config: dict[str, Any] | None = None,
    guardrail: GuardrailSettings | None = None,
) -> dict[str, Any]:
    inference: dict[str, Any] = {"maxTokens": model.max_tokens}
    if model.temperature is not None:
        inference["temperature"] = model.temperature
    request: dict[str, Any] = {
        "modelId": model.model_id,
        "messages": messages,
        "inferenceConfig": inference,
    }
    if system:
        request["system"] = [{"text": system}]
    if tool_config:
        request["toolConfig"] = tool_config
    if guardrail and (g := guardrail.as_converse_param()):
        request["guardrailConfig"] = g
    return request


def converse(
    client: Any,
    model: ModelSettings,
    messages: list[dict[str, Any]],
    *,
    system: str | None = None,
    tool_config: dict[str, Any] | None = None,
    guardrail: GuardrailSettings | None = None,
    tracer: Tracer = NULL_TRACER,
) -> ConverseResult:
    request = build_request(model, messages, system=system, tool_config=tool_config, guardrail=guardrail)
    tracer.event("bedrock.request", model_key=model.key, request=request)
    started = time.perf_counter()
    try:
        response = client.converse(**request)
    except (ClientError, BotoCoreError) as exc:
        error = BedrockCallError.from_exception(exc, model.model_id)
        tracer.event("bedrock.error", model_key=model.key,
                     elapsed_ms=round((time.perf_counter() - started) * 1000, 1), error=error.as_dict())
        raise error from exc
    elapsed_ms = (time.perf_counter() - started) * 1000

    response.pop("ResponseMetadata", None)
    message = response["output"]["message"]
    usage = response.get("usage", {})
    in_tok = int(usage.get("inputTokens", 0))
    out_tok = int(usage.get("outputTokens", 0))
    result = ConverseResult(
        model_key=model.key,
        model_id=model.model_id,
        text="".join(b["text"] for b in message.get("content", []) if "text" in b).strip(),
        stop_reason=response.get("stopReason", "unknown"),
        input_tokens=in_tok,
        output_tokens=out_tok,
        latency_ms_client=round(elapsed_ms, 1),
        latency_ms_server=response.get("metrics", {}).get("latencyMs"),
        cost_usd=model.estimate_cost(in_tok, out_tok),
        message=message,
        request=request,
    )
    tracer.event("bedrock.response", model_key=model.key, response=response,
                 latency_ms_client=result.latency_ms_client, cost_usd=round(result.cost_usd, 6))
    return result
