"""Cloud offload runner - executes queued jobs in the cloud and writes results back to the repo.

Every job produces results/<id>/_receipt.json so the local machine can verify
that the cloud finished and pull the artifacts. No job is ever considered done
without a receipt on disk.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
import ssl
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PENDING = ROOT / "jobs" / "pending"
DONE = ROOT / "jobs" / "done"
RESULTS = ROOT / "results"
MAX_JOBS = 4
DEFAULT_TIMEOUT = 180
CTX = ssl._create_unverified_context()


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_receipt(job_id, status, started_ts, started_epoch, payload_info, out_dir, log_text, extra=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file() and p.name != "_receipt.json":
            files.append({"path": str(p.relative_to(out_dir)).replace("\\", "/"), "bytes": p.stat().st_size})
    rec = {
        "id": job_id,
        "status": status,
        "started_at": started_ts,
        "finished_at": utcnow(),
        "duration_sec": round(time.time() - started_epoch, 2),
        "runner": "github-actions",
        "runner_os": os.name,
        "payload": payload_info,
        "files": files,
        "stdout_tail": log_text[-4000:],
    }
    if extra:
        rec.update(extra)
    (out_dir / "_receipt.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = [
        f"# Cloud Result: {job_id}",
        "",
        f"- status: **{status}**",
        f"- finished: {rec['finished_at']}",
        f"- duration: {rec['duration_sec']}s",
        f"- files: {len(files)}",
        "",
        "## Files",
    ]
    for f in files:
        summary.append(f"- `{f['path']}` ({f['bytes']} bytes)")
    summary += ["", "## Log tail", "", "```", rec["stdout_tail"][-2000:], "```"]
    (out_dir / "RESULT.md").write_text("\n".join(summary), encoding="utf-8")
    return rec


def run_cmd(cmd, cwd, timeout, env):
    try:
        p = subprocess.run(
            cmd, cwd=str(cwd), env=env, shell=True, capture_output=True,
            text=True, timeout=timeout, errors="replace",
        )
        return p.returncode, (p.stdout or "") + ("\n[stderr]\n" + p.stderr if p.stderr else "")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"") if isinstance(e.stdout, bytes) else (e.stdout or "")
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, str(out) + f"\n[TIMEOUT after {timeout}s]"


def execute_job(job_path):
    job = json.loads(job_path.read_text(encoding="utf-8"))
    job_id = str(job.get("id") or job_path.stem)
    payload = job.get("payload") or {}
    jtype = str(job.get("type") or "python").lower()
    timeout = int(job.get("timeout") or DEFAULT_TIMEOUT)
    started_ts = utcnow()
    started_epoch = time.time()
    out_dir = RESULTS / job_id
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["CLOUD_JOB_ID"] = job_id
    env["CLOUD_RESULT_DIR"] = str(out_dir)
    log = ""
    status = "ok"
    extra = {}

    try:
        if jtype == "noop":
            log = "cloud runner alive\n"
            (out_dir / "hello.txt").write_text(f"cloud ok {started_ts}\n", encoding="utf-8")
        elif jtype == "python":
            for rel, content in (payload.get("files") or {}).items():
                fp = out_dir / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content, encoding="utf-8")
            code = payload.get("code") or ""
            script = out_dir / (payload.get("entry") or "job.py")
            if not script.exists():
                script.write_text(code, encoding="utf-8")
            rc, log = run_cmd(f'"{sys.executable}" "{script}"', out_dir, timeout, env)
            status = "ok" if rc == 0 else "failed"
            extra["exit_code"] = rc
        elif jtype == "shell":
            cmd = payload.get("cmd") or ""
            rc, log = run_cmd(cmd, out_dir, timeout, env)
            status = "ok" if rc == 0 else "failed"
            extra["exit_code"] = rc
        elif jtype == "fetch":
            urls = payload.get("urls") or []
            rows = []
            for i, u in enumerate(urls):
                try:
                    req = urllib.request.Request(str(u), headers={"User-Agent": "Mozilla/5.0 cloud-offload"})
                    with urllib.request.urlopen(req, timeout=min(20, timeout), context=CTX) as r:
                        body = r.read(2 * 1024 * 1024)
                        ct = r.headers.get("Content-Type", "")
                        name = f"fetch_{i:03d}.txt"
                        text = body.decode("utf-8", "replace")
                        (out_dir / name).write_text(text, encoding="utf-8")
                        rows.append({"url": str(u), "status": r.status, "content_type": ct, "bytes": len(body), "file": name})
                except Exception as e:
                    rows.append({"url": str(u), "status": "error", "error": str(e)})
            (out_dir / "index.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
            log = f"fetched {len(rows)} urls, ok={sum(1 for r in rows if r.get('status') == 200)}"
            extra["fetch_summary"] = {"total": len(rows), "ok": sum(1 for r in rows if r.get("status") == 200)}
        else:
            status = "failed"
            log = f"unknown job type: {jtype}"
    except Exception:
        status = "error"
        log = traceback.format_exc()

    rec = write_receipt(job_id, status, started_ts, started_epoch, {"type": jtype, "keys": list(payload.keys())}, out_dir, log, extra)
    DONE.mkdir(parents=True, exist_ok=True)
    shutil.move(str(job_path), str(DONE / job_path.name))
    print(f"[{status}] {job_id} -> {out_dir} ({len(rec['files'])} files)")


def main():
    PENDING.mkdir(parents=True, exist_ok=True)
    DONE.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    jobs = sorted(PENDING.glob("*.json"))
    print(f"cloud-offload runner {utcnow()} pending={len(jobs)}")
    for jp in jobs[:MAX_JOBS]:
        execute_job(jp)
    print("done")


if __name__ == "__main__":
    main()
