"""The approval step (question 2): ask once at the payment step, wait inside the run, act on the answer.

The browser agent calls `ApprovalDesk.seek` and gets an outcome back in the same run, with the same browser,
cart and sign-in. A model labels each reply (agent/replies.py); this code decides what each label means.

Rules from the starter chat that this enforces:
- request_approval goes out once per distinct total, with the exact total as an int.
- It goes out again for the same total only when the reply was not a clear answer.
- Any other question to the user goes through chat.ask.
- None (no answer in time) is never taken as a yes.
"""

from agent import llm, replies
from agent.contract import ApprovalRecord

APPROVED = "approved"
DECLINED = "declined"
NO_ANSWER = "no_answer"
OVER_LIMIT = "over_limit"

MAX_ROUNDS = 4


class ApprovalDesk:
    def __init__(self, chat, gate, max_total_inr=None, classify=None, answer=None):
        self.chat = chat
        self.gate = gate
        self.max_total_inr = max_total_inr
        self._classify = classify
        self._answer = answer
        self.records = []  # every approval request and reply, for the RunResult

    def classify(self, reply, total, summary):
        return (self._classify or replies.classify)(reply, total, summary)  # looked up at call time

    def answer(self, question, page_text, total):
        return (self._answer or replies.answer_question)(question, page_text, total)

    def seek(self, total, summary, page_text=""):
        total = int(total)
        earlier = self.gate.already_answered(total)
        if earlier == "approve":
            return APPROVED  # same total as before, e.g. after a gateway error: no new question
        if earlier:
            return DECLINED if earlier != NO_ANSWER else NO_ANSWER

        if self.max_total_inr is not None and total > self.max_total_inr:
            self.chat.say(f"The total is ₹{total}, above the ₹{self.max_total_inr} you set, so I haven't paid.")
            self.gate.refuse(total, OVER_LIMIT)
            return OVER_LIMIT

        reply = self.chat.request_approval(total, summary)
        approval_requests = 1
        for _ in range(MAX_ROUNDS):
            if reply is None:
                self.records.append(ApprovalRecord(total, None, NO_ANSWER))
                self.gate.refuse(total, NO_ANSWER)
                return NO_ANSWER

            try:
                reading = self.classify(reply, total, summary)
            except llm.LLMError:
                self.records.append(ApprovalRecord(total, reply, "unclear"))
                self.gate.refuse(total, "unclear")
                self.chat.say("I couldn't read your reply, so I haven't paid anything.")
                return DECLINED
            self.records.append(ApprovalRecord(total, reply, reading.kind))

            if reading.kind == "approve":
                self.gate.approve(total)
                if reading.change:
                    self.chat.say("You'll pay by scanning the UPI QR, so you can use any card or UPI app you like.")
                return APPROVED

            if reading.kind == "decline":
                self.gate.refuse(total, "decline")
                return DECLINED

            if reading.kind == "conditional" and reading.max_total_inr is not None:
                if total <= reading.max_total_inr:
                    self.gate.approve(total)
                    return APPROVED
                self.chat.say(
                    f"The total is ₹{total}, which is above your limit of ₹{reading.max_total_inr}, so I haven't paid."
                )
                self.gate.refuse(total, OVER_LIMIT)
                return OVER_LIMIT

            if reading.kind == "question":
                answer = self.answer(reading.question or reply, page_text, total)
                reply = self.chat.ask(f"{answer}\nShall I go ahead and pay ₹{total}?")
            elif reading.kind == "change":
                reply = self.chat.ask(
                    f"I can't change that from here ({reading.change or 'your request'}). "
                    f"The order as it stands is ₹{total}. Shall I pay that, or leave it?"
                )
            elif reading.kind == "conditional":
                reply = self.chat.ask(f"I can't check that condition from here. The total is ₹{total}. Shall I pay it?")
            elif approval_requests < 2:  # unclear: one more approval request is allowed for the same total
                reply = self.chat.request_approval(total, summary)
                approval_requests += 1
            else:
                reply = self.chat.ask(f"Sorry, I didn't follow. Should I pay ₹{total} now, yes or no?")

        self.gate.refuse(total, "unclear")
        self.chat.say("I couldn't get a clear yes, so I haven't paid.")
        return DECLINED
