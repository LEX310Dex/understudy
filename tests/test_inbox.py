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
    assert "(link)" in text and "customer@harborlegal.example" in text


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
