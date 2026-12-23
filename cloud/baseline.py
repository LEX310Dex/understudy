# Runs on Kaggle: how well does the untrained small model do both job sets?
import json
import os
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from itertools import cycle
from pathlib import Path

from understudy import company as co
from understudy.agent import TOOLS, ChatModel, ModelUnavailable
from understudy.hard import build
from understudy.run import run_task
from understudy.sim import SimRoom
from understudy.tasks import build_tasks

MODEL = "Qwen/Qwen3.5-4B"
LABEL = "qwen3.5-4b"
OUT = Path("/kaggle/working")
GPUS = 2
PARALLEL = 8  # jobs at once on each GPU


def shell(command: str) -> None:
    print("$", command, flush=True)
    subprocess.run(command, shell=True, check=True)


def serve() -> list[str]:
    """One copy of the model on each GPU. Returns their addresses."""
    servers = []
    for gpu in range(GPUS):
        port, log = 8000 + gpu, open(OUT / f"server-{gpu}.log", "w")
        process = subprocess.Popen(
            ["/tmp/serve/bin/vllm", "serve", MODEL, "--port", str(port),
             "--served-model-name", "local", "--dtype", "float16",  # T4 GPUs lack bfloat16
             "--max-model-len", "16384", "--gpu-memory-utilization", "0.9",
             "--max-num-seqs", str(PARALLEL), "--enable-auto-tool-choice",
             "--tool-call-parser", "qwen3_coder", "--reasoning-parser", "qwen3"],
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


def run_set(name: str, world, tasks, servers, thinking: bool) -> None:
    label = f"{name}{LABEL}{'-thinking' if thinking else ''}"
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


shell("nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv")
shell("pip install -q uv && uv venv -q --python 3.12 /tmp/serve && "
      "uv pip install -q --python /tmp/serve/bin/python vllm")
servers = serve()

# Prove that tool calls work before spending GPU time on 180 jobs.
probe = ChatModel("probe", servers[0], "local", requests_per_minute=1e9,
                  extra={"chat_template_kwargs": {"enable_thinking": False}})
message, _ = probe.complete([{"role": "user", "content": "Look up order S1001."}], TOOLS)
print("probe:", json.dumps(message)[:500], flush=True)
assert message.get("tool_calls"), "the server did not return a tool call"

world, hard = build()
for thinking in (False, True):
    run_set("", co.CORE, build_tasks(), servers, thinking)
    run_set("hard-", world, hard, servers, thinking)
