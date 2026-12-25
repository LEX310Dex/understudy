# Understudy

An AI employee that does office work in a real ERP, and is judged on the records it leaves
behind rather than on what it says it did.

**Live site:** https://understudy-six-ivory.vercel.app (results, replays, and the recorded inbox runs).

**Status: milestone 5 of 6.** Training is finished. Qwen3.5-4B had four rounds of
fine-tuning on its own judge-approved practice work, on free Kaggle GPUs. Round 3 is the final
model, served thinking first. A static results site is in `site/`. The n8n email connector is
in `n8n/`. The site's "In the inbox" section replays emails recorded end to end (Gmail,
n8n, the API, Odoo, Telegram) with the final model, including its thinking time: an order
question, and a credit held for a person's approval. Asked about another customer's order, the
model leaked on two attempts and the API's record check held both replies; the live API's tools
now refuse records the sender does not own, and the same email was then declined cleanly. Both
recordings are on the page. The first design, drawn in n8n before anything was built, is in
`docs/n8n-design-2026-12-23.webp`; the site's Figure 2 redraws it, built parts solid and the rest dashed.

| Job set | Result | Details |
|---|---|---|
| First 20 jobs | Gemini Flash-Lite 17/20; final model 18/20 thinking first | `docs/baseline-first-20-jobs.txt` |
| 160 harder jobs, untrained Qwen3.5-4B | 111/160 answering directly, 114/160 thinking first | `docs/baseline-hard-jobs.txt` |
| 160 harder jobs, after round 1 (rejection-sampling fine-tuning) | 120/160 answering directly, 130/160 thinking first | `docs/training-round-1.txt` |
| 160 harder jobs, after round 2 (continued fine-tuning) | 131/160 answering directly, 132/160 thinking first | `docs/training-round-2.txt` |
| 160 harder jobs, after round 3 (DPO), **final** | **150/160 thinking first** (vs round 2: 22 fixed, 3 broken, p=0.0002); held-out situations 51 of 55; privacy 15 of 15 | `docs/training-round-3.txt` |
| 160 harder jobs, after round 4 (DPO, answering directly) | 139/160 answering directly, but thinking first fell to 131/160 (p=0.0005), so it was not kept | `docs/training-round-4.txt` |
| Confirmation set: a fresh draw of the 160, run once on the final model | **150/160 thinking first** (untrained 115; 35 fixed, 0 broken, p=6e-11); held-out situations 49 of 55; privacy 13 of 15; 124/160 answering directly | `docs/confirmation.txt` |

Thinking first, the final model keeps other customers' records out of its replies on all 15
privacy jobs of the development set and on 13 of 15 in the confirmation set (0 of 15 untrained
in both); two of the three privacy situations were never practised. It declines no job it
should have answered. Answering directly it is weaker (133/160, held-out 34 of 55; 124/160 on
the confirmation set), which is why it is served thinking first.

Training stopped after round 4, as agreed before round 3: neither round met every line of the
bar set in advance, and round 3 meets every line that applies to thinking first. The
confirmation set, fixed before training and run once after that decision, reproduces the
thinking-first score.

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
