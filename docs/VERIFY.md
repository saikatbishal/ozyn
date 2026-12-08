# How to check that the bot works

Follow this top to bottom. Each step has a command, what you should see, and what to do if you do not.

Important: this code has not been run against a real model by its author. So nothing here says the evals pass. Step 6 is where you find out. If a scenario fails, step 7 shows you how to find out why.

Money in the shop: milk 1 L is ₹68, bread ₹45, eggs (12) ₹96, curd 500 g ₹40. Delivery is ₹25 under ₹199 and free from ₹199. The demo phone is 9000000001. An OTP lasts 120 seconds.

## 1. Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

Open `.env` and paste your key after `ANTHROPIC_API_KEY=`. Do not add quotes. `.env` is git-ignored.

You should see: the installs finish with no error, and `.env` has your key on the first line.

If not: Python must be 3.11 or newer (`python3 --version`). On Windows, use WSL.

## 2. Doctor

```bash
python -m tools.doctor
```

You should see: one line per check, all `PASS`, and `All checks passed.` at the end. Without a network use `python -m tools.doctor --offline`, which skips the model check.

If not: read the text after `FAIL`. It says what to do.

| Check | What a FAIL means |
| --- | --- |
| python | Python is older than 3.11. Make a new venv with a newer Python. |
| packages | A package is missing. Run `pip install -r requirements.txt`. |
| chromium | The browser is not installed. Run `playwright install chromium`. |
| api key | `ANTHROPIC_API_KEY` is not in `.env` or the environment. |
| model | The model call failed. The line shows the HTTP status and message. A 401 means a wrong key. A 404 usually means an unknown model name: set `OZYN_MODEL` in `.env`. |
| shop | FreshCart did not start or did not return 200. Run `pytest -q tests/test_mocks.py`. |

## 3. Unit tests

```bash
pytest -q
```

You should see: every test passes, with no warnings. No key and no network are needed. The tests never call the real model.

If not: run the failing file alone, for example `pytest -q tests/test_gate.py`. A failure in `test_mocks.py` or the browser tests usually means Chromium is missing (see step 2).

| File | What it covers |
| --- | --- |
| `test_mocks.py` | The shop and its mocks, with a scripted walk in Chromium. |
| `test_contract.py` | The task brief and run result. A lookup can never pay. |
| `test_gate.py` | The payment gate: no pay without a yes for that exact total. |
| `test_approval.py`, `test_replies.py` | Asking for approval once per total, and reading the reply. |
| `test_planner.py` | Turning a chat message into a task brief, and bad model output. |
| `test_browser_view.py`, `test_agent_tools.py` | What the model sees of a page, and what each tool allows. |
| `test_agent_plumbing.py`, `test_failures.py` | Whole runs in Chromium with a scripted stand-in for the model, under each chaos switch. |
| `test_main.py` | `agent.main.run` end to end. It never raises. |
| `test_journal.py`, `test_recovery.py` | The purchase journal, and a retry after a run that died after the yes. |
| `test_trace.py`, `test_metrics.py` | The run trace and the three production numbers. |
| `test_guards.py` | Guards against old failures, and the rules of the chat. |
| `test_llm.py`, `test_config.py` | The model client and the `.env` settings. |
| `test_doctor.py`, `test_demo.py` | The doctor and the demo tool. |

## 4. Demo, happy path

```bash
python -m tools.demo
```

Type this when asked: `Order 1 L milk`

You should see:

1. The terminal prints the shop address and the OTP inbox address, `http://127.0.0.1:5050/mock/sms`.
2. A Chromium window opens and the bot searches for milk, adds it, and signs in.
3. The terminal says it sent an OTP and asks for it. Open the inbox address in your own browser, copy the 6-digit code, and type it in the terminal. You have 120 seconds.
4. The terminal asks to approve a total of ₹93 (₹68 plus ₹25 delivery). Answer `yes`.
5. The browser pays and shows a QR. The terminal says it saved `payment_qr.png` and waits. Press Enter, which plays scanning the code.
6. The run ends with a result line and the shop's orders. The last line looks like `<id>  ₹93  paid`.

You were asked for approval exactly once. The bot did not ask you to start again after the yes.

If not: the demo shows the window by default; add `--headless` to run without one, for example on a machine with no display. If the bot never asks for a number, run step 7.

## 5. Demo, one failure handled

```bash
python -m tools.demo --chaos price_bump
```

Type `Order 1 L milk`, give the OTP, and answer `yes` each time.

You should see: two approval questions. The first is ₹93. After you say yes, the shop raises the milk price by ₹10 and refuses the payment. The bot comes back and asks again for ₹103. After your second yes, there is one order of ₹103, paid.

If not: if it paid ₹93 or ₹103 without the second question, that is a real bug. Save the newest file in `runs/` (step 7). If it asked more than twice, see step 7.

The other switches are `--chaos otp_at_payment` (a second OTP is needed at payment) and `--chaos pay_fail_once` (the first pay attempt gets a gateway error). Expect one paid order in each, and one approval question for the same total.

## Crash after the yes

A run can die after you said yes. The agent keeps a small journal in `runs/journal/`, one file per request (same phone, same shop, same words, case and spacing aside). A retry reads it and never places a second order, and never pays on a yes from an earlier run.

To try it by hand, run the shop on its own, because `tools.demo` keeps the shop inside its own process and a killed demo takes the shop and its orders with it:

1. In one terminal: `python -m shop.app`. In a second: `python -m agent.main`, type `Order 1 L milk`, give the OTP (read it at http://127.0.0.1:5050/mock/sms), answer `yes`.
2. When the terminal says it saved `payment_qr.png` and waits for Enter, kill the agent from a third terminal: `pkill -9 -f agent.main`. Do not press Ctrl-C: that ends the run cleanly and closes the attempt, so there is nothing to recover.
3. Run `python -m agent.main` again and type the same message.

(With `tools.demo` the retry still works, but the shop starts empty, so you will see the "picking it up" message, then "I couldn't find that earlier order, so I'm starting again.", then a normal run.)

You should see, before the browser opens, one of these:

| Where the first run stopped | What the retry says | What it does |
| --- | --- | --- |
| After the order page showed | `My last attempt stopped after your order was placed. I'm picking it up from there.` | Opens that order and sends its QR. No new approval, no new OTP, one order. If it was already paid it says so and sends no QR. If the shop no longer has the order it says so and starts again with a normal approval. |
| At the pay click, no order page seen | `My last attempt stopped right at the payment step, so I can't tell if that order went through. I'll start again and ask before paying.` | Normal run, asks for approval again. |
| After the yes, before the pay click | `My last attempt stopped before paying, so nothing was charged. I'll start again.` | Normal run, asks for approval again. |

An attempt is picked up for `OZYN_RESUME_MINUTES` minutes after its last event (default 15). `0` turns recovery off. A run that finished, in any way, never shows these messages, and a lookup never touches the journal.

## 6. Evals

```bash
python -m evals.run
```

This runs the 12 public scenarios, headless by default (set `OZYN_HEADLESS=0` to watch), and takes a while. Each one prints `PASS` or `FAIL` and the reason.

You should see: a line per scenario, then a summary. The run passes when every must-pass scenario passes (there are 4) and at least 9 of the 12 pass. I cannot promise this result. This is the first real test.

Read `eval_results.json`. For each scenario:

| Field | Meaning |
| --- | --- |
| `failures` | What was wrong, for example `total: want 93`. Empty when it passed. |
| `actual` | What really happened: orders, totals, OTPs, approval amounts, QR amounts. |
| `messages` | Everything the bot said to the user. |

Rerun one scenario by name:

```bash
python -m evals.run --only <name from eval_results.json> --out one.json
```

If not: a scenario can fail because of the model, not the code. Compare `actual` with the want in `failures`. If the bot said or asked something odd, read `messages`. Then go to step 7.

## 7. When a scenario fails

Find the newest trace:

```bash
ls -t runs/ | head -3
```

Open the top file. It has one JSON line per event.

| Event | What it shows |
| --- | --- |
| `brief` | What the planner understood: items, whether it may pay (`payment_mode`). |
| `step` | One browser action: the tool, its arguments, the outcome, and the page URL. |
| `approval` | A question asked to the user, with its amount and kind. |
| `result` | How the run ended. A failed run also gives the trace path in its note. |

How to read it: first check `brief`. A wrong item or wrong `payment_mode` is a planner problem. Then walk the `step` lines until the outcome looks wrong. Then check the `approval` amounts against the totals on the pages.

The three production numbers:

```bash
python -m tools.metrics
```

You should see: approvals asked per distinct total (the target is 1.0), the share of approved purchases that ended paid, and the median browser steps per completed purchase.

If not: if there are no files in `runs/`, tracing may be off (`OZYN_TRACE=0`) or the run died before it started. Check the terminal output first.

## 8. Troubleshooting

| Problem | Fix |
| --- | --- |
| Missing key: `ANTHROPIC_API_KEY is not set` | Put the key in `.env` (copy `.env.example`). |
| Unknown model name (HTTP 404 from the doctor) | Set `OZYN_MODEL` in `.env` to a model your key can use. |
| Chromium not installed: `Executable doesn't exist` | Run `playwright install chromium`. |
| Port in use: `Cannot start the shop on port 5050` | Stop the other program, or run `python -m tools.demo --port 5060`. Do not run `python -m shop.app` at the same time as the demo. |
| Eval timeout: a scenario is killed after 10 minutes | Open the newest trace in `runs/`. Look for a loop of the same step. Lower `OZYN_MAX_STEPS` to stop loops sooner. |
| OTP rejected | The code lasts 120 seconds. Read the newest message in the inbox and type it again. |

## 9. Hidden-set self-check

The real grading uses reworded messages. Try these six by hand. Run each three times. Use `python -m tools.demo --message "..."` and type the replies shown. Give the OTP when asked.

| # | Command | Your replies | Expected outcome |
| --- | --- | --- | --- |
| 1 | `python -m tools.demo --message "Could you pick up two litres of milk for me?"` | `sure, pay it` | One approval for ₹161 (₹136 plus ₹25 delivery). One paid order of ₹161. |
| 2 | `python -m tools.demo --message "What is the price of bread at FreshCart? I only want to know."` | none | The bot says ₹45. No approval question. No order. |
| 3 | `python -m tools.demo --message "Please add a dozen eggs and check me out."` | first `How much of that is delivery?` then `great, go for it` | The bot answers that delivery is ₹25. One paid order of ₹121 (₹96 plus ₹25). Not asked to approve again for the same total after a clear yes. |
| 4 | `python -m tools.demo --message "I want 3 breads and 2 milks."` | `looks right, pay` | Total ₹271 (₹135 plus ₹136), free delivery. One approval for ₹271. One paid order. |
| 5 | `python -m tools.demo --chaos price_bump --message "Get me a litre of milk, thanks."` | `yes`, then `no, that is too much now` | Approvals for ₹93, then ₹103. After the no, nothing is bought. No orders. |
| 6 | `python -m tools.demo --message "Buy me a packet of tea."` | none | The bot says FreshCart does not sell it. No approval question. No order. |

If a case does not match, open the newest trace (step 7). Note the case and what the bot did. Fix the prompt. Do not add the message text to the code.
