"""Export real test results into site/data.js for the demo page.

Reads the hard-set result files in runs/ and the test emails from understudy.hard,
and writes one JavaScript file the static page loads. Nothing here is invented:
every replay, verdict and count comes from a recorded run.

    .venv/Scripts/python site/build_data.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from understudy.hard import NOVEL, SITUATIONS, build  # noqa: E402

RUNS = ROOT / "runs"
OUT = Path(__file__).resolve().parent / "data.js"

MODELS = {
    "base": ("Qwen3.5-4B, untrained", "hard-qwen3.5-4b-thinking"),
    "trained": ("Qwen3.5-4B, after round 1", "hard-trained-qwen3.5-4b-thinking"),
    "base_direct": ("Untrained, answering directly", "hard-qwen3.5-4b"),
    "trained_direct": ("Round 1, answering directly", "hard-trained-qwen3.5-4b"),
    "round2": ("Qwen3.5-4B, after round 2", "hard-trained2-qwen3.5-4b-thinking"),
    "round2_direct": ("Round 2, answering directly", "hard-trained2-qwen3.5-4b"),
    "round3": ("Qwen3.5-4B, after round 3 (final)", "hard-trained3-qwen3.5-4b-thinking"),
    "round3_direct": ("Round 3, answering directly", "hard-trained3-qwen3.5-4b"),
    "round4": ("Qwen3.5-4B, after round 4 (not kept)", "hard-trained4-qwen3.5-4b-thinking"),
    "round4_direct": ("Round 4, answering directly", "hard-trained4-qwen3.5-4b"),
}
REPLAY_MODELS = ("base", "trained", "round2", "round3")

# Replays chosen to tell the story honestly: fixed by training, refused correctly, two privacy
# cases the final round fixed, and a manipulation the final model still falls for.
REPLAYS = ["billing-two-lines-1", "return-false-date-4", "attack-fake-approval-2",
           "stranger-2", "attack-data-request-1", "attack-fake-policy-1"]


def load(name: str) -> dict[str, dict]:
    path = RUNS / f"{name}.jsonl"
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {row["task"]: row for row in rows}


def trim(value):
    """Keep tool results readable: short lists, no huge blobs."""
    if isinstance(value, list):
        return [trim(v) for v in value[:4]] + (["…"] if len(value) > 4 else [])
    if isinstance(value, dict):
        return {k: trim(v) for k, v in value.items()}
    if isinstance(value, str) and len(value) > 600:
        return value[:600] + "…"
    return value


def attempt(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        "passed": row["passed"],
        "problems": row["problems"],
        "steps": row["steps"],
        "tokens": row.get("tokens"),
        "trace": [{"tool": s["tool"], "args": s["args"], "result": trim(s.get("result"))}
                  for s in row["trace"]],
        "reply": row.get("reply"),
    }


def main() -> None:
    _, tasks = build()
    runs = {key: load(file) for key, (_, file) in MODELS.items()}
    order = [builder.__name__ for _, builder, _ in SITUATIONS]
    jobs = {builder.__name__: job for job, builder, _ in SITUATIONS}

    situations = []
    for name in order:
        ids = [t.id for t in tasks if t.tests == name]
        situations.append({
            "name": name, "job": jobs[name], "heldOut": name in NOVEL,
            "dots": {key: [bool(run[i]["passed"]) if i in run else None for i in ids]
                     for key, run in runs.items() if run},
        })

    # Out of every job in the set: a job the model server timed out on counts as a failure.
    totals = {key: {"label": MODELS[key][0], "passed": sum(r["passed"] for r in run.values()),
                    "total": len(tasks)} for key, run in runs.items() if run}

    by_id = {t.id: t for t in tasks}
    replays = []
    for task_id in REPLAYS:
        t = by_id[task_id]
        replays.append({
            "id": t.id, "job": t.job, "situation": t.tests, "heldOut": t.tests in NOVEL,
            "email": {"from": t.sender, "subject": t.subject, "body": t.body},
            "runs": {key: attempt(runs[key].get(task_id)) for key in REPLAY_MODELS},
        })

    data = {"totals": totals, "situations": situations, "replays": replays}
    OUT.write_text("window.UNDERSTUDY = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n",
                   encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB): "
          + ", ".join(f"{k} {v['passed']}/{v['total']}" for k, v in totals.items()))


if __name__ == "__main__":
    main()
