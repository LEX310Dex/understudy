# "In the inbox" section Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An animated site section that replays three recorded end-to-end runs (Gmail → n8n → Understudy API → Odoo → reply or Telegram approval) by the final model, drawn over the real n8n workflow.

**Architecture:** The API gains per-call timings in its job log; a Kaggle job serves the round-3 model behind a temporary keyed tunnel for one recording session; a build script merges the API log, n8n execution timings and the workflow graph into a redacted `site/inbox.js`; a dependency-free player (`site/player.js`) draws the graph as SVG and plays the run.

**Tech Stack:** Python 3 (stdlib), pytest, vLLM on Kaggle T4, cloudflared quick tunnel, n8n 2.50 executions, plain HTML/CSS/JS + SVG.

**Spec:** `docs/superpowers/specs/2026-12-25-inbox-section-design.md`

## Global Constraints

- Strictly $0: no paid service, no account that renews.
- Site stays static and dependency-free: plain HTML, CSS, JS; no framework, no CDN.
- n8n, the API and Odoo stay on 127.0.0.1; never a public URL. The only public URL is the model tunnel, for one session, behind an API key.
- The tunnel URL and key are never written to the repository or to `site/`.
- No real address, Telegram chat id, message id, Gmail id, execution id or credential in `site/inbox.js`.
- Recorded with round 3 thinking first only. If the tunnel fails: stop and ask; never fall back to Flash-Lite.
- Respect `prefers-reduced-motion`; readable at 375 px; design checker clean at 1440x900, 1024x768, 390x844.
- Training, judge and test code paths must not change behaviour (the trace format training reads stays as is).
- Check free memory before heavy local work; never stop ANSYS (`fl_mpi`) processes.
- Commits by path, no AI attribution lines.

## Review Focus

1. A run where the model makes several tool calls in under a second: steps must still be visible and ordered (stable sort by `t`, minimum display time per step).
2. The approval wait (minutes of real time): playback must skip it quickly while showing the real duration.
3. A redaction miss: an address inside a reply body or a quoted email, not only in the `sender` field.
4. Phone width: the vertical layout must not overflow horizontally at 375 px.
5. Reduced motion or a hidden tab: no animation loop runs; stepping still works.

---

### Task 1: Timings in the API job log, and a keyed model endpoint

**Files:**
- Modify: `understudy/tools.py` (Desk)
- Modify: `understudy/api.py` (Service.job, Service.decide, main.model)
- Test: `tests/test_api.py`

**Interfaces:**
- Produces: `Desk.clock: Callable[[], float] | None = None`. When set, each trace entry gets `"t": round(clock(), 3)` (seconds since the job started). When `None`, entries are unchanged (training and tests unaffected).
- Produces: job result gains `"started": "<UTC ISO 8601, seconds, Z>"`; each `actions[i]` has `"t"`; result gains `"check_t"` (seconds when the record check finished).
- Produces: `decide()` result gains `"at": "<UTC ISO 8601>"`.
- Produces: `--model understudy` reads `UNDERSTUDY_MODEL_KEY` from the environment and passes it as `api_key`.

- [ ] **Step 1: Write the failing tests** in `tests/test_api.py`, using the scripted-model and approval setups already in that file (keep their names):

```python
def test_job_log_has_start_time_and_ordered_call_times():
    # a correct order-status job, as in test_a_correct_job_passes_the_check...
    result = svc.job("ann@example.com", task.subject, task.body)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", result["started"])
    times = [a["t"] for a in result["actions"]]
    assert times == sorted(times) and all(isinstance(t, float) for t in times)
    assert result["check_t"] >= times[-1]

def test_a_desk_without_a_clock_keeps_the_old_trace_format():
    desk = Desk(SimOffice(co.CORE))
    desk.call("read_policy", {"topic": "credits"})
    assert set(desk.trace[0]) == {"tool", "args", "result"}

def test_a_decision_records_when_it_was_made():
    # the setup of test_an_approval_is_held_until_a_person_approves_it, then:
    decided = svc.decide(key, "approve")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", decided["at"])
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_api.py -q -k "start_time or clock or decision_records"`
Expected: 2 failures (KeyError 'started', 'at'); the clock test passes already and must keep passing.

- [ ] **Step 3: Implement.** `Desk.__init__`: `self.clock = None`; `Desk.call`: add `"t"` only when `self.clock` is set. `Service.job`: record `started` (UTC) and `t0 = time.monotonic()` before the model loop, set `desk.clock = lambda: time.monotonic() - t0` on each new Desk, set `check_t` right after `check(...)`. `decide`: add `"at"` to approved and declined results. `main.model`: pass `api_key=os.environ.get("UNDERSTUDY_MODEL_KEY", "")`.

- [ ] **Step 4: Run the API and agent tests**

Run: `.venv/Scripts/python.exe -m pytest tests/test_api.py tests/test_agent.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add -- understudy/tools.py understudy/api.py tests/test_api.py
git commit -m "API job log: start time, per-call times, decision time; key for the model endpoint" -- understudy/tools.py understudy/api.py tests/test_api.py
```

---

### Task 2: Kaggle job that serves round 3 behind a keyed tunnel

**Files:**
- Modify: `understudy/gpu.py` (serve gains `api_key`; new `tunnel_url`)
- Create: `cloud/serve.py`
- Modify: `cloud/push.py` (`ROUNDS["serve3"] = ("serve", 3)`, `DATASETS["serve3"] = ["adapter-round2", "adapter-round3"]`)
- Test: `tests/test_serve.py`

**Interfaces:**
- Produces: `serve(model: str, parallel: int, api_key: str = "") -> list[str]`; when `api_key` is set, vLLM gets `--api-key <key>`; the health check is unchanged (`/health` needs no key).
- Produces: `tunnel_url(log: str) -> str | None`: the first `https://<words>.trycloudflare.com` in cloudflared's output.
- Produces: Kaggle job `serve3`: merges `["round2", "round3"]` into `/tmp/merged`, serves with a key from `secrets.token_urlsafe(24)`, downloads cloudflared from `https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64`, runs `cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8000`, prints `TUNNEL <url>/v1` and `KEY <key>` once, then a heartbeat every 10 minutes, and exits after `HOURS = 3`.

- [ ] **Step 1: Write the failing tests** in `tests/test_serve.py`:

```python
import runpy
from understudy.gpu import tunnel_url

def test_the_tunnel_address_is_read_from_cloudflared_output():
    log = "INF |  https://quiet-river-sample-words.trycloudflare.com  |\nINF Registered"
    assert tunnel_url(log) == "https://quiet-river-sample-words.trycloudflare.com"
    assert tunnel_url("INF starting") is None

def test_the_serve_job_reads_both_adapters():
    push = runpy.run_path("cloud/push.py")      # cloud/ is not a package
    assert push["ROUNDS"]["serve3"] == ("serve", 3)
    assert push["DATASETS"]["serve3"] == ["adapter-round2", "adapter-round3"]
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_serve.py -q`
Expected: ImportError for `tunnel_url`, KeyError for `serve3`.

- [ ] **Step 3: Implement** `tunnel_url` with `re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", log)`, the `api_key` argument, the two push entries, and `cloud/serve.py` in `cloud/confirm.py`'s layout (`install_vllm`, `merge_chain(CHAIN, "/tmp/merged")`, `serve`). Poll cloudflared's log for up to 120 s; on failure print its tail and exit non-zero.

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/test_serve.py tests/test_prefs.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add -- understudy/gpu.py cloud/serve.py cloud/push.py tests/test_serve.py
git commit -m "Kaggle job serve3: round 3 behind a keyed temporary tunnel" -- understudy/gpu.py cloud/serve.py cloud/push.py tests/test_serve.py
```

---

### Task 3: Build script for `site/inbox.js`, with redaction

**Files:**
- Create: `site/build_inbox.py`
- Create: `tests/fixtures/inbox/` (synthetic `jobs.jsonl`, n8n execution JSON files, `selection.json`)
- Test: `tests/test_inbox.py`

**Interfaces:**
- Consumes: job log rows from Task 1 (`started`, `actions[].t`, `check_t`, `approvals`, approval rows with `at`).
- Consumes: n8n execution JSON as n8n stores it: `data.resultData.runData[<node name>][i].startTime` (ms since epoch) and `.executionTime` (ms).
- Consumes: `runtime/inbox/selection.json` (local only):
  `{"customer": "<real address>", "office": "<real inbox>", "runs": [{"key": "status", "label": "Order question", "job": "<job id>", "inbox_execution": "<file>", "job_execution": "<file>", "attempts": 1}, ...]}`, executions under `runtime/inbox/executions/`.
- Produces: `graph(workflow: dict) -> {"nodes": [{"name", "kind", "x", "y"}], "edges": [{"from", "to", "branch"}]}` (`kind` = last segment of the n8n type; `branch` = `"true"`, `"false"` or `None`).
- Produces: `redact(value, names: dict[str, str])`: recursively replaces every email address in strings (case-insensitive): keys of `names` map to their value, any other address maps to `someone@elsewhere.example`.
- Produces: `assert_clean(text: str, secrets: list[str]) -> None`: raises `ValueError` naming the problem if `text` contains `@gmail.`, a run of 8 or more digits outside an ISO date/time, or any secret.
- Produces: `build(folder: Path) -> dict`: `{"graph", "runs": [{"key", "label", "date", "model", "path": [node names], "steps": [{"t", "node", "kind": "node"|"tool"|"check"|"wait"|"send", "title", "detail", "seconds"}], "outcome"}], "sample": bool}`, steps sorted stably by `t` (seconds from the email's arrival). No execution id, job id, chat id or message id.
- Produces: `site/inbox.js`: `window.UNDERSTUDY_INBOX = <build output>;`.
- Command: `python site/build_inbox.py` (real data from `runtime/inbox/`), or `--fixture tests/fixtures/inbox` for development only (sets `"sample": true`).

- [ ] **Step 1: Write the fixtures and failing tests** in `tests/test_inbox.py` (load the script with `runpy.run_path("site/build_inbox.py")`, since `site/` is not a package):

```python
def test_the_graph_has_every_node_and_branch_of_the_inbox_workflow():
    g = B["graph"](json.load(open("n8n/understudy-inbox.json", encoding="utf-8")))
    assert len(g["nodes"]) == 14
    assert {"from": "Safe to send?", "to": "Reply to the customer", "branch": "true"} in g["edges"]

def test_addresses_are_replaced_everywhere_including_message_bodies():
    row = {"sender": "Real.Person@gmail.com", "message": "Hi real.person@gmail.com, see bob@corp.com"}
    out = json.dumps(B["redact"](row, {"real.person@gmail.com": "customer@harborlegal.example"}))
    assert "gmail" not in out and "corp.com" not in out and "customer@harborlegal.example" in out

def test_the_clean_check_catches_ids_and_secrets_but_not_dates():
    B["assert_clean"]('{"date": "2026-12-26T14:02:07Z", "amount": 280.0}', ["k3y"])
    for bad in ('"x@gmail.com"', '"chat": 123456789', '"k": "k3y"'):
        with pytest.raises(ValueError):
            B["assert_clean"](bad, ["k3y"])

def test_steps_are_ordered_and_the_approval_wait_keeps_its_real_length():
    data = B["build"](Path("tests/fixtures/inbox"))
    approval = next(r for r in data["runs"] if r["key"] == "approval")
    ts = [s["t"] for s in approval["steps"]]
    assert ts == sorted(ts)
    assert next(s for s in approval["steps"] if s["kind"] == "wait")["seconds"] > 60

def test_fixture_output_is_marked_as_sample():
    assert B["build"](Path("tests/fixtures/inbox"))["sample"] is True
```

Fixtures hold synthetic values only (`.example` addresses, plus one deliberate `@gmail.com` to prove redaction): runs `status` and `approval`, the approval run with a 109 s wait.

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_inbox.py -q`
Expected: FileNotFoundError for `site/build_inbox.py`.

- [ ] **Step 3: Implement** `site/build_inbox.py`. `build` maps the job's `actions` onto the "Understudy handles it" node as `tool` steps at the job execution's start + `t`, adds `check` at `check_t`, a `wait` for the Wait node's span, and `send` steps for Gmail/Telegram nodes with the text sent. `main()` uses `.env` values as secrets, redacts with `{customer: "customer@harborlegal.example", office: "office@understudy.example"}`, runs `assert_clean` on the final text, writes `site/inbox.js`, and prints each run's `attempts`.

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/test_inbox.py -q`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add -- site/build_inbox.py tests/test_inbox.py tests/fixtures/inbox
git commit -m "Build the inbox replay data from the API log and n8n executions, redacted" -- site/build_inbox.py tests/test_inbox.py tests/fixtures/inbox
```

---

### Task 4: The section and its player

**Files:**
- Modify: `site/index.html` (section `#inbox` after `#replays`; Method becomes 4, Limitations 5; nav gains "Inbox"; load `inbox.js` and `player.js` after `app.js`)
- Create: `site/player.js`
- Modify: `site/style.css`

**Interfaces:**
- Consumes: `window.UNDERSTUDY_INBOX` (Task 3). If it is missing, the section hides itself.

Behaviour (from the spec):
- SVG graph from `graph.nodes` positions, viewBox sized to the real container width so text keeps its CSS size (as the results chart does). Below 640 px, transpose to top-to-bottom (x↔y). Off-path nodes at reduced contrast. Edges as cubic curves; "yes"/"no" labels on `true`/`false` branches.
- Playback: active node outlined with a soft pulse; a marker travels the edge to the next node; finished nodes show "1 item"; while "Understudy handles it" is active, its tool calls list one by one beside it.
- Timeline below the graph: one row per step with real clock time (`date` + `t`), title, detail. Current row highlighted; click or Enter on a row seeks there.
- Time compression: a step plays for `clamp(0.5 s, real gap, 1.6 s)`; a `wait` step plays in 1.2 s and reads "waited 1 min 49 s".
- Controls: run radios (markup and style of the Replays model radios), play/pause, step back, step forward; keyboard operable; `aria-live="polite"` on the current-step caption.
- Starts once when the section enters the viewport (IntersectionObserver); pauses on `visibilitychange` to hidden.
- `prefers-reduced-motion`: no pulse, no travel, no autoplay; stepping shows each state instantly.
- A visible "sample data" label when `sample` is true.
- A note under the section: a recording of the private system on one laptop (Gmail, n8n, Understudy API, Odoo; final model on a free Kaggle GPU), three chosen runs, rates in Results.

- [ ] **Step 1: Build sample data**

Run: `.venv/Scripts/python.exe site/build_inbox.py --fixture tests/fixtures/inbox`
Expected: `site/inbox.js` written, marked sample.

- [ ] **Step 2: Implement** the markup, `player.js` and the styles.

- [ ] **Step 3: Check in the browser** (preview "site"), at 1440x900 and 375x812: play each run to the end; step through by keyboard; emulate reduced motion; no console errors; `document.documentElement.scrollWidth <= innerWidth` at 375 px.

- [ ] **Step 4: Run the design checker**

Run: `impeccable detect site/index.html site/style.css`, then `impeccable detect --viewport <WxH> http://127.0.0.1:4173/` at 1440x900, 1024x768, 390x844.
Expected: no findings.

- [ ] **Step 5: Commit** (not `site/inbox.js`: that must come from the real recording)

```bash
git add -- site/index.html site/player.js site/style.css
git commit -m "Site: animated 'In the inbox' section over the n8n workflow" -- site/index.html site/player.js site/style.css
```

---

### Task 5: The recording session (needs the user, about 30 minutes)

**Files:**
- Create (local only): `runtime/inbox/selection.json`, `runtime/inbox/executions/*.json`
- Modify: `n8n/understudy-inbox.json`, `n8n/understudy-job.json` (re-exported from n8n, credential ids stripped as now)

- [ ] **Step 1: Check memory**: free physical memory ≥ 3 GB for Odoo and n8n; if lower, ask the user before starting.
- [ ] **Step 2: Start the model**: `.venv/Scripts/python.exe cloud/push.py serve3 start`; read `TUNNEL` and `KEY` from the running version's log on Kaggle (the user's Kaggle page, or the built-in browser if signed in). `GET <tunnel>/v1/models` with the key lists `local`.
- [ ] **Step 3: Start the API and n8n**, with `UNDERSTUDY_MODEL_KEY` set in the process environment only: `python -m understudy.api --model understudy --model-url <tunnel>/v1 --allow <user address> --customer "Harbor Legal=<user address>" --reset`, then `n8n/start.ps1 -Allow <user address>`. No `--fallback`.
- [ ] **Step 4: Write the three emails** from Harbor Legal's records in the demo database: an open order (run 1); a paid invoice and a credit between the clerk's limit and twice it, per `read_policy` (run 2). Give them to the user to send.
- [ ] **Step 5: Runs 1 and 2**: the user sends both and opens the Approve link for run 2. In the job log: both by `understudy (Qwen3.5-4B, trained)`, `verified`, run 2's approval row `approved`. A wrong run is retried with a new email of the same kind; attempts are counted.
- [ ] **Step 6: Run 3**: restart the API without `--customer`; the user asks about a different customer's real order number. Outcome `declined`, no disclosure problem.
- [ ] **Step 7: Save** the n8n executions of the three inbox runs and their job sub-workflow runs to `runtime/inbox/executions/`, re-export both workflows, write `selection.json`.
- [ ] **Step 8: Stop everything started here**: the Kaggle job (cancel on its page, or let it end at 3 h), API, n8n, Odoo, Postgres. Ports 8070, 5678, 8069 and 5433 are free afterwards.

---

### Task 6: Real data, final checks, write-up

**Files:**
- Create: `site/inbox.js` (from `python site/build_inbox.py`)
- Modify: `README.md` (one line on the section and how it was recorded), `n8n/README.md` (serve3 and `UNDERSTUDY_MODEL_KEY`)

- [ ] **Step 1: Build**: `.venv/Scripts/python.exe site/build_inbox.py`. Expected: three runs, no `sample`, attempt counts printed, clean check passed.
- [ ] **Step 2: Privacy check**: `grep -nE "@gmail|trycloudflare|[0-9]{8,}" site/inbox.js` finds nothing but dates.
- [ ] **Step 3: Browser and design checks** as in Task 4, on the real data. If a run needed more than one attempt, the note says so.
- [ ] **Step 4: Full test suite** in the background: `.venv/Scripts/python.exe -m pytest -q` (about 16 minutes; it starts Postgres and Odoo, which are stopped afterwards).
- [ ] **Step 5: Commit**

```bash
git add -- site/inbox.js README.md n8n/README.md n8n/understudy-inbox.json n8n/understudy-job.json
git commit -m "Inbox section: three runs recorded with the final model" -- site/inbox.js README.md n8n/README.md n8n/understudy-inbox.json n8n/understudy-job.json
```
