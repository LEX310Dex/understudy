# n8n: the connector layer

n8n moves messages; it makes no decisions. The agent, the money limits and the record check run in
the local Python API (`understudy/api.py`, port 8070), the same code the model was trained and
tested with. Everything listens on this machine only.

| Workflow | What it does |
|---|---|
| `understudy-job.json` | Takes one email (webhook `POST /webhook/understudy-job`, or from another workflow), runs it through the API, returns the result. |
| `understudy-inbox.json` | Polls a Gmail inbox. Replies by Gmail only when the API says `send_ok` (an allowed address and a clean record check); otherwise sends you the draft and the reason on Telegram. Credits and purchases above the limit come to Telegram with an Approve and a Decline link; the decision goes back to the API, which carries it out, and the customer gets a follow-up email. |

## Start

```powershell
.\n8n\start.ps1 -Allow you@personal.example
```

The spare Gmail plays the office inbox; the allowed address is the one you send test emails
from, playing the customer.

Then open http://localhost:5678. The first visit asks you to create the n8n owner account (local
only).

## Connect Gmail and Telegram (once, about 10 minutes)

1. **Gmail**: use a spare account. In Google Cloud Console, create a project, enable the Gmail
   API, set the OAuth consent screen to External / Testing with your spare address as a test
   user, and create an OAuth client of type *Web application* with the redirect URI
   `http://localhost:5678/rest/oauth2-credential/callback`. In n8n, add a *Gmail OAuth2*
   credential with that client id and secret and sign in. All free.
2. **Telegram**: message @BotFather, `/newbot`, and paste the token into a *Telegram* credential
   in n8n. Message your bot once, then get your chat id from @userinfobot and put it in the
   `telegramChat` field of the *Read the email* node.
3. Open *Understudy - inbox*, pick the two credentials on the Gmail and Telegram nodes, and
   publish it.

Telegram refuses `localhost` addresses on buttons, so the approval message carries two plain links
and the workflow waits until one is opened. Open it on this laptop. Approving from a phone would
need n8n on a public URL, which would also expose the job webhook, so it is left off.

To make yourself a known customer, so the clerk can look up "your" orders, start the API with
`--customer "Harbor Legal=you@personal.example"` (the address you send from).

Google keeps a Testing-mode sign-in for 7 days; after that, sign in again on the credential.

## With the trained model (for a recording)

The laptop has no GPU, so the final model runs on Kaggle for one session:

```powershell
.venv\Scripts\python.exe cloud\push.py serve3 start
```

The job merges the round-2 and round-3 adapters, serves them with vLLM behind a Cloudflare quick
tunnel (no account), and prints `TUNNEL <url>/v1` and `KEY <key>` once, in its private log on
Kaggle; it stops itself after 3 hours. Keep both out of the repository (`runtime/` is ignored),
then start the API with the key in its environment and no fallback model:

```powershell
$env:UNDERSTUDY_MODEL_KEY = "<key>"
.venv\Scripts\python.exe -m understudy.api --model understudy --model-url <url>/v1 --allow you@personal.example
```

Start n8n on its own (the settings in `start.ps1`, without its API line). The API's job log
(`runtime/api/jobs.jsonl`) times every tool call; `site/build_inbox.py` turns chosen runs into the
site's inbox section.

## Limits

- Pending approvals live in the API's memory; restarting the API drops them.
- The record check is a consistency check, not the full judge: a live email has no expected
  answer. It catches replies that disagree with Odoo and replies about another customer's records.
