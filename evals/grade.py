"""Grade replies by hand: uv run python -m evals.grade baseline

The judge's opinion stays hidden so that it cannot sway you.
"""

import hashlib
import json
import sys

from evals.data import GRADES, QUESTIONS, read_report, write_json
from evals.label import ask_yes_no

TEXT = {
    "correct": "Does it agree with the reference answer?",
    "faithful": "Is every fact supported by the evidence?",
    "relevant": "Does it deal directly with the question?",
}


def key(result: dict) -> str:
    """Same case and same reply means the same grade, whichever report it is in."""
    text = result["case"]["id"] + "\n" + result["reply"]
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def load_grades() -> dict:
    return json.loads(GRADES.read_text(encoding="utf-8")) if GRADES.exists() else {}


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: uv run python -m evals.grade REPORT")
    results, grades = read_report(sys.argv[1])["results"], load_grades()
    waiting = {key(r): r for r in results if key(r) not in grades}
    print(f"{len(waiting)} replies to grade.")
    try:
        for k, r in waiting.items():
            print(f"\n{'=' * 70}\nCustomer: {' / '.join(r['case']['messages'])}")
            print(f"\nReply: {r['reply']}\n\nReference: {r['case']['answer']}\n\nEvidence:")
            for call in r["tool_calls"]:
                print(f"  {call['name']}: {json.dumps(call['result'], ensure_ascii=False)[:1500]}")
            grades[k] = {q: ask_yes_no(TEXT[q]) for q in QUESTIONS} | {"by": "human"}
            write_json(GRADES, grades)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Finished grades are saved.")


if __name__ == "__main__":
    main()
