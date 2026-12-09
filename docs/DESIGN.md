# One approval, one run

A design note for the Ozyn buying flow.
Code: this repo. Evals: 12/12 on the public set (`eval_results.json`), run against Claude Sonnet 5.5.

## How I read the problem

The three failures look like three bugs, but they share a cause: each was a sensible edit to a sentence.
"Stop before paying" was prose the agent had to interpret, and it interpreted it correctly — it stopped.
Reading "ask the user to approve" as the end of the job is a fair reading. And prose about checking a price
contains the words of prose about buying, so a keyword list over a brief was always going to misfire.

So I did not treat this as a prompt-quality problem. Prose cannot hold a decision that has to hold every
time. My design moves all three payment decisions out of prose into a typed field or a few lines of plain
code, and leaves the model the two jobs it is good at: reading a web page, and working out what a sentence
means. Three moves do most of the work:

1. **Permission to pay is a typed field,** `payment_mode`, not a sentence in the brief. That is failure C.
2. **Approval is a function call that blocks inside the run** and returns the user's answer to the same
   browser, cart and sign-in. That is failures A and B.
3. **A payment gate in plain code is the only thing that can release a pay click.** This is what makes A
   and B unrepeatable rather than merely unlikely.

## 1. The contract

The planner sends a `TaskBrief` and gets back a `RunResult`. Both are dataclasses in `agent/contract.py`,
so a bad brief fails at construction rather than halfway down a browser run.

```python
Intent      = Literal["lookup", "purchase"]
PaymentMode = Literal["never", "after_approval"]
RunStatus   = Literal["paid", "declined", "no_answer", "not_found", "answered", "failed"]

@dataclass
class Item:
    name: str                             # the user's words, e.g. "milk, 1 L"
    qty:  int = 1

@dataclass
class TaskBrief:
    task_id:       str
    intent:        Intent
    items:         list[Item]
    store_url:     str
    user_phone:    str
    payment_mode:  PaymentMode
    goal:          str                    # one sentence for the browser agent
    max_total_inr: Optional[int] = None   # a ceiling the user stated themselves
    resume:        Optional[dict] = None  # {"order_url", "total_inr", "qr_sent"} — see failure 3

@dataclass
class ApprovalRecord:
    amount_inr: int
    reply:      Optional[str]   # None = the user never answered
    kind:       str             # approve|decline|question|conditional|change|unclear|no_answer

@dataclass
class RunResult:
    task_id:     str
    status:      RunStatus
    total_inr:   Optional[int] = None
    approvals:   list[ApprovalRecord] = []   # one per reply read, in order
    otps_used:   int = 0
    answer_text: Optional[str] = None
    note:        Optional[str] = None
```

The planner model does not write the brief. It fills in `BRIEF_SCHEMA` — `intent`, `payment_mode`,
`items`, `goal`, `max_total_inr` — and `agent/planner.py` builds the brief around it. `task_id`,
`store_url` and `user_phone` come from the run request, because a model has no business choosing which
shop to open or which phone number to use.

**How the agent knows it may pay.** Four layers, deliberately redundant:

- `payment_mode` is a `Literal`, validated in `__post_init__`; anything else raises `ValueError`.
- `intent == "lookup"` forces `payment_mode = "never"`, whatever the planner wrote.
- `brief.may_pay` decides the tool list. A run that may not pay is never handed `request_approval`, `pay`
  or `send_payment_qr`. The model cannot call a tool it cannot see, which I prefer to a prompt asking it
  not to.
- `PaymentGate.check_pay()` re-checks in code at the moment of the click.

I also treat the planner's output as untrusted: an unrecognised `intent` becomes `lookup`, an unrecognised
`payment_mode` becomes `never`, a purchase with no items becomes a lookup. Every ambiguity falls to the
side that cannot spend money.

## 2. Approval

```
PLAN ──lookup──> BROWSE ──> ANSWER ──> DONE (answered)
  └─purchase──> SIGN IN (otp) ──> CART ──> CHECKOUT (read exact total)
                                              │
                                              v
                                    AWAIT APPROVAL <──────────┐
                                   request_approval(total)     │
                      ┌───────────┬────────┴──┬──────────┐     │
                   decline     no answer   question   approve   │
                  over limit     (None)       │          │      │
                      v            v      ask()──reply───┘      │
                    STOP         STOP                    │      │
                  (no order)   (no order)                v      │
                                                        PAY     │
                      ┌──────────┬──────────┬────────────┤      │
                 409 new total  502 err  OTP asked  signed out  │
                      │          │          │            │      │
                      └ CHECKOUT ┴─ retry ──┴── code ────┴ sign in
                        (new total) ─────────────────────────────┘
                                                        │ QR shown
                                                        v
                                                   DONE (paid)
```

**How the paused run waits.** It does not pause. `chat.request_approval(amount_inr, summary)` blocks, so
"waiting for the user" is a function that has not returned yet. The Playwright page, the browser context,
the cart and the sign-in cookie are all still in local variables. There is nothing to serialise and
nothing to resume, because the run never ended.

Concretely: the model calls the `request_approval` tool, that handler calls `ApprovalDesk.seek()`
(`agent/approval.py`), and `seek` returns `approved`, `declined`, `no_answer` or `over_limit` into the
same stack frame. On `approved`, the tool result handed back to the model says the user approved and to
pay now. The tool's own description says approval "is a step in the middle of the job, not the end" — and
a test asserts that sentence is still there.

**Telling a yes from a no without keyword rules.** A model labels the reply; code decides what the label
means. `agent/replies.py` asks for one structured object: `kind` out of six values, plus `max_total_inr`,
`question` and `change`. The prompt tells it to judge meaning rather than words, which is why "no problem,
go ahead" lands as a yes and "hmm, not today" as a no. Then `seek` acts on the label, in code:

| Label | What the code does |
| --- | --- |
| `approve` | `gate.approve(total)`; the run pays |
| `decline` | `gate.refuse`; stop, no order |
| `question` | answer it from the checkout page via `chat.ask`, then read the next reply |
| `conditional` | compare the total against the stated limit; pay or stop, and say which |
| `change` | explain what cannot be changed here via `chat.ask`, then read the next reply |
| `unclear` | one more `request_approval` for the same total, then `ask` |

This split puts judgement where judgement belongs and money where rules belong. A model is good at "what
did this person mean"; it has no business deciding "may I spend ₹93". The practical payoff is that every
branch above is unit-testable with a table of labels: `tests/test_approval.py` has 29 tests and makes zero
API calls.

The starter chat's rules are enforced here rather than hoped for — one `request_approval` per distinct
total, a second for the same total only after an unclear reply, every other question through `ask`, and
`None` never read as a yes. The desk also never asks a question whose answer it will not read: on the last
round it stops instead of sending one more `ask` into the void.

## 3. Failures

**The user never answers.** `request_approval` returns `None`. I record `ApprovalRecord(total, None,
"no_answer")`, call `gate.refuse`, tell the user nothing was bought, and end with status `no_answer`. The
cart is left alone. I deliberately do not re-ask: a question nobody answered is not improved by asking it
again, and every approval request is counted against me.

**The total changes after approval.** FreshCart refuses the first pay click with a 409 and then shows ₹103
where it showed ₹93. The important part is that the old yes dies before the new question goes out:
`gate.start_seeking(103)` clears `approved_total`, so even if the user now says nothing at all, ₹93 can no
longer be paid. The user sees exactly two requests, ₹93 then ₹103, and one order of ₹103 is placed. Two
checks sit under this: `check_pay` compares the approved total with the page total, and `pay` requires the
amount to appear on the control it is about to click — otherwise a yes to a ₹68 line item could release a
₹93 button.

**The run crashes after the yes.** This needs state outside the process, so `agent/journal.py` keeps an
append-only record under `runs/journal/`, keyed by `sha256(phone + store origin + normalised message)`.
Each line is flushed and fsynced as written: `started`, `approved`, `pay_clicked`, `order_page`,
`qr_sent`, `closed`. A killed run never writes `closed`, and that missing line is the whole crash signal.
A retry within 15 minutes reads it and behaves by how far the dead run got:

| Dead run reached | What the retry does |
| --- | --- |
| `order_page` | opens that saved order page and sends its QR — no cart, no sign-in, no OTP, no second order |
| `qr_sent`, already paid | tells the user it is placed and paid, and stops |
| `pay_clicked` only | says it cannot tell whether the order went through, starts over, asks before paying |
| `approved` only | says nothing was charged, starts over, asks for approval again |
| saved page gone | notices in code before the model sees it, says so, runs a normal purchase |

While resuming, the gate allows exactly one thing: the QR for that one total, from that one URL. Pay
clicks and new approval requests are refused in code. An approval from a dead run is never reused as
permission in a new one, which is why the last two rows ask again — a second question in exchange for
never paying on a yes given to a different process.

**The site needs a new OTP mid-checkout.** `fill_otp(ref, new_code_sent)` carries a flag, and the agent
remembers the last code for 90 seconds. After a payment error the model re-enters the same code with
`new_code_sent=false` and no new SMS goes out; a fresh one is sent only when the site says the code was
wrong or expired, capped at four requests per run. The ordering matters more than the mechanism: the code
is asked for *after* the yes, because it expires in 120 seconds, and asking earlier wastes it while the
user is still deciding.

## 4. Guarding it against the next prompt edit

A, B and C arrived as reasonable edits, so I need tests that break when a reasonable edit is made. These
live in `tests/test_guards.py`, and they are what I would point a new engineer at first:

| Must not come back | Test |
| --- | --- |
| C: a lookup talked into paying | `test_lookup_can_never_pay_whatever_the_planner_wrote` |
| C: a non-paying run reaching the pay tools | `test_a_lookup_run_is_not_even_offered_the_payment_tools` |
| A/B: paying with no approval | `test_pay_is_refused_before_any_approval` |
| A/B: an approval that does not release this run | `test_a_yes_opens_the_gate_for_that_exact_total_only` |
| B: approval reading as the end of the job | `test_request_approval_describes_itself_as_a_step_not_the_end` |
| extra OTPs from vague prompt wording | `test_the_prompt_tells_the_model_how_to_handle_a_send_code_link_that_changes_nothing` |
| auto-fail: agent reading shop data | `test_agent_code_never_touches_the_shop_data_or_mock_endpoints` |
| auto-fail: hard-coded eval text | `test_no_eval_scenario_text_is_hard_coded_in_the_agent` |

The last two scan every file under `agent/`; the eval-text guard reads `evals/scenarios.json` and fails if
any of its wording appears in the agent. It has already earned its place by catching my own
reply-labelling prompt using "no problem, go ahead" as an example — a reply straight out of the public
set.

Two of these tests assert on the text of a prompt and a tool description, which is unusual and
intentional: failures A and B were prompt edits, so a prompt edit is exactly what has to trip a wire.
Below them sit 248 test functions in all — the gate and desk branch by branch with no model, the browser tools
against real Chromium, and `tests/test_failures.py` and `tests/test_recovery.py` running the shop's chaos
switches in combination, since the hidden set combines them.

## 5. Three numbers I would watch in production

These come out of the trace files; `python -m tools.metrics` prints them. The figures are from the 40 runs
in `runs/`, so they measure my own testing rather than production, but they show the numbers work:

1. **Approval requests per distinct total — target 1.0, currently 1.07.** This is A and B's fingerprint.
   If an edit makes the agent stop at approval and a new run re-ask, this climbs before anyone files a bug.
2. **Share of approved purchases that ended paid — currently 95% of 21.** A yes that does not become a
   payment is trust leaking away. This is the one I would alert on.
3. **Browser steps per completed purchase, median — currently 11.** Cost and latency in one figure, and an
   early warning: a model that has started hunting around a page shows up here first.

I would keep the status split (`paid`, `declined`, `no_answer`, `not_found`, `failed`) beside them, because
the three above are only readable against it.

## What I cut, and what I know is weak

- **The journal is a local file,** so recovery only works if the retry runs on the same machine. In
  production it belongs in a shared store keyed the same way; the key function is already separate so the
  swap is small. Two concurrent runs of one request would also interleave in a single file.
- **"Is this the order page?" is a weak check** — a QR-shaped element plus the approved total. A real shop
  would key off an order id. I pinned the QR to the exact saved URL to limit the damage.
- **The crash-recovery key is the user's exact words** (case and spacing aside). It only decides whether a
  new message is a retry of an unfinished purchase in the journal, so "order 1 L milk" and "order a litre
  of milk" count as two requests there. Fuzzy matching risks resuming the wrong order, which is worse than
  asking twice, so I left it strict. Searching the shop is separate: the model picks its own short search
  words and tries others ("spice", then "masala") on purpose.
- **The page view is text plus a numbered element list, no screenshots.** Enough for FreshCart, cheaper,
  and far easier to test — but a site with prices in images would break it.
- **No CAPTCHA handling, no real payment path, no multi-store support,** and one tool call per turn. Out
  of scope, and I would rather say so than half-build them.
- **I have not run the hidden set.** The public set passes 12/12 and I combined chaos switches in tests for
  exactly this reason, but new wording is where I would expect to lose a scenario.

Given another week I would put the journal behind an interface with a Redis implementation, add an order
id to the resume record so recovery stops relying on page shape, and build a reply-labelling test set of a
few hundred paraphrases scored in CI. That classifier is the one place where I am trusting a model with
something that costs money, and I am currently testing it with examples I wrote myself.
