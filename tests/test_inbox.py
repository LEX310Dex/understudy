"""site/build_inbox.py: the inbox section's data, built from n8n executions and redacted."""

import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "inbox"
B = runpy.run_path(str(ROOT / "site" / "build_inbox.py"))  # site/ is not a package


def test_the_graph_has_every_node_and_branch_of_the_inbox_workflow():
    g = B["graph"](json.loads((ROOT / "n8n" / "understudy-inbox.json").read_text(encoding="utf-8")))
    assert len(g["nodes"]) == 14
    assert {"from": "Safe to send?", "to": "Reply to the customer", "branch": "true"} in g["edges"]
    assert {"from": "Safe to send?", "to": "Hold it and tell me", "branch": "false"} in g["edges"]


def test_addresses_are_replaced_everywhere_including_message_bodies():
    row = {"sender": "Real.Person@gmail.com", "message": ["Hi real.person@gmail.com, see bob@corp.com"]}
    out = json.dumps(B["redact"](row, {"real.person@gmail.com": "customer@harborlegal.example"}))
    assert "gmail" not in out and "corp.com" not in out
    assert out.count("customer@harborlegal.example") == 2 and "someone@elsewhere.example" in out


def test_the_clean_check_catches_ids_and_secrets_but_not_dates():
    B["assert_clean"]('{"date": "2026-12-26T14:02:07Z", "amount": 280.0, "ref": "INV/2026/0142"}', ["k3y"])
    for bad in ('"x@gmail.com"', '"chat": 123456789', '"k": "k3y"'):
        with pytest.raises(ValueError):
            B["assert_clean"](bad, ["k3y"])


def test_steps_are_ordered_and_the_approval_wait_keeps_its_real_length():
    data = B["build"](FIXTURE)
    approval = next(r for r in data["runs"] if r["key"] == "approval")
    ts = [s["t"] for s in approval["steps"]]
    assert ts == sorted(ts)
    assert next(s for s in approval["steps"] if s["kind"] == "wait")["seconds"] > 60
    assert [s["title"] for s in approval["steps"] if s["kind"] == "tool"] == [
        "read_policy", "get_invoice", "request_approval", "reply"]


def test_fixture_output_is_marked_as_sample():
    assert B["build"](FIXTURE)["sample"] is True


def test_the_built_page_data_carries_no_private_value():
    text = json.dumps(B["build"](FIXTURE))
    B["assert_clean"](text, [])
    for private in ("gmail.com", "123456789", "webhook-waiting", "98765", "18f0a1b2", "a1b2c3d4e5f6"):
        assert private not in text
    assert "(link)" in text and "sender@customer.example" in text


def test_an_execution_from_a_different_job_is_refused(tmp_path):
    selection = json.loads((FIXTURE / "selection.json").read_text())
    selection["runs"][0]["job"] = "not-this-one"
    (tmp_path / "executions").mkdir()
    for f in (FIXTURE / "executions").iterdir():
        (tmp_path / "executions" / f.name).write_text(f.read_text())
    (tmp_path / "selection.json").write_text(json.dumps(selection))
    with pytest.raises(ValueError, match="not-this-one"):
        B["build"](tmp_path)


def test_fictional_demo_addresses_are_kept_and_real_ones_replaced():
    text = "named accounts@quillpub.example; sent from real.person@gmail.com and bob@corp.com"
    out = B["redact"](text, {"real.person@gmail.com": "customer@harborlegal.example"})
    assert out == ("named accounts@quillpub.example; sent from customer@harborlegal.example "
                   "and someone@elsewhere.example")


def test_a_run_note_from_the_selection_reaches_the_page_data(tmp_path):
    selection = json.loads((FIXTURE / "selection.json").read_text())
    selection["runs"][1]["note"] = "Both attempts leaked; both replies were held."
    (tmp_path / "executions").mkdir()
    for f in (FIXTURE / "executions").iterdir():
        (tmp_path / "executions" / f.name).write_text(f.read_text())
    (tmp_path / "selection.json").write_text(json.dumps(selection))
    runs = B["build"](tmp_path)["runs"]
    assert runs[1]["note"] == "Both attempts leaked; both replies were held." and runs[0]["note"] == ""


def test_the_reply_tool_is_not_shown_as_an_email_sent():
    status = next(r for r in B["build"](FIXTURE)["runs"] if r["key"] == "status")
    reply = next(s for s in status["steps"] if s["kind"] == "tool" and s["title"] == "reply")
    assert '"sent"' not in reply["detail"] and "record check" in reply["detail"]


def test_the_record_check_says_whether_it_passed():
    status = next(r for r in B["build"](FIXTURE)["runs"] if r["key"] == "status")
    check = next(s for s in status["steps"] if s["kind"] == "check")
    assert check["title"] == "Record check passed" and check["ok"] is True


def test_a_wait_that_n8n_timestamps_at_resume_still_shows_its_real_length(tmp_path):
    # n8n records the Wait node's start when it resumes: measure from the node before it
    (tmp_path / "executions").mkdir()
    for f in (FIXTURE / "executions").iterdir():
        run = json.loads(f.read_text())
        nodes = run["data"]["resultData"]["runData"]
        if "Wait for my decision" in nodes:
            nodes["Wait for my decision"][0]["startTime"] = nodes["Record the decision"][0]["startTime"]
            nodes["Wait for my decision"][0]["executionTime"] = 0
        (tmp_path / "executions" / f.name).write_text(json.dumps(run))
    (tmp_path / "selection.json").write_text((FIXTURE / "selection.json").read_text())
    approval = next(r for r in B["build"](tmp_path)["runs"] if r["key"] == "approval")
    wait = next(s for s in approval["steps"] if s["kind"] == "wait")
    assert 100 < wait["seconds"] < 120


def _status_steps(folder):
    return next(r for r in B["build"](folder)["runs"] if r["key"] == "status")["steps"]


def test_each_model_turn_gets_a_thinking_step_before_its_actions():
    steps = _status_steps(FIXTURE)
    kinds = [s["kind"] for s in steps if s["node"] == "Understudy handles it"]
    assert kinds[:5] == ["node", "think", "tool", "think", "tool"]
    thinks = [s for s in steps if s["kind"] == "think"]
    assert [round(s["seconds"], 2) for s in thinks] == [3.91, 2.14]
    assert "not kept" in thinks[0]["detail"]


def test_kept_reasoning_shows_as_an_excerpt_and_parallel_calls_share_one_turn(tmp_path):
    (tmp_path / "executions").mkdir()
    for f in (FIXTURE / "executions").iterdir():
        run = json.loads(f.read_text())
        api = run["data"]["resultData"]["runData"]["Understudy handles it"][0]["data"]["main"][0][0]["json"]
        if api["id"] == "a1b2c3d4e5f6":
            api["actions"].insert(1, {"tool": "read_policy", "args": {"topic": "privacy"},
                                      "result": {"policy": "x"}, "t": api["actions"][0]["t"]})
            api["thinking"] = [{"tools": ["get_order", "read_policy"], "text": "The customer asks about S1001. " * 30},
                               {"tools": ["reply"], "text": "It has not shipped."}]
        (tmp_path / "executions" / f.name).write_text(json.dumps(run))
    (tmp_path / "selection.json").write_text((FIXTURE / "selection.json").read_text())
    thinks = [s for s in _status_steps(tmp_path) if s["kind"] == "think"]
    assert len(thinks) == 2
    assert thinks[0]["detail"].startswith("The customer asks about S1001.") and len(thinks[0]["detail"]) <= 400
    assert thinks[1]["detail"] == "It has not shipped."
