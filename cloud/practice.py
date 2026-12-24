# Runs on Kaggle: the model attempts fresh practice jobs; the judge keeps correct work.
# Round 1 uses the untrained model. Round 2 uses the round-1 model (its adapter is an attached
# private dataset) and adds extra privacy practice.
import json
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from understudy.agent import SYSTEM, ChatModel, ModelUnavailable, run_job
from understudy.gpu import (BASE, GPUS, OUT, find_input, install_unsloth, install_vllm, serve,
                            tune)
from understudy.judge import grade
from understudy.practice import (PRACTICE_SEEDS, PRIVACY, PRIVACY_SEEDS, ROUND2_SEEDS, example,
                                 hint, practice_sets)
from understudy.sim import SimRoom

ROUND = globals().get("ROUND", 1)
PARALLEL = 8 if ROUND == 1 else 16   # round 1 left the GPUs underused at 8
ATTEMPTS = 2           # per job and round
TEMPERATURE = 0.8      # varied attempts, so a hard job gets more than one real chance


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


if ROUND == 1:
    model, sets = BASE, list(zip(PRACTICE_SEEDS, practice_sets()))
else:
    install_unsloth()
    adapter = find_input("adapter_model.safetensors").parent
    tune("merge", start_from=str(adapter), merged="/tmp/merged")
    model = "/tmp/merged"
    sets = (list(zip(ROUND2_SEEDS, practice_sets(ROUND2_SEEDS)))
            + list(zip(PRIVACY_SEEDS, practice_sets(PRIVACY_SEEDS, only=PRIVACY))))
install_vllm()
servers = serve(model, PARALLEL)

jobs = [(world, task, seed) for seed, (world, tasks) in sets for task in tasks]
print(len(jobs), "practice jobs", dict(Counter(t.tests for _, t, _ in jobs)), flush=True)
rows = []
for hinted in (False, True):
    # The hinted round is only for jobs that no attempt solved in the plain round.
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

name = "practice.jsonl" if ROUND == 1 else f"practice{ROUND}.jsonl"
(OUT / name).write_text("".join(json.dumps(r) + "\n" for r in rows))
usable = Counter(r["situation"] for r in rows if r.get("example"))
print("usable examples by situation:", dict(usable), flush=True)
