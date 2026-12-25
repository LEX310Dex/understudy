"""The serve3 Kaggle job: round 3 behind a keyed tunnel for one recording session."""

import runpy
from pathlib import Path

from understudy.gpu import tunnel_url

ROOT = Path(__file__).resolve().parent.parent


def test_the_tunnel_address_is_read_from_cloudflared_output():
    log = "INF |  https://quiet-river-sample-words.trycloudflare.com  |\nINF Registered"
    assert tunnel_url(log) == "https://quiet-river-sample-words.trycloudflare.com"
    assert tunnel_url("INF starting tunnel") is None


def test_the_serve_job_reads_both_adapters():
    push = runpy.run_path(str(ROOT / "cloud" / "push.py"))  # cloud/ is not a package
    assert push["ROUNDS"]["serve3"] == ("serve", 3)
    assert push["DATASETS"]["serve3"] == ["adapter-round2", "adapter-round3"]
