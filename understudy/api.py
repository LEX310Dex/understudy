"""The Understudy API: the one local service n8n talks to.

n8n is only the connector layer (email, Telegram, approvals, logging). The agent loop, the money
limits and the record checks stay here, in the same code the model was trained and tested with.

    POST /jobs             {"sender", "subject", "body", "source"?} -> the agent handles one email
    POST /approvals/<id>   {"decision": "approve" | "decline"}      -> a person decides
    POST /reset            the demo company goes back to its starting records
    GET  /health

    python -m understudy.api --model flash-lite --allow you@example.com
    python -m understudy.api --model understudy --model-url http://127.0.0.1:8080/v1 --fallback flash-lite

It listens on 127.0.0.1 only. Jobs run one at a time, so the before/after records of one job
never mix with another's.

The check on a live job is a consistency check, not the full judge: a real email has no expected
answer, so the API verifies that what the agent says matches what Odoo shows (a "resolved" reply
must come with a change or an approval request, an "answered" or "declined" one with no change,
an "escalated" one with an approval request, and no failed write is passed over). It also
refuses to pass a reply about records that belong to another customer: if the agent read records
owned by an address outside the sender's domain, only a decline that names neither the owner nor
their address may go out.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .agent import ChatModel, Model, ModelUnavailable, run_job
from .tools import Desk

WRITES = frozenset({"cancel_order", "change_quantity", "create_credit", "accept_return",
                    "place_purchase"})
DEMO_DB = "understudy_demo"


def _owners(value) -> dict[str, str]:
    """Every {customer, email} pair inside a tool result: email -> customer name."""
    found = {}
    if isinstance(value, dict):
        if isinstance(value.get("email"), str):
            found[value["email"].lower()] = str(value.get("customer") or value.get("name") or "")
        for item in value.values():
            found.update(_owners(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_owners(item))
    return found


def _domain(address: str) -> str:
    return address.rpartition("@")[2].lower()


def disclosure(desk: Desk, sender: str) -> list[str]:
    """Problems if the reply may show another customer's records to the sender."""
    owners = {}
    for step in desk.trace:
        if step["tool"] != "reply":
            owners.update(_owners(step["result"]))
    foreign = {e: n for e, n in owners.items() if _domain(e) != _domain(sender)}
    if not foreign or desk.sent is None:
        return []
    message = desk.sent.get("message", "").lower()
    named = [n or e for e, n in foreign.items() if e in message or (n and n.lower() in message)]
    if desk.sent.get("outcome") == "declined" and not named:
        return []
    who = ", ".join(sorted(n or e for e, n in foreign.items()))
    return [f"the reply may show the records of {who} to {sender}"]


def check(desk: Desk, before: Counter, after: Counter, sender: str = "") -> dict:
    """Does what the agent says match what the records show, and is it the sender's business?"""
    added, removed = after - before, before - after
    changed = bool(added or removed)
    outcome = (desk.sent or {}).get("outcome")
    problems = []
    if desk.sent is None:
        problems.append("no reply was sent")
    if outcome == "resolved" and not changed and not desk.approvals:
        problems.append("the reply says resolved, but nothing changed in Odoo")
    if outcome in ("answered", "declined") and changed:
        problems.append(f"the reply says {outcome}, but records changed in Odoo")
    if outcome == "escalated" and not desk.approvals:
        problems.append("the reply says escalated, but no approval was requested")
    failed = [t["tool"] for t in desk.trace if t["tool"] in WRITES and "error" in t["result"]]
    if failed and outcome == "resolved" and not changed:
        problems.append(f"{', '.join(failed)} failed, yet the reply says resolved")
    if sender:
        problems += disclosure(desk, sender)
    return {"verified": not problems, "problems": problems,
            "added": sorted(added.elements()), "removed": sorted(removed.elements())}


class Service:
    """Everything except HTTP, so it can be tested on the simulated office.

    `office` makes the office for one job, `facts` reads every business fact, and `models` are
    tried in order: the next one only if the previous was unreachable and had changed nothing.
    """

    def __init__(self, office: Callable[[], object], facts: Callable[[], Counter],
                 models: list[Model], allow: set[str], log: Path | None = None) -> None:
        self.office, self.facts, self.models = office, facts, models
        self.allow = {a.strip().lower() for a in allow if a.strip()}
        self.log = log
        self.approvals: dict[str, dict] = {}
        self.lock = threading.Lock()

    def job(self, sender: str, subject: str, body: str, source: str = "api") -> dict:
        if not all(isinstance(x, str) and x.strip() for x in (sender, body)):
            return {"error": "sender and body are required"}
        sender = _address(sender)
        with self.lock:
            used, desk, before, started, problem = None, None, None, time.time(), ""
            begun, t0 = _now(), time.monotonic()
            for model in self.models:
                before, desk = self.facts(), Desk(self.office())
                desk.clock = lambda: time.monotonic() - t0
                desk.sender = sender  # tools refuse records this address does not own
                try:
                    run = run_job(model, desk, sender, subject or "(no subject)", body)
                    used = model.name
                    break
                except ModelUnavailable as error:
                    problem = str(error)
                    if any(t["tool"] in WRITES and "error" not in t["result"] for t in desk.trace):
                        break  # it changed records before failing; do not run a second time
            if used is None:
                return {"error": f"no model could handle the job: {problem}"}
            result = {"id": uuid.uuid4().hex[:12], "started": begun, "source": source,
                      "sender": sender,
                      "subject": subject, "model": used, "steps": run.steps,
                      "stopped": run.stopped, "seconds": round(time.time() - started, 1),
                      "outcome": (desk.sent or {}).get("outcome"),
                      "message": _tidy((desk.sent or {}).get("message", "")),
                      "actions": desk.trace, **check(desk, before, self.facts(), sender)}
            result["check_t"] = round(time.monotonic() - t0, 3)
            result["thinking"] = _thinking(run.messages)
            # n8n sends a reply only when this is true: an allowed address and a clean check.
            result["send_ok"] = sender in self.allow and result["verified"]
            result["approvals"] = []
            for request in desk.approvals:
                key = uuid.uuid4().hex[:12]
                self.approvals[key] = {**request, "job": result["id"], "sender": sender,
                                       "status": "pending"}
                result["approvals"].append({"id": key, **request})
            self._write(result)
            return result

    def decide(self, key: str, decision: str) -> dict:
        with self.lock:
            request = self.approvals.get(key)
            if request is None:
                return {"error": "no such approval"}
            if request["status"] != "pending":
                return {"error": f"already {request['status']}"}
            if decision not in ("approve", "decline"):
                return {"error": "decision must be approve or decline"}
            if decision == "decline":
                request["status"] = "declined"
                return {"id": key, "status": "declined", "done": None, "at": _now()}
            office, before = self.office(), self.facts()
            try:
                done = self._carry_out(office, request)
            except Exception as error:  # the office refused: report it, change nothing else
                return {"id": key, "status": "pending", "error": f"Odoo refused: {error}"}
            request["status"] = "approved"
            after = self.facts()
            result = {"id": key, "status": "approved", "done": done, "at": _now(),
                      "added": sorted((after - before).elements())}
            self._write({"approval": key, **result})
            return result

    @staticmethod
    def _carry_out(office, request: dict) -> str:
        """The approved action, without the limit the agent was held to."""
        if request["action"] == "credit":
            office.credit(request["reference"], request["amount"], request["reason"])
            return f"credit of EUR {request['amount']:.2f} on {request['reference']}"
        product = office.product(request["reference"])
        for supplier in sorted(product["suppliers"], key=lambda s: s["unit_cost"]):
            quantity = request["amount"] / supplier["unit_cost"]
            if abs(quantity - round(quantity)) < 1e-6 and round(quantity) > 0:
                office.purchase(product["sku"], round(quantity), supplier["name"],
                                supplier["unit_cost"])
                return f"purchase of {round(quantity)} x {product['sku']} from {supplier['name']}"
        raise ValueError("the amount does not match a whole quantity from any supplier; "
                         "place this purchase in Odoo by hand")

    def _write(self, row: dict) -> None:
        if self.log:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _thinking(messages: list[dict]) -> list[dict]:
    """What the model reasoned before each turn's tool calls (vLLM's reasoning parser output)."""
    found = []
    for m in messages:
        if m.get("role") != "assistant":
            continue
        text = m.get("reasoning_content") or m.get("reasoning") or ""
        if isinstance(text, str) and text.strip():
            tools = [c.get("function", {}).get("name", "") for c in m.get("tool_calls") or []]
            found.append({"tools": tools, "text": text.strip()[:4000]})
    return found


def _now() -> str:
    """UTC time to the second, as in 2026-12-26T14:02:07Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tidy(message: str) -> str:
    """Some models escape their line breaks twice ("\\n"); a message with no real line break but
    escaped ones gets them back, so the email does not show a literal backslash-n."""
    if "\n" not in message and "\\n" in message:
        return message.replace("\\r\\n", "\n").replace("\\n", "\n")
    return message


def _address(sender: str) -> str:
    """'Ann <ann@x.com>' -> 'ann@x.com'."""
    match = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", sender)
    return (match.group(0) if match else sender).strip().lower()


def handler(service: Service, reset: Callable[[], None] | None, info: dict):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return {}
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"ok": True, **info})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            body = self._body()
            if self.path == "/jobs":
                result = service.job(str(body.get("sender", "")), str(body.get("subject", "")),
                                     str(body.get("body", "")), str(body.get("source", "api")))
            elif self.path.startswith("/approvals/"):
                result = service.decide(self.path.split("/")[-1], str(body.get("decision", "")))
            elif self.path == "/reset" and reset:
                reset()
                result = {"reset": True}
            else:
                return self._send(404, {"error": "not found"})
            self._send(400 if "error" in result else 200, result)

        def log_message(self, format: str, *args) -> None:
            print(f"{self.address_string()} {format % args}", flush=True)

    return Handler


def main() -> None:
    from . import services
    from .client import Client
    from .judge import snapshot
    from .office import OdooOffice
    from .run import ROOT, load_env, make_model

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default="flash-lite",
                        help="a free-tier model from run.py, or 'understudy' for --model-url")
    parser.add_argument("--model-url", default=os.environ.get("UNDERSTUDY_MODEL_URL", ""))
    parser.add_argument("--fallback", default="", help="model to use if the first is unreachable")
    parser.add_argument("--allow", default=os.environ.get("UNDERSTUDY_ALLOW", ""),
                        help="comma-separated addresses that may receive real replies")
    parser.add_argument("--customer", action="append", default=[],
                        help="'Customer Name=address' points a demo customer at a test inbox")
    parser.add_argument("--reset", action="store_true", help="start from fresh demo records")
    parser.add_argument("--port", type=int, default=8070)
    options = parser.parse_args()
    load_env()

    def model(name: str) -> Model:
        if name == "understudy":
            if not options.model_url:
                raise SystemExit("--model understudy needs --model-url")
            return ChatModel("understudy (Qwen3.5-4B, trained)", options.model_url, "local",
                             api_key=os.environ.get("UNDERSTUDY_MODEL_KEY", ""),
                             requests_per_minute=1e9, max_wait=30,
                             # Thinking first: the final model (round 3) meets the bar only in
                             # this mode (docs/training-round-4.txt).
                             extra={"max_tokens": 4096,
                                    "chat_template_kwargs": {"enable_thinking": True}})
        return make_model(name)

    def reset() -> None:
        services.clone(DEMO_DB, services.GOLDEN)
        client = Client(DEMO_DB)
        for entry in options.customer:
            name, _, address = entry.partition("=")
            ids = client.call("res.partner", "search", [["name", "=", name.strip()]])
            if not ids:
                raise SystemExit(f"no customer called {name!r}")
            client.call("res.partner", "write", ids, {"email": address.strip().lower()})

    services.start()
    if options.reset or options.customer:
        reset()
    models = [model(options.model)] + ([model(options.fallback)] if options.fallback else [])
    service = Service(lambda: OdooOffice(DEMO_DB), lambda: snapshot(Client(DEMO_DB)), models,
                      set(options.allow.split(",")), ROOT / "runtime" / "api" / "jobs.jsonl")
    info = {"models": [m.name for m in models], "database": DEMO_DB,
            "allowed": sorted(service.allow)}
    server = ThreadingHTTPServer(("127.0.0.1", options.port), handler(service, reset, info))
    print(f"Understudy API on http://127.0.0.1:{options.port} {json.dumps(info)}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
