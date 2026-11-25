"""Configuration loading.

Everything environment-specific (Region, model IDs / inference profiles, prices,
resource IDs, limits) lives in a TOML file or environment variables -- never in
application logic. Credentials are deliberately NOT part of this config: boto3
resolves them from its default chain (AWS_PROFILE + `aws sso login`, instance
role, etc.). A config file that contains credential-looking keys is rejected.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_ENV_VAR = "CONTROL_ASSISTANT_CONFIG"
DEFAULT_CONFIG_FILE = "config.toml"

# Keys that must never appear anywhere in the config file.
_FORBIDDEN_KEYS = {
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
    "access_key",
    "secret_key",
    "session_token",
    "password",
    "api_key",
}


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


@dataclass(frozen=True)
class AwsSettings:
    region: str
    region_source: str  # "env:AWS_REGION", "env:AWS_DEFAULT_REGION" or "config"
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_attempts: int


@dataclass(frozen=True)
class ModelSettings:
    key: str
    model_id: str  # foundation-model ID, inference-profile ID, or ARN
    label: str
    max_tokens: int
    temperature: float | None
    price_input_per_mtok: float
    price_output_per_mtok: float
    pricing_source: str

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.price_input_per_mtok
            + output_tokens * self.price_output_per_mtok
        ) / 1_000_000


@dataclass(frozen=True)
class AgentSettings:
    model: str
    system_prompt_file: Path
    max_tool_calls: int
    max_turns: int
    tool_timeout_seconds: float
    total_timeout_seconds: float


@dataclass(frozen=True)
class ToolSettings:
    control_status_spec_file: Path
    simulated_delay_seconds: float


@dataclass(frozen=True)
class GuardrailSettings:
    identifier: str | None
    version: str | None

    def as_converse_param(self) -> dict[str, str] | None:
        if not self.identifier:
            return None
        return {"guardrailIdentifier": self.identifier, "guardrailVersion": self.version or "DRAFT"}


@dataclass(frozen=True)
class AppConfig:
    source_path: Path
    aws: AwsSettings
    models: dict[str, ModelSettings]
    default_model: str
    comparison_models: tuple[str, ...]
    prompts_file: Path
    results_dir: Path
    agent: AgentSettings
    tool: ToolSettings
    guardrail: GuardrailSettings

    def model(self, key: str | None = None) -> ModelSettings:
        key = key or self.default_model
        try:
            return self.models[key]
        except KeyError:
            known = ", ".join(sorted(self.models))
            raise ConfigError(f"Unknown model key {key!r}. Configured keys: {known}") from None


def resolve_config_path(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        return Path(explicit)
    if env := os.environ.get(CONFIG_ENV_VAR):
        return Path(env)
    return Path(DEFAULT_CONFIG_FILE)


def load_config(
    path: str | os.PathLike[str] | None = None,
    environ: dict[str, str] | None = None,
) -> AppConfig:
    environ = dict(os.environ) if environ is None else environ
    config_path = resolve_config_path(path)
    if not config_path.is_file():
        raise ConfigError(
            f"Config file not found: {config_path}. Copy config.example.toml to config.toml "
            f"or set {CONFIG_ENV_VAR}."
        )
    with config_path.open("rb") as fh:
        raw = tomllib.load(fh)
    _reject_credentials(raw)
    return _build(raw, config_path.resolve().parent, config_path, environ)


def _reject_credentials(node: Any, trail: str = "") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            where = f"{trail}.{key}" if trail else key
            if key.lower() in _FORBIDDEN_KEYS:
                raise ConfigError(
                    f"Credential-like key {where!r} found in config. Credentials must come from "
                    "the AWS default chain (e.g. AWS_PROFILE + `aws sso login`), not the repo."
                )
            _reject_credentials(value, where)


def _section(raw: dict[str, Any], name: str) -> dict[str, Any]:
    value = raw.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _require(table: dict[str, Any], key: str, where: str) -> Any:
    if key not in table or table[key] in ("", None):
        raise ConfigError(f"Missing required setting {where}.{key}")
    return table[key]


def _build(raw: dict[str, Any], base: Path, source: Path, environ: dict[str, str]) -> AppConfig:
    aws_raw = _section(raw, "aws")
    if environ.get("AWS_REGION"):
        region, region_source = environ["AWS_REGION"], "env:AWS_REGION"
    elif environ.get("AWS_DEFAULT_REGION"):
        region, region_source = environ["AWS_DEFAULT_REGION"], "env:AWS_DEFAULT_REGION"
    elif aws_raw.get("region"):
        region, region_source = aws_raw["region"], "config"
    else:
        raise ConfigError("No Region: export AWS_REGION or set [aws].region in the config file")

    aws = AwsSettings(
        region=region,
        region_source=region_source,
        connect_timeout_seconds=float(aws_raw.get("connect_timeout_seconds", 5)),
        read_timeout_seconds=float(aws_raw.get("read_timeout_seconds", 60)),
        max_attempts=int(aws_raw.get("max_attempts", 3)),
    )

    models_raw = _section(raw, "models")
    if not models_raw:
        raise ConfigError("At least one [models.<key>] table is required")
    models: dict[str, ModelSettings] = {}
    for key, m in models_raw.items():
        where = f"models.{key}"
        temperature = m.get("temperature")
        models[key] = ModelSettings(
            key=key,
            model_id=str(_require(m, "model_id", where)),
            label=str(m.get("label", key)),
            max_tokens=int(m.get("max_tokens", 1024)),
            temperature=None if temperature is None else float(temperature),
            price_input_per_mtok=float(_require(m, "price_input_per_mtok", where)),
            price_output_per_mtok=float(_require(m, "price_output_per_mtok", where)),
            pricing_source=str(m.get("pricing_source", "unspecified")),
        )

    app = _section(raw, "app")
    default_model = str(_require(app, "default_model", "app"))
    comparison = _section(raw, "comparison")
    comparison_models = tuple(comparison.get("models", list(models)[:2]))
    if len(comparison_models) < 2:
        raise ConfigError("[comparison].models must list at least two model keys")

    agent_raw = _section(raw, "agent")
    agent = AgentSettings(
        model=str(agent_raw.get("model", default_model)),
        system_prompt_file=base / agent_raw.get("system_prompt_file", "prompts/agent_system.txt"),
        max_tool_calls=int(agent_raw.get("max_tool_calls", 4)),
        max_turns=int(agent_raw.get("max_turns", 6)),
        tool_timeout_seconds=float(agent_raw.get("tool_timeout_seconds", 2.0)),
        total_timeout_seconds=float(agent_raw.get("total_timeout_seconds", 90)),
    )
    if agent.max_tool_calls < 1 or agent.max_turns < 2:
        raise ConfigError("[agent] needs max_tool_calls >= 1 and max_turns >= 2")

    tool_raw = _section(raw, "tool")
    tool = ToolSettings(
        control_status_spec_file=base
        / tool_raw.get("control_status_spec_file", "prompts/tool_control_status.json"),
        simulated_delay_seconds=float(tool_raw.get("simulated_delay_seconds", 0.0)),
    )

    guard_raw = _section(raw, "guardrail")
    guardrail = GuardrailSettings(
        identifier=guard_raw.get("identifier") or None,
        version=guard_raw.get("version") or None,
    )

    cfg = AppConfig(
        source_path=source,
        aws=aws,
        models=models,
        default_model=default_model,
        comparison_models=comparison_models,
        prompts_file=base / comparison.get("prompts_file", "prompts/comparison_prompts.json"),
        results_dir=base / comparison.get("results_dir", "results"),
        agent=agent,
        tool=tool,
        guardrail=guardrail,
    )
    for key in (cfg.default_model, cfg.agent.model, *cfg.comparison_models):
        cfg.model(key)  # raises ConfigError on dangling references
    return cfg
