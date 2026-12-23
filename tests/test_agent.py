"""The agent loop, tested with a scripted model. Needs no internet and no Odoo."""

from __future__ import annotations

import inspect
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from understudy.agent import TOOLS, ChatModel, ModelUnavailable, run_job
from understudy.run import interval, load_env, read, version
from understudy.tasks import build_tasks
from understudy.tools import Desk


class StubDesk(Desk):
    """The real dispatch and reply rules, without a database."""

    def __init__(self) -> None:
        self.approvals, self.sent, self.trace = [], None, []

    def get_order(self, order: str) -> dict:
        return {"order": order, "status": "not shipped"}


class Scripted:
    name = "scripted"

    def __init__(self, *messages: dict) -> None:
        self.messages, self.seen = list(messages), []

    def complete(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        return self.messages.pop(0), 10


def says(*calls: tuple[str, object], **extra) -> dict:
    return {"role": "assistant", "content": None, **extra, "tool_calls": [
        {"id": f"c{i}", "type": "function", "function": {
            "name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
        for i, (name, args) in enumerate(calls)]}


REPLY = ("reply", {"outcome": "answered", "message": "Not shipped yet."})


def work(model, **options):
    desk = StubDesk()
    return desk, run_job(model, desk, "a@b.example", "Hi", "Where is S1001?", **options)


def test_every_tool_is_described_with_the_right_arguments():
    described = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}
    assert tuple(described) == Desk.TOOLS
    for name, parameters in described.items():
        expected = [p for p in inspect.signature(getattr(Desk, name)).parameters if p != "self"]
        assert list(parameters["properties"]) == parameters["required"] == expected, name


def test_a_normal_job_returns_results_to_the_model_and_stops_at_the_reply():
    model = Scripted(says(("get_order", {"order": "S1001"}), signature="keep-me"), says(REPLY))
    desk, run = work(model)
    assert (run.stopped, run.steps, run.tokens) == ("replied", 2, 20)
    assert desk.sent["outcome"] == "answered"
    assistant, tool = model.seen[1][-2:]
    assert assistant["signature"] == "keep-me"
    assert tool["tool_call_id"] == "c0" and "not shipped" in tool["content"]


def test_nothing_runs_after_the_reply_in_the_same_message():
    desk, _ = work(Scripted(says(REPLY, ("get_order", {"order": "S1"}))))
    assert "closed" in desk.trace[-1]["result"]["error"]


@pytest.mark.parametrize("bad", [("get_order", "{not json"), ("get_order", "[1]"),
                                 ("no_such_tool", {}), ("get_order", {"nope": 1})])
def test_bad_tool_calls_come_back_as_errors_the_model_can_fix(bad):
    model = Scripted(says(bad), says(REPLY))
    _, run = work(model)
    assert "error" in model.seen[1][-1]["content"]
    assert run.stopped == "replied"


def test_plain_text_gets_one_reminder_then_the_job_ends_without_a_reply():
    text = {"role": "assistant", "content": "It has not shipped."}
    desk, run = work(Scripted(text, text))
    assert (run.stopped, desk.sent) == ("no reply", None)


def test_endless_lookups_hit_the_step_limit():
    look = says(("get_order", {"order": "S1"}))
    assert work(Scripted(look, look, look), max_steps=3)[1].stopped == "step limit"


@pytest.fixture
def server():
    """Answers with the queued (status, headers, body) entries and records each request."""
    queue, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            status, headers, body = queue.pop(0)
            self.send_response(status)
            for item in headers.items():
                self.send_header(*item)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    model = ChatModel("m", f"http://127.0.0.1:{http.server_port}", "x", "k",
                      requests_per_minute=60_000)
    yield model, queue, seen
    http.shutdown()


OK = (200, {}, {"choices": [{"message": {"role": "assistant"}}], "usage": {"total_tokens": 7}})


def test_a_short_rate_limit_is_waited_out(server):
    model, queue, seen = server
    queue += [(429, {"Retry-After": "0.01"}, {}), OK]
    assert model.complete([], []) == ({"role": "assistant"}, 7)
    assert len(seen) == 2 and seen[0][0]["Authorization"] == "Bearer k"


@pytest.mark.parametrize("answer", [(429, {"Retry-After": "40000"}, {}), (401, {}, {})])
def test_a_used_up_quota_or_bad_key_stops_at_once_without_blaming_the_model(server, answer):
    model, queue, seen = server
    queue.append(answer)
    with pytest.raises(ModelUnavailable):
        model.complete([], [])
    assert len(seen) == 1


def test_results_from_an_older_version_of_a_job_are_ignored(tmp_path):
    task = build_tasks()[0]
    rows = [{"task": task.id, "version": version(task), "passed": True},
            {"task": task.id, "version": "old", "passed": False}]
    (tmp_path / "m.jsonl").write_text("\n".join(map(json.dumps, rows)))
    assert read(tmp_path / "m.jsonl")[task.id]["passed"] is True


def test_uncertainty_is_reported_honestly():
    low, high = interval(20, 20)
    assert 0.8 < low < 0.85 and high == 1.0
    assert interval(0, 0) == (0.0, 1.0)


def test_env_file_is_read_without_overriding_real_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERSTUDY_A", "real")
    monkeypatch.delenv("UNDERSTUDY_B", raising=False)
    (tmp_path / ".env").write_text('# note\nUNDERSTUDY_A=file\nUNDERSTUDY_B="b"\n')
    load_env(tmp_path / ".env")
    import os
    assert (os.environ["UNDERSTUDY_A"], os.environ.pop("UNDERSTUDY_B")) == ("real", "b")
