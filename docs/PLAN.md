# Plan: one approval, one run

The stepwise list of everything needed to finish the take-home. Each task builds on the one before
it and lives on its own branch, stacked in order. Spec: `PROBLEM_STATEMENT.md` and `README.md`.

Starting point (`main`, commit "first commit"): a first version of the agent exists in `agent/`
(contract, gate, planner, reply reading, approval desk, browser view, browser agent loop) with
`tests/test_guards.py` and `tests/test_agent_plumbing.py`. It has never been run against a real model.

## Global Constraints

- Python 3.11+. No new pip dependencies: only `flask`, `playwright`, `pytest`, `requests` and the standard library.
- Keep `agent.main.run(message, chat, shop_url)` exactly as the entry point.
- The agent talks to the user only through `chat.say`, `chat.ask`, `chat.request_otp`, `chat.request_approval`, `chat.send_payment_qr`.
- `chat.request_approval(amount_inr, summary)` is called once per distinct total, with the exact total as an `int`. It is called again for the same total only if the reply was not a clear answer. Any other question goes through `chat.ask`. `None` from `ask`/`request_approval` means no answer and is never a yes.
- A fresh browser context for each run.
- Code under `agent/` never imports `shop.*`, never reads the shop's data, and never calls a `/mock/*` endpoint. Harness code (tests, `tools/`) may.
- No keyword rules over the user's text decide intent or approval: a model labels text, code acts on the label. No eval text from `evals/scenarios.json` is hard-coded anywhere in `agent/`.
- Whether a run may pay comes only from `TaskBrief.payment_mode`. Paying happens only through `PaymentGate.check_pay` for the exact approved total.
- Do not change `evals/`, `shop/`, `chat.py` or `tests/test_mocks.py`.
- Tests never call the real model API and need no network or API key. Tests that use the model replace `agent.llm.create` / `agent.llm.structured` / `agent.llm.text` with fakes.
- Run the suite with `PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers pytest -q` in this workspace (plain `pytest -q` on the user's machine). Output must be pristine: no warnings.
- API keys only in environment variables or a git-ignored `.env`; never in the repo.
- Every commit message ends with these two lines:
  `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_018HezH85B4J7wpDgSDdxMeb`

## Tasks

### Task 1: Contract and payment gate, unit tested

Branch: `feature/01-contract-and-gate`

Files: `agent/contract.py`, `agent/gate.py` (exist; fix only what the tests expose), new `tests/test_contract.py`, new `tests/test_gate.py`. Also delete the stray empty file `.probe` from the repo root.

What to do:
- `tests/test_contract.py`: `TaskBrief` turns item dicts into `Item`; `intent="lookup"` forces `payment_mode="never"`; `may_pay` is true only for `after_approval`; `to_dict()` round-trips into `TaskBrief(**d)`; `BRIEF_SCHEMA` requires exactly `intent, payment_mode, items, goal, max_total_inr` and its enums match the `Intent` and `PaymentMode` literals; `RunResult` defaults (`approvals == []`, `otps_used == 0`).
- Add validation to `TaskBrief.__post_init__`: an `intent` or `payment_mode` outside the allowed values raises `ValueError`; an item `qty` below 1 raises `ValueError`. Test both.
- `tests/test_gate.py`: every public method of `PaymentGate`: pay refused before approval; approve opens the gate for that exact total only; a string total like `"93"` is treated as `93`; `refuse` closes it; a later approval of a new total replaces the old one (old total refused); `already_answered` returns the final kind; mode `never` refuses `approve` and `check_pay`.
- Move the gate and contract tests that currently sit in `tests/test_guards.py` only if they are exact duplicates of the new ones; otherwise leave that file alone.

Done when: the full suite passes and both new test files exist with the cases above.

### Task 2: Settings from `.env`, and a tested model client

Branch: `feature/02-config-and-llm-client`

Files: new `agent/config.py`, change `agent/llm.py`, new `.env.example`, change `.gitignore`, new `tests/test_config.py`, new `tests/test_llm.py`.

What to do:
- `agent/config.py`: `load_env(path=None)` reads `KEY=value` lines from `.env` at the repo root (the parent of `agent/`) into `os.environ` without overwriting variables that are already set. It skips blank lines and `#` comments, accepts an optional leading `export `, and strips one pair of matching single or double quotes around the value. A missing file is not an error. `settings()` returns a small frozen dataclass read from the environment at call time: `api_key` (`ANTHROPIC_API_KEY`, default `""`), `model` (`OZYN_MODEL`, default `claude-sonnet-5-5`), `fast_model` (`OZYN_FAST_MODEL`, default: same as `model`), `headless` (true unless `OZYN_HEADLESS` is `0`, `false` or `no`), `max_steps` (`OZYN_MAX_STEPS`, default 50, int).
- `agent/llm.py`: call `load_env()` once on import; read the key and models through `settings()` at call time instead of module constants (so tests and `.env` changes take effect). Keep `create`, `structured`, `text` and `LLMError` with their current signatures. A missing key raises `LLMError("ANTHROPIC_API_KEY is not set. Put it in .env (see .env.example).")`. Make the retry sleep injectable for tests (a module-level `_sleep = time.sleep` that tests replace).
- `.env.example`: `ANTHROPIC_API_KEY=` plus the optional variables commented out, each with a one-line comment. `.gitignore`: add `.env` and `runs/`.
- `agent/main.py`: use `settings().headless` instead of reading the environment itself.
- `tests/test_config.py`: parsing cases above using `tmp_path` and `monkeypatch`; existing variables are not overwritten; defaults.
- `tests/test_llm.py`: replace `requests.post` with a fake. Cases: success returns the JSON; sends `x-api-key`, `anthropic-version: 2023-06-01`, the chosen model, `tools` and `tool_choice` only when given; status 529 then 200 retries and succeeds; status 400 raises `LLMError` after one call; a `requests.RequestException` then 200 succeeds; five 500s raise `LLMError`; missing key raises before any HTTP call; `structured` returns the `tool_use` input and raises `LLMError` when there is none; `text` joins text blocks.

Done when: the full suite passes; `grep -rn "os.environ" agent/` shows hits only in `agent/config.py`.

### Task 3: Planner, validated and tested

Branch: `feature/03-planner`

Files: `agent/planner.py`, new `tests/test_planner.py`.

What to do:
- `plan(message, profile, store_url)` keeps its signature. Harden it against bad model output, always failing safe (never able to pay when unsure):
  - unknown `intent` → `"lookup"`; unknown `payment_mode` → `"never"`;
  - `intent == "purchase"` with an empty item list → `"lookup"`/`"never"` (nothing to buy);
  - item `qty` missing, not an int or below 1 → 1; items without a non-empty `name` are dropped;
  - `max_total_inr` that is not a positive int → `None`;
  - empty `goal` → the user's message.
- `tests/test_planner.py` with a fake `llm.structured`: a purchase maps field by field (phone from `profile`, `store_url`, a fresh non-empty `task_id`, two calls give different ids); a lookup comes out `never` even if the model said `after_approval`; each hardening rule above; an `LLMError` from the model propagates; the prompt passed to the model contains the user's message; the schema passed is `BRIEF_SCHEMA`.
- Static test: `agent/planner.py` contains none of the strings from the `message` fields of `evals/scenarios.json` (read the file in the test) and no `re` import (no keyword rules).

Done when: the full suite passes.

### Task 4: Reply reading and the approval desk, tested

Branch: `feature/04-approval`

Files: `agent/replies.py`, `agent/approval.py`, new `tests/test_replies.py`, new `tests/test_approval.py`, `tests/test_guards.py` (move approval-desk tests out of it into `tests/test_approval.py`; keep the rest).

What to do:
- `replies.classify`: tests with a fake `llm.structured`: each kind maps to a `Reading`; an unknown kind becomes `"unclear"`; a non-int or negative `max_total_inr` becomes `None`; the prompt contains the reply, the amount and the summary.
- Price limits: change the schema description of `max_total_inr` to say it is the highest total the user accepts, inclusive, in whole rupees ("under 90" → 89, "90 or less" → 90, "up to 100" → 100). The desk keeps comparing `total <= max_total_inr`.
- `replies.answer_question`: test that the page text, the total and the question reach the model, and that an empty model answer becomes a fixed fallback sentence that states the total.
- `approval.ApprovalDesk`: keep behaviour; add what is missing and test every branch:
  - approve, decline, no answer (`None`), over the brief's `max_total_inr` (no approval request at all), conditional met, conditional not met, conditional without a number (asks through `ask`), question then yes, question then no, question then `None` from `ask` (→ no answer), change request, approve with a `change` note (pays, and says the QR line), unclear twice (exactly two approval requests for that total, then `ask`), still unclear after `MAX_ROUNDS` (declined, nothing approved);
  - same total after a yes returns approved with no new chat call; same total after a no returns declined with no new chat call; a new total after a yes asks again and the old total can no longer pay;
  - `records` holds one `ApprovalRecord` per reply read, with the right kinds;
  - `request_approval` is always called with an `int` amount.
  - If `classify` raises `LLMError`, the desk treats the reply as not understood: it does not approve, tells the user it could not read the reply and nothing was paid, records kind `"unclear"`, and returns declined.

Done when: the full suite passes.

### Task 5: Browser view and agent tools, tested

Branch: `feature/05-browser-agent`

Files: `agent/browser.py`, `agent/browser_agent.py`, `agent/main.py`, new `tests/test_browser_view.py`, new `tests/test_agent_tools.py`, new `tests/conftest.py`, `tests/test_agent_plumbing.py`, `tests/test_guards.py`.

What to do:
- `tests/conftest.py`: shared fixtures: `shop` (FreshCart on a free local port in a thread, module scope, `/mock/reset` before each test), `page` (headless Chromium, fresh context), and move `ScriptedShopper` to `tests/scripted_shopper.py`. `tests/test_agent_plumbing.py` uses them. `tests/test_mocks.py` stays untouched.
- `tests/test_browser_view.py` against the real shop pages: `observe` lists the search box, each product's "Add to cart" with the product name in its `(in: …)` context, the cart link, and on checkout the pay button with `id=pay-button`; hidden inputs are not listed; refs are renumbered on each `observe`; `locate` raises `LookupError` for a stale ref; `looks_like_pay_control` is true for the pay button and false for "Add to cart", "Send OTP", "Verify" and "Checkout"; the QR element is listed on the payment page.
- `tests/test_agent_tools.py` (real Chromium, no model): drive `BrowserAgent._dispatch` directly. `goto` refuses another origin and `/mock/...`; `click` on the pay button is refused; `pay` before approval is refused and no order exists; `request_approval` with a total the page does not show is refused and the chat is not called; `request_approval` on a lookup brief is refused; `fill_otp` counts `otps_used` and a `None` code ends the run as `no_answer`; an unknown tool and bad arguments return an `ERROR:` string rather than raising; `finish` ends the run with the given status; `send_payment_qr` sends PNG bytes (starts with the PNG signature) and the int total.
- `_shows_amount` unit tests: `₹93`, `₹ 93`, `Rs. 93`, `INR 93` match; `₹930` and `93` alone do not.
- `BrowserAgent.run`: use `settings().max_steps`; when the step budget runs out the user is told nothing was paid and the status is `failed`.
- `agent/main.py`: any unexpected exception inside the browser run is caught: the user is told nothing was paid (unless the run already ended), the browser is closed, and a `RunResult` with status `failed` and the error in `note` is returned. `run` never raises.
- `tests/test_guards.py`: keep the static guard that `agent/` never touches `shop`/`mock`; extend it to every `.py` under `agent/` recursively, and add: no `evals/scenarios.json` message or reply text appears in any file under `agent/`.

Done when: the full suite passes.

### Task 6: Failure handling inside the run

Branch: `feature/06-failure-handling`

Files: `agent/browser_agent.py`, `agent/gate.py`, `tests/scripted_shopper.py`, new `tests/test_failures.py`.

What to do:
- One code per request: `fill_otp` gets a second argument `new_code_sent` (bool: "true if the site sent a new code since you last used fill_otp"). The agent remembers the last code and when it got it. With `new_code_sent=false` and a code younger than 90 seconds, it types the remembered code and does not ask the user. Otherwise it calls `chat.request_otp`. At most 4 `chat.request_otp` calls per run; the 5th ends the run as `failed` with a message that nothing was paid. Update the system prompt: on the payment page send a fresh code once; after a payment error re-enter the code without sending another; send another only if the site says the code is wrong or expired.
- Stuck detection: if the model makes the same tool call (name and arguments) three times in a row with the page URL and text unchanged, the tool result is prefixed with `STUCK: that did not change anything; try something else.` After 6 such repeats in a row the run ends as `failed`, telling the user nothing was paid.
- Paid once: `PaymentGate` gets `mark_paid()`; after it, `check_pay` raises `GateClosed("this run has already paid")`. `send_payment_qr` calls it before ending the run. `pay` is refused if the current page is not a page with the approved total and a pay control (already checked by amount; keep that).
- Sign-in expiry: nothing new in code, but prove it works: plumbing test with chaos `session_ttl` set so the session expires between reaching checkout and paying (the scripted shopper must handle being sent back to sign-in after approval). Expect: signs in again, same total, no second approval request, one paid order.
- `tests/test_failures.py` (scripted shopper, real Chromium), each asserting orders, totals, approval amounts and OTP count:
  - `price_bump` + `otp_at_payment`: approvals `[93, 103]`, one order of 103, exactly 2 OTPs sent (the remembered code is reused after the total changes if still valid; otherwise at most 3);
  - `pay_fail_once` + `price_bump`: approvals `[93, 103]`, one order of 103;
  - `pay_fail_once` + `otp_at_payment`: approvals `[93]`, one order of 93, 2 OTPs sent;
  - `session_ttl` case above;
  - user approves 93, price changes, user says no to 103: no order, approvals `[93, 103]`;
  - user never answers the OTP request: no order, status `no_answer`;
  - stuck detection: a fake model that repeats one harmless click gets the `STUCK:` prefix and the run ends `failed` with no order;
  - paid once: after `send_payment_qr`, a further `pay` dispatch is refused.

Done when: the full suite passes, and it still passes when run three times in a row.

### Task 7: Run trace and the three numbers

Branch: `feature/07-run-trace`

Files: new `agent/trace.py`, `agent/browser_agent.py`, `agent/main.py`, new `tools/__init__.py`, new `tools/metrics.py`, new `tests/test_trace.py`, new `tests/test_metrics.py`.

What to do:
- `agent/trace.py`: `Trace(task_id, directory)` appends one JSON object per line to `runs/<UTC timestamp>-<task_id>.jsonl` (directory from `OZYN_RUNS_DIR` via `settings()`, default `runs`; add `runs_dir` to settings). Events: `brief` (the TaskBrief dict), `step` (tool name, arguments, the first 300 characters of the outcome, page URL), `approval` (amount, kind), `result` (the RunResult dict). Every event has `t` (seconds since the run started, 2 decimals) and `event`. OTP codes never appear: the `fill_otp` outcome and arguments are logged without the code, and any 6-digit run in a logged user reply to an OTP request is not logged at all. Writing must never break a run: any `OSError` is swallowed and tracing turns itself off. `OZYN_TRACE=0` disables it.
- Wire it into `BrowserAgent` (steps, approvals) and `main.run` (brief, result). At the end `main.run` prints nothing; the trace file path is put in `RunResult.note` only when the run failed.
- `tools/metrics.py` (`python -m tools.metrics [runs_dir]`): reads the trace files and prints the three production numbers from the design: approvals asked per distinct total (target 1.0), share of approved purchases that ended `paid`, and browser steps per completed purchase (median). Also counts of each final status. Pure function `summarise(events_by_run) -> dict` plus a thin CLI.
- Tests: trace file content for a scripted purchase (events in order, no OTP code anywhere in the file, valid JSON lines); disabled by `OZYN_TRACE=0`; unwritable directory does not break the run; `summarise` on hand-written event lists, including zero runs.

Done when: the full suite passes; `runs/` is git-ignored.

### Task 8: Doctor, one-command demo and the verification guide

Branch: `feature/08-doctor-demo-verify`

Files: new `tools/doctor.py`, new `tools/demo.py`, new `tests/test_doctor.py`, new `tests/test_demo.py`, new `docs/VERIFY.md`, `README.md`.

What to do:
- `tools/doctor.py` (`python -m tools.doctor`): runs checks in order and prints one line each, `PASS` or `FAIL` plus a one-line fix. Checks: Python is 3.11+; `flask`, `playwright`, `pytest`, `requests` import; Chromium launches headless and opens `about:blank`; `.env` or the environment has `ANTHROPIC_API_KEY`; the model answers (one `llm.text` call asking for the single word OK, max 5 tokens; skipped with `--offline`); FreshCart starts on a free port and its home page returns 200. Exit code 0 only if nothing failed. Each check is a function returning `(ok: bool, detail: str)` so tests can call it. A failing model check prints the HTTP status and message it got (for example an unknown model name) and suggests setting `OZYN_MODEL`.
- `tools/demo.py` (`python -m tools.demo [--chaos price_bump|otp_at_payment|pay_fail_once] [--message "..."] [--headless]`): starts FreshCart in this process on port 5050 (or `--port`), resets it, turns on the chosen chaos switch through the shop's own state (this is harness code, so it may), then runs `agent.main.run` with `chat.TerminalChat` pointed at that port. Without `--message` it asks in the terminal. It prints the OTP inbox URL once at the start. On exit it prints the orders the shop holds so the result can be checked.
- Tests: each doctor check with fakes for pass and fail (no network); the CLI exit code; `demo` argument parsing and that the chaos switch is set on the shop state; no real model call.
- `docs/VERIFY.md`: a checklist a person follows top to bottom, each step with the exact command and what they should see:
  1. Setup (venv, install, `playwright install chromium`, copy `.env.example` to `.env`, paste the key).
  2. `python -m tools.doctor` → all PASS; what each FAIL means.
  3. `pytest -q` → all pass, no key needed; what the test files cover (table).
  4. Demo, happy path: `python -m tools.demo`, the message to type, where to read the OTP, what to answer, what the terminal and browser show, and the final order line.
  5. Demo, one failure handled: `python -m tools.demo --chaos price_bump`: expect two approval questions (₹93 then ₹103) and one order of ₹103.
  6. Evals: `python -m evals.run`, the pass rule (4 must-pass and 9 of 12), how to read `eval_results.json` (`failures`, `actual`, `messages`), and how to rerun one scenario.
  7. When a scenario fails: open the newest file in `runs/`, what the events mean, `python -m tools.metrics`.
  8. A troubleshooting table: missing key, unknown model name, Chromium not installed, port in use, eval timeout.
  9. A hidden-set self-check: six reworded messages and replies to try by hand through `tools.demo` (written fresh, not copied from `evals/scenarios.json`) with the expected outcome of each.
- `README.md`: replace the "Run my agent" block with at most 5 commands that end in a working demo, link `docs/VERIFY.md` and `docs/PLAN.md`, and update the file table for the new files.

Done when: the full suite passes; `python -m tools.doctor --offline` exits 0 in this workspace when run with `PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers` and a dummy `ANTHROPIC_API_KEY`.

### Task 10: Crash recovery across runs

Branch: `feature/10-crash-recovery`

Files: new `agent/journal.py`, `agent/config.py`, `agent/gate.py`, `agent/contract.py`, `agent/browser_agent.py`, `agent/main.py`, new `tests/test_journal.py`, new `tests/test_recovery.py`, `tests/scripted_shopper.py`, `docs/VERIFY.md`, `README.md`, `.env.example`.

The problem: a run can crash or be killed after the user said yes. The retry is a new call to `run(message, chat, shop_url)` in a new process with a fresh browser context: no cart, no sign-in, no memory. Without a record, the retry could place a second order, or the first order could sit unpaid for ever.

The rule this task implements: a retry never places a second order for the same request, and it never pays on an approval given in an earlier run.

What to do:
- `agent/journal.py`: a small durable record of where a purchase run got to. `Journal.open(directory, phone, store_url, message, now)` computes a key: SHA-256 over the phone, the store's origin and the message with case folded and whitespace collapsed (an idempotency key, not a rule about what the user wants), and uses one JSON-lines file per key under `<runs_dir>/journal/`. Each line is flushed and fsynced. Events: `started` (task_id), `approved` (total), `pay_clicked` (total), `order_page` (url, total), `qr_sent` (total), `closed` (status). `Journal.unfinished(...)` returns the state of the newest attempt for that key if it has no `closed` event and its last event is younger than `settings().resume_minutes` (env `OZYN_RESUME_MINUTES`, default 15; 0 turns recovery off): a dataclass `Unfinished(approved_total, pay_clicked, order_url, qr_sent)`; otherwise `None`. A new `started` event begins a new attempt in the same file. Any `OSError` or bad line is swallowed: the journal must never break a run, and a journal that cannot be read means no recovery. OTP codes and user replies are never written.
- `agent/browser_agent.py` writes the events: `approved` when the desk returns approved; `pay_clicked` just before the click in `pay`; `order_page` right after the click when the URL changed and the new page passes the same check `send_payment_qr` uses (an svg/img/canvas and the approved total shown); `qr_sent` after `chat.send_payment_qr` returns. `agent/main.py` writes `started` after planning (purchases that may pay only) and `closed` with the final status in a `finally`, whatever happened, including an exception. A killed process writes no `closed`: that is the crash signal.
- Recovery in `agent/main.py`, before browsing, when `unfinished` is not `None` and the new brief may pay:
  1. `order_url` known: the order already exists. `TaskBrief` gets an optional `resume` field (`{"order_url", "total_inr", "qr_sent"}`, default `None`). The agent opens that URL first instead of the store's home page. `PaymentGate` gets `allow_qr_only(total)`: it lets `send_payment_qr` through for that total and nothing else; `check_pay` for a pay click stays closed. The system prompt gets a short "Resuming" paragraph: if the page shows the payment QR for that total, and the page does not say it is already paid, send the QR and finish; if it says paid, tell the user the order is already placed and paid and finish with "answered"; do not search, add to cart or pay. If the page does not show that order (not found), tell the user and start the purchase from the beginning in the normal way: `BrowserAgent` then clears the resume state (`gate.clear_qr_only()`), so a normal approval is needed. The user is told once, through `chat.say`, before anything else: "My last attempt stopped after your order was placed. I'm picking it up from there."
  2. `pay_clicked` but no `order_url`: unknown whether an order exists. Say: "My last attempt stopped right at the payment step, so I can't tell if that order went through. I'll start again and ask before paying." Then the normal flow, with a normal approval request.
  3. `approved_total` only: say "My last attempt stopped before paying, so nothing was charged. I'll start again." Then the normal flow, with a normal approval request (an approval from an earlier run is never reused).
  4. Nothing approved yet: no message, normal flow.
- A completed run always closes its attempt, so a later identical request starts clean. Lookups never touch the journal.
- `tests/test_journal.py`: key is stable under case and spacing and differs by phone, store and message; events round-trip; `unfinished` is `None` after `closed`, after the time limit (injected clock), with recovery off, with a missing or corrupt file, and for a different key; a second `started` hides the first attempt's events; unwritable directory does not raise.
- `tests/test_recovery.py` (real Chromium, scripted shopper, the autouse temp `OZYN_RUNS_DIR`): simulate the crash by raising `KeyboardInterrupt` (a BaseException, so `closed` must still be written by the `finally`: use instead a fake that kills the run without the `finally` running, for example by writing the journal lines of a dead attempt directly) and then call `agent.main.run` again with the same message:
  - dead after `order_page`: second run sends the QR for the same order, the shop holds exactly one order and it ends paid, no approval request in the second run, no OTP request in the second run;
  - dead after `qr_sent` with the order already paid: second run tells the user it is already paid, sends no QR, one order;
  - dead after `order_page` but the shop was reset (order gone): second run says so, runs the normal flow with one approval request, one order;
  - dead after `approved` only: second run says nothing was charged, asks approval again, one order;
  - dead after `pay_clicked` only: the "can't tell" message, approval asked again;
  - a normal completed run followed by the same message: no recovery message, a second normal order (two orders), one approval request per run;
  - with `allow_qr_only`, a `pay` dispatch is refused.
- Docs: a short "Crash after the yes" section in `docs/VERIFY.md` (how to try it by hand: start the demo, approve, press Ctrl-C... note that Ctrl-C closes the attempt cleanly, so to try recovery kill the process with `kill -9` from another terminal, then run the same message again) and one row in the README file table. `.env.example` gets `OZYN_RESUME_MINUTES`.

Done when: the full suite passes three times in a row; `os.environ` still appears under `agent/` only in `agent/config.py`; no eval text in `agent/`.

## After the code (not automated)

9. Run `python -m tools.doctor`, then the evals, with a real key. Fix prompt problems the failing scenarios show. Commit `eval_results.json`.
10. Hidden-set practice: the reworded cases in `docs/VERIFY.md`, each three times.
11. Design note (2 to 4 pages): schema, state diagram, answers to questions 1 to 5.
12. List of what was skipped and why.
13. AI usage report.
14. Screen recording under 5 minutes: happy path, then `--chaos price_bump`.
15. Send everything in one email before the deadline.
