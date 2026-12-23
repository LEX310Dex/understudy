# Runs on Kaggle: the untrained model attempts fresh practice jobs; the judge keeps correct work.
import json
import os
import random
import subprocess
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from understudy.agent import SYSTEM, ChatModel, ModelUnavailable, run_job
from understudy.judge import grade
from understudy.practice import PRACTICE_SEEDS, example, hint, practice_sets
from understudy.sim import SimRoom

MODEL = "Qwen/Qwen3.5-4B"
OUT = Path("/kaggle/working")
GPUS, PARALLEL = 2, 8
ATTEMPTS = 2           # per job and round
TEMPERATURE = 0.8      # varied attempts, so a hard job gets more than one real chance


def shell(command: str) -> None:
    print("$", command, flush=True)
    subprocess.run(command, shell=True, check=True)


def serve() -> list[str]:
    servers = []
    for gpu in range(GPUS):
        port, log = 8000 + gpu, open(OUT / f"server-{gpu}.log", "w")
        process = subprocess.Popen(
            ["/tmp/serve/bin/vllm", "serve", MODEL, "--port", str(port),
             "--served-model-name", "local", "--dtype", "float16", "--max-model-len", "16384",
             "--gpu-memory-utilization", "0.9", "--max-num-seqs", str(PARALLEL),
             "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder",
             "--reasoning-parser", "qwen3"],
            env={**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu)}, stdout=log, stderr=log)
        servers.append((process, port, gpu))
    deadline = time.time() + 1500
    for process, port, gpu in servers:
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5)
                break
            except OSError:
                if process.poll() is not None or time.time() > deadline:
                    print((OUT / f"server-{gpu}.log").read_text()[-6000:], flush=True)
                    raise SystemExit("the model server did not start")
                time.sleep(5)
    return [f"http://127.0.0.1:{port}/v1" for _, port, _ in servers]


def attempt(args):
    url, world, task, seed, hinted = args
    model = ChatModel("practice", url, "local", requests_per_minute=1e9,
                      extra={"temperature": TEMPERATURE, "max_tokens": 4096,
                             "chat_template_kwargs": {"enable_thinking": True}})
    room = SimRoom(world)
    desk = room.fresh()
    try:
        run = run_job(model, desk, task.sender, task.subject, task.body,
                      system=hint(task) if hinted else SYSTEM)
    except ModelUnavailable as error:
        print("not counted:", task.id, error, flush=True)
        return None
    verdict = grade(task, room.before, room.facts(), desk.approvals, desk.sent)
    row = {"task": f"{seed}-{task.id}", "situation": task.tests, "job": task.job,
           "hinted": hinted, "passed": verdict.passed, "problems": list(verdict.problems),
           "steps": run.steps}
    if verdict.passed:
        row["example"] = example(run.messages)
    return row


shell("pip install -q uv && uv venv -q --python 3.12 /tmp/serve && "
      "uv pip install -q --python /tmp/serve/bin/python vllm")
servers = serve()

jobs = [(world, task, seed) for seed, (world, tasks) in zip(PRACTICE_SEEDS, practice_sets())
        for task in tasks]
print(len(jobs), "practice jobs", flush=True)
rows = []
for hinted in (False, True):
    # Round two gives hints only for jobs that no attempt solved in round one.
    solved = {r["task"] for r in rows if r["passed"]}
    todo = [(w, t, s) for w, t, s in jobs if f"{s}-{t.id}" not in solved]
    calls = [(servers[i % GPUS], w, t, s, hinted)
             for i, (w, t, s) in enumerate(todo * ATTEMPTS)]
    random.Random(0).shuffle(calls)
    started = time.time()
    with ThreadPoolExecutor(PARALLEL * GPUS) as pool:
        new = [r for r in pool.map(attempt, calls) if r]
    rows += new
    print(f"round {'with hints' if hinted else 'plain'}: {sum(r['passed'] for r in new)}/"
          f"{len(new)} attempts correct in {time.time() - started:.0f}s", flush=True)

(OUT / "practice.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
usable = Counter(r["situation"] for r in rows if r.get("example"))
print("usable examples by situation:", dict(usable), flush=True)
