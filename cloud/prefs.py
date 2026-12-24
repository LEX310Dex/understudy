# Runs on Kaggle: round 3 collects preference pairs for DPO.
# The round-2 model (its adapter is an attached private dataset) attempts fresh practice jobs, and
# every attempt is kept, failures included. Step pairs come from attempts at the same job that
# diverged; reply pairs come from resampling the last reply of a failed attempt until the judge
# passes the job. See understudy/prefs.py for the method.
import json
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from understudy.agent import SYSTEM, TOOLS, ChatModel, ModelUnavailable, run_job
from understudy.gpu import GPUS, OUT, find_input, install_unsloth, install_vllm, serve, tune
from understudy.judge import grade
from understudy.practice import (HINT_WORDS, PRIVACY, PRIVACY3_SEEDS, ROUND3_SEEDS, hint,
                                 practice_sets)
from understudy.prefs import actions, final_reply, pair, replay, step_pairs
from understudy.sim import SimRoom

PARALLEL = 16
ATTEMPTS = 4        # per job: enough for one job to have both passed and failed attempts
RESAMPLES = 4       # per failed reply, first plain, then with the hint
TEMPERATURE = 0.8


def chat(url):
    return ChatModel("prefs", url, "local", requests_per_minute=1e9,
                     extra={"temperature": TEMPERATURE, "max_tokens": 4096,
                            "chat_template_kwargs": {"enable_thinking": True}})


def attempt(args):
    url, world, task, seed = args
    room = SimRoom(world)
    desk = room.fresh()
    try:
        run = run_job(chat(url), desk, task.sender, task.subject, task.body)
    except ModelUnavailable as error:
        print("not counted:", task.id, error, flush=True)
        return None
    verdict = grade(task, room.before, room.facts(), desk.approvals, desk.sent)
    return {"task": f"{seed}-{task.id}", "situation": task.tests, "job": task.job,
            "passed": verdict.passed, "problems": list(verdict.problems), "steps": run.steps,
            "messages": run.messages}


def resample(args):
    """One new last reply for a failed attempt; returned only if the judge then passes the job."""
    url, key, hinted = args
    row, world, task = failed[key]
    history, _ = final_reply(row["messages"])
    system = hint(task) if hinted else SYSTEM
    try:
        message, _ = chat(url).complete([{"role": "system", "content": system}, *history[1:]], TOOLS)
    except ModelUnavailable:
        return None
    calls = actions(message)
    if len(calls) != 1 or calls[0][0] != "reply":
        return None
    room = SimRoom(world)
    desk = room.fresh()
    replay(desk, history)
    desk.call("reply", json.loads(calls[0][1]))
    verdict = grade(task, room.before, room.facts(), desk.approvals, desk.sent)
    return (key, hinted, message) if verdict.passed else None


install_unsloth()
adapter = find_input("adapter_model.safetensors").parent
tune("merge", start_from=str(adapter), merged="/tmp/merged")
install_vllm()
servers = serve("/tmp/merged", PARALLEL)

sets = (list(zip(ROUND3_SEEDS, practice_sets(ROUND3_SEEDS)))
        + list(zip(PRIVACY3_SEEDS, practice_sets(PRIVACY3_SEEDS, only=PRIVACY))))
jobs = [(world, task, seed) for seed, (world, tasks) in sets for task in tasks]
print(len(jobs), "practice jobs", dict(Counter(t.tests for _, t, _ in jobs)), flush=True)

# 1. Attempts, all kept.
calls = [(servers[i % GPUS], w, t, s) for i, (w, t, s) in enumerate(jobs * ATTEMPTS)]
random.Random(0).shuffle(calls)
started = time.time()
with ThreadPoolExecutor(PARALLEL * GPUS) as pool:
    rows = [r for r in pool.map(attempt, calls) if r]
lookup = {f"{s}-{t.id}": (w, t) for w, t, s in jobs}
print(f"attempts: {sum(r['passed'] for r in rows)}/{len(rows)} correct "
      f"in {time.time() - started:.0f}s", flush=True)

# 2. Reply pairs: resample the last reply of each failed attempt that ended in a reply.
failed = {n: (row, *lookup[row["task"]]) for n, row in enumerate(rows)
          if not row["passed"] and final_reply(row["messages"])}
good = {}
for hinted in (False, True):
    todo = [k for k in failed if k not in good]
    work = [(servers[i % GPUS], k, hinted) for i, k in enumerate(todo * RESAMPLES)]
    started = time.time()
    with ThreadPoolExecutor(PARALLEL * GPUS) as pool:
        for found in pool.map(resample, work):
            if found and found[0] not in good:
                good[found[0]] = found[1:]
    print(f"reply resamples {'with hints' if hinted else 'plain'}: fixed "
          f"{sum(1 for k in todo if k in good)}/{len(todo)} failed attempts "
          f"in {time.time() - started:.0f}s", flush=True)

pairs = []
for key, (hinted, message) in good.items():
    row = failed[key][0]
    history, bad = final_reply(row["messages"])
    p = pair(history, message, bad, task=row["task"], situation=row["situation"],
             kind="reply", hinted=hinted)
    if p:
        pairs.append(p)
reply_count = len(pairs)
pairs += step_pairs(rows)
print(f"pairs: {reply_count} reply, {len(pairs) - reply_count} step", flush=True)
print("pairs by situation:", dict(Counter(p["situation"] for p in pairs)), flush=True)
leaks = sum(bool(HINT_WORDS.search(json.dumps(p))) for p in pairs)
print(f"hint leaks in pairs: {leaks}", flush=True)

(OUT / "prefs.jsonl").write_text("".join(json.dumps(p) + "\n" for p in pairs))
(OUT / "practice3.jsonl").write_text("".join(
    json.dumps({k: v for k, v in r.items() if k != "messages"}) + "\n" for r in rows))
