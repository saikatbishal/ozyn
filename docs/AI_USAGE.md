# AI usage report

I used AI for almost everything in this take-home: planning, code, tests, debugging and a fair amount of the
writing. This report says which models did what, where they got things wrong, and where I pushed back. When I
quote a prompt, it is what I actually typed, typos and all.

## Models and tools

| What                                                   | Model / tool                                                                                                                    | Used for                                                                                                    |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Building the agent (Tasks 1 to 10 in `docs/PLAN.md`) | Claude Fable 5.2 in a Claude Code cloud session                                                                                 | The stepwise plan, the code on each `feature/*` branch, the tests, the final review fixes, crash recovery |
| Running it on my machine and fixing what broke         | Claude Code locally: Claude Sonnet 5.5 at first, then Claude Opus 5.5 (I switched with `/model` partway through)              | Setup, debugging real runs, the Sonnet 5.5 fixes, the loop fix, this report's first draft                   |
| The agent itself at runtime                            | `claude-sonnet-5-5` (both `OZYN_MODEL` and `OZYN_FAST_MODEL`)                                                             | Planning the task, driving the browser, reading the user's replies                                          |
| Checking the work                                      | `pytest` (248 test functions, 292 cases with the parametrised ones; the model is faked), `python -m evals.run` (12 public scenarios, real model), `tools.doctor`, `tools.demo` | Unit and browser tests never call the model; the evals and demo do                                          |

No agent libraries (Browser Use, Stagehand). The agent drives Playwright directly.

## How the work was split

**Fable 5.2 phase (cloud).** The starting repo had a first version of the agent that, as the plan put it, "has
never been run against a real model". Fable wrote `docs/PLAN.md`: ten tasks, each on its own branch, each with a
"done when". It then worked through them one by one: contract and payment gate, `.env` settings and the model
client, planner, approval desk, browser agent, failure handling, tracing, doctor/demo, a final review, and crash
recovery with a durable journal. Every task merged into `staging` with its tests.

The constraints at the top of the plan matter, because they are the rules everything else was held to: no new
dependencies, the agent never touches the shop's data or `/mock/*`, no keyword rules over the user's text (a model
labels text, code acts on the label), paying only through `PaymentGate` for the exact approved total, and tests
that never call the real model.

**How that phase was actually run.** I did not write the code task by task myself. I asked for a structure
and then steered it. Each of the ten tasks was written by one subagent working from a brief extracted from
the plan, and then reviewed by a *separate* subagent that saw only the diff, the brief and the project's
constraints — not the conversation that produced it. If the review found something, the first subagent was
resumed to fix it, and the reviewer re-checked only its own findings. A ledger file tracked which tasks were
done and which commits they produced, so the work survived the session losing context.

That review step earned its place. Things it caught that I would otherwise have shipped:

- **The payment gate only checked that "₹93" appeared somewhere on the page.** Line amounts appear on the
  checkout page too, so a yes to a ₹68 line item could have released the real ₹93 pay button. The gate now
  checks the amount against the control it is about to click.
- **The browser ran with a visible window by default.** On a grader's Linux machine with no display, every
  scenario would have failed. It now defaults to headless and the demo turns the window on.
- **The metrics pooled distinct totals across all runs,** so two healthy runs that each asked once for ₹93
  read as 2.0 approvals per total instead of 1.0 — the exact number that is supposed to detect failures A
  and B. Worse, the test had locked the wrong behaviour in.
- **A resumed run that restarted and then died again** left a journal pointing at the *old* order, so the
  next retry would have told me the wrong thing about which order existed.
- **My own prompt used a public eval reply as an example.** The guard test that scans `agent/` for text from
  `evals/scenarios.json` caught "no problem, go ahead" sitting in the reply-labelling prompt — which is the
  kind of thing that counts as hard-coding eval text and fails the submission automatically.

**What I changed or added to the plan.** The ten-task plan was the AI's; the scope calls were mine. Crash
recovery across runs was not in the original plan at all — the first version listed it as a deliberate
omission, and I asked for it to be built, which became task 10 and the journal. I set the branch strategy
(one branch per feature, stacked, merged into `staging` rather than straight to `main`). I also kept the
`Co-Authored-By: Claude` trailers in every commit rather than stripping them: the history is the clearest
evidence of how this was built, and this report would be worth less without it.

**Local phase (Sonnet 5.5, then Opus 5.5).** This is where the code met a real model and my real laptop, and it is
where most of the interesting failures happened.

## The prompts behind the main decisions

The cloud session is linked as `Claude-Session:` in every commit message, and the local session is the one I
ran this report from. Those links only open for me, so here are the prompts that actually decided things,
word for word as I typed them.

| Decision | What I typed | What came out |
| --- | --- | --- |
| How to approach the problem at all | "read the problem statement and create a plan for how to approach this problem. what does the problem statement say and how do I solve it." | The reading that failures A, B and C are one bug — a decision living in prose — which is the argument the whole design note is built on |
| How the work would be structured | "create a stepwise exhaustive list of things to complete. each one building on the other. create subagents to think and then write the code in the repository. create branches for each feature and push each feature on a separate branch. also, create unit tests and a document to check if the bot is working. the only thing I need to do is add the claude api key in the env and the project should work." | `docs/PLAN.md`, the ten branches, the subagent-plus-reviewer loop, and `docs/VERIFY.md` |
| Scope: crash recovery | "can we build the crash recovery across runs" | Task 10: `agent/journal.py`, the resume path, and the gate's QR-only mode. It had been on the cut list until I asked |
| Progress I could see | "cannot see any additions to the code" | Branches pushed as they finished instead of held locally. I could not review what I could not see |
| Understanding what I had | "give me the list of things that have been done, in detail what each one accomplishes and how was it achieved with code" | The walkthrough I used to check the code did what the plan claimed |
| Integration | "now merge all the branches to a staging/main branch" | `staging`, with one merge commit per feature branch |
| Submission readiness | "before that check the current status of the project and tell me what else do I need to complete before submitting the project" | Found that `main` was still the starter repo and `eval_results.json` was git-ignored — both would have shipped broken |
| The design note | "create a design note markdown file inside the repo. make it sound like a human written document. use 1st person wherever necessary." | `docs/DESIGN.md`, drafted by the AI from the code and reviewed by me (see below) |
| This report | "add whatever is required in the AI_USAGE.md" | The section you are reading, plus the method and review-catch notes above |

## Who wrote the documents

Since you are grading the writing as well as the code, it should be clear what I typed and what I did not.

- **`docs/DESIGN.md`, `docs/SKIPPED.md` and this report** were drafted by Claude from the code and from our
  sessions, in my voice and at my direction, then read and corrected by me. The design note's argument, the
  trade-offs it defends and the limits it admits are decisions I made and can defend; the sentences are
  largely not mine.
- **`docs/PLAN.md` and `docs/VERIFY.md`** are the AI's, written to my instructions and checked by me.
- **The code and tests** are the AI's, task by task, under the plan and constraints above, reviewed by a
  second AI and then by me running it.
- **The numbers** in the design note (12/12 evals, 1.07 approvals per total, 95% of 21 approved purchases
  paid, 11 steps median) are from my own runs on my machine, not estimates.

I am stating this plainly because the alternative — letting polished prose imply hours of my own writing —
is exactly the thing this report is supposed to prevent. What I will defend in a review call is every design
decision, not the authorship of the paragraphs.

## What failed first, and how we fixed it

In the order I hit them.

### 1. "Everything installed" did not match my terminal

My prompt: `install requirements.txt`, then `playwright install chromium`. Claude reported that everything was
already there. Then `python -m tools.doctor` said:

```
FAIL  packages  Missing: playwright.
FAIL  chromium  Chromium did not start (No module named 'playwright').
```

Both statements were true. Claude had checked the `.venv` virtualenv (Python 3.12). My terminal had a second
virtualenv active, and it was named **`.env`** (Python 3.13). That name also clashed with the `.env` file the
project wants for the API key, which is why I asked "how do I create a .env file if it is already a folder?". Fix:
I replaced the stray venv with a `.env` config file made from `.env.example`, and switched my shell to `.venv`.

What the AI got wrong: it answered "installed" for the environment it checked, not the one I was using. It did not
ask which interpreter my shell or IDE used.

### 2. A test that passed alone and failed in the suite

`pytest -q` showed one failure:
`test_a_saved_order_page_that_does_not_load_restarts_in_code`. Playwright said "Navigation … is interrupted by
another navigation". Claude reran it in isolation three times, and it passed every time. It was flaky, not broken.
When the saved order page refuses the connection, Chromium's error page sometimes starts its own navigation, and
that cuts off ours. The code retried only once. The fix retries up to three times and waits for the page to settle
between tries. The suite then passed three runs in a row.

### 3. The demo could not even start: "Sorry, I couldn't work out that request right now"

My first real demo run (`Order 1L milk`) failed before the browser opened. The planner had swallowed the
exception, so the trace only said `failed`. Claude called the planner directly to see the error:

```
400: tool_choice: type "tool" and "any" are not supported for this model.
```

The agent had been written against an older API habit, forcing the model to call a tool. Claude Sonnet 5.5 no
longer allows that. The unit tests had never caught it because they fake the model. Fix: `tool_choice: auto`, plus
a line in the prompt naming the tool to call. The browsing loop already handled "the model answered without a tool
call" by nudging it.

### 4. The second Sonnet 5.5 surprise: "thinking block is bound to a different conversation"

With the planner fixed, the next run got further and died with:

```
messages.7.content.0: Invalid `signature` in `thinking` block. The block is bound to a different conversation.
```

Sonnet 5.5 ties each thinking block to the exact history before it. To keep calls small, our loop rewrites that
history every step, cutting older page views down to "(older page view omitted)". The rewritten history no longer
matched, so the API rejected the replayed thinking. Fix: the loop no longer stores thinking blocks. The model still
thinks on every step; it just doesn't see its old thinking replayed. Claude added a test that fails without the
fix, and the real-model `buy_milk` eval passed in about 20 s.

### 5. My machine, not the code

While fixing #3, the whole browser test suite suddenly hung. Claude stashed its own change and ran the same test
again. It still hung, which proved the code change wasn't the cause. The real cause: seven Playwright driver
processes stuck in the macOS kernel (state `UE`), which not even `kill -9` could remove. A reboot fixed it. I'm
including it because the AI could easily have "fixed" the code for a problem that wasn't in the code. Checking the
same test with its own change stashed stopped that.

### 6. The spice loop (the edge case I found by just using it)

I asked the demo to `buy 20gm of spice`, which FreshCart doesn't sell. The agent searched spice, masala, spice,
masala, spice… nine visits to the same "No products match." page over 25 steps, and only then said "not found".
See the disagreement story below for how this went.

## Edge cases we missed before

None of these were in the original tests or the plan:

- **The real model API changed under us.** Forced `tool_choice` and replaying thinking blocks both break on Sonnet
  5.5. The plan's rule that "tests never call the real model" kept the suite fast and free, but it also meant a
  fully green suite said nothing about the real API. Only running against the real model found these.
- **Loops that aren't exact repeats.** Stuck detection only counted the *same* call several times in a row.
  Alternating between two searches reset the counter every step.
- **Trimming the history erased facts the model needed.** Older page views became "(older page view omitted)", so
  the model forgot that a search had returned nothing, and went back to check.
- **A navigation race with Chromium's own error page** (the flaky test).
- **Environment collisions**: a virtualenv named `.env`, conda's `(base)` on top, and another Claude session
  restarting the shop on port 5050 every time I stopped it.
- **Still open:** one of my demo runs answered "The brief asked for nothing to be done", which looks like the
  planner received an empty message. Not fixed yet; it's on the skipped list.

## Where I disagreed with the AI

### The spice loop: "the outcome was correct" vs. "this is not correct behaviour"

When I saw the trace bouncing between `?q=spice` and `?q=masala`, I asked:

> when I asked to buy spice (not in the list of items), the agent repeatedly searched for spice and then masala
> again and again. is this the correct behaviour? how many times does this happen before failing

Claude's first answer led with the defence: the final result was right. It ended `not_found`, never asked to pay,
and charged nothing. That's true, and from a safety point of view it's what matters most. But I didn't accept
"correct" as the bar. A user waiting on their phone for 45 seconds while the assistant checks the same empty search
nine times isn't getting correct behaviour. And if this happened on a real shop, with a real site behind it, that's
pointless load.

To be fair to it, once pressed it was honest about the cause instead of tuning the prompt. Neither safety net had
fired. The stuck detector only saw back-to-back repeats, and the step cap is 50, so this loop could have gone on for
about 1.5 minutes. The root cause was our own history trimming: the model literally could not see that "spice" had
already come back empty. It offered three fixes. The cheapest one, lowering the step cap, would also have starved
long real purchases. I picked the two that fix the cause: keep a one-line gist of every older page (URL and the
start of its text, so "No products match." survives), and count *arrivals* at a page already seen unchanged (a note
at the 3rd, stop at the 6th).

Result on the same request: 10 steps instead of 25, 13.5 s instead of 45 s, no repeated search, and all 12 real
evals still passing, so the new stop rule doesn't cut off real purchases. What I took from it: an agent can be
safe and still bad, and the AI judged it by the spec's safety rules unless I judged it as a user.

### Port 5050: "it's free now" vs. what my terminal said

I asked Claude to stop everything on port 5050. It killed the shop process, checked, and told me the port was
free. My next demo run said the port was still in use. Claude killed it again, and my next message was simply
"still". The third time, it traced the process's parent instead of killing it again. Another Claude Code session
on my machine was restarting `shop.app` each time, the last time with `nohup … & disown`.

The disagreement here is about method. Twice it "confirmed" success by checking once, right after its own action.
I stopped taking "done" from it as proof and started checking with my own commands. After that it changed tactics:
it gave me the choice (use `--port 5060`, or stop the other session first), and only freed the port once that
session had gone idle. Then it checked again 15 seconds later to make sure the port stayed free.

### "Fixed" before it was verified end to end

After the `tool_choice` fix, the planner worked and the unit tests passed, but the browser loop had not been run
against the real model because of the stuck processes. Claude said that plainly in its summary. My next demo run
still failed, with the thinking-block error. I'm counting this as a near-miss rather than a disagreement: the claim
was hedged correctly. But it's why I now treat "the real-model eval passed" as the only meaning of "fixed" for
anything touching the model API.

### What I'd tell the next person using AI on this

1. Run the real model early. A suite that fakes the model will stay green through API changes.
2. Judge the agent as a user, not just against the spec. "Didn't pay, ended `not_found`" was correct and still
   wasn't good enough.
3. Don't take "done" from the AI as proof. Check with your own command, especially for anything involving
   processes, ports or environments.
4. Make it explain the cause before it fixes anything. Every fix here that held came from finding the cause, not
   from tuning the prompt.
