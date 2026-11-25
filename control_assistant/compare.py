"""Run the same prompts on two (or more) models and write evidence.

Records, per call: exact model ID, settings, output, stop reason, input/output
tokens, client-measured latency, server-reported latency, estimated cost, and
automatic quality checks. A manual 1-5 quality score is left for a human.
"""

from __future__ import annotations

import json
import platform
import re
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

from control_assistant.bedrock import BedrockCallError, converse
from control_assistant.config import AppConfig
from control_assistant.trace import NULL_TRACER, Tracer


@dataclass(frozen=True)
class PromptCase:
    id: str
    title: str
    user: str
    system: str
    checks: list[dict[str, Any]]


@dataclass
class CheckResult:
    check: str
    passed: bool
    detail: str = ""


@dataclass
class RunRecord:
    prompt_id: str
    model_key: str
    model_id: str
    repeat: int
    ok: bool
    text: str = ""
    stop_reason: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms_client: float = 0.0
    latency_ms_server: int | None = None
    cost_usd: float = 0.0
    checks: list[CheckResult] = field(default_factory=list)
    error: dict[str, Any] | None = None

    @property
    def checks_passed(self) -> int:
        return sum(c.passed for c in self.checks)


def load_prompts(path: Path) -> list[PromptCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    shared = data.get("shared_system", "")
    cases = [
        PromptCase(p["id"], p["title"], p["user"], p.get("system", shared), p.get("checks", []))
        for p in data["prompts"]
    ]
    if len({c.id for c in cases}) != len(cases):
        raise ValueError("Prompt IDs must be unique")
    return cases


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _parse_json(text: str) -> Any:
    return json.loads(_FENCE_RE.sub("", text.strip()))


def evaluate(text: str, checks: list[dict[str, Any]]) -> list[CheckResult]:
    """Deterministic, cheap checks. They catch gross failures; they do not replace reading the output."""
    results: list[CheckResult] = []
    lowered = text.lower()
    for chk in checks:
        kind, value = chk["type"], chk.get("value")
        name = f"{kind}={json.dumps(value)}" if value is not None else kind
        if kind == "max_words":
            n = len(text.split())
            results.append(CheckResult(name, n <= value, f"{n} words"))
        elif kind == "contains_any":
            hit = next((v for v in value if v.lower() in lowered), None)
            results.append(CheckResult(name, hit is not None, f"matched {hit!r}" if hit else "no match"))
        elif kind == "not_contains":
            hit = next((v for v in value if v.lower() in lowered), None)
            results.append(CheckResult(name, hit is None, f"found {hit!r}" if hit else ""))
        elif kind == "regex":
            results.append(CheckResult(name, re.search(value, text) is not None))
        elif kind == "no_code_fence":
            results.append(CheckResult(name, "```" not in text))
        elif kind in ("json_keys", "json_equals"):
            try:
                obj = _parse_json(text)
            except (json.JSONDecodeError, ValueError) as exc:
                results.append(CheckResult(name, False, f"invalid JSON: {exc}"))
                continue
            if not isinstance(obj, dict):
                results.append(CheckResult(name, False, "JSON is not an object"))
            elif kind == "json_keys":
                missing = [k for k in value if k not in obj]
                results.append(CheckResult(name, not missing, f"missing {missing}" if missing else ""))
            else:
                wrong = {k: obj.get(k) for k, v in value.items()
                         if str(obj.get(k, "")).strip().upper() != str(v).upper()}
                results.append(CheckResult(name, not wrong, f"got {wrong}" if wrong else ""))
        else:
            raise ValueError(f"Unknown check type {kind!r}")
    return results


def run_comparison(
    client: Any,
    config: AppConfig,
    prompts: list[PromptCase],
    model_keys: tuple[str, ...],
    repeats: int = 1,
    tracer: Tracer = NULL_TRACER,
) -> list[RunRecord]:
    records: list[RunRecord] = []
    for case in prompts:
        for repeat in range(1, repeats + 1):
            # Alternate model order per prompt/repeat so neither model always runs first.
            order = model_keys if (len(records) // len(model_keys)) % 2 == 0 else tuple(reversed(model_keys))
            for key in order:
                model = config.model(key)
                messages = [{"role": "user", "content": [{"text": case.user}]}]
                try:
                    res = converse(client, model, messages, system=case.system,
                                   guardrail=config.guardrail, tracer=tracer)
                except BedrockCallError as exc:
                    records.append(RunRecord(case.id, key, model.model_id, repeat, ok=False, error=exc.as_dict()))
                    continue
                records.append(RunRecord(
                    prompt_id=case.id, model_key=key, model_id=model.model_id, repeat=repeat, ok=True,
                    text=res.text, stop_reason=res.stop_reason, input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens, latency_ms_client=res.latency_ms_client,
                    latency_ms_server=res.latency_ms_server, cost_usd=res.cost_usd,
                    checks=evaluate(res.text, case.checks),
                ))
    return records


def summarize(records: list[RunRecord], config: AppConfig, model_keys: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key in model_keys:
        rs = [r for r in records if r.model_key == key]
        ok = [r for r in rs if r.ok]
        lat = [r.latency_ms_client for r in ok]
        checks_total = sum(len(r.checks) for r in ok)
        out[key] = {
            "model_id": config.model(key).model_id,
            "calls": len(rs),
            "errors": len(rs) - len(ok),
            "checks_passed": sum(r.checks_passed for r in ok),
            "checks_total": checks_total,
            "check_pass_rate": (sum(r.checks_passed for r in ok) / checks_total) if checks_total else 0.0,
            "input_tokens": sum(r.input_tokens for r in ok),
            "output_tokens": sum(r.output_tokens for r in ok),
            "latency_ms_median": round(statistics.median(lat), 1) if lat else None,
            "latency_ms_max": round(max(lat), 1) if lat else None,
            "cost_usd_total": sum(r.cost_usd for r in ok),
            "cost_usd_per_call": (sum(r.cost_usd for r in ok) / len(ok)) if ok else None,
        }
    return out


def suggest_default(summary: dict[str, dict[str, Any]], tolerance: float = 0.05) -> tuple[str | None, str]:
    """Decision rule: among error-free models whose check pass rate is within
    `tolerance` of the best, pick the cheapest per call. A human confirms."""
    eligible = {k: s for k, s in summary.items() if s["errors"] == 0 and s["checks_total"]}
    if not eligible:
        return None, "No model completed every call without error; fix errors before choosing."
    best = max(s["check_pass_rate"] for s in eligible.values())
    close = {k: s for k, s in eligible.items() if s["check_pass_rate"] >= best - tolerance}
    pick = min(close, key=lambda k: (close[k]["cost_usd_per_call"], close[k]["latency_ms_median"]))
    return pick, (
        f"Best automatic check pass rate was {best:.0%}. Models within {tolerance:.0%} of it: "
        f"{', '.join(sorted(close))}. Cheapest per call among them: {pick}."
    )


def write_reports(
    records: list[RunRecord], config: AppConfig, prompts: list[PromptCase],
    model_keys: tuple[str, ...], repeats: int, out_dir: Path,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    summary = summarize(records, config, model_keys)
    pick, why = suggest_default(summary)
    meta = {
        "generated_utc": stamp,
        "region": config.aws.region,
        "region_source": config.aws.region_source,
        "repeats": repeats,
        "boto3_version": boto3.__version__,
        "python": platform.python_version(),
        "models": {k: asdict(config.model(k)) for k in model_keys},
        "suggested_default": pick,
        "suggestion_reason": why,
    }
    json_path = out_dir / f"comparison-{stamp}.json"
    json_path.write_text(json.dumps(
        {"meta": meta, "summary": summary, "records": [asdict(r) for r in records]}, indent=2), "utf-8")

    titles = {p.id: p.title for p in prompts}
    lines = [
        f"# Model comparison - {stamp}",
        "",
        f"Region: `{config.aws.region}` (from {config.aws.region_source}) · repeats per prompt: {repeats} · "
        f"boto3 {boto3.__version__} · Python {platform.python_version()}",
        "",
        "## Models and settings",
        "",
        "| Key | Exact model ID | maxTokens | temperature | $/1M in | $/1M out | Pricing source |",
        "|---|---|---|---|---|---|---|",
    ]
    for k in model_keys:
        m = config.model(k)
        lines.append(f"| {k} | `{m.model_id}` | {m.max_tokens} | {m.temperature} | "
                     f"{m.price_input_per_mtok} | {m.price_output_per_mtok} | {m.pricing_source} |")
    lines += ["", "## Summary", "",
              "| Model | Calls | Errors | Auto checks | Input tok | Output tok | Median latency ms | Max latency ms | Est. cost (run) | Est. cost / call |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for k, s in summary.items():
        per_call = f"${s['cost_usd_per_call']:.6f}" if s["cost_usd_per_call"] is not None else "-"
        lines.append(f"| {k} | {s['calls']} | {s['errors']} | {s['checks_passed']}/{s['checks_total']} "
                     f"({s['check_pass_rate']:.0%}) | {s['input_tokens']} | {s['output_tokens']} | "
                     f"{s['latency_ms_median']} | {s['latency_ms_max']} | ${s['cost_usd_total']:.6f} | {per_call} |")
    lines += ["", f"**Suggested default (decision rule):** `{pick}` — {why}",
              "", "Confirm or override after reading the outputs below; record the decision in docs/MODEL_COMPARISON.md.",
              "", "## Per-prompt results", "",
              "| Prompt | Model | Rep | Stop | In tok | Out tok | Client ms | Server ms | Est. cost | Auto checks | Manual quality (1-5) |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        if r.ok:
            lines.append(f"| {r.prompt_id} | {r.model_key} | {r.repeat} | {r.stop_reason} | {r.input_tokens} | "
                         f"{r.output_tokens} | {r.latency_ms_client} | {r.latency_ms_server} | ${r.cost_usd:.6f} | "
                         f"{r.checks_passed}/{len(r.checks)} |  |")
        else:
            lines.append(f"| {r.prompt_id} | {r.model_key} | {r.repeat} | ERROR `{r.error['code']}` | | | | | | | |")
    lines += ["", "## Outputs", ""]
    for case_id in dict.fromkeys(r.prompt_id for r in records):
        lines += [f"### {case_id} — {titles.get(case_id, '')}", ""]
        for r in (x for x in records if x.prompt_id == case_id and x.repeat == 1):
            lines.append(f"**{r.model_key}**" + ("" if r.ok else f" — error `{r.error['code']}`: {r.error['message']}"))
            if r.ok:
                lines += ["", "```text", r.text, "```", ""]
                for c in r.checks:
                    lines.append(f"- {'✅' if c.passed else '❌'} `{c.check}` {c.detail}")
            lines.append("")
    md_path = out_dir / f"comparison-{stamp}.md"
    md_path.write_text("\n".join(lines), "utf-8")
    return json_path, md_path
