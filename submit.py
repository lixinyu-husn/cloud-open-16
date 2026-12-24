"""Submit a job to the cloud offload repo. Local machine only uploads the job spec."""
import argparse
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from git_helper import git as _git, sync_and_push

ROOT = Path(__file__).resolve().parent
PENDING = ROOT / "jobs" / "pending"


def git(*args):
    return _git(*args).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", default="noop", choices=["noop", "python", "shell", "fetch"])
    ap.add_argument("--code", default="")
    ap.add_argument("--cmd", default="")
    ap.add_argument("--urls", nargs="*", default=[])
    ap.add_argument("--code-file", default="")
    ap.add_argument("--id", default="")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--job", default="", help="path to a full job JSON file")
    args = ap.parse_args()

    PENDING.mkdir(parents=True, exist_ok=True)
    if args.job:
        job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    else:
        payload = {}
        if args.type == "python":
            code = Path(args.code_file).read_text(encoding="utf-8") if args.code_file else args.code
            payload["code"] = code
        elif args.type == "shell":
            payload["cmd"] = args.cmd
        elif args.type == "fetch":
            payload["urls"] = args.urls
        job = {"type": args.type, "payload": payload, "timeout": args.timeout}
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    job_id = str(job.get("id") or f"{ts}-{args.type}")
    job["id"] = job_id
    job.setdefault("created_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    job.setdefault("created_by", "local-submit")
    # 并发派单同秒同 id 时不覆盖：文件名带短随机后缀（RULE-224 效率守护）
    fp = PENDING / f"{ts}-{uuid.uuid4().hex[:8]}-{job_id.replace('/', '_')}.json"
    fp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")

    sync_and_push(f"submit {job_id}")
    print(json.dumps({"submitted": job_id, "type": job["type"], "expect_result": f"AI-Hub/cloud-results/{job_id}/RESULT.md"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
