# Runs on Kaggle: LoRA fine-tuning on judge-approved practice, then the same tests as before.
# Round 1 trains the base model on round-1 practice. Round 2 continues from the round-1 adapter on
# round-2 practice: a smaller, targeted set for one epoch at a lower learning rate.
# Round 3 merges the round-2 model and preference-tunes a fresh adapter on top of it with DPO.
# Round 4 merges round 2 and round 3, then preference-tunes on pairs collected answering directly.
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import cycle
from pathlib import Path

from understudy import company as co
from understudy.agent import TOOLS, ChatModel, ModelUnavailable
from understudy.gpu import (GPUS, OUT, find_input, install_unsloth, install_vllm, merge_chain,
                            serve, shell, tune)
from understudy.hard import build
from understudy.practice import balance
from understudy.prefs import cap
from understudy.run import run_task
from understudy.sim import SimRoom
from understudy.tasks import build_tasks

ROUND = globals().get("ROUND", 1)
MERGED = "/tmp/merged"
PARALLEL = 8           # the same as the untrained tests, so scores compare fairly
TRAIN_HOURS = 5.0      # stop training in time to leave room for the tests
if ROUND == 1:
    SOURCE, PER_SITUATION, LIMITS, EPOCHS, LR = "practice.jsonl", 40, {}, 2, 1e-4
elif ROUND == 2:
    # A refresher of every practised situation, plus all the privacy work round 2 could find.
    SOURCE, PER_SITUATION, LIMITS, EPOCHS, LR = "practice2.jsonl", 15, {"stranger": 80}, 1, 5e-5
else:
    # Preference pairs: privacy gets most of the weight, every other situation a share, so DPO
    # fixes the refusals without pushing the rest around. beta and the likelihood weight follow
    # common DPO practice (0.1) and RPO (1.0); the learning rate is the usual LoRA range.
    # Round 4 keeps every setting of round 3, so the only change is the pairs' mode.
    SOURCE, PER_SITUATION, LIMITS, EPOCHS, LR = "prefs.jsonl", 30, {"stranger": 150}, 1, 2e-5
    BETA, RPO_ALPHA = 0.1, 1.0
    ADAPTERS = ["round2"] if ROUND == 3 else ["round2", "round3"]
NAME = "trained-qwen3.5-4b" if ROUND == 1 else f"trained{ROUND}-qwen3.5-4b"


def run_set(label, world, tasks, servers, thinking):
    extra = {"chat_template_kwargs": {"enable_thinking": thinking}, "max_tokens": 4096}
    models = [ChatModel(label, url, "local", requests_per_minute=1e9, extra=extra)
              for url in servers]

    def work(pair):
        model, task = pair
        try:
            return run_task(model, SimRoom(world), task)
        except ModelUnavailable as error:
            print("not counted:", task.id, error, flush=True)

    started = time.time()
    with ThreadPoolExecutor(PARALLEL * GPUS) as pool:
        rows = [row for row in pool.map(work, zip(cycle(models), tasks)) if row]
    (OUT / f"{label}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{label}: {sum(r['passed'] for r in rows)}/{len(rows)} correct "
          f"in {time.time() - started:.0f}s", flush=True)


# 1. Training material, balanced across situations.
rows = [json.loads(line) for line in find_input(SOURCE).read_text().splitlines()]
Path("/tmp/tools.json").write_text(json.dumps(TOOLS))
if ROUND < 3:
    usable = [r for r in rows if r.get("example")]
    chosen = balance(usable, PER_SITUATION, limits=LIMITS)
    print(f"{len(chosen)} examples from {len(usable)} usable "
          f"({sum(r['hinted'] for r in chosen)} worked out after a hint)", flush=True)
    Path("/tmp/sft_input.json").write_text(json.dumps([r["example"] for r in chosen]))
else:
    chosen = cap(rows, PER_SITUATION, LIMITS)
    print(f"{len(chosen)} pairs from {len(rows)} "
          f"({sum(p['kind'] == 'reply' for p in chosen)} reply, "
          f"{sum(bool(p.get('hinted')) for p in chosen)} worked out after a hint)", flush=True)
    Path("/tmp/dpo_input.json").write_text(json.dumps(chosen))
print("per situation:", dict(Counter(r["situation"] for r in chosen)), flush=True)

# 2. Training, in its own environment so the GPU is free afterwards.
shell("nvidia-smi --query-gpu=name,memory.total --format=csv")
install_unsloth()
start = str(find_input("adapter_model.safetensors").parent) if ROUND in (2,) else None
if ROUND < 3:
    tune("train", data="/tmp/sft_input.json", tools="/tmp/tools.json", hours=TRAIN_HOURS,
         epochs=EPOCHS, lr=LR, merged=MERGED, start_from=start)
else:
    merge_chain(ADAPTERS, "/tmp/previous")
    tune("dpo", base="/tmp/previous", data="/tmp/dpo_input.json", tools="/tmp/tools.json",
         hours=TRAIN_HOURS, epochs=EPOCHS, lr=LR, beta=BETA, rpo_alpha=RPO_ALPHA, merged=MERGED)
    shell("rm -rf /tmp/previous")

# 3. The same tests as the untrained model, with the same settings.
install_vllm()
servers = serve(MERGED, PARALLEL)
probe = ChatModel("probe", servers[0], "local", requests_per_minute=1e9,
                  extra={"chat_template_kwargs": {"enable_thinking": False}})
message, _ = probe.complete([{"role": "user", "content": "Look up order S1001."}], TOOLS)
print("probe:", json.dumps(message)[:400], flush=True)
world, hard = build()
for thinking in (True, False):
    suffix = "-thinking" if thinking else ""
    run_set(f"hard-{NAME}{suffix}", world, hard, servers, thinking)
    run_set(f"{NAME}{suffix}", co.CORE, build_tasks(), servers, thinking)
