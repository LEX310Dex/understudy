"""Write site/inbox.js: three recorded end-to-end runs for the "In the inbox" section.

Each run is one n8n execution of the inbox workflow (Gmail -> n8n -> Understudy API -> Odoo ->
reply or Telegram approval). The node "Understudy handles it" returns the API's full result,
with the time of every tool call, so one execution holds the whole story. Only a fixed list of
fields is copied, every address is replaced, links are dropped, and the result is checked for
anything private before it is written.

    python site/build_inbox.py                                 # from runtime/inbox/ (local only)
    python site/build_inbox.py --fixture tests/fixtures/inbox  # sample data, for development
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "n8n" / "understudy-inbox.json"
RUNTIME = ROOT / "runtime" / "inbox"
OUT = Path(__file__).resolve().parent / "inbox.js"

# one stand-in for the sender: in the recording one real address played several demo customers
CUSTOMER = "sender@customer.example"
OFFICE = "office@understudy.example"
STRANGER = "someone@elsewhere.example"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LINK = re.compile(r"https?://\S+")
ISO = re.compile(r"\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d)?(?:\.\d+)?Z?)?")

API_NODE = "Understudy handles it"


def graph(workflow: dict) -> dict:
    """Nodes at their n8n positions, and every connection with its branch (if nodes)."""
    kinds = {n["name"]: n["type"].rsplit(".", 1)[-1] for n in workflow["nodes"]}
    nodes = [{"name": n["name"], "kind": kinds[n["name"]],
              "x": n["position"][0], "y": n["position"][1]} for n in workflow["nodes"]]
    edges = []
    for source, outputs in workflow["connections"].items():
        for index, targets in enumerate(outputs.get("main", [])):
            branch = None
            if kinds.get(source) == "if":
                branch = "true" if index == 0 else "false"
            for target in targets or []:
                edges.append({"from": source, "to": target["node"], "branch": branch})
    return {"nodes": nodes, "edges": edges}


def _swap(address: str, known: dict[str, str]) -> str:
    low = address.lower()
    if low in known:
        return known[low]
    # the demo company's own addresses (customer@name.example) are fictional: keep them
    return address if low.endswith(".example") else STRANGER


def redact(value, names: dict[str, str]):
    """Real addresses in every string: known ones to their stand-in, any other to a stranger's."""
    known = {k.lower(): v for k, v in names.items()}
    if isinstance(value, str):
        return EMAIL.sub(lambda m: _swap(m.group(0), known), value)
    if isinstance(value, list):
        return [redact(v, names) for v in value]
    if isinstance(value, dict):
        return {k: redact(v, names) for k, v in value.items()}
    return value


def assert_clean(text: str, secrets: list[str]) -> None:
    """Refuse page data that holds a real mailbox, an id-like number, or a secret."""
    if "@gmail." in text.lower():
        raise ValueError("a gmail address is left in the page data")
    digits = re.search(r"\d{8,}", ISO.sub("", text))
    if digits:
        raise ValueError(f"an id-like number is left in the page data: {digits.group(0)[:4]}...")
    for secret in secrets:
        if secret and secret in text:
            raise ValueError("a value from .env is in the page data")


def _items(runs: dict, name: str) -> list[dict]:
    first = runs[name][0]
    main = (first.get("data") or {}).get("main") or [[]]
    return [i["json"] for output in main for i in (output or [])]


def _json(runs: dict, name: str) -> dict:
    items = _items(runs, name)
    return items[0] if items else {}


def _short(value, limit: int = 180) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _plain(text: str) -> str:
    return LINK.sub("(link)", text or "")


def _iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _follow_up(workflow: dict, done: str) -> str:
    node = next(n for n in workflow["nodes"] if n["name"] == "Follow up by email")
    template = node["parameters"]["message"].lstrip("=")
    return template.replace("{{ $json.done }}", done)


def _turns(api: dict) -> list[tuple[dict | None, list[dict]]]:
    """The API's actions grouped by the model turn that made them, with that turn's reasoning.

    With reasoning logged, each turn names its tools; without it, calls made at the same moment
    count as one turn.
    """
    actions, thinking = list(api.get("actions", [])), api.get("thinking") or []
    turns: list[tuple[dict | None, list[dict]]] = []
    if thinking:
        for turn in thinking:
            count = max(1, len(turn.get("tools") or []))
            taken, actions = actions[:count], actions[count:]
            if taken:
                turns.append((turn, taken))
        if actions:
            turns.append((None, actions))
        return turns
    for action in actions:
        if turns and action.get("t") == turns[-1][1][0].get("t"):
            turns[-1][1].append(action)
        else:
            turns.append((None, [action]))
    return turns


def run_steps(execution: dict, workflow: dict) -> tuple[list[dict], dict, float]:
    """The run as timed steps (seconds from the email's arrival), plus the API result."""
    runs = execution["data"]["resultData"]["runData"]
    t0 = min(r[0]["startTime"] for r in runs.values())
    at = lambda name: (runs[name][0]["startTime"] - t0) / 1000  # noqa: E731
    took = lambda name: runs[name][0].get("executionTime", 0) / 1000  # noqa: E731
    api = _json(runs, API_NODE)
    email = _json(runs, "Read the email")
    steps = []

    def add(t, node, kind, title, detail="", seconds=0.0, **extra):
        steps.append({"t": round(t, 3), "node": node, "kind": kind, "title": title,
                      "detail": _plain(detail), "seconds": round(seconds, 3), **extra})

    for name in sorted(runs, key=at):
        if name == "New email":
            add(at(name), name, "node", "Email received",
                f"{email.get('subject', '')}\n\n{email.get('body', '')}".strip(), took(name))
        elif name == "Read the email":
            add(at(name), name, "node", "Read the email", "sender, subject and text", took(name))
        elif name == API_NODE:
            add(at(name), name, "node", "Sent to the Understudy API",
                f"{api.get('model', '')}, {api.get('steps', 0)} steps", took(name))
            last = 0.0  # seconds into the API call when the previous turn's actions ended
            for turn, actions in _turns(api):
                start = actions[0].get("t", last)
                if start - last >= 1.5:  # the model reasoned before this turn's actions
                    text = (turn or {}).get("text", "")
                    add(at(name) + last, name, "think", "Thinking",
                        _short(" ".join(text.split()), 400) if text
                        else "The model's reasoning was not kept for this run.", start - last)
                for action in actions:
                    # the reply tool hands the reply to the API; whether it is sent is decided later
                    result = ("handed to the record check" if action["tool"] == "reply"
                              else _short(action.get("result")))
                    detail = _short(action.get("args", {}), 140) + "\n→ " + result
                    add(at(name) + action.get("t", 0.0), name, "tool", action["tool"], detail)
                last = max(a.get("t", last) for a in actions)
            check = ("Nothing wrong: the records and the reply agree."
                     if api.get("verified") else "; ".join(api.get("problems", [])))
            changed = ", ".join(api.get("added", []))
            ok = bool(api.get("verified"))
            add(at(name) + api.get("check_t", took(name)), name, "check",
                "Record check passed" if ok else "Record check failed",
                check + (f"\nRecorded: {changed}" if changed else "\nNothing changed in Odoo."), ok=ok)
        elif name == "Safe to send?":
            add(at(name), name, "node", "Safe to send?",
                "yes: allowed address, clean check" if api.get("send_ok") else "no: held")
        elif name == "Needs approval?":
            count = len(api.get("approvals", []))
            add(at(name), name, "node", "Needs approval?",
                f"yes: {count} request" if count else "no")
        elif name == "Reply to the customer":
            add(at(name), name, "send", "Reply sent by email", api.get("message", ""), took(name))
        elif name == "Hold it and tell me":
            add(at(name), name, "send", "Held; draft sent to Telegram",
                _json(runs, name).get("result", {}).get("text", ""), took(name))
        elif name == "One per approval":
            add(at(name), name, "node", "One per approval", "1 item", took(name))
        elif name == "Ask me on Telegram":
            add(at(name), name, "send", "Approval asked on Telegram",
                _json(runs, name).get("result", {}).get("text", ""), took(name))
        elif name == "Wait for my decision":
            # n8n timestamps a Wait node when it resumes: the wait runs from the end of the node
            # before it to the start of the node after it
            feeds = [src for src, outs in workflow["connections"].items()
                     for targets in outs.get("main", []) for tgt in (targets or [])
                     if tgt["node"] == name and src in runs]
            start = max((at(n) + took(n) for n in feeds), default=at(name))
            leads = [tgt["node"] for targets in workflow["connections"].get(name, {}).get("main", [])
                     for tgt in (targets or []) if tgt["node"] in runs]
            end = min((at(n) for n in leads), default=at(name) + took(name))
            decision = _json(runs, name).get("query", {}).get("decision", "")
            add(min(start, at(name)), name, "wait", "Waiting for a person",
                f"opened: {decision}" if decision else "", max(0.0, end - start))
        elif name == "Record the decision":
            d = _json(runs, name)
            detail = (f"{d.get('status', '')}: {d.get('done') or 'nothing changed'}"
                      + (f"\nRecorded: {', '.join(d['added'])}" if d.get("added") else ""))
            add(at(name), name, "node", "Decision carried out in Odoo", detail, took(name))
        elif name == "Tell me what happened":
            add(at(name), name, "send", "Result sent to Telegram",
                _json(runs, name).get("result", {}).get("text", ""), took(name))
        elif name == "Approved and allowed?":
            add(at(name), name, "node", "Approved and allowed?",
                "yes" if _items(runs, name) else "no")
        elif name == "Follow up by email":
            done = _json(runs, "Record the decision").get("done", "")
            add(at(name), name, "send", "Follow-up sent by email", _follow_up(workflow, done),
                took(name))
        else:
            add(at(name), name, "node", name, "", took(name))
    steps.sort(key=lambda s: s["t"])  # stable: equal times keep execution order
    return steps, api, t0


def build(folder: Path, workflow_path: Path = WORKFLOW) -> dict:
    folder = Path(folder)
    selection = json.loads((folder / "selection.json").read_text(encoding="utf-8"))
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    names = {selection["customer"]: CUSTOMER, selection["office"]: OFFICE}
    runs = []
    for chosen in selection["runs"]:
        execution = json.loads((folder / chosen["execution"]).read_text(encoding="utf-8"))
        steps, api, t0 = run_steps(execution, workflow)
        if api.get("id") != chosen["job"]:
            raise ValueError(f"{chosen['execution']} is not job {chosen['job']} "
                             f"(it is {api.get('id')})")
        path = []
        for step in steps:
            if not path or path[-1] != step["node"]:
                path.append(step["node"])
        runs.append({"key": chosen["key"], "label": chosen["label"], "date": _iso(t0),
                     "model": api.get("model", ""), "outcome": api.get("outcome", ""),
                     "path": path, "steps": steps, "attempts": chosen.get("attempts", 1),
                     "note": chosen.get("note", "")})
    sample = folder.resolve() != RUNTIME.resolve()
    return redact({"graph": graph(workflow), "runs": runs, "sample": sample}, names)


def _secrets() -> list[str]:
    env = ROOT / ".env"
    if not env.exists():
        return []
    values = []
    for line in env.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#") and len(value.strip()) >= 6:
            values.append(value.strip().strip('"').strip("'"))
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fixture", type=Path, help="build from sample data instead")
    options = parser.parse_args()
    data = build(options.fixture or RUNTIME)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert_clean(text, _secrets())
    OUT.write_text("/* Written by site/build_inbox.py. */\nwindow.UNDERSTUDY_INBOX = "
                   + text + ";\n", encoding="utf-8")
    print(f"wrote {OUT.name}: {len(data['runs'])} runs, {len(text) // 1024} KB"
          + (", SAMPLE DATA" if data["sample"] else ""))
    for run in data["runs"]:
        print(f"  {run['key']}: {run['outcome']}, {len(run['steps'])} steps, "
              f"attempts {run['attempts']}, {run['model']}")


if __name__ == "__main__":
    main()
