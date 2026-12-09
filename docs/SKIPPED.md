# What I skipped, and why

The short version of this list is in `docs/DESIGN.md`. This is the full one.

One rule decided most of these cuts: when I could either build something half-way or leave it out and say
so, I left it out. The thing being graded is a payment flow, and a payment flow that half-handles a case is
worse than one that stops and tells the user. Where I cut something that a real version would need, I have
said what I would build instead.

## Product scope

- **Substitutions.** If an item is not sold, the agent tells the user and ends with `not_found`. It never
  offers "500 ml instead?" or picks a different brand. Substituting means spending the user's money on
  something they did not ask for, and I would rather hand that decision back than guess at it.
- **Partial orders.** For a two-item order where one item is missing, the agent reports `not_found` rather
  than buying the item it did find. Same reasoning: the user asked for both.
- **Address and delivery slot.** FreshCart has neither, so there was nothing to build against. I did not
  write speculative support for fields I could not test.
- **Payment method choice.** The shop pays by UPI QR only. A reply like "go ahead but use my other card"
  is labelled `change` and answered by saying the QR works with any app or card — which is true of this
  shop. I did not build a method selector for a shop with one method.
- **Cancellation and refunds.** No flow. The brief is about getting a purchase approved and paid once.
- **Order history and reorder.** No "same as last week". Out of scope.
- **Multiple shops.** `store_url` is in the brief, so the contract already carries it, but the prompt and
  the page reader have only ever run against FreshCart. I expect a second shop to need prompt work rather
  than design work, and I would rather claim that as an expectation than a feature.
- **Real payments.** Forbidden by the rules, and rightly.
- **CAPTCHA.** Not handled. The problem statement lists it as a real-world difficulty, but I had no CAPTCHA
  to work against, and something that defeats a fake one would prove nothing.

## How the agent is built

- **No agent library.** No Browser Use, no Stagehand. I wrote the loop myself, around 50 lines. Two
  reasons: I will be asked to defend every line of this in a review call, and a library's failure modes are
  harder to explain than my own; and the payment gate has to sit between the model and the click, which is
  easier when I own the loop. The cost is real — I wrote my own page reader, and I had to handle the
  Messages API's `tool_use`/`tool_result` pairing myself, which is where two of my worst bugs came from.
- **No screenshots.** The model sees page text plus a numbered list of elements, read from the live DOM.
  Cheaper, deterministic, and far easier to assert on in a test. A shop that puts prices in images would
  break it, and then I would add a screenshot per step rather than replace what is there.
- **One tool call per turn.** Parallel tool use would be faster, but two calls in one turn act on the same
  numbered element list, and the first can invalidate the second. Extra calls in a turn get a result saying
  they were skipped.
- **No vision fallback and no model fallback.** If the configured model is unavailable, the run fails
  cleanly and tells the user nothing was paid. A fallback chain is a production concern and would need its
  own tests to be worth anything.
- **Fixed budgets, not adaptive ones.** 50 steps per run, 4 code requests, 4 approval rounds, 6 identical
  repeats before the run gives up. I chose these from watching runs, not by tuning. They are environment
  variables or module constants, so they are easy to change.
- **No caching between steps.** Every step re-reads the page. Simple and always correct, and it costs
  tokens.
- **No pre-authorisation or spending rules.** Nothing like "always buy milk under ₹100 without asking".
  Every purchase asks once. A standing rule is the first thing I would expect to quietly reintroduce an
  unapproved payment, which is the whole failure this exercise is about.
- **Conditional approvals handle price limits only.** "Yes, if it is under ₹90" is checked numerically.
  "Yes, if it arrives tomorrow" is a condition the agent cannot verify, so it says so and asks for a plain
  yes or no instead of guessing.
- **Rupees only.** No currency handling.

## Crash recovery

- **The journal is a local file** under `runs/journal/`, so a retry only recovers if it runs on the same
  machine. In production this belongs in a shared store keyed exactly the same way; `key_for` is already a
  separate function so the swap is small.
- **No concurrency control.** Two runs of the same request at the same moment would interleave lines in one
  file. A single-user CLI does not hit this; a shared store would need a lock or a compare-and-set.
- **Identifying the saved order page is weak** — a QR-shaped element plus the approved total. A real shop
  would key off an order id, and I would put that id in the resume record. I pinned the QR to the exact
  saved URL to limit what a wrong match could do.
- **No reconciliation sweep.** Nothing scans for unfinished journals and follows up on its own. Recovery
  only happens if the same request arrives again within the window. A real system needs a job that finds
  an order placed but never confirmed and tells the user without being asked.
- **An approval is never reused across runs.** This is deliberate, and it costs the user a second question
  when a run dies between the yes and the payment. I would rather ask twice than pay on a yes that was
  given to a different process.

## Observability

- **Traces stay on disk.** `runs/*.jsonl`, one line per event. Nothing ships them anywhere.
- **Metrics are a CLI, not a dashboard.** `python -m tools.metrics` reads the trace files and prints the
  three numbers from the design note. No alerting, no thresholds, no history.
- **No cost or token accounting.** I know the median run is about 11 browser steps; I do not track what a
  run costs.
- **Redaction is blunt.** Any six-digit run in a logged value is removed, so a six-digit price would be
  removed too. I preferred over-redacting to leaking a one-time code.
- **Trace filenames have one-second resolution,** so two runs of the same task id in the same second would
  share a file. Not worth fixing for a demo; a counter would do it.

## Testing

- **I have not run the hidden set,** because I cannot. The public set passes 12 of 12, and I combined the
  shop's chaos switches in `tests/test_failures.py` for exactly this reason, but new wording is where I
  would expect to lose a scenario.
- **No CI.** There are 248 tests and one command runs them, but there is no workflow running them on push.
  The guard tests in `tests/test_guards.py` are the ones that most need to run automatically, since their
  whole job is to break when someone edits a prompt. This is the first gap I would close.
- **The reply classifier is tested with examples I wrote myself.** No large paraphrase set, nothing
  adversarial. It is the one component where a model's judgement decides something that costs money, so
  this is the weakest part of my test coverage and I know it.
- **No performance or concurrency testing.** I have not measured latency properly or run two agents at once.
- **Chromium only,** as the brief requires. No Firefox or WebKit.
- **macOS and Linux only.** I have not run this on Windows; the README points Windows users at WSL.
- **Dependency versions are the starter's pins.** I have not tried a newer Playwright or Python 3.14.
- **One open bug I have not fixed.** In a late demo run the agent answered "The brief asked for nothing to
  be done", which looks like the planner received an empty message. I could not reproduce it before the
  deadline, and it does not appear in any eval run or any test. I would rather name it than leave it for you
  to find: it is in `docs/AI_USAGE.md` too, under the edge cases I missed.

## Security and operations

- **The key lives in `.env`,** read by a small loader, and `.env` is git-ignored. No vault, no KMS, no
  rotation. Fine for a take-home, not for production.
- **No secret scanning** in the repo or in CI.
- **Traces and the journal are plain files.** They hold totals, statuses and an order page address. No
  one-time codes and no user replies to a code request are ever written, but nothing is encrypted at rest.
- **No rate limiting** beyond the model client's own retry and backoff.

## If this were shipping, in order

1. CI running the full suite, with the guard tests gating merges.
2. The journal behind a small interface with a shared-store implementation, and an order id in the resume
   record so recovery stops depending on page shape.
3. A paraphrase test set of a few hundred replies for the classifier, scored on every change.
4. A reconciliation job for orders placed but never confirmed.
