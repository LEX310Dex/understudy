# Understudy

An AI employee that does office work in a real ERP, and is judged on the records it leaves
behind rather than on what it says it did.

**Status: milestone 3 of 6.** Qwen3.5-4B has had two rounds of fine-tuning on its own
judge-approved practice work, on free Kaggle GPUs. A static results site is in `site/`.

| Job set | Result | Details |
|---|---|---|
| First 20 jobs | Gemini Flash-Lite 17/20; trained Qwen3.5-4B 17/20 thinking first (both rounds) | `docs/baseline-first-20-jobs.txt` |
| 160 harder jobs, untrained Qwen3.5-4B | 111/160 answering directly, 114/160 thinking first | `docs/baseline-hard-jobs.txt` |
| 160 harder jobs, after round 1 | 120/160 answering directly, 130/160 thinking first (p=0.0025); held-out situations 34 → 40 of 55 | `docs/training-round-1.txt` |
| 160 harder jobs, after round 2 | **131/160 answering directly** (vs round 1 p=0.013), **132/160 thinking first** (vs round 1 p=0.81); held-out 41 of 55 thinking first | `docs/training-round-2.txt` |

Privacy refusals are better but not solved: thinking first, the model now declines 5 of 15
privacy jobs (0 before), three of them in situations it never practised. See the round-2 report.

Job sets are corrected when a review finds an unfair job, and results from older versions are dropped.

## The idea

1. A request arrives: a late order, a wrong invoice, a return, low stock, a changed order.
2. An agent reads company policy, looks things up in Odoo and acts, using a small set of tools.
3. Money limits are enforced inside the tools, so no prompt can talk its way past them.
4. The judge compares every business record before and after. The change must match the expected
   change exactly: missing work fails, and so does an unwanted side effect.
5. Next: a small open model learns from verified jobs, and hands over when it is unsure.

## Run it (Windows)

Needs the Odoo 19 source in `runtime/odoo` and PostgreSQL 17 binaries in `runtime/pg_new`.

```powershell
.venv\Scripts\python -m understudy.seed install      # once, slow
.venv\Scripts\python -m understudy.services start
.venv\Scripts\python -m understudy.seed fill         # builds the fictional company
.venv\Scripts\python -m understudy.seed fill-hard    # builds the larger one
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m understudy.services stop
```

Everything runs on your machine, bound to `127.0.0.1`. The company and its customers are fictional.

## Layout

| File | Purpose |
|---|---|
| `understudy/company.py` | The company: catalogue, customers, history, policies |
| `understudy/seed.py` | Builds that company inside Odoo |
| `understudy/tools.py` | What an agent is allowed to do |
| `understudy/tasks.py` | 20 jobs, each with an expected result and a reference solution |
| `understudy/hard.py` | A larger company and 160 harder jobs, generated from rules |
| `understudy/agent.py`, `understudy/run.py` | The agent loop, and the runner that scores a model |
| `understudy/judge.py` | Compares records and decides pass or fail |
| `docs/superpowers/` | Design and build plan |
