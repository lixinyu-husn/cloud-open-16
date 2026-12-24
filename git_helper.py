"""Git transport helper: ghproxy mirror + in-memory Basic auth, per-repo lock + timeout.

RULE-196/197: no token on disk, no overlapping git trees, no hung remote-https zombies.
"""
import base64
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MIRROR = "https://ghproxy.net/https://github.com/lixinyu-husn/cloud-open-16.git"
REPO = "lixinyu-husn/cloud-open-16"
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
    """Cache gh token in process memory: never on disk, avoids 7x subprocess per sync."""
    global _AUTH_HDR
    if _AUTH_HDR is None:
        tok = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
        _AUTH_HDR = "Authorization: Basic " + base64.b64encode(("x-access-token:" + tok).encode()).decode()
    return _AUTH_HDR


sys.path.insert(0, "C:/Users/mzy/AI-Hub/cloud-offload")
from cloud_lock import file_lock


class repo_lock(file_lock):
    """OS-level byte lock; never unlinks lock files (safe-delete shim compatible)."""
    def __init__(self, wait=45, stale=240):
        super().__init__(LOCK, wait=wait)


def git(*args, check=True):
    ensure_remote()
    cmd = ["git", "-c", "http.extraheader=" + auth_header(), *args]
    with repo_lock():
        try:
            p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                               errors="replace", timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"git {' '.join(args)} timed out after {GIT_TIMEOUT}s in {ROOT}")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(p.stdout + p.stderr)[-400:]}")
    return p


def sync_and_push(msg="local sync"):
    """Single canonical write path: commit, rebase if remote exists, push, verify remote head."""
    git("add", "-A")
    staged = git("diff", "--cached", "--quiet", check=False)
    if staged.returncode != 0:
        git("commit", "-m", msg)
    head = git("ls-remote", "--heads", "origin", "main", check=False)
    if "refs/heads/main" in (head.stdout or ""):
        git("pull", "--rebase", "origin", "main")
    for attempt in range(4):
        git("push", "-u", "origin", "main")
        verify = git("ls-remote", "--heads", "origin", "main", check=False)
        if "refs/heads/main" in (verify.stdout or ""):
            return
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("push reported ok but remote main missing after retries (mirror visibility lag)")
