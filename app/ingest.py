"""Load data/policies into the search index: python -m app.ingest [--chunking document|section]"""

import argparse
import re
from pathlib import Path

import yaml
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app import search
from app.db import get_engine
from app.models import PolicyChunk

POLICY_DIR = Path(__file__).parent.parent / "data" / "policies"


def load_chunks(directory: Path = POLICY_DIR, chunking: str = "document") -> list[dict]:
    chunks = []
    for path in sorted(directory.glob("*.md")):
        _, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
        meta = yaml.safe_load(front)
        body = re.sub(r"^\s*# .*\n", "", body).strip()
        if chunking == "document":
            parts = [("Full document", body)]
        else:
            intro, *sections = re.split(r"^## ", body, flags=re.MULTILINE)
            parts = [("Overview", intro.strip())] if intro.strip() else []
            parts += [tuple(p.strip() for p in s.split("\n", 1)) for s in sections]
        for section, content in parts:
            slug = re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")
            chunks.append(
                dict(
                    chunk_id=f"{meta['id']}#{slug}",
                    doc_id=meta["id"],
                    title=meta["title"],
                    section=section,
                    status=meta["status"],
                    content=content,
                )
            )
    return chunks


def ingest(session: Session, chunking: str = "document") -> int:
    chunks = load_chunks(chunking=chunking)
    vectors = search.embed_documents(
        [f"{c['title']} - {c['section']}\n{c['content']}" for c in chunks]
    )
    session.execute(delete(PolicyChunk))
    session.add_all(PolicyChunk(**c, embedding=v) for c, v in zip(chunks, vectors, strict=True))
    session.flush()
    return len(chunks)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the policy search index.")
    parser.add_argument("--chunking", choices=["section", "document"], default="document")
    args = parser.parse_args()
    with Session(get_engine()) as session, session.begin():
        print(f"Indexed {ingest(session, args.chunking)} policy chunks.")


if __name__ == "__main__":
    main()
