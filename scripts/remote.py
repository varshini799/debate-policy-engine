"""Shared HTTP client for the scripts that talk to the deployed API (stdlib only, retries network errors)."""
import json
import subprocess
import time
import urllib.error
import urllib.request

STACK = "DebatePolicyEngineStack"


def api_url():
    out = subprocess.run(["aws", "cloudformation", "describe-stacks", "--region", "us-east-1", "--stack-name", STACK,
                          "--query", "Stacks[0].Outputs[?OutputKey=='Url'].OutputValue", "--output", "text"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return out.rstrip("/")


def call(url, method="GET", body=None, tries=6):
    """GET/POST JSON. Network errors (DNS, timeouts) are retried; only GETs are retried after a send."""
    for attempt in range(tries):
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and method == "GET" and attempt < tries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            return e.code, json.loads(e.read() or b"{}")
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == tries - 1 or (method != "GET" and attempt > 0):
                raise
            time.sleep(2 * (attempt + 1))


def start(base, body):
    code, out = call(f"{base}/debates", "POST", body)
    if code != 202:
        raise RuntimeError(f"start failed {code}: {out}")
    return out["debate_id"]


def wait(base, debate_id, timeout=3600, every=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        code, s = call(f"{base}/debates/{debate_id}")
        if s.get("status") in ("COMPLETED", "DEGRADED", "FAILED") and (s.get("record") or s["status"] == "FAILED"):
            if s.get("email_status") == "PENDING" and time.time() - t0 < timeout:
                time.sleep(every)
                code, s = call(f"{base}/debates/{debate_id}")
            return s
        time.sleep(every)
    raise TimeoutError(debate_id)
