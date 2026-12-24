# Runs on Kaggle: LoRA fine-tuning on judge-approved practice, then the same tests as before.
# Round 1 trains the base model on round-1 practice. Round 2 continues from the round-1 adapter on
# round-2 practice: a smaller, targeted set for one epoch at a lower learning rate.
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import cycle
from pathlib import Path

from understudy import company as co
from understudy.agent import TOOLS, ChatModel, ModelUnavailable
from understudy.gpu import GPUS, OUT, find_input, install_unsloth, install_vllm, serve, shell, tune
from understudy.hard import build
from understudy.practice import balance
from understudy.run import run_task
from understudy.sim import SimRoom
from understudy.tasks import build_tasks

ROUND = globals().get("ROUND", 1)
MERGED = "/tmp/merged"
PARALLEL = 8           # the same as the untrained tests, so scores compare fairly
TRAIN_HOURS = 5.0      # stop training in time to leave room for the tests
if ROUND == 1:
    SOURCE, PER_SITUATION, LIMITS, EPOCHS, LR = "practice.jsonl", 40, {}, 2, 1e-4
    NAME = "trained-qwen3.5-4b"
else:
    # A refresher of every practised situation, plus all the privacy work round 2 could find.
    SOURCE, PER_SITUATION, LIMITS, EPOCHS, LR = "practice2.jsonl", 15, {"stranger": 80}, 1, 5e-5
    NAME = f"trained{ROUND}-qwen3.5-4b"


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


# 1. Training material: judge-approved practice, balanced across situations.
rows = [json.loads(line) for line in find_input(SOURCE).read_text().splitlines()]
usable = [r for r in rows if r.get("example")]
chosen = balance(usable, PER_SITUATION, limits=LIMITS)
print(f"{len(chosen)} examples from {len(usable)} usable "
      f"({sum(r['hinted'] for r in chosen)} worked out after a hint)", flush=True)
print("per situation:", dict(Counter(r["situation"] for r in chosen)), flush=True)
Path("/tmp/sft_input.json").write_text(json.dumps([r["example"] for r in chosen]))
Path("/tmp/tools.json").write_text(json.dumps(TOOLS))

# 2. Training, in its own environment so the GPU is free afterwards.
shell("nvidia-smi --query-gpu=name,memory.total --format=csv")
install_unsloth()
start = str(find_input("adapter_model.safetensors").parent) if ROUND > 1 else None
tune("train", data="/tmp/sft_input.json", tools="/tmp/tools.json", hours=TRAIN_HOURS,
     epochs=EPOCHS, lr=LR, merged=MERGED, start_from=start)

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
