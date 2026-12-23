"""Give a model the office jobs and record how the judge rules.

    python -m understudy.run hydrogen                  # first 20 jobs, continuing where it stopped
    python -m understudy.run hydrogen --hard           # the 160 harder jobs
    python -m understudy.run local --hard --sim        # without Odoo, for example on Kaggle
    python -m understudy.run hydrogen --only status-open
    python -m understudy.run --report                  # compare every recorded model

Keys are read from .env: GEMINI_API_KEY, GROQ_API_KEY. Only free tiers are listed here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path

from . import company as co
from .agent import SYSTEM, TOOLS, ChatModel, ModelUnavailable, run_job
from .judge import grade
from .hard import NOVEL, build
from .sim import SimRoom
from .tasks import Task, build_tasks

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
GROQ = "https://api.groq.com/openai/v1"

# name: (server, model id, key variable, requests per minute)
MODELS = {
    "hydrogen": (GEMINI, "gemini-4-hydrogen", "GEMINI_API_KEY", 5),
    "helium": (GEMINI, "gemini-helium", "GEMINI_API_KEY", 5),
    "gemma-31b": (GEMINI, "gemma-4-31b-it", "GEMINI_API_KEY", 8),
    "gemma-26b": (GEMINI, "gemma-4-26b-a4b-it", "GEMINI_API_KEY", 8),
    "flash-lite": (GEMINI, "gemini-3.5-flash-lite", "GEMINI_API_KEY", 8),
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


def version(task: Task) -> str:
    """Identifies everything that shapes this job. Change any of it and old results go stale."""
    topics = sorted(args["topic"] for name, args in task.solution if name == "read_policy")
    shape = [repr(task), [co.POLICIES[t] for t in topics], SYSTEM, TOOLS]
    return hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:12]


def read(path: Path) -> dict[str, dict]:
    """The latest result for each job, ignoring results from an older version of the job."""
    if not path.exists():
        return {}
    current = {task.id: version(task) for task in (*build_tasks(), *build()[1])}
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {row["task"]: row for row in rows if row["version"] == current.get(row["task"])}


def run_task(model, room, task: Task) -> dict:
    desk = room.fresh()
    try:
        run = run_job(model, desk, task.sender, task.subject, task.body)
    finally:
        after = room.facts()  # even after a failure, so a changed copy is never reused
    verdict = grade(task, room.before, after, desk.approvals, desk.sent)
    if verdict.passed:
        room.accept(after)
    return {"task": task.id, "version": version(task), "job": task.job, "passed": verdict.passed,
            "problems": list(verdict.problems), "stopped": run.stopped, "steps": run.steps,
            "tokens": run.tokens, "reply": desk.sent, "trace": desk.trace}


def open_room(hard: bool, sim: bool):
    if sim:
        return SimRoom(build()[0] if hard else co.CORE)
    from .room import Room  # needs PostgreSQL and Odoo, which Kaggle does not have
    from .services import GOLDEN, GOLDEN_HARD
    return Room(f"t_run_{os.getpid()}", GOLDEN_HARD if hard else GOLDEN, independent=hard)


def interval(passed: int, total: int) -> tuple[float, float]:
    """95% Wilson interval: how uncertain a pass rate is with this few jobs."""
    if not total:
        return 0.0, 1.0
    z, rate = 1.96, passed / total
    middle = (rate + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total**2)) / (1 + z * z / total)
    return max(0.0, middle - spread), min(1.0, middle + spread)


def only_mislabelled(row: dict) -> bool:
    """The work and the message were right, and only the outcome label was wrong."""
    return not row["passed"] and all(p.startswith("outcome was") for p in row["problems"])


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
        labels = sum(map(only_mislabelled, rows))
        if labels:
            lines.append(f"  {passed + labels}/{len(rows)} if a wrong outcome label is forgiven")
        novel = [row["passed"] for row in rows if row["task"].rsplit("-", 1)[0].replace("-", "_")
                 in NOVEL]
        if novel:
            lines.append(f"  situations kept out of training {sum(novel)}/{len(novel)}")
        lines += [f"  FAILED {row['task']}: {'; '.join(row['problems'])}"
                  for row in rows if not row["passed"]]
    return "\n".join(lines) or "no runs recorded yet"


def main() -> None:
    parser = argparse.ArgumentParser(prog="understudy.run")
    parser.add_argument("model", nargs="?", choices=MODELS)
    parser.add_argument("--only", nargs="+", metavar="TASK")
    parser.add_argument("--hard", action="store_true")
    parser.add_argument("--sim", action="store_true", help="use the practice office, not Odoo")
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args()
    if options.model:
        load_env()
        model = make_model(options.model)
        # One job of every situation first, so a run cut short by a quota is still representative.
        chosen = sorted(build()[1], key=lambda t: t.id[-1]) if options.hard else build_tasks()
        tasks = {task.id: task for task in chosen}
        unknown = set(options.only or ()) - set(tasks)
        if unknown:
            sys.exit(f"unknown tasks: {', '.join(sorted(unknown))}")
        path = RUNS / f"{'hard-' if options.hard else ''}{options.model}.jsonl"
        RUNS.mkdir(exist_ok=True)
        finished = read(path)
        waiting = [tasks[name] for name in options.only or tasks if name not in finished]
        room = open_room(options.hard, options.sim)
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
