"""Eval cases and saved reports."""

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from app.tools import TOOLS

HERE = Path(__file__).parent
CASES, DRAFTS = HERE / "cases.yaml", HERE / "drafts.yaml"
REPORTS, GRADES = HERE / "reports", HERE / "grades.json"
BASELINE = HERE / "baseline.json"
QUESTIONS = ("correct", "faithful", "relevant")


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    split: Literal["smoke", "tune", "holdout"]
    customer: str
    messages: list[str]


class Case(Draft):
    tools: list[str] = []
    allowed: list[str] = []
    args: dict[str, dict] = {}
    sources: list[str] = []
    escalate: bool
    pending: Literal["cancel_order", "change_address"] | None = None
    answer: str
    # Who decided what is correct: the project brief, Claude, or a person.
    labelled_by: Literal["brief", "claude", "human"]

    @model_validator(mode="after")
    def known_tools(self):
        if unknown := {*self.tools, *self.allowed, *self.args} - set(TOOLS):
            raise ValueError(f"{self.id}: unknown tools {sorted(unknown)}")
        return self


def load(path: Path, model: type[Draft]) -> list:
    rows = [model(**row) for row in yaml.safe_load(path.read_text(encoding="utf-8")) or []]
    ids = [r.id for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path.name} has duplicate ids")
    return rows


def report_path(name: str) -> Path:
    return REPORTS / f"{name}.json"


def read_report(name: str) -> dict:
    path = report_path(name)
    if not path.exists():
        found = ", ".join(sorted(p.stem for p in REPORTS.glob("*.json"))) or "none"
        raise SystemExit(f"There is no report called {name!r}. Available: {found}")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
