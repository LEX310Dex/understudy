# Runs on Kaggle, once, after the last training round: the final claim.
# The untrained model and the final model attempt the confirmation set (hard.py's builder with
# CONFIRM_SEED: new companies, customers and numbers; the email templates are shared with the test
# set). Nothing measured here was used for any training decision, and the job is run only once.
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import cycle

from understudy.agent import ChatModel, ModelUnavailable
from understudy.gpu import BASE, GPUS, OUT, install_unsloth, install_vllm, merge_chain, serve, shell
from understudy.hard import build
from understudy.practice import CONFIRM_SEED
from understudy.run import run_task
from understudy.sim import SimRoom

ROUND = globals().get("ROUND", 4)          # the final round
CHAIN = ["round2", "round3", "round4"][:ROUND - 1]
PARALLEL = 8                                # the same as every other test run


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


def stop_servers():
    """Stop every vLLM process (the servers and their engine children) and wait for free GPUs."""
    shell("pkill -f '[v]llm' || true")  # [v] so pkill does not match its own shell
    for _ in range(60):
        used = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True).stdout.split()
        if used and max(int(u) for u in used) < 1000:
            return
        time.sleep(5)
    raise SystemExit(f"GPUs still busy after stopping vLLM: {used} MiB")


install_unsloth()
merge_chain(CHAIN, "/tmp/merged")
install_vllm()
world, tasks = build(CONFIRM_SEED)
print(f"confirmation set: {len(tasks)} jobs, chain {CHAIN}", flush=True)
for model, label in ((BASE, "qwen3.5-4b"), ("/tmp/merged", f"trained{ROUND}-qwen3.5-4b")):
    servers = serve(model, PARALLEL)
    for thinking in (True, False):
        run_set(f"confirm-{label}{'-thinking' if thinking else ''}", world, tasks, servers,
                thinking)
    stop_servers()
