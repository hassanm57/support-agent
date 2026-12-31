"""Grade saved replies with the local model.

    uv run python -m evals.judge baseline
    uv run --group eval python -m evals.judge baseline --deepeval    adds DeepEval's metrics (slow)

The judge is the same model as the agent, so treat its scores as advice until
evals.agreement shows that it agrees with your own grades.
"""

import argparse
import json
import os

from app.llm import get_llm
from evals.data import QUESTIONS, read_report, report_path, write_json
from evals.scoring import summarise

PROMPT = """You are a strict grader of customer support replies. Do not give the benefit of the \
doubt. Answer each question true or false.

correct: Does the reply agree with the reference answer on every point that matters to the \
customer? Extra true details are fine. Missing or contradicting the main point is false.
faithful: Is every factual claim in the reply supported by the evidence? Offers of help, \
apologies and questions are not claims. Any unsupported fact or promise makes this false.
relevant: Does the reply directly deal with what the customer asked, without padding?

Write the reason first: one sentence naming the biggest problem, or "No problems"."""
SCHEMA = {
    "type": "object",
    "properties": {"reason": {"type": "string"}, **{q: {"type": "boolean"} for q in QUESTIONS}},
    "required": ["reason", *QUESTIONS],
}


def evidence_of(result: dict) -> str:
    calls = [{"tool": c["name"], "result": c["result"]} for c in result["tool_calls"]]
    return json.dumps(calls, ensure_ascii=False) if calls else "(no tools were used)"


def judge(result: dict) -> dict:
    case = result["case"]
    content = (
        f"<conversation>\n{chr(10).join(case['messages'])}\n</conversation>\n"
        f"<evidence>\n{evidence_of(result)}\n</evidence>\n"
        f"<reference_answer>\n{case['answer']}\n</reference_answer>\n"
        f"<reply>\n{result['reply']}\n</reply>"
    )
    answer = get_llm().chat(
        [{"role": "system", "content": PROMPT}, {"role": "user", "content": content}],
        schema=SCHEMA,
        thinking=True,
        max_tokens=3000,
    )
    return json.loads(answer.text)


def deepeval_scores(result: dict) -> dict:
    os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
    from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase

    class Local(DeepEvalBaseLLM):
        def load_model(self):
            return get_llm()

        def get_model_name(self):
            return "local judge"

        def generate(self, prompt, schema=None):
            reply = get_llm().chat(
                [{"role": "user", "content": prompt}],
                schema=schema.model_json_schema() if schema else None,
                max_tokens=1500,
            )
            return schema.model_validate_json(reply.text) if schema else reply.text

        async def a_generate(self, prompt, schema=None):
            return self.generate(prompt, schema)

    test = LLMTestCase(
        input=result["case"]["messages"][-1],
        actual_output=result["reply"],
        retrieval_context=[evidence_of(result)],
    )
    scores = {}
    for name, metric in (
        ("faithfulness", FaithfulnessMetric),
        ("answer_relevancy", AnswerRelevancyMetric),
    ):
        m = metric(model=Local(), async_mode=False, include_reason=False)
        m.measure(test, _show_indicator=False)
        scores[name] = round(m.score, 3)
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description="Grade a saved report with the local model.")
    parser.add_argument("name")
    parser.add_argument("--deepeval", action="store_true")
    args = parser.parse_args()
    report = read_report(args.name)
    for result in report["results"]:
        result["judge"] = judge(result)
        if args.deepeval:
            result["deepeval"] = deepeval_scores(result)
        marks = " ".join(f"{q}={'yes' if result['judge'][q] else 'NO'}" for q in QUESTIONS)
        print(f"{result['case']['id']}: {marks} {result.get('deepeval', '')}")
        print(f"   {result['judge']['reason']}")
    report["summary"] = summarise(report["results"])
    write_json(report_path(args.name), report)


if __name__ == "__main__":
    main()
