"""Run a job on Kaggle's free GPUs from this computer.

    python cloud/push.py baseline          # upload and start (private notebook)
    python cloud/push.py baseline status
    python cloud/push.py baseline fetch    # download results into runs/
    python cloud/push.py train save round1 # keep the trained adapter: models/round1 on this
                                           # computer and a private Kaggle dataset

Needs KAGGLE_API_TOKEN in .env. The job file is sent with the `understudy` package packed inside,
and nothing else: no keys, no .env, no local data.
"""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from understudy.run import RUNS, load_env  # noqa: E402

WORK = ROOT / "runtime" / "kaggle"
KAGGLE = Path(sys.executable).with_name("kaggle.exe" if os.name == "nt" else "kaggle")

# Only what a job without Odoo needs.
MODULES = ("__init__", "agent", "company", "gpu", "hard", "judge", "practice", "prefs", "run",
           "sim", "tasks", "tools")
MODELS = ROOT / "models"

# Later rounds reuse a job's script with ROUND set: name -> (script, round).
ROUNDS = {"practice2": ("practice", 2), "train2": ("train", 2), "prefs3": ("prefs", 3),
          "train3": ("train", 3), "prefs4": ("prefs", 4), "train4": ("train", 4),
          "confirm3": ("confirm", 3), "confirm4": ("confirm", 4), "serve3": ("serve", 3)}

# Jobs that read the output of an earlier job, and private datasets they read.
INPUTS = {"train": ["practice"], "train2": ["practice2"], "train3": ["prefs3"],
          "train4": ["prefs4"]}
DATASETS = {"practice2": ["adapter-round1"], "train2": ["adapter-round1"],
            "prefs3": ["adapter-round2"], "train3": ["adapter-round2"],
            "prefs4": ["adapter-round2", "adapter-round3"],
            "train4": ["adapter-round2", "adapter-round3"],
            "confirm3": ["adapter-round2", "adapter-round3"],
            "confirm4": ["adapter-round2", "adapter-round3", "adapter-round4"],
            "serve3": ["adapter-round2", "adapter-round3"]}

UNPACK = '''import base64, io, sys, zipfile
zipfile.ZipFile(io.BytesIO(base64.b64decode("""{payload}"""))).extractall("/kaggle/working/src")
sys.path.insert(0, "/kaggle/working/src")

'''


def package() -> str:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULES:
            path = ROOT / "understudy" / f"{name}.py"
            archive.writestr(f"understudy/{name}.py",
                             path.read_text(encoding="utf-8") if path.exists() else "")
    return base64.b64encode(buffer.getvalue()).decode()


def kaggle(*args: str) -> str:
    environment = {**os.environ, "KAGGLE_CONFIG_DIR": str(WORK), "PYTHONUTF8": "1"}
    done = subprocess.run([str(KAGGLE), *args], env=environment, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if done.returncode:
        sys.exit((done.stdout + done.stderr).strip())
    return done.stdout.strip()


def owner() -> str:
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    return api.config_values["username"]


def main() -> None:
    job, action = sys.argv[1], (sys.argv[2:] or ["start"])[0]
    WORK.mkdir(parents=True, exist_ok=True)
    os.environ["KAGGLE_CONFIG_DIR"] = str(WORK)
    load_env()
    if not os.environ.get("KAGGLE_API_TOKEN"):
        sys.exit("KAGGLE_API_TOKEN is missing from .env")
    name = f"{owner()}/understudy-{job}"
    if action == "status":
        print(kaggle("kernels", "status", name))
    elif action == "fetch":
        target = WORK / f"{job}-output"
        print(kaggle("kernels", "output", name, "-p", str(target), "-o"))
        for path in target.glob("*.jsonl"):
            (RUNS / path.name).write_bytes(path.read_bytes())
            print("saved", RUNS / path.name)
    elif action == "save":
        save(job, sys.argv[3], name.split("/")[0])
    elif action == "start":
        folder = WORK / job
        folder.mkdir(exist_ok=True)
        script, round_ = ROUNDS.get(job, (job, 1))
        source = (ROOT / "cloud" / f"{script}.py").read_text(encoding="utf-8")
        (folder / "job.py").write_text(UNPACK.format(payload=package()) + f"ROUND = {round_}\n\n"
                                       + source, encoding="utf-8")
        (folder / "kernel-metadata.json").write_text(json.dumps({
            "id": name, "title": f"understudy-{job}", "code_file": "job.py", "language": "python",
            "kernel_type": "script", "is_private": "true", "enable_gpu": "true",
            "enable_internet": "true", "machine_shape": "NvidiaTeslaT4",
            "dataset_sources": [f"{name.split('/')[0]}/understudy-{d}"
                                for d in DATASETS.get(job, [])],
            "competition_sources": [],
            "kernel_sources": [f"{name.split('/')[0]}/understudy-{j}" for j in INPUTS.get(job, [])],
            "model_sources": []}), encoding="utf-8")
        print(kaggle("kernels", "push", "-p", str(folder), "--accelerator", "NvidiaTeslaT4"))
    else:
        sys.exit(__doc__)


def save(job: str, tag: str, user: str) -> None:
    """Copy a job's adapter to models/<tag> and upload it as a private Kaggle dataset."""
    source = WORK / f"{job}-output" / "adapter"
    if not (source / "adapter_model.safetensors").exists():
        sys.exit(f"no adapter in {source}; run fetch first")
    target = MODELS / tag
    target.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        (target / path.name).write_bytes(path.read_bytes())
    slug = f"understudy-adapter-{tag}"
    (target / "dataset-metadata.json").write_text(json.dumps({
        "title": slug, "id": f"{user}/{slug}", "licenses": [{"name": "other"}]}), encoding="utf-8")
    print("saved", target)
    exists = slug in kaggle("datasets", "list", "--mine", "-s", slug, "--csv")
    print(kaggle("datasets", "version", "-p", str(target), "-m", "update") if exists
          else kaggle("datasets", "create", "-p", str(target)))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main()
