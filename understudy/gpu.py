"""Helpers for the Kaggle GPU jobs in cloud/: shell commands, model servers, LoRA tuning.

Only the jobs use this module; nothing here runs on the local computer.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

BASE = "Qwen/Qwen3.5-4B"
OUT = Path("/kaggle/working")
GPUS = 2
TRAIN_ENV = "/tmp/train/bin/python"


def shell(command: str) -> None:
    print("$", command, flush=True)
    subprocess.run(command, shell=True, check=True)


def install_vllm() -> None:
    shell("pip install -q uv && uv venv -q --python 3.12 /tmp/serve && "
          "uv pip install -q --python /tmp/serve/bin/python vllm")


def install_unsloth() -> None:
    shell("pip install -q uv && uv venv -q --python 3.12 /tmp/train && "
          f"uv pip install -q --python {TRAIN_ENV} unsloth")


def serve(model: str, parallel: int, api_key: str = "") -> list[str]:
    """One vLLM server per GPU, each answering as model name "local". Returns their URLs.

    With api_key, every request but /health must carry it (for a server reached over a tunnel).
    """
    servers = []
    for gpu in range(GPUS):
        port, log = 8000 + gpu, open(OUT / f"server-{gpu}.log", "w")
        process = subprocess.Popen(
            ["/tmp/serve/bin/vllm", "serve", model, "--port", str(port),
             "--served-model-name", "local", "--dtype", "float16", "--max-model-len", "16384",
             "--gpu-memory-utilization", "0.9", "--max-num-seqs", str(parallel),
             "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder",
             "--reasoning-parser", "qwen3"] + (["--api-key", api_key] if api_key else []),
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


def tunnel_url(log: str) -> str | None:
    """The public address a cloudflared quick tunnel prints, or None if it has not yet."""
    match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", log)
    return match.group(0) if match else None


def find_adapter(tag: str) -> Path:
    """The folder of one attached adapter dataset, by its tag (round2, round3, ...)."""
    found = sorted(p.parent for p in Path("/kaggle/input").rglob("adapter_model.safetensors")
                   if f"adapter-{tag}" in str(p))
    if not found:
        raise SystemExit(f"adapter-{tag} not found under /kaggle/input")
    return found[0]


def merge_chain(tags: list[str], merged: str) -> None:
    """Merge adapters in order, each on top of the model the previous ones made."""
    base = None
    for n, tag in enumerate(tags):
        target = merged if n == len(tags) - 1 else f"/tmp/chain{n}"
        tune("merge", start_from=str(find_adapter(tag)), merged=target,
             **({"base": base} if base else {}))
        if base:
            shell(f"rm -rf {base}")
        base = target


def find_input(name: str) -> Path:
    """A file from an attached Kaggle input (an earlier job's output or a dataset)."""
    found = sorted(Path("/kaggle/input").rglob(name))
    if not found:
        raise SystemExit(f"{name} not found under /kaggle/input")
    return found[0]


# Runs inside the Unsloth environment. Settings follow Unsloth's Qwen3.5 recipe and "LoRA Learns
# Less and Forgets Less" (2024): 16-bit LoRA (not 4-bit) on attention and MLP layers, a
# conservative learning rate, and the loss only on what the model writes (reasoning and tool
# calls), never on tool results.
#   python tune.py train SETTINGS.json   fine-tune, save the adapter and a merged model
#   python tune.py dpo SETTINGS.json     preference-tune on pairs (DPO with an RPO likelihood term)
#   python tune.py merge SETTINGS.json   merge an existing adapter into the base model
# For dpo, "base" is the merged previous model: the fresh adapter learns on top of it, and the
# same model with the adapter switched off is the frozen reference DPO compares against.
TUNE = r'''
import json, sys, time
from pathlib import Path
from unsloth import FastLanguageModel

mode, settings = sys.argv[1], json.load(open(sys.argv[2]))
MAX = 12288
model, tokenizer = FastLanguageModel.from_pretrained(
    model_name=settings["base"], max_seq_length=MAX, load_in_4bit=False, load_in_16bit=True,
    full_finetuning=False)
text_tokenizer = getattr(tokenizer, "tokenizer", tokenizer)
model = FastLanguageModel.get_peft_model(
    model, r=16, lora_alpha=32, lora_dropout=0, bias="none",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    use_gradient_checkpointing="unsloth", random_state=3407, max_seq_length=MAX)

if settings.get("start_from"):
    # Continue from an earlier round's adapter: same shape, its weights loaded in place.
    from peft import set_peft_model_state_dict
    from safetensors.torch import load_file
    weights = load_file(str(Path(settings["start_from"]) / "adapter_model.safetensors"))
    result = set_peft_model_state_dict(model, weights)
    unexpected = list(getattr(result, "unexpected_keys", []) or [])
    print(f"loaded {len(weights)} adapter tensors, {len(unexpected)} unexpected", flush=True)
    assert not unexpected, unexpected[:5]

from transformers import TrainerCallback

class Budget(TrainerCallback):
    def __init__(self): self.start = time.time()
    def on_step_end(self, args, state, control, **kwargs):
        if time.time() - self.start > settings["hours"] * 3600:
            print("time budget reached; stopping", flush=True)
            control.should_training_stop = True

if mode == "train":
    from unsloth.chat_templates import train_on_responses_only
    from datasets import Dataset
    from trl import SFTTrainer, SFTConfig

    data, tools = json.load(open(settings["data"])), json.load(open(settings["tools"]))
    texts = [text_tokenizer.apply_chat_template(d["messages"], tools=tools, tokenize=False)
             for d in data]
    lengths = [len(text_tokenizer(t).input_ids) for t in texts]
    keep = [t for t, n in zip(texts, lengths) if n <= MAX]
    print(f"examples {len(keep)}/{len(texts)} fit; tokens median "
          f"{sorted(lengths)[len(lengths)//2]}, max {max(lengths)}", flush=True)

    trainer = SFTTrainer(
        model=model, tokenizer=text_tokenizer,
        train_dataset=Dataset.from_list([{"text": t} for t in keep]).shuffle(seed=3407),
        callbacks=[Budget()],
        args=SFTConfig(dataset_text_field="text", max_seq_length=MAX,
                       per_device_train_batch_size=1, gradient_accumulation_steps=8,
                       num_train_epochs=settings["epochs"], learning_rate=settings["lr"],
                       lr_scheduler_type="cosine", warmup_ratio=0.05, weight_decay=0.0,
                       logging_steps=5, optim="adamw_8bit", seed=3407, output_dir="/tmp/sft",
                       save_strategy="no", report_to="none", dataset_num_proc=1))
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

if mode == "dpo":
    from unsloth import PatchDPOTrainer
    PatchDPOTrainer()
    from datasets import Dataset
    from trl import DPOConfig, DPOTrainer

    pairs, tools = json.load(open(settings["data"])), json.load(open(settings["tools"]))
    rows, longest = [], 0
    for p in pairs:
        # Render with the chat template ourselves, so the prompt is exactly what the model sees
        # and each side is only the one assistant turn that differs.
        # A pair collected answering directly is rendered that way too: the empty think block
        # then sits in the prompt, as at inference, and is never learned as part of the answer.
        mode_kw = {"enable_thinking": p.get("thinking", True)}
        prompt = text_tokenizer.apply_chat_template(p["prompt"], tools=tools, tokenize=False,
                                                    add_generation_prompt=True, **mode_kw)
        row = {"prompt": prompt, "thinking": mode_kw["enable_thinking"]}
        for side in ("chosen", "rejected"):
            full = text_tokenizer.apply_chat_template(p["prompt"] + [p[side]], tools=tools,
                                                      tokenize=False, **mode_kw)
            if not full.startswith(prompt):
                row = None
                break
            row[side] = full[len(prompt):]
        if row is None:
            continue
        n = len(text_tokenizer(prompt).input_ids) + max(
            len(text_tokenizer(row[s]).input_ids) for s in ("chosen", "rejected"))
        if n <= MAX:
            rows.append(row)
            longest = max(longest, n)
    print(f"pairs {len(rows)}/{len(pairs)} usable, longest {longest} tokens; first chosen "
          f"{rows[0]['chosen'][:300]!r}", flush=True)
    assert rows and all("<tool_response>" not in r["chosen"] + r["rejected"] for r in rows)
    direct = [r for r in rows if not r["thinking"]]
    assert all("think>" not in r["chosen"] + r["rejected"] for r in direct), "think tags learned"
    print(f"{len(direct)} pairs answering directly", flush=True)
    rows = [{k: r[k] for k in ("prompt", "chosen", "rejected")} for r in rows]

    config = DPOConfig(
        beta=settings["beta"], rpo_alpha=settings["rpo_alpha"],
        max_length=MAX, max_prompt_length=MAX - 1024,
        per_device_train_batch_size=1, gradient_accumulation_steps=8,
        num_train_epochs=settings["epochs"], learning_rate=settings["lr"],
        lr_scheduler_type="cosine", warmup_ratio=0.1, weight_decay=0.0, logging_steps=5,
        optim="adamw_8bit", seed=3407, output_dir="/tmp/dpo", save_strategy="no",
        report_to="none", dataset_num_proc=1)
    data = Dataset.from_list(rows).shuffle(seed=3407)
    try:
        trainer = DPOTrainer(model=model, ref_model=None, args=config, train_dataset=data,
                             processing_class=text_tokenizer, callbacks=[Budget()])
    except TypeError:  # older TRL
        trainer = DPOTrainer(model=model, ref_model=None, args=config, train_dataset=data,
                             tokenizer=text_tokenizer, callbacks=[Budget()])
    stats = trainer.train()
    print("training:", stats.metrics, flush=True)
    logs = [l for l in trainer.state.log_history if "rewards/accuracies" in l]
    for l in logs[:1] + logs[-1:]:
        print("dpo:", {k: round(v, 4) for k, v in l.items()
                       if k.startswith(("rewards/", "logps/", "loss", "epoch"))}, flush=True)
    json.dump(trainer.state.log_history, open("/kaggle/working/training-log.json", "w"))
    model.save_pretrained("/kaggle/working/adapter")
    text_tokenizer.save_pretrained("/kaggle/working/adapter")

model.save_pretrained_merged(settings["merged"], tokenizer, save_method="merged_16bit")
'''


def tune(mode: str, **settings) -> None:
    """Run TUNE on GPU 0 in the Unsloth environment (install_unsloth first)."""
    Path("/tmp/tune.py").write_text(TUNE)
    Path("/tmp/tune.json").write_text(json.dumps({"base": BASE, **settings}))
    started = time.time()
    subprocess.run([TRAIN_ENV, "/tmp/tune.py", mode, "/tmp/tune.json"], check=True,
                   env={**os.environ, "CUDA_VISIBLE_DEVICES": "0"})
    print(f"{mode} took {(time.time() - started) / 60:.0f} min", flush=True)
