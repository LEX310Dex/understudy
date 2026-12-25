# Runs on Kaggle, for one recording session of the site's inbox section.
# Serves the final model (round 3, thinking first is chosen by the caller) to the laptop's API
# through a cloudflared quick tunnel: no account, a new random address each time, and every
# request must carry a key made here. The address and key are printed once, to this private log,
# and nowhere else. The job ends by itself after HOURS.
import secrets
import subprocess
import time

from understudy.gpu import OUT, install_unsloth, install_vllm, merge_chain, serve, shell, tunnel_url

ROUND = globals().get("ROUND", 3)
CHAIN = ["round2", "round3", "round4"][:ROUND - 1]
HOURS = 3
CLOUDFLARED = ("https://github.com/cloudflare/cloudflared/releases/latest/download/"
               "cloudflared-linux-amd64")

install_unsloth()
merge_chain(CHAIN, "/tmp/merged")
install_vllm()
key = secrets.token_urlsafe(24)
serve("/tmp/merged", 4, api_key=key)

shell(f"curl -sSL -o /tmp/cloudflared {CLOUDFLARED} && chmod +x /tmp/cloudflared")
log_path = OUT / "tunnel.log"
tunnel = subprocess.Popen(["/tmp/cloudflared", "tunnel", "--no-autoupdate",
                           "--url", "http://127.0.0.1:8000"],
                          stdout=open(log_path, "w"), stderr=subprocess.STDOUT)
url, deadline = None, time.time() + 120
while url is None and time.time() < deadline and tunnel.poll() is None:
    time.sleep(2)
    url = tunnel_url(log_path.read_text())
if url is None:
    print(log_path.read_text()[-4000:], flush=True)
    raise SystemExit("the tunnel did not start")

print(f"chain {CHAIN}", flush=True)
print(f"TUNNEL {url}/v1", flush=True)
print(f"KEY {key}", flush=True)
ends = time.time() + HOURS * 3600
while time.time() < ends and tunnel.poll() is None:
    time.sleep(600)
    print(f"serving, {max(0, ends - time.time()) / 60:.0f} min left", flush=True)
tunnel.terminate()
print("session over", flush=True)
