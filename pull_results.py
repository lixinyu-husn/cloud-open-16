"""Pull cloud results back to the local machine and maintain an inbox manifest."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from git_helper import git as _git, sync_and_push

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
STATE = ROOT / "state" / "processed.json"
LOCAL_OUT = Path("C:/Users/mzy/AI-Hub/cloud-results")
INBOX = LOCAL_OUT / "inbox.json"


def git(*args):
    return _git(*args).stdout.strip()


def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_state(d):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def pull_once():
    sync_and_push("local sync before cloud pull")
    state = load_state()
    LOCAL_OUT.mkdir(parents=True, exist_ok=True)
    synced = []
    for rec_file in sorted(RESULTS.glob("*/_receipt.json")):
        try:
            raw = rec_file.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            job_id = rec_file.parent.name
            if state.get(job_id) == digest:
                continue
            rec = json.loads(raw.decode("utf-8"))
            dest = LOCAL_OUT / job_id
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(rec_file.parent, dest)
            state[job_id] = digest
            synced.append({"id": job_id, "status": rec.get("status"), "finished_at": rec.get("finished_at"), "files": len(rec.get("files") or [])})
        except Exception as e:
            print(f"[WARN] {rec_file}: {e}", file=sys.stderr)
    save_state(state)
    inbox = []
    for rec_file in sorted(RESULTS.glob("*/_receipt.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            rec = json.loads(rec_file.read_text(encoding="utf-8"))
            inbox.append({
                "id": rec.get("id"),
                "status": rec.get("status"),
                "finished_at": rec.get("finished_at"),
                "files": [f["path"] for f in (rec.get("files") or [])],
                "local_dir": str(LOCAL_OUT / rec_file.parent.name),
            })
        except Exception:
            pass
    INBOX.write_text(json.dumps({"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "count": len(inbox), "items": inbox}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"synced_now": synced, "inbox_total": len(inbox), "inbox": str(INBOX)}, ensure_ascii=False))
    return synced


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=int, default=0, help="loop interval seconds; 0 = once")
    args = ap.parse_args()
    if args.loop <= 0:
        pull_once()
        return
    while True:
        try:
            pull_once()
        except Exception as e:
            print(f"[ERR] {datetime.now(timezone.utc).isoformat()} {e}", file=sys.stderr)
        time.sleep(args.loop)


if __name__ == "__main__":
    main()
