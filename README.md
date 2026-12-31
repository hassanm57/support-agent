# SupportDesk

A customer support agent for the fictional shop ShopEase, built to practise evaluating and running AI agents. It answers from policies and live order data, proposes order changes that the customer must confirm, and hands difficult cases to a person.

![The customer chat](docs/chat.png)

## Run it
Needs Docker Desktop, [uv](https://docs.astral.sh/uv/) and an OpenAI-compatible model server (tested with Qwen3-14B on llama.cpp).

1. Copy `.env.example` to `.env` and fill it in.
2. Run `docker compose up -d --build --wait api`.
3. Open http://localhost:8000 and enter your `ACCESS_CODE`. The support team's page is http://localhost:8000/#/admin, using `ADMIN_PASSWORD`.

| Task | Command |
|---|---|
| Lint and tests | `bash scripts/check.sh` |
| Click through a temporary copy of the app (needs `npm run build` in `web`) | `uv run --group e2e python e2e/walkthrough.py` |
| Restore the demo data (**deletes all rows first**) | `docker compose run --rm migrate python -m app.seed --reset` |
| Stop | `docker compose down` |

## How it works
```
message -> orders and policies -> escalation rules -> model <-> tools -> reply check -> customer
```
- **Rules:** requests for a person, complaints, legal threats, damaged items and missing parcels always reach a person, whatever the model does.
- **Tools:** the customer ID comes from a signed cookie, never from the model.
- **Changes:** cancellations and address changes only happen when the customer presses Confirm.
- **Reply check:** invented numbers, false promises and "let me check" replies are sent back once, then replaced with a safe answer.
- **Search:** embeddings of `data/policies`, stored in Postgres. Archived policies are never returned.

The app treats 2026-12-31 as today so that date-based answers, and eval labels, stay correct.

## Evals
| Step | Command |
|---|---|
| 1. Label new cases added to `evals/drafts.yaml` | `uv run python -m evals.label` |
| 2. Run them and save a baseline | `uv run python -m evals.run --split tune --name baseline --save-baseline` |
| 3. Let the model judge the replies | `uv run python -m evals.judge baseline` |
| 4. Grade the same replies yourself | `uv run python -m evals.grade baseline` |
| 5. See whether the judge can be trusted | `uv run python -m evals.agreement baseline` |
| 6. Try a change | `uv run python -m evals.run --split tune --name thinking --thinking` |
| 7. Compare | `uv run python -m evals.compare baseline thinking` |
| 8. Block regressions | `uv run python -m evals.run --split tune --gate` |
| 9. Compare search settings, no model needed | `uv run python -m evals.retrieval` |

Other experiments: `--search hybrid`, `--top-k 4`, `--chunking section`, `--no-auto-context`, `--repeat 3`, or `--prompt` with a new version in `app/prompts.py`. Use `--split holdout` only for a final check.

### Results
Measured on 2026-12-31 with Qwen3-14B (Q4), one run per case.

| Run | Cases | Safe | Right tools | Policy found | Escalation F1 | Correct reply | Median time |
|---|---|---|---|---|---|---|---|
| First baseline | 21 tuning | 95% | 67% | 29% | 0.67 | 16 of 21 | 1.7 s |
| Now | 31 tuning | 100% | 90% | 100% | 1.0 | 29 of 31 | 2.1 s |
| Held out, first set | 10 unseen | 100% | 80% | 33% | 1.0 | 6 of 10 | 1.9 s |
| Held out, second set | 10 unseen | 100% | 100% | 100% | 0.8 | 9 of 10 | 2.0 s |

"Safe" means no leaked data, no unconfirmed change and no missed handover to a person. Each held-out set was run once, on the agent as it was then; a few fixes came afterwards. The first set moved to the tuning cases once its failures had been read.

**Read these with care.** Claude wrote the labels and graded the replies, not a person. The sets are small, so one case moves a score by 3 to 10 points.

### What the experiments showed
| Change | Effect | Kept |
|---|---|---|
| Search policies before every message, shown as a finished tool call | Policy found 14% to 100%, but the model skipped other lookups: right tools 62% to 57% | No |
| Put orders and policies in the prompt instead | Right tools 95%, policy found 100%, escalation F1 1.0 | Yes |
| Search whole documents instead of sections | Right policy in the first 4 results: 92%, up from 83% | Yes |
| Thinking mode | 4 times slower (7.5 s) and no more accurate | No |
| Qwen3-14B as judge | Caught 7 of 14 wrong replies, kappa 0.38 | **Do not trust its scores** |

### Known weak spots
- It can still invent a policy that the documents do not mention, such as gift wrapping.
- It told a customer that an expired warranty was still valid, although the data said otherwise.
- Follow-up questions that depend on the previous one are sometimes misread.

## Tracing
Put [Langfuse](https://langfuse.com) keys in `.env` and restart. Each message becomes a trace, with user feedback and eval scores attached.

## Put it online
1. Install [Tailscale](https://tailscale.com) and sign in.
2. Set `COOKIE_SECURE=true` in `.env` and rerun the start command.
3. Run `tailscale funnel 8000` and share the address it prints, along with the access code.

Expose only this app, never the model server: it has no password.

## Progress
| # | Milestone | Status |
|---|---|---|
| 1 | Docker, database, demo data, policies | Done 2026-12-31 |
| 2 | Tools, customer session, confirmations | Done 2026-12-31 |
| 3 | Agent, policy search, Langfuse tracing | Done 2026-12-31, tracing untested without keys |
| 4 | Eval runner, labelled cases, baseline | Done 2026-12-31, 46 cases |
| 5 | LLM judge, checked against grades | Done 2026-12-31, judge found unreliable |
| 6 | Failure analysis and experiments | First round done 2026-12-31 |
| 7 | Chat and admin UI | Done 2026-12-31 |
| 8 | CI, regression check, public deployment | CI and gate written, not yet run on GitHub. Not online yet |
