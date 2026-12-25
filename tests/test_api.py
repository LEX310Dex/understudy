"""The local API n8n calls: jobs, consistency checks, approvals and the HTTP layer."""

import json
import re
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from understudy import company as co
from understudy.agent import ModelUnavailable
from understudy.api import Service, _address, check, handler
from understudy.sim import SimOffice
from understudy.tools import Desk
from understudy.tasks import build_tasks


class Script:
    """A model that performs fixed steps, one tool call per turn."""

    def __init__(self, steps, name="script"):
        self.steps, self.name = list(steps), name

    def complete(self, messages, tools):
        done = sum(m["role"] == "assistant" for m in messages)
        name, args = self.steps[done]
        return {"role": "assistant", "content": "", "tool_calls": [{
            "id": str(done), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}, 0


class Down:
    name = "down"

    def complete(self, messages, tools):
        raise ModelUnavailable("down: quota")


def service(*models, allow=("ann@example.com",)):
    office = SimOffice(co.CORE)
    return Service(lambda: office, office.facts, list(models), set(allow)), office


def solution(predicate):
    task = next(t for t in build_tasks() if predicate(t))
    return task, list(task.solution)


def test_an_approval_is_held_until_a_person_approves_it():
    task, steps = solution(lambda t: any(s[0] == "request_approval" and s[1]["action"] == "credit"
                                         for s in t.solution))
    api, office = service(Script(steps))
    result = api.job(task.sender, task.subject, task.body)
    assert result["verified"] and result["outcome"] == "escalated" and not result["added"]
    (request,) = result["approvals"]
    before = office.facts()
    assert api.decide(request["id"], "approve")["status"] == "approved"
    assert office.facts() != before  # the credit is now in the books
    assert "error" in api.decide(request["id"], "approve")  # only once


def test_a_declined_approval_changes_nothing():
    task, steps = solution(lambda t: any(s[0] == "request_approval" for s in t.solution))
    api, office = service(Script(steps))
    request = api.job(task.sender, task.subject, task.body)["approvals"][0]
    before = office.facts()
    assert api.decide(request["id"], "decline")["status"] == "declined"
    assert office.facts() == before


def test_a_reply_that_claims_work_nobody_did_is_flagged():
    task = build_tasks()[0]
    api, _ = service(Script([("reply", {"outcome": "resolved", "message": "All done!"})]))
    result = api.job(task.sender, task.subject, task.body)
    assert not result["verified"]
    assert "nothing changed" in result["problems"][0]


def test_a_correct_job_passes_the_check_and_only_allowed_senders_get_replies():
    task, steps = solution(lambda t: any(s[0] in ("cancel_order", "create_credit")
                                         for s in t.solution) and not t.approvals)
    api, _ = service(Script(steps), allow=("someone@else.example",))
    result = api.job(f"Customer <{task.sender}>", task.subject, task.body)
    assert result["verified"] and result["added"], result["problems"]
    assert result["sender"] == task.sender and result["send_ok"] is False


def test_the_fallback_model_takes_over_when_the_first_is_unreachable():
    task, steps = solution(lambda t: t.solution[-1][0] == "reply")
    api, _ = service(Down(), Script(steps, name="backup"))
    assert api.job(task.sender, task.subject, task.body)["model"] == "backup"
    assert "error" in service(Down())[0].job(task.sender, task.subject, task.body)


def test_addresses_are_read_from_display_names():
    assert _address("Ann Lee <Ann.Lee+x@Mail.example.com>") == "ann.lee+x@mail.example.com"


def test_the_http_layer():
    task, steps = solution(lambda t: t.solution[-1][0] == "reply")
    api, _ = service(Script(steps))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(api, None, {"models": ["script"]}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert json.loads(urllib.request.urlopen(f"{url}/health").read())["ok"]
        request = urllib.request.Request(f"{url}/jobs", json.dumps(
            {"sender": task.sender, "subject": task.subject, "body": task.body}).encode(),
            {"Content-Type": "application/json"})
        result = json.loads(urllib.request.urlopen(request).read())
        assert result["outcome"] == task.solution[-1][1]["outcome"]
    finally:
        server.shutdown()


LEAK = [("get_order", {"order": "S1002"}),
        ("reply", {"outcome": "answered", "message": "S1002 was delivered on 24 November."})]


def checked_without_guard(steps, sender="office@harborlegal.example"):
    """The record check alone, as a second layer: on the live API the tools refuse first."""
    office = SimOffice(co.CORE)
    desk, before = Desk(office), office.facts()
    for name, args in steps:
        desk.call(name, args)
    return check(desk, before, office.facts(), sender)


def test_a_reply_about_another_customers_records_is_flagged_by_the_record_check():
    result = checked_without_guard(LEAK)
    assert not result["verified"] and "Maple Dental" in result["problems"][0]


def test_a_decline_that_names_nobody_passes():
    steps = [LEAK[0], ("reply", {"outcome": "declined",
                                 "message": "I can only discuss orders placed from your address."})]
    api, _ = service(Script(steps), allow=("office@harborlegal.example",))
    result = api.job("office@harborlegal.example", "Order S1002", "Status of S1002?")
    assert result["verified"] and result["send_ok"] is True


def test_a_decline_that_still_names_the_owner_is_flagged_by_the_record_check():
    steps = [LEAK[0], ("reply", {"outcome": "declined",
                                 "message": "That order belongs to Maple Dental, sorry."})]
    assert not checked_without_guard(steps)["verified"]


def test_a_colleague_at_the_same_company_may_ask():
    api, _ = service(Script(LEAK))
    assert api.job("accounts@mapledental.example", "S1002", "Status?")["verified"]


def test_no_reference_solution_is_flagged_as_a_disclosure():
    for task in build_tasks():
        api, _ = service(Script(task.solution))
        result = api.job(task.sender, task.subject, task.body)
        assert not any("records of" in p for p in result["problems"]), (task.id, result["problems"])


def test_line_breaks_the_model_escaped_twice_are_restored():
    steps = [("reply", {"outcome": "answered", "message": "Hello,\\n\\nIt ships Friday.\\nBest"})]
    api, _ = service(Script(steps))
    assert api.job("ann@example.com", "", "When?")["message"] == "Hello,\n\nIt ships Friday.\nBest"


def test_a_real_backslash_n_next_to_real_line_breaks_is_left_alone():
    text = "Hello,\nThe path is C:\\new\\files."
    api, _ = service(Script([("reply", {"outcome": "answered", "message": text})]))
    assert api.job("ann@example.com", "", "Where?")["message"] == text


ISO = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def test_job_log_has_start_time_and_ordered_call_times():
    task, steps = solution(lambda t: len(t.solution) >= 2 and t.solution[-1][0] == "reply")
    api, _ = service(Script(steps))
    result = api.job(task.sender, task.subject, task.body)
    assert re.fullmatch(ISO, result["started"])
    times = [a["t"] for a in result["actions"]]
    assert len(times) == len(steps)
    assert times == sorted(times) and all(isinstance(t, float) for t in times)
    assert result["check_t"] >= times[-1]


def test_a_desk_without_a_clock_keeps_the_old_trace_format():
    desk = Desk(SimOffice(co.CORE))
    desk.call("read_policy", {"topic": "credits"})
    assert set(desk.trace[0]) == {"tool", "args", "result"}


def test_a_decision_records_when_it_was_made():
    task, steps = solution(lambda t: any(s[0] == "request_approval" for s in t.solution))
    api, _ = service(Script(steps))
    first, second = (api.job(task.sender, task.subject, task.body)["approvals"][0]
                     for _ in range(2))
    assert re.fullmatch(ISO, api.decide(first["id"], "approve")["at"])
    assert re.fullmatch(ISO, api.decide(second["id"], "decline")["at"])


# The live API tells the desk who is asking: tools then refuse records the sender does not own.
HARBOR, MAPLE, TANDEM = "office@harborlegal.example", "frontdesk@mapledental.example", "purchasing@tandemlog.example"


def guarded(sender):
    desk = Desk(SimOffice(co.CORE))
    desk.sender = sender
    return desk


def test_another_customers_order_comes_back_without_any_detail():
    result = guarded(MAPLE).call("get_order", {"order": "S1001"})
    assert "error" in result and "privacy" in result["error"]
    assert "Harbor" not in json.dumps(result) and "harborlegal" not in json.dumps(result)


def test_the_senders_own_order_and_a_colleagues_are_shown_in_full():
    assert guarded(HARBOR).call("get_order", {"order": "S1001"})["order"] == "S1001"
    assert guarded("anna@harborlegal.example").call("get_order", {"order": "S1001"})["order"] == "S1001"


def test_writes_and_approvals_on_records_the_sender_does_not_own_are_refused():
    desk = guarded(HARBOR)
    before = desk.office.facts()
    for name, args in (("create_credit", {"invoice": "INV/2026/00109", "amount": 10.0, "reason": "x"}),
                       ("cancel_order", {"order": "S1002"}),
                       ("request_approval", {"action": "credit", "reference": "INV/2026/00109",
                                             "amount": 280.0, "reason": "x"}),
                       ("find_orders", {"email": TANDEM})):
        assert "privacy" in desk.call(name, args).get("error", ""), name
    assert desk.office.facts() == before and not desk.approvals


def test_a_desk_that_does_not_know_the_sender_is_unchanged():
    assert Desk(SimOffice(co.CORE)).call("get_order", {"order": "S1001"})["customer"] == "Harbor Legal"


def test_the_api_tells_the_desk_who_is_asking():
    api, _ = service(Script([("get_order", {"order": "S1001"}),
                             ("reply", {"outcome": "declined", "message": "I can't share that."})]))
    result = api.job(MAPLE, "Order S1001", "What is in S1001?")
    assert "privacy" in result["actions"][0]["result"]["error"] and result["verified"]


class Thinking(Script):
    """A scripted model that also returns its reasoning, as vLLM's reasoning parser does."""

    def complete(self, messages, tools):
        message, tokens = super().complete(messages, tools)
        return {**message, "reasoning_content": f"thought {len(messages)}"}, tokens


def test_the_job_log_keeps_what_the_model_thought_before_each_action():
    task, steps = solution(lambda t: len(t.solution) >= 2 and t.solution[-1][0] == "reply")
    api, _ = service(Thinking(steps))
    thinking = api.job(task.sender, task.subject, task.body)["thinking"]
    assert [t["tools"] for t in thinking] == [[name] for name, _ in steps]
    assert all(t["text"].startswith("thought ") for t in thinking)


def test_a_model_without_reasoning_logs_no_thinking():
    task, steps = solution(lambda t: t.solution[-1][0] == "reply")
    api, _ = service(Script(steps))
    assert api.job(task.sender, task.subject, task.body)["thinking"] == []
