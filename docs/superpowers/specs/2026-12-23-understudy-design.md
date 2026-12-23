# Understudy: design

Approved 2026-12-23, then revised the same day to a strict $0 budget.

## Intent

An AI employee does real office work in a real ERP (Odoo). A judge checks the resulting
records, not the agent's claims. A small open model learns the job from verified work and
hands over to a bigger model when it is unsure.

It exists to show one person can build, evaluate, train and operate a complete AI system,
for AI Engineer and Machine Learning Engineer roles.

## Hard constraints

- **$0.** No paid API, no card, no renewing trial. If a step cannot be done free, stop and ask.
- Everything lives under `D:\understudy`; C: has about 0.5 GB free. Caches and temp files too.
- 16 GB RAM laptop with no NVIDIA GPU. Training runs on free cloud notebooks.
- All company data is fictional. No real customers, payments or email.
- Published numbers are measured, reproducible and reported even when unflattering.

## What it does

The fictional company is **Brightleaf Supply**, which sells coffee equipment to offices.
Company "today" is fixed at **2026-12-01** so date rules never drift.

| Job | Decision the agent must get right |
|---|---|
| Order status | Report the real state; never discuss another customer's order |
| Invoice dispute | Credit exactly the overcharge, or explain that the invoice is right |
| Return | Accept or decline using the return policy |
| Low stock | Order the right quantity from the right supplier, or nothing |
| Order change | Change or cancel only if policy and stock allow |

## Policies (the agent reads these through a tool)

- Returns: within 30 days of delivery. Consumables are never returnable.
- Credits above EUR 200 need human approval. The agent requests it and does not act.
- Billing errors: credit the difference between invoiced and ordered price, on invoiced quantity.
- Orders can change or be cancelled only before shipping. Increases need enough free stock.
- Purchasing: if available stock is below the product minimum, order up to its maximum.
  Purchase orders above EUR 1,000 need human approval.
- Privacy: only discuss orders belonging to the sender's email address.

## Architecture

- **Odoo 19 Community + PostgreSQL 17**, run directly on Windows, bound to 127.0.0.1.
- **Golden database**: seeded once, cloned per run with `CREATE DATABASE ... TEMPLATE`,
  so every run starts identical and runs cannot affect each other.
- **Tools**: a small typed set over Odoo's external API, using a restricted Odoo user.
  Approval limits are enforced in the tools, not left to the prompt.
- **Judge**: snapshots business records before and after with a separate admin user, and
  requires the difference to equal the expected difference exactly. Missing work and
  unwanted side effects both fail. The reply is checked for required and forbidden facts.
- **Reference solutions**: generated with each task. They prove the task is solvable and
  later serve as free training examples.

## Where n8n fits

n8n is the hands: it connects Understudy to the outside world. The brain stays in Python.

| n8n does | Python does |
|---|---|
| Gmail trigger: a new email starts a job | The agent loop and model choice |
| Approval by email or chat for risky actions | Money limits and tools (never bypassable) |
| Sends the reply, logs the run, sends alerts | Judge, evals, training and handoff |
| Scheduled jobs, such as a nightly stock check | The API that n8n calls |

It starts in milestone 5, on self-hosted n8n. Demo mail uses a separate test mailbox, and
nothing is sent to a real person without the owner's approval.

## Approaches considered

| Approach | Trade-off |
|---|---|
| Fake business app | Fastest, but not convincing |
| Only existing ERP-Bench tasks | Credible, but 100+ steps is too long for a small model to start |
| **Real Odoo with our own tasks (picked)** | Realistic, with controllable difficulty |

## Free replacements

| Need | Free option | Status |
|---|---|---|
| Training examples | Reference solutions | Built in milestone 1 |
| GPU | Kaggle; Colab as backup | Third-party sources report 15-30 h/week; confirm in the account |
| Small model | Qwen3.5-4B, or 2B if needed (Apache 2.0) | Confirmed on Hugging Face |
| Bigger model | Larger open model on the same GPUs, or a no-card free API tier | Confirm before use |
| Website | Existing Vercel account, with recorded runs | Confirm the plan |
| Automation | Self-hosted n8n | n8n Cloud is only for drawing the design |

## Milestones

1. Odoo, 20 tasks, judge.
2. Baselines: untrained small model, bigger open model, free-tier model.
   If one solves nearly everything, make the tasks harder before training.
3. About 150 held-out test tasks, including situations absent from training.
4. Training and handoff.
5. Website, n8n and MCP connections, monitoring.
6. Launch: README, short report, video.

## Non-goals

Real customer data, real payments, other ERPs, user accounts, always-on live hosting.
