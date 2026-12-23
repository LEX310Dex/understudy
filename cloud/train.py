# Runs on Kaggle: LoRA fine-tuning on judge-approved practice, then the same tests as before.
import json
import os
import subprocess
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import cycle
from pathlib import Path

from understudy import company as co
from understudy.agent import TOOLS, ChatModel, ModelUnavailable
from understudy.hard import build
from understudy.practice import balance
from understudy.run import run_task
from understudy.sim import SimRoom
from understudy.tasks import build_tasks

BASE = "Qwen/Qwen3.5-4B"
OUT = Path("/kaggle/working")
MERGED = Path("/tmp/merged")
GPUS, PARALLEL = 2, 8
PER_SITUATION = 40     # examples kept per situation, so easy situations cannot dominate
TRAIN_HOURS = 5.0      # stop training in time to leave room for the tests

# Settings follow Unsloth's Qwen3.5 recipe and "LoRA Learns Less and Forgets Less" (2024):
# 16-bit LoRA (not 4-bit) on attention and MLP layers, a conservative learning rate, and the loss
# only on what the model writes (reasoning and tool calls), never on tool results.
SFT = r'''
import json, sys, time
from unsloth import FastLanguageModel
from unsloth.chat_templates import train_on_responses_only
from datasets import Dataset
from transformers import TrainerCallback
from trl import SFTTrainer, SFTConfig

data, tools, budget = json.load(open("/tmp/sft_input.json")), json.load(open("/tmp/tools.json")), float(sys.argv[1])
MAX = 12288
model, tokenizer = FastLanguageModel.from_pretrained(
    model_name="BASE", max_seq_length=MAX, load_in_4bit=False, load_in_16bit=True,
    full_finetuning=False)
text_tokenizer = getattr(tokenizer, "tokenizer", tokenizer)
texts = [text_tokenizer.apply_chat_template(d["messages"], tools=tools, tokenize=False)
         for d in data]
lengths = [len(text_tokenizer(t).input_ids) for t in texts]
keep = [t for t, n in zip(texts, lengths) if n <= MAX]
print(f"examples {len(keep)}/{len(texts)} fit; tokens median {sorted(lengths)[len(lengths)//2]}, "
      f"max {max(lengths)}", flush=True)
model = FastLanguageModel.get_peft_model(
    model, r=16, lora_alpha=32, lora_dropout=0, bias="none",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    use_gradient_checkpointing="unsloth", random_state=3407, max_seq_length=MAX)

class Budget(TrainerCallback):
    def __init__(self): self.start = time.time()
    def on_step_end(self, args, state, control, **kwargs):
        if time.time() - self.start > budget * 3600:
            print("time budget reached; stopping", flush=True)
            control.should_training_stop = True

trainer = SFTTrainer(
    model=model, tokenizer=text_tokenizer,
    train_dataset=Dataset.from_list([{"text": t} for t in keep]).shuffle(seed=3407),
    callbacks=[Budget()],
    args=SFTConfig(dataset_text_field="text", max_seq_length=MAX,
                   per_device_train_batch_size=1, gradient_accumulation_steps=8,
                   num_train_epochs=2, learning_rate=1e-4, lr_scheduler_type="cosine",
                   warmup_ratio=0.05, weight_decay=0.0, logging_steps=5, optim="adamw_8bit",
                   seed=3407, output_dir="/tmp/sft", save_strategy="no", report_to="none",
                   dataset_num_proc=1))
trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\n",
                                  response_part="<|im_start|>assistant\n")

# Check the mask before spending hours: only the model's own turns may carry a loss.
labels = trainer.train_dataset[0]["labels"]
trained = text_tokenizer.decode([t for t in labels if t != -100])
print(f"mask check: {sum(t != -100 for t in labels)}/{len(labels)} tokens trained; "
      f"starts {trained[:300]!r}", flush=True)
assert "<tool_response>" not in trained and "# Tools" not in trained, "the mask is wrong"

stats = trainer.train()
print("training:", stats.metrics, flush=True)
json.dump(trainer.state.log_history, open("/kaggle/working/training-log.json", "w"))
model.save_pretrained("/kaggle/working/adapter")
text_tokenizer.save_pretrained("/kaggle/working/adapter")
model.save_pretrained_merged("MERGED", tokenizer, save_method="merged_16bit")
'''.replace("BASE", BASE).replace("MERGED", str(MERGED))


def shell(command: str) -> None:
    print("$", command, flush=True)
    subprocess.run(command, shell=True, check=True)


def serve(model: str) -> list[str]:
    servers = []
    for gpu in range(GPUS):
        port, log = 8000 + gpu, open(OUT / f"server-{gpu}.log", "w")
        process = subprocess.Popen(
            ["/tmp/serve/bin/vllm", "serve", model, "--port", str(port),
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
found = sorted(Path("/kaggle/input").rglob("practice.jsonl"))
if not found:
    raise SystemExit("practice.jsonl not found under /kaggle/input")
rows = [json.loads(line) for line in found[0].read_text().splitlines()]
usable = [r for r in rows if r.get("example")]
chosen = balance(usable, PER_SITUATION)
print(f"{len(chosen)} examples from {len(usable)} usable "
      f"({sum(r['hinted'] for r in chosen)} worked out after a hint)", flush=True)
print("per situation:", dict(Counter(r["situation"] for r in chosen)), flush=True)
Path("/tmp/sft_input.json").write_text(json.dumps([r["example"] for r in chosen]))
Path("/tmp/tools.json").write_text(json.dumps(TOOLS))
Path("/tmp/sft.py").write_text(SFT)

# 2. Training, in its own environment so the GPU is free afterwards.
shell("nvidia-smi --query-gpu=name,memory.total --format=csv")
shell("pip install -q uv && uv venv -q --python 3.12 /tmp/train && "
      "uv pip install -q --python /tmp/train/bin/python unsloth")
started = time.time()
subprocess.run(["/tmp/train/bin/python", "/tmp/sft.py", str(TRAIN_HOURS)], check=True,
               env={**os.environ, "CUDA_VISIBLE_DEVICES": "0"})
print(f"training took {(time.time() - started) / 60:.0f} min", flush=True)

# 3. The same tests as the untrained model, with the same settings.
shell("uv venv -q --python 3.12 /tmp/serve && "
      "uv pip install -q --python /tmp/serve/bin/python vllm")
servers = serve(str(MERGED))
probe = ChatModel("probe", servers[0], "local", requests_per_minute=1e9,
                  extra={"chat_template_kwargs": {"enable_thinking": False}})
message, _ = probe.complete([{"role": "user", "content": "Look up order S1001."}], TOOLS)
print("probe:", json.dumps(message)[:400], flush=True)
world, hard = build()
for thinking in (True, False):
    suffix = "-thinking" if thinking else ""
    run_set(f"hard-trained-qwen3.5-4b{suffix}", world, hard, servers, thinking)
    run_set(f"trained-qwen3.5-4b{suffix}", co.CORE, build_tasks(), servers, thinking)
