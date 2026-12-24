"""Git transport helper v2: atomic transaction lock + conflict auto-resolution.

RULE-196/197/228: no token on disk, no overlapping git trees, no half-finished rebase.
"""
import base64
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = ROOT.name
MIRROR = "https://ghproxy.net/https://github.com/lixinyu-husn/" + NAME + ".git"
REPO = "lixinyu-husn/" + NAME
LOCK = ROOT / ".git" / "fleet_op.lock"
GIT_TIMEOUT = 60

_REMOTE_READY = False
_AUTH_HDR = None


def ensure_remote():
    global _REMOTE_READY
    if _REMOTE_READY:
        return
    subprocess.run(["git", "remote", "set-url", "origin", MIRROR], cwd=str(ROOT), check=True,
                   capture_output=True)
    _REMOTE_READY = True


def auth_header():
    global _AUTH_HDR
    if _AUTH_HDR is None:
        tok = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
        _AUTH_HDR = "Authorization: Basic " + base64.b64encode(("x-access-token:" + tok).encode()).decode()
    return _AUTH_HDR


sys.path.insert(0, "C:/Users/mzy/AI-Hub/cloud-offload")
from cloud_lock import file_lock


class repo_lock(file_lock):
    def __init__(self, wait=90, stale=300):
        super().__init__(LOCK, wait=wait)


def _raw(*args, check=True, env=None):
    ensure_remote()
    cmd = ["git", "-c", "http.extraheader=" + auth_header(), *args]
    e = dict(os.environ)
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           errors="replace", timeout=GIT_TIMEOUT, env=e)
    except subprocess.TimeoutExpired:
        raise RuntimeError("git %s timed out after %ds in %s" % (" ".join(args), GIT_TIMEOUT, ROOT))
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), (p.stdout + p.stderr)[-400:]))
    return p


def git(*args, check=True, env=None):
    with repo_lock():
        return _raw(*args, check=check, env=env)


def _rebase_continue():
    """Resolve task-data conflicts in favor of local commit (rebase --theirs = local)."""
    for _ in range(5):
        p = _raw("diff", "--name-only", "--diff-filter=U", check=False)
        files = [x.strip() for x in (p.stdout or "").splitlines() if x.strip()]
        if not files:
            return True
        for f in files:
            if f.startswith(("jobs/", "results/", "state/")) or f.endswith("_receipt.json"):
                _raw("checkout", "--theirs", "--", f, check=False)
            else:
                _raw("checkout", "--ours", "--", f, check=False)
        _raw("add", "-A", check=False)
        c = _raw("rebase", "--continue", check=False, env={"GIT_EDITOR": "true"})
        if c.returncode == 0:
            return True
    return False


def sync_and_push(msg="local sync"):
    """Single atomic transaction: lock held across commit/rebase/push; never leaves rebase dirty."""
    with repo_lock():
        _raw("add", "-A")
        staged = _raw("diff", "--cached", "--quiet", check=False)
        if staged.returncode != 0:
            _raw("commit", "-m", msg)
        head = _raw("ls-remote", "--heads", "origin", "main", check=False)
        if "refs/heads/main" in (head.stdout or ""):
            r = _raw("pull", "--rebase", "origin", "main", check=False, env={"GIT_EDITOR": "true"})
            if r.returncode != 0:
                try:
                    ok = _rebase_continue()
                except Exception:
                    ok = False
                if not ok:
                    _raw("rebase", "--abort", check=False)
                    raise RuntimeError("atomic rebase failed and aborted cleanly: %s" % (r.stdout + r.stderr)[-300:])
        for attempt in range(4):
            p = _raw("push", "-u", "origin", "main", check=False)
            if p.returncode == 0:
                verify = _raw("ls-remote", "--heads", "origin", "main", check=False)
                if "refs/heads/main" in (verify.stdout or ""):
                    return
            time.sleep(3 * (attempt + 1))
        raise RuntimeError("push failed after retries in " + NAME)
