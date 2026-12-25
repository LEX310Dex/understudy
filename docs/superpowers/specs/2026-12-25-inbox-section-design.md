# "In the inbox": the agent at work, start to finish (design)

Date: 2026-12-25. Status: approved in conversation; the calls marked *(my call)* are open to
correction.

## Intent

The site shows test scores and single-job replays. It does not yet show the whole system at work:
a real email arriving in a real inbox, n8n passing it on, the trained clerk working in Odoo, the
record check, and the reply or the approval on Telegram. This section shows that, animated the way
an n8n execution lights up node by node, so a visitor (mostly recruiters for AI and ML engineering
roles) watches one run from start to finish.

It is a recording. Nothing on the public page calls n8n, the API or Odoo, and no computer has to
stay on for it to work.

## Goals

- A new section, "In the inbox", after Replays, in the site's existing style.
- A drawing of the real n8n workflow (`n8n/understudy-inbox.json`), animated: the active node lights
  up, a marker travels along each connection, finished nodes show what they passed on, as in n8n.
- Three recorded runs, each from the first email to the last message:
  1. A customer asks about an order and gets an email reply.
  2. A credit above the clerk's limit is held for approval on Telegram; it is approved, the credit
     is posted in Odoo, and the customer gets a follow-up email.
  3. A stranger asks about another customer's order and is declined without being told anything.
- For each run, a timeline with real times: email received, each tool call the clerk made and what
  it returned, the record check, exactly what was sent (email or Telegram text), and the Odoo
  records that changed.
- Recorded with the final model (round 3, thinking first), the model the rest of the page is about.

## Non-goals

- A live demo or a "try it" form. That needs a server that is always on, and is out of scope.
- Showing the n8n editor itself, or every node property.
- New measurements. The three runs illustrate the system; the rates stay in Results.

## Anti-goals (a failure even if it works)

- A recording made with Gemini Flash-Lite shown as the trained model.
- Any real address, Telegram chat id, message id or credential on the public page.
- A demo-video look: autoplaying motion that cannot be paused, read or followed with a keyboard.
- Animation that hides the data. Every step must be readable when paused.
- Implying the three runs are typical. They are chosen examples, and the section says so.

## Constraints

- Strictly $0. No paid service, no account that renews.
- The site stays static and dependency-free: plain HTML, CSS and JS, no framework, no CDN, no build
  step beyond `site/build_data.py`.
- n8n, the API and Odoo stay on this laptop, never on a public URL.
- The laptop has no NVIDIA GPU and often runs ANSYS; check free memory before heavy local work.
- Respect `prefers-reduced-motion`; work at 375 px wide; pass the design checker at 1440, 1024 and
  390 px.

## Approaches

| | How | Trade-off |
|---|---|---|
| **A (chosen)** | Draw the workflow as SVG from the node positions and connections in `understudy-inbox.json`, in the site's style, and play the recorded run over it with plain JS. | Full control over timing, data panels, accessibility and mobile; no dependency; matches the site. More code to write. |
| B | Embed n8n's own canvas (`n8n-demo` web component). | Looks exactly like n8n, but loads scripts from a CDN, cannot play a recorded run step by step, and clashes with the site's style. |
| C | A screen recording of the n8n editor during a run. | Quick, but heavy, blurry on phones, not readable or searchable, and reads as a demo video. |

A was chosen *(my call)*: the user asked for "animated like n8n", and only A can animate the real
graph while keeping each step's data readable.

## Design

### What the visitor sees

```
 In the inbox                                       ( 1 Order question | 2 Credit approval | 3 Stranger )

  [Gmail]──●──▶[Read the email]──▶[Understudy API]──▶[Reply allowed?]──yes──▶[Send reply]
                                       │                    └──no──▶[Telegram draft]
                                       └──approval──▶[Ask on Telegram]──▶[Wait]──▶[Carry out]──▶[Follow-up]

  ▶ Play   ━━━━━━━━━━━●━━━━━━━━━━━  0:42 of 2:13 (real time)

  14:02:07  Email received       "Hi, could you credit €280 on INV/2026/0142 ..."
  14:02:08  get_invoice           INV/2026/0142, €1,120.00, paid
  14:02:11  request_approval      credit €280.00 (limit €200)
  14:02:12  Record check          nothing changed in Odoo, nothing disclosed
  14:02:12  Telegram              "Approve credit of €280.00 on INV/2026/0142? ..."
  14:04:01  Approved              credit posted: INV/2026/0142, €280.00
  14:04:03  Email sent            "The credit of €280.00 is now posted ..."
```

(Node names, tools and values above are placeholders; the real ones come from the workflow and the
recording.)

- **Graph**: every node of the inbox workflow, drawn from its n8n position. Nodes not on the
  current run's path stay faint. *(my call)*
- **Motion**: the active node gets an outline and a soft pulse; a marker travels along the edge to
  the next node; a finished node shows a small count ("1 item"), as n8n does. The Understudy API
  node, while active, lists the clerk's tool calls one by one under it. *(my call)*
- **Timeline**: below the graph, one row per step, real clock times. The row of the current step
  is highlighted, and selecting a row moves playback there. Long waits (the Telegram approval) are
  shown as "waited 1 min 49 s" and skipped quickly in playback. Playback time is compressed; the
  real time is always shown. *(my call)*
- **Controls**: run selector (same radio style as Replays), play/pause, step back and forward,
  keyboard operable. Playback starts the first time the section scrolls into view, once.
- **Reduced motion**: no travel or pulse; steps appear in place as the user steps through.
- **Phone width**: the graph is laid out top to bottom instead of left to right, using the same
  nodes and edges. *(my call)*
- **Note under the section**: says it is a recording of the system running privately on one laptop
  (Gmail, n8n, the Understudy API and Odoo, with the final model on a free Kaggle GPU), that the
  three runs are chosen examples, and points to Results for rates. Exact wording left to the
  builder.

### Recording the runs

- **Model**: round 3, thinking first, served by vLLM on a free Kaggle T4 for one session, reached
  from the laptop's API through a free Cloudflare quick tunnel (no account), protected by an API
  key generated inside the session. The tunnel URL and key are read from the running notebook's
  log and never written to the repository. *(my call)* If the tunnel cannot be made to work, stop
  and ask; do not fall back to Flash-Lite silently.
- **Session**: the user is needed for about 30 minutes: start n8n and the API, send three emails
  from the allowed address, and open the Approve link for run 2. For run 3 the API is restarted
  without the `--customer` mapping, so the same address is a stranger. *(my call)*
- **Timing data**: today the API logs the clerk's tool calls without times. Add a time offset to
  each trace entry and the job's start time, in the API's job log. n8n keeps per-node start times
  and durations for each execution; those are read after the session through the n8n API.
- **The emails**: written to match three situations from the test set (an order status question, a
  credit above the limit, a stranger asking about another customer's order), so the runs connect to
  the measured results.
- **If the model gets a run wrong**: record it again with a new email of the same kind; keep a count
  of attempts and print it in the build output, so the note can say so if it was not first time.

### Data and privacy

- A new script reads the selected API job log entries and n8n executions and writes
  `site/inbox.js`. It keeps a fixed list of fields; it never copies a raw execution.
- Every address is replaced: the customer address with an `.example` address, the office inbox
  with `office@understudy.example`. Telegram chat and message ids, Gmail ids, OAuth data and
  execution ids are dropped. A test fails the build if `inbox.js` contains `@gmail.`, a digit run
  of 8 or more that is not a date or amount, or any value from `.env`.
- The raw logs stay in `runtime/`, which is not in the repository.

## What is left to the builder

- The exact SVG look of nodes and edges within the site's style, easing curves and playback speed.
- How faint off-path nodes are, and the exact wording of the note and the run labels.
- The vertical layout rules for phones, as long as it is readable at 375 px.

## Notes from the builder check

- `understudy-inbox.json` has 14 nodes, each with an n8n position, and connections from 10 of
  them: the drawing can follow n8n's own layout. The API call sits in the sub-workflow
  `understudy-job.json`, behind the node "Understudy handles it"; that node is the one that lists
  the clerk's tool calls while active.
- Export both published workflows from n8n before drawing: credentials were picked in the editor,
  so node settings may differ from the files in the repository, though not the graph. *(my call)*
- Per-node execution times come from n8n's executions, read through the n8n connection already used
  in this project or its REST API, for the inbox workflow and the job sub-workflow.

## Where the final model is

Round 3 is an adapter on top of round 2, which is an adapter on Qwen3.5-4B: both are needed.
Stored in `models/round2` and `models/round3` on this laptop (101 MB each, not in git) and in the
private Kaggle datasets `understudy-adapter-round2` and `understudy-adapter-round3`.
