"""Compare search settings without the model: uv run python -m evals.retrieval"""

from sqlalchemy.orm import Session

from app.scratch_db import scratch_database
from app.search import search_chunks
from evals.data import CASES, Case, load


def main() -> None:
    cases = [c for c in load(CASES, Case) if c.sources]
    print(f"{len(cases)} cases. Share whose policy is in the first k results:")
    for chunking in ("section", "document"):
        with scratch_database("supportdesk_eval_search", chunking) as engine:
            with Session(engine) as db:
                for mode in ("vector", "hybrid"):
                    ranks = {}
                    for case in cases:
                        hits = search_chunks(db, case.messages[-1], mode, 15)
                        docs = [h.doc_id for h in hits]
                        found = [docs.index(s) + 1 for s in case.sources if s in docs]
                        ranks[case.id] = min(found) if found else 99
                    shares = "  ".join(
                        f"k={k}: {sum(r <= k for r in ranks.values()) / len(ranks):.0%}"
                        for k in (1, 2, 4, 6, 8)
                    )
                    worst = {c: r for c, r in ranks.items() if r > 4}
                    print(f"{chunking:9} {mode:7} {shares}  later than 4: {worst}")


if __name__ == "__main__":
    main()
