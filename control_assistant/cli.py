"""Command-line entry point: ask | compare | agent | tool | config."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from control_assistant import control_status
from control_assistant.agent import run_agent
from control_assistant.bedrock import BedrockCallError, converse, make_runtime_client
from control_assistant.compare import load_prompts, run_comparison, write_reports
from control_assistant.config import ConfigError, load_config
from control_assistant.trace import Tracer


def _print_error(exc: BedrockCallError) -> int:
    print(f"\nBedrock call failed: {exc.code}\n  message: {exc.message}\n  hint:    {exc.hint}\n"
          f"  model:   {exc.model_id}\n  retryable: {exc.retryable}", file=sys.stderr)
    return 2


def cmd_config(args, cfg) -> int:
    print(json.dumps({
        "source": str(cfg.source_path),
        "aws": asdict(cfg.aws),
        "default_model": cfg.default_model,
        "models": {k: asdict(m) for k, m in cfg.models.items()},
        "comparison_models": cfg.comparison_models,
        "agent": asdict(cfg.agent),
        "tool": asdict(cfg.tool),
        "guardrail": asdict(cfg.guardrail),
        "credentials": "resolved by boto3 default chain (AWS_PROFILE / SSO); not read by this app",
    }, indent=2, default=str))
    return 0


def cmd_ask(args, cfg) -> int:
    tracer = Tracer.for_command("ask", echo=args.trace)
    model = cfg.model(args.model)
    res = converse(make_runtime_client(cfg.aws), model, [{"role": "user", "content": [{"text": args.prompt}]}],
                   system=args.system, guardrail=cfg.guardrail, tracer=tracer)
    print(res.text)
    print(f"\n[{model.model_id}] stop={res.stop_reason} in={res.input_tokens} out={res.output_tokens} "
          f"client_ms={res.latency_ms_client} server_ms={res.latency_ms_server} est_cost=${res.cost_usd:.6f}"
          f"\ntrace: {tracer.path}", file=sys.stderr)
    return 0


def cmd_compare(args, cfg) -> int:
    tracer = Tracer.for_command("compare", echo=args.trace)
    prompts = load_prompts(Path(args.prompts) if args.prompts else cfg.prompts_file)
    if args.only:
        prompts = [p for p in prompts if p.id in set(args.only)]
    keys = tuple(args.models) if args.models else cfg.comparison_models
    for k in keys:
        cfg.model(k)
    client = make_runtime_client(cfg.aws)
    total = len(prompts) * len(keys) * args.repeats
    print(f"Running {len(prompts)} prompts x {len(keys)} models x {args.repeats} repeats = {total} calls "
          f"in {cfg.aws.region} ...", file=sys.stderr)
    records = run_comparison(client, cfg, prompts, keys, repeats=args.repeats, tracer=tracer)
    json_path, md_path = write_reports(records, cfg, prompts, keys, args.repeats, cfg.results_dir)
    errors = [r for r in records if not r.ok]
    for r in errors:
        print(f"  ERROR {r.prompt_id}/{r.model_key}: {r.error['code']} - {r.error['hint']}", file=sys.stderr)
    print(f"Report: {md_path}\nRaw:    {json_path}\nTrace:  {tracer.path}")
    return 1 if errors else 0


def cmd_agent(args, cfg) -> int:
    tracer = Tracer.for_command("agent", echo=args.trace)
    result = run_agent(make_runtime_client(cfg.aws), cfg, args.question, model_key=args.model, tracer=tracer)
    print(result.answer or "(no answer text)")
    print(f"\n[{result.model_id}] stop={result.stop} turns={result.turns} tool_calls={len(result.tool_calls)} "
          f"in={result.input_tokens} out={result.output_tokens} est_cost=${result.cost_usd:.6f}", file=sys.stderr)
    for rec in result.tool_calls:
        print(f"  tool {rec.name}({json.dumps(rec.proposed_input)}) -> {rec.outcome} ({rec.duration_ms} ms)",
              file=sys.stderr)
    print(f"trace: {tracer.path}", file=sys.stderr)
    return 0


def cmd_tool(args, cfg) -> int:
    """Run the tool directly -- the same validation path the agent uses, no model involved."""
    try:
        raw = json.loads(args.arguments)
    except json.JSONDecodeError as exc:
        print(f"arguments must be JSON: {exc}", file=sys.stderr)
        return 2
    try:
        validated = control_status.validate_arguments(raw)
        print(json.dumps(control_status.execute(validated), indent=2))
        return 0
    except control_status.ToolArgumentError as exc:
        print(json.dumps({"error": "INVALID_ARGUMENTS", "problems": exc.problems}, indent=2))
    except control_status.ControlNotFoundError as exc:
        print(json.dumps({"error": "CONTROL_NOT_FOUND", "control_id": str(exc),
                          "known_control_ids": control_status.known_control_ids()}, indent=2))
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="control-assistant", description=__doc__)
    p.add_argument("--config", help="Path to config TOML (default: $CONTROL_ASSISTANT_CONFIG or ./config.toml)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("config", help="Show resolved configuration (no credentials)")
    s.set_defaults(func=cmd_config)

    s = sub.add_parser("ask", help="Single Converse call")
    s.add_argument("prompt")
    s.add_argument("--model", help="Model key from config (default: [app].default_model)")
    s.add_argument("--system", help="Optional system prompt")
    s.add_argument("--trace", action="store_true", help="Echo request/response JSON to stderr")
    s.set_defaults(func=cmd_ask)

    s = sub.add_parser("compare", help="Run the comparison prompts on the comparison models")
    s.add_argument("--models", nargs="+", help="Override model keys")
    s.add_argument("--prompts", help="Override prompts file")
    s.add_argument("--only", nargs="+", help="Only these prompt IDs")
    s.add_argument("--repeats", type=int, default=1, help="Repeats per prompt/model (latency stability)")
    s.add_argument("--trace", action="store_true")
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("agent", help="Answer a question using the control-status tool (bounded loop)")
    s.add_argument("question")
    s.add_argument("--model", help="Model key (default: [agent].model)")
    s.add_argument("--trace", action="store_true")
    s.set_defaults(func=cmd_agent)

    s = sub.add_parser("tool", help="Call the mock tool directly with JSON arguments (no model)")
    s.add_argument("arguments", help='e.g. \'{"control_id": "S3-002", "include_evidence": true}\'')
    s.set_defaults(func=cmd_tool)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tool":
        return cmd_tool(args, None)
    try:
        cfg = load_config(args.config)
        return args.func(args, cfg)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    except BedrockCallError as exc:
        return _print_error(exc)


if __name__ == "__main__":
    raise SystemExit(main())
