"""Live end-to-end check against REAL models: upload fixture(s), run a chat task, print results.
Usage: uv run python scripts/live_task_check.py <fixture> [<fixture2>...] -m "message" [--port 8770]
Starts its own temporary server (temp data dir), so it never touches your real data."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT.parent / "fixtures"


def call(base, path, body=None, files=None):
    if files:
        b = uuid.uuid4().hex
        data = b""
        for fn, content in files:
            data += (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fn}"\r\n\r\n').encode() + content + b"\r\n"
        data += f"--{b}--\r\n".encode()
        req = urllib.request.Request(base + path, data=data, headers={"content-type": f"multipart/form-data; boundary={b}"})
    else:
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json"}, method="POST" if body is not None else "GET")
    return json.load(urllib.request.urlopen(req, timeout=180))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("fixtures", nargs="+")
    ap.add_argument("-m", "--message", required=True)
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--timeout", type=int, default=420)
    a = ap.parse_args()
    base = f"http://localhost:{a.port}"
    env = {**os.environ, "DATA_DIR": tempfile.mkdtemp(prefix="docagent-live-")}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(a.port)], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                call(base, "/health")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        docs = [call(base, "/documents/upload", files=[(f, (FIX / f).read_bytes())]) for f in a.fixtures]
        for d in docs:
            print(f"uploaded {d['name']}: {d['detected_family']} / {d['source_format']} / {d['language']}")
        t = call(base, "/tasks", {"document_id": docs[0]["id"], "document_ids": [d["id"] for d in docs[1:]], "message": a.message})
        end = time.time() + a.timeout
        while time.time() < end:
            time.sleep(3)
            task = call(base, f"/tasks/{t['id']}")
            if task["status"] not in ("queued", "running"):
                break
        print("status:", task["status"], "| plan:", (task["plan"] or {}).get("strategy"), [x["agent"] for x in (task["plan"] or {}).get("tasks", [])])
        print("ANSWER:", ((task.get("output") or {}).get("answer") or task.get("error") or "")[:700])
        print("\nFINDINGS:")
        for d in docs:
            for f in call(base, f"/documents/{d['id']}/findings"):
                rv = f.get("review")
                print(f"- [{f['severity']}/{f['finding_type']}] {f['description'][:110]}" + (f"  => REVIEW {rv['verdict']} ({rv['reviewer']}): {rv['reason'][:80]}" if rv else ""))
        print("\nPROPOSALS:")
        for p in call(base, f"/documents/{docs[0]['id']}/proposals"):
            rv = p["validation"].get("review")
            print(f"- {p['operation']} alts={len(p['alternatives'])} facts={p['validation']['fact_preservation']} {json.dumps(p['alternatives'][0]['content'], ensure_ascii=False)[:90]}" + (f"  => REVIEW {rv['verdict']} ({rv['reviewer']}): {rv['reason'][:80]}" if rv else ""))
        q = call(base, f"/documents/{docs[0]['id']}/quality")
        print("quality:", {d["dimension"]: (d["status"], d["findings"]) for d in q["dimensions"]})
        sse = urllib.request.urlopen(base + f"/tasks/{t['id']}/events", timeout=30).read().decode()
        for line in sse.splitlines():
            if line.startswith("data: ") and ('"model_error"' in line or '"fallback"' in line or '"review_result"' in line or '"cooldown_skip"' in line):
                ev = json.loads(line[6:])
                print("  EVENT", {k: v for k, v in ev.items() if k in ("event", "agent", "kind", "model", "reason", "message", "attempt", "from_model", "to_model", "status", "reviewer", "reviewed")})
        print("agents:", [(k["agent"], k["exit_reason"], k["tokens"]) for k in call(base, f"/tasks/{t['id']}/agents")])
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
