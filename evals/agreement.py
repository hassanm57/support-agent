"""How far can the judge be trusted? uv run python -m evals.agreement baseline"""

import sys

from evals.data import QUESTIONS, read_report
from evals.grade import key, load_grades

ENOUGH, GOOD_KAPPA = 20, 0.6


def agreement(pairs: list[tuple[bool, bool]]) -> dict:
    """pairs are (yours, judge's)."""
    n = len(pairs)
    agree = sum(h == j for h, j in pairs) / n
    human, model = sum(h for h, _ in pairs) / n, sum(j for _, j in pairs) / n
    chance = human * model + (1 - human) * (1 - model)
    bad = [j for h, j in pairs if not h]
    return {
        "n": n,
        "agree": round(agree, 2),
        # Kappa discounts lucky agreement. It is undefined if both always give the same answer.
        "kappa": None if chance == 1 else round((agree - chance) / (1 - chance), 2),
        "bad_replies": len(bad),
        "bad_caught": round(sum(not j for j in bad) / len(bad), 2) if bad else None,
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: uv run python -m evals.agreement REPORT")
    grades = load_grades()
    both = {
        key(r): (grades[key(r)], r["judge"])
        for r in read_report(sys.argv[1])["results"]
        if key(r) in grades and "judge" in r
    }
    if not both:
        raise SystemExit("Grade this report (evals.grade) and judge it (evals.judge) first.")
    for q in QUESTIONS:
        a = agreement([(h[q], j[q]) for h, j in both.values()])
        if a["n"] < ENOUGH or a["kappa"] is None:
            verdict = "not enough evidence yet"
        else:
            verdict = "usable" if a["kappa"] >= GOOD_KAPPA else "do not rely on it"
        print(
            f"{q:9} {verdict}: agrees on {a['agree']:.0%} of {a['n']}, kappa {a['kappa']}, "
            f"caught {a['bad_caught']} of {a['bad_replies']} replies you marked bad"
        )


if __name__ == "__main__":
    main()
