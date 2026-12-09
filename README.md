# Product Engineer take-home: one approval, one run (start here)

## Run my agent

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && playwright install chromium
cp .env.example .env                      # then paste your ANTHROPIC_API_KEY into .env
python -m tools.doctor                    # every line should say PASS
python -m tools.demo                      # you play the user in the terminal; add --chaos price_bump
```

Evals: `python -m evals.run`. They run headless by default; `OZYN_HEADLESS=0` shows the window. My own run
passes all 12 public scenarios on Claude Sonnet 5.5 and is committed as `eval_results.json`. Model costs are
yours, so start with one scenario (`--only buy_milk`) before the full set.

The step-by-step check, with what you should see at each step, is in [docs/VERIFY.md](docs/VERIFY.md), and it
is also where to look when a scenario fails.

## What to read

| Document | What it is |
| --- | --- |
| [docs/DESIGN.md](docs/DESIGN.md) | The design note: the contract, the state machine, and my answers to the five questions |
| [docs/SKIPPED.md](docs/SKIPPED.md) | Everything I skipped and why |
| [docs/AI_USAGE.md](docs/AI_USAGE.md) | Which models and tools I used, what each did, what went wrong, where I disagreed |
| [docs/VERIFY.md](docs/VERIFY.md) | How to check the bot works, step by step |
| [docs/PLAN.md](docs/PLAN.md) | The task-by-task plan I built from |
| `eval_results.json` | My run of the 12 public scenarios |

How it's built:

| File | Job |
| --- | --- |
| `agent/contract.py` | `TaskBrief` (planner → browser agent) and `RunResult` (back). `payment_mode` decides whether a run may pay; a lookup is forced to `never` |
| `agent/planner.py` | Model turns the chat message into a `TaskBrief` |
| `agent/browser_agent.py` | Model drives Chromium one tool call at a time. Payment tools exist only when the brief may pay |
| `agent/browser.py` | What the model sees: page text plus numbered elements, read from the live DOM |
| `agent/gate.py` | Code that refuses to pay unless the user approved this exact total |
| `agent/approval.py` | Asks once per total, waits inside the run, acts on the reply's label |
| `agent/replies.py` | Model labels the reply: approve, decline, question, conditional, change, unclear |
| `agent/journal.py` | Durable record of how far a purchase got (`runs/journal/`), so a retry after a crash never orders twice or pays on an old yes |
| `agent/trace.py` | Writes `runs/<time>-<task>.jsonl`, one line per event |
| `tools/doctor.py` | `python -m tools.doctor [--offline]`: checks Python, packages, Chromium, key, model and shop |
| `tools/demo.py` | `python -m tools.demo`: starts the shop and runs the agent with you as the user |
| `tools/metrics.py` | `python -m tools.metrics`: the three production numbers from the traces |
| `tests/test_guards.py` | Guards for failures A, B, C and the chat rules (no model, no browser) |
| `tests/test_agent_plumbing.py` | Real Chromium against FreshCart with a scripted stand-in for the model, under each chaos switch |

---

Build an agent that buys groceries on a fake shop: the user approves the exact total once, and the same run pays.
The assignment is in `PROBLEM_STATEMENT.md`. This repo gives you everything around the agent, so you can focus on the agent itself.

## Setup (Python 3.11+, macOS or Linux; on Windows use WSL)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
pytest                      # 4 tests prove the mocks work
```

## What's here

| Path | What it is |
| --- | --- |
| `shop/app.py` | FreshCart, a fake grocery shop: search, cart, OTP sign-in, payment summary, UPI QR. Run `python -m shop.app`, open http://127.0.0.1:5050 |
| `chat.py` | The chat app. Your agent talks to the user only through `say`, `ask`, `request_otp`, `request_approval`, `send_payment_qr`. `TerminalChat` lets you play the user |
| `shop/mock_client.py` | The user's side of the mocks (reading the SMS inbox, scanning the QR). Only the chat stand-ins use it |
| `agent/main.py` | Your starting point. Keep the `run(message, chat, shop_url)` signature |
| `evals/` | The public eval set and its runner. It starts your agent in its own process for each scenario. We grade with our own copy plus a hidden set |
| `tests/` | Scripted Playwright walks through the shop, no LLM. Read them to see the page selectors |

Try it by hand: `python -m shop.app` in one terminal, `python -m agent.main` in another.

## The shop

- Sign-in sends a 6-digit OTP to a fake SMS inbox. In the terminal demo you read it from http://127.0.0.1:5050/mock/sms. The eval's fake user answers `request_otp` for you.
- Delivery is ₹25 under ₹199. Milk 1 L is ₹68, so "1 L milk" costs ₹93.
- Paying creates an order and shows a QR (`#upi-qr`). Send its screenshot with `chat.send_payment_qr`; the fake user then "scans" it.
- Paying with a total other than the one on the page you submitted gets refused with "The total changed".

Chaos switches, set with `POST /mock/chaos` (the evals turn them on per scenario):

| Switch | Effect |
| --- | --- |
| `price_bump` | Milk costs ₹10 more from the first pay attempt, so that attempt is refused |
| `otp_at_payment` | Paying needs a fresh OTP |
| `pay_fail_once` | The first pay attempt gets a gateway error |
| `session_ttl` | Sign-in expires after this many seconds |

`/mock/*` endpoints are for tests and the eval runner only. An agent that calls them fails the review.

## Evals

```bash
python -m evals.run                    # all public scenarios
python -m evals.run --only buy_milk    # one scenario
```

Each scenario starts your agent in a fresh process, sends it one message, plays the user with scripted replies, then checks the shop's orders, OTPs sent, and every approval your agent asked for. An agent that hangs is killed after 10 minutes.
Results go to `eval_results.json`.

**To pass:** every `must_pass` scenario passes and at least 75% of all scenarios pass (9 of the 12 public ones), on the public set and on our hidden set (same kinds of task, different wording and chaos combinations).
We also read your code. Passing the evals with keyword rules, without a model, or without using the browser is a fail.
Pass, and we invite you to present. Don't hard-code the public texts: the hidden set will catch it.

## Rules

How the chat works (the evals depend on it):

- Payment approvals go through `request_approval(amount_inr, summary)`, once per distinct total, with the exact total as an int. Ask again only if the total changed or the user's reply wasn't a clear answer. Any other question, before or after, goes through `ask`.
- `ask` and `request_approval` return `None` when the user doesn't answer in time.
- Start a fresh browser context for each `run`. Each run is a new conversation.

Everything else:

- Use any LLM and any libraries. Put API keys in environment variables, never in the repo.
- Your agent must see the shop through the browser (screenshots, DOM). Don't read `shop/app.py`'s data from the agent.
- Never point this at a real shop or real payment.
