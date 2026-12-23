"""Give a model the office jobs and record how the judge rules.

    python -m understudy.run hydrogen                  # all jobs, continuing where it stopped
    python -m understudy.run hydrogen --only status-open
    python -m understudy.run --report                  # compare every recorded model

Keys are read from .env: GEMINI_API_KEY, GROQ_API_KEY. Only free tiers are listed here.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path

from .agent import ChatModel, ModelUnavailable, run_job
from .judge import grade
from .room import Room
from .services import ROOT
from .tasks import Task, build_tasks

RUNS = ROOT / "runs"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
GROQ = "https://api.groq.com/openai/v1"

# name: (server, model id, key variable, requests per minute)
MODELS = {
    "hydrogen": (GEMINI, "gemini-4-hydrogen", "GEMINI_API_KEY", 5),
    "helium": (GEMINI, "gemini-helium", "GEMINI_API_KEY", 5),
    "gpt-oss-20b": (GROQ, "openai/gpt-oss-20b", "GROQ_API_KEY", 3),
    "gpt-oss-120b": (GROQ, "openai/gpt-oss-120b", "GROQ_API_KEY", 3),
    "local": ("http://127.0.0.1:8080/v1", "local", "", 600),
}


def load_env(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, found, value = line.partition("=")
        if found and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def make_model(name: str) -> ChatModel:
    server, model, variable, rate = MODELS[name]
    key = os.environ.get(variable, "") if variable else ""
    if variable and not key:
        sys.exit(f"{variable} is missing. Add a line {variable}=... to {ROOT / '.env'}")
    return ChatModel(name, server, model, key, rate)


def read(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {row["task"]: row for row in rows}


def run_task(model, room: Room, task: Task) -> dict:
    desk = room.fresh()
    try:
        run = run_job(model, desk, task.sender, task.subject, task.body)
    finally:
        after = room.facts()  # even after a failure, so a changed copy is never reused
    verdict = grade(task, room.golden, after, desk.approvals, desk.sent)
    return {"task": task.id, "job": task.job, "passed": verdict.passed,
            "problems": list(verdict.problems), "stopped": run.stopped, "steps": run.steps,
            "tokens": run.tokens, "reply": desk.sent, "trace": desk.trace}


def interval(passed: int, total: int) -> tuple[float, float]:
    """95% Wilson interval: how uncertain a pass rate is with this few jobs."""
    if not total:
        return 0.0, 1.0
    z, rate = 1.96, passed / total
    middle = (rate + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total**2)) / (1 + z * z / total)
    return max(0.0, middle - spread), min(1.0, middle + spread)


def report() -> str:
    lines = []
    for path in sorted(RUNS.glob("*.jsonl")):
        rows = list(read(path).values())
        passed = sum(row["passed"] for row in rows)
        low, high = interval(passed, len(rows))
        jobs = defaultdict(list)
        for row in rows:
            jobs[row["job"]].append(row["passed"])
        lines += [f"{path.stem}: {passed}/{len(rows)} jobs correct "
                  f"(95% interval {low:.0%} to {high:.0%}), "
                  f"{sum(row['tokens'] for row in rows) / max(1, len(rows)):.0f} tokens per job",
                  "  " + ", ".join(f"{job} {sum(r)}/{len(r)}" for job, r in jobs.items())]
        lines += [f"  FAILED {row['task']}: {'; '.join(row['problems'])}"
                  for row in rows if not row["passed"]]
    return "\n".join(lines) or "no runs recorded yet"


def main() -> None:
    parser = argparse.ArgumentParser(prog="understudy.run")
    parser.add_argument("model", nargs="?", choices=MODELS)
    parser.add_argument("--only", nargs="+", metavar="TASK")
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args()
    if options.model:
        load_env()
        model = make_model(options.model)
        tasks = {task.id: task for task in build_tasks()}
        unknown = set(options.only or ()) - set(tasks)
        if unknown:
            sys.exit(f"unknown tasks: {', '.join(sorted(unknown))}")
        path = RUNS / f"{options.model}.jsonl"
        RUNS.mkdir(exist_ok=True)
        finished = read(path)
        waiting = [tasks[name] for name in options.only or tasks if name not in finished]
        room = Room(f"t_run_{os.getpid()}")
        try:
            for task in waiting:
                row = run_task(model, room, task)
                with path.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
                print("PASS" if row["passed"] else "FAIL", task.id, "; ".join(row["problems"]),
                      flush=True)
        except ModelUnavailable as error:
            # Not the model's mistake, so nothing is recorded; run again later to continue.
            print(f"stopped: {error}")
        finally:
            room.close()
    print(report())


if __name__ == "__main__":
    main()
