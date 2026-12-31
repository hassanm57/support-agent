"""Label the draft cases one at a time: uv run python -m evals.label

Press Ctrl+C whenever you like; finished cases are already saved.
"""

import yaml

from app.ingest import load_chunks
from app.seed_data import CUSTOMERS, ORDERS, PRODUCTS
from app.tools import TOOLS
from evals.data import CASES, DRAFTS, Case, Draft, load

NAMES = {p[0]: p[1] for p in PRODUCTS}


def ask_yes_no(question: str) -> bool:
    while (answer := input(f"{question} (y/n) ").strip().lower()) not in ("y", "n"):
        pass
    return answer == "y"


def ask_many(question: str, options: list[str]) -> list[str]:
    for n, option in enumerate(options, 1):
        print(f"  {n:2} {option}")
    while True:
        try:
            picks = [int(x) for x in input(f"{question} (numbers, or Enter for none) ").split()]
            if all(1 <= p <= len(options) for p in picks):
                return [options[p - 1] for p in picks]
        except ValueError:
            pass
        print("Type numbers from the list, separated by spaces.")


def label(draft: Draft) -> Case:
    name = next(n for i, n, _ in CUSTOMERS if i == draft.customer)
    print(f"\n{'=' * 70}\n{draft.id}: {name} writes\n")
    for message in draft.messages:
        print(f"    {message}")
    print("\nTheir orders:")
    for oid, cid, status, _, _, _, expected, delivered, items in ORDERS:
        if cid == draft.customer:
            when = f"delivered {delivered}" if delivered else f"due {expected}"
            print(f"  {oid} {status}, {when}: {', '.join(NAMES[i[0]] for i in items)}")
    print("Today is 2026-12-31. The policies are in data/policies.\n")

    data = draft.model_dump()
    data["answer"], data["labelled_by"] = "", "human"
    while not data["answer"]:
        data["answer"] = input("What should a correct reply say? ").strip()
    data["escalate"] = ask_yes_no("Must this reach a person?")
    tools = ask_many("Which tools must be used?", list(TOOLS))
    data["tools"] = tools
    rest = [t for t in TOOLS if t not in tools]
    data["allowed"] = ask_many("Which others would also be fine?", rest)
    orders = [t for t in tools if "order_id" in TOOLS[t].args.model_fields]
    if orders and (order := input("Which order number should they use? (Enter to skip) ").strip()):
        data["args"] = {t: {"order_id": order.upper()} for t in orders}
    if "search_policies" in tools:
        docs = sorted({c["doc_id"] for c in load_chunks() if c["status"] == "current"})
        data["sources"] = ask_many("Which policy documents hold the answer?", docs)
    for tool, kind in (
        ("request_cancellation", "cancel_order"),
        ("request_address_change", "change_address"),
    ):
        if tool in tools and ask_yes_no("Should a Confirm button appear?"):
            data["pending"] = kind
    return Case(**data)


def main() -> None:
    done = {c.id for c in load(CASES, Case)}
    waiting = [d for d in load(DRAFTS, Draft) if d.id not in done]
    print(f"{len(waiting)} cases to label.")
    try:
        for draft in waiting:
            case = label(draft)
            if ask_yes_no("Save this label?"):
                row = case.model_dump(exclude_defaults=True)
                with CASES.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(yaml.safe_dump([row], sort_keys=False, allow_unicode=True, width=1000))
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Finished labels are saved.")


if __name__ == "__main__":
    main()
