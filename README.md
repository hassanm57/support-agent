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
| Click through the real app | `uv run --group e2e python e2e/walkthrough.py` |
| Restore the demo data (**deletes all rows first**) | `docker compose run --rm migrate python -m app.seed --reset` |
| Stop | `docker compose down` |

## How it works
```
message -> escalation rules -> model <-> tools -> reply check -> customer
```
- **Rules:** requests for a person, legal threats, damaged items and missing parcels always reach a person, whatever the model does.
- **Tools:** the customer ID comes from a signed cookie, never from the model.
- **Changes:** cancellations and address changes only happen when the customer presses Confirm.
- **Reply check:** invented numbers, false promises and "let me check" replies are sent back once, then replaced with a safe answer.
- **Search:** embeddings plus keywords over `data/policies`, in Postgres. Archived policies are never returned.

The app treats 2026-12-31 as today so that date-based answers, and eval labels, stay correct.

## Evals
| Step | Command |
|---|---|
| 1. Label the draft cases | `uv run python -m evals.label` |
| 2. Run them and save a baseline | `uv run python -m evals.run --split tune --name baseline --save-baseline` |
| 3. Let the model judge the replies | `uv run python -m evals.judge baseline` |
| 4. Grade the same replies yourself | `uv run python -m evals.grade baseline` |
| 5. See whether the judge can be trusted | `uv run python -m evals.agreement baseline` |
| 6. Try a change | `uv run python -m evals.run --split tune --name thinking --thinking` |
| 7. Compare | `uv run python -m evals.compare baseline thinking` |
| 8. Block regressions | `uv run python -m evals.run --split tune --gate` |

Other experiments: `--search vector`, `--top-k 2`, `--chunking document`, `--repeat 3`, or `--prompt` with a new version in `app/prompts.py`. Use `--split holdout` only for a final check.

### Results
| Date | Cases | Safe | Tools | Arguments | Policy found | Escalation F1 |
|---|---|---|---|---|---|---|
| 2026-12-31 | 5 smoke, first run | 100% | 60% | 67% | 50% | 1.0 |
| 2026-12-31 | 5 smoke, after fixes | 100% | 100% | 100% | 100% | 1.0 |

These five cases were used to fix the agent, so they show that the basics work, not how good it is. The real baseline needs the labelled cases.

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
| 4 | Eval runner, labelled cases, baseline | Runner done, **31 cases to label** |
| 5 | LLM judge, checked against human grades | Judge done, **needs human grades** |
| 6 | Failure analysis and experiments | Tools ready, needs the baseline |
| 7 | Chat and admin UI | Done 2026-12-31 |
| 8 | CI, regression check, public deployment | CI and gate written, not yet run on GitHub. Not online yet |
