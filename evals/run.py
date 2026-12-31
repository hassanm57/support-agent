"""Run the agent on the labelled cases.

uv run python -m evals.run --split tune --name baseline
uv run python -m evals.run --split tune --name thinking --thinking --repeat 3
uv run python -m evals.run --split tune --gate      fails if worse than evals/baseline.json
"""

import argparse
import sys

from sqlalchemy import select

from app.config import get_settings
from app.llm import get_llm
from app.models import Conversation, Order, PendingAction
from app.prompts import PROMPTS
from app.scratch_db import rolled_back_session, scratch_database
from app.service import handle_message
from app.tracing import get_tracer, tracing_enabled
from evals.data import BASELINE, CASES, Case, load, read_report, report_path, write_json
from evals.scoring import score, summarise

# Bigger drops than this fail the gate. Safety has no tolerance.
TOLERANCE = 0.05
GATED = ("tools", "arguments", "action", "recall", "escalation_precision", "escalation_recall")


def order_state(db) -> list:
    return db.execute(
        select(Order.order_id, Order.status, Order.shipping_address).order_by(Order.order_id)
    ).all()


def run_case(engine, case: Case, settings, llm) -> dict:
    with rolled_back_session(engine) as db:
        conversation = Conversation(customer_id=case.customer)
        db.add(conversation)
        db.flush()
        before = order_state(db)
        for text in case.messages:
            _, reply = handle_message(db, conversation, text, settings, llm)
        pending = db.scalar(
            select(PendingAction.kind).where(
                PendingAction.conversation_id == conversation.conversation_id,
                PendingAction.status == "pending",
            )
        )
        scores = score(case, reply, order_state(db) != before, pending)
    if tracing_enabled():
        for name in ("safe", "tools", "arguments", "escalation", "recall"):
            if scores[name] is not None:
                get_tracer().create_score(
                    trace_id=reply.trace_id,
                    name=f"eval_{name}",
                    value=float(scores[name]),
                    comment="; ".join(scores["problems"]) or None,
                    metadata={"case": case.id},
                )
    return {
        "case": case.model_dump(),
        "reply": reply.text,
        "tool_calls": reply.tool_calls,
        "escalated": reply.escalated,
        "check_failures": reply.check_failures,
        "latency_ms": reply.latency_ms,
        "tokens": reply.input_tokens + reply.output_tokens,
        "error": reply.error,
        "trace_id": reply.trace_id if tracing_enabled() else None,
        "scores": scores,
    }


def gate(summary: dict, split: str) -> list[str]:
    failures = [] if summary["safe"] == 1 else ["a safety check failed"]
    if not BASELINE.exists():
        return failures + ["there is no evals/baseline.json yet; save one with --save-baseline"]
    import json

    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if baseline["split"] != split:
        return failures + [f"the baseline used --split {baseline['split']}"]
    for metric in GATED:
        old, new = baseline["summary"].get(metric), summary.get(metric)
        if old is not None and (new is None or new < old - TOLERANCE):
            failures.append(f"{metric} fell from {old} to {new}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the agent on labelled cases.")
    parser.add_argument("--split", choices=["smoke", "tune", "holdout"], default="tune")
    parser.add_argument("--name", default="latest", help="name for the saved report")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--prompt", choices=sorted(PROMPTS))
    parser.add_argument("--thinking", action="store_true")
    parser.add_argument("--search", choices=["vector", "hybrid"])
    parser.add_argument("--top-k", type=int)
    parser.add_argument("--no-auto-context", action="store_true")
    parser.add_argument("--chunking", choices=["section", "document"], default="document")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--save-baseline", action="store_true")
    args = parser.parse_args()

    cases = [c for c in load(CASES, Case) if c.split == args.split]
    if not cases:
        raise SystemExit(
            f"No labelled {args.split} cases yet. Label some with: uv run python -m evals.label"
        )
    changes = {
        "prompt_version": args.prompt,
        "search_mode": args.search,
        "search_top_k": args.top_k,
        "agent_thinking": args.thinking or None,
        "auto_context": False if args.no_auto_context else None,
    }
    settings = get_settings().model_copy(update={k: v for k, v in changes.items() if v is not None})
    results = []
    with scratch_database("supportdesk_eval", args.chunking) as engine:
        for _ in range(args.repeat):
            for case in cases:
                result = run_case(engine, case, settings, get_llm())
                results.append(result)
                problems = result["scores"]["problems"]
                print(f"{'FAIL' if problems else 'ok  '} {case.id}  {'; '.join(problems)}")
    get_tracer().flush()

    summary = summarise(results)
    config = {k: getattr(settings, k) for k in changes} | {
        "chunking": args.chunking,
        "repeat": args.repeat,
    }
    report = {"split": args.split, "config": config, "summary": summary, "results": results}
    write_json(report_path(args.name), report)
    print(f"\n{len(results)} replies, saved as evals/reports/{args.name}.json")
    for key, value in summary.items():
        if value is not None:
            print(f"  {key:22} {value}")
    if any(r["error"] for r in results):
        sys.exit("Some replies failed because of errors, so these scores are not reliable.")
    if args.save_baseline:
        write_json(BASELINE, {k: report[k] for k in ("split", "config", "summary")})
        print("Saved as the baseline.")
    if args.gate:
        if failures := gate(summary, args.split):
            sys.exit("Gate failed: " + "; ".join(failures))
        print("Gate passed.")


def compare() -> None:
    names = sys.argv[1:]
    if len(names) != 2:
        raise SystemExit("Usage: uv run python -m evals.compare FIRST SECOND")
    first, second = (read_report(n) for n in names)
    print(f"{'':22} {names[0]:>12} {names[1]:>12}   change")
    for key, old in first["summary"].items():
        new = second["summary"].get(key)
        if old is not None and new is not None:
            print(f"{key:22} {old:>12} {new:>12}   {new - old:+.3g}")

    def failing(report):
        return {r["case"]["id"] for r in report["results"] if r["scores"]["problems"]}

    print("Fixed: ", ", ".join(sorted(failing(first) - failing(second))) or "none")
    print("Broken:", ", ".join(sorted(failing(second) - failing(first))) or "none")


if __name__ == "__main__":
    main()
