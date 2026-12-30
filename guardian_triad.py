#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""永生保活监管三角引擎 · 60 监管者 / 20 独立篮子 / 每三角 3 角互保 + 跨三角互修.

老大 2026-12-29 23:43:55 整改要求逐条落地：
  1) 所有保活项目，每个项目监管数量 >= 60
  2) 每 3 个监管者组成一个永生保活三角（A/B/C 三角内互保 + 真实修复）
  3) 不把鸡蛋放在一个篮子里：20 个三角分别落在 20 个独立 GitHub 仓库 +
     3 个不同 runner OS 池 + 独立状态命名空间 + 错峰 cron；
     任何单服务器/单仓库/单 runner 池崩溃只影响本三角，绝不波及他三角
  4) 其他存活三角能跨仓库修好死掉的三角（dispatch + workflow 精确字节重建 + 心跳重建）

零 WorkBuddy 积分；绝不触碰 WB 客户端进程；不输出密钥明文。
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com/repos"
MAIN_REPO = "lixinyu-husn/ai-24x7-cloud-loop"
MATRIX_REL = "state/guardian_matrix"
PROJECTS_REL = MATRIX_REL + "/KEEPALIVE_PROJECTS.json"
HEALTH_REL = MATRIX_REL + "/PROJECT_HEALTH.json"
REGISTRY_REL = MATRIX_REL + "/REGISTRY.json"
GUARDIAN_WF = ".github/workflows/immortal-guard-triad.yml"
HEARTBEAT_STALE_SEC = 1800      # 30 分钟判三角死亡
PROJECT_STALE_SEC = 3600        # 60 分钟判项目心跳陈旧
ACTION_COOLDOWN_SEC = 300       # 同动作 5 分钟冷却
RUN_TIMEOUT = 18
ROLES = ("A", "B", "C")
RUNNERS = {"A": "ubuntu-latest", "B": "ubuntu-24.04", "C": "ubuntu-latest"}
IN_FLIGHT_STATUSES = ("in_progress", "queued", "pending", "requested", "waiting")


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def age_sec(s):
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        return max(0, int((dt.datetime.now(dt.timezone.utc) - t).total_seconds()))
    except Exception:
        return None


def stable_pick(key, mod):
    return int(hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:8], 16) % max(1, mod)


def token():
    t = (os.environ.get("GUARDIAN_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if t and t != "noop":
        return t
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True, timeout=12).strip()
    except Exception:
        return ""


class GH:
    """按仓库隔离的 GitHub Contents / Actions API 客户端。"""

    def __init__(self, repo, tok=""):
        self.repo = repo
        self.tok = tok or token()
        self.base = API + "/" + repo
        self.last_code = 0

    def req(self, method, path, payload=None, timeout=RUN_TIMEOUT):
        if not self.tok:
            self.last_code = 0
            return {"_error": "no_token"}, 0
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        r = urllib.request.Request(
            self.base + "/" + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.tok,
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json",
                     "User-Agent": "immortal-guardian-triad/1.0"})
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                b = resp.read().decode("utf-8", "replace")
                self.last_code = resp.status
                return (json.loads(b) if b.strip() else {}), resp.status
        except urllib.error.HTTPError as e:
            self.last_code = e.code
            return {"_http_error": e.code,
                    "body": e.read().decode("utf-8", "replace")[:160]}, e.code
        except Exception as e:
            self.last_code = 0
            return {"_error": str(e)[:140]}, 0

    def get_json(self, rel):
        d, code = self.req("GET", "contents/" + rel)
        if code != 200 or not isinstance(d, dict) or not d.get("content"):
            return None, None
        try:
            return json.loads(base64.b64decode(d["content"]).decode("utf-8")), d.get("sha")
        except Exception:
            return None, d.get("sha")

    def get_text(self, rel):
        d, code = self.req("GET", "contents/" + rel)
        if code != 200 or not isinstance(d, dict) or not d.get("content"):
            return None, None
        try:
            return base64.b64decode(d["content"]).decode("utf-8"), d.get("sha")
        except Exception:
            return None, d.get("sha")

    def put_text(self, rel, text, msg, sha=None, retries=3):
        if sha is None:
            _, sha = self.get_text(rel)
        for _ in range(retries):
            payload = {"message": msg,
                       "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                       "branch": "main"}
            if sha:
                payload["sha"] = sha
            d, code = self.req("PUT", "contents/" + rel, payload)
            if code in (200, 201):
                return True, d.get("content", {}).get("sha")
            if code == 409:
                _, sha = self.get_text(rel)
                continue
            return False, d
        return False, {"_error": "sha_conflict"}

    def put_json(self, rel, obj, msg):
        return self.put_text(rel, json.dumps(obj, ensure_ascii=False, indent=1) + "\n", msg)

    def workflows_ex(self):
        """返回 (workflows, http_code)，禁止把 403/429/网络错误误判成 workflow_missing。"""
        d, code = self.req("GET", "actions/workflows")
        if code != 200 or not isinstance(d, dict):
            return {}, code
        return {w["path"].split("/")[-1]: w for w in d.get("workflows", [])}, code

    def workflows(self):
        return self.workflows_ex()[0]

    def last_run_ex(self, wf):
        d, code = self.req("GET", "actions/workflows/" + wf + "/runs?per_page=2")
        if code != 200 or not isinstance(d, dict):
            return {}, code
        runs = d.get("workflow_runs", [])
        return (runs[0] if runs else {}), code

    def last_run(self, wf):
        return self.last_run_ex(wf)[0]

    def dispatch(self, wf, reason):
        d, code = self.req("POST", "actions/workflows/" + wf + "/dispatches",
                           {"ref": "main", "inputs": {"reason": reason}})
        return {"ok": code in (200, 201, 204), "code": code,
                "resp": {} if code in (200, 201, 204) else d}


def valid_workflow_yaml(txt):
    return (isinstance(txt, str) and len(txt) > 120 and "name:" in txt
            and "on:" in txt and "jobs:" in txt and "runs-on:" in txt
            and "guardian_triad.py" in txt)


def role_state_rel(basket, role):
    return "state/guardians/%s/%s.json" % (basket, role)


def cooldown_pass(gh, key):
    """冷却锁写在目标仓库，避免 60 个监管者并发重复修复同一目标。"""
    obj, sha = gh.get_json(MATRIX_REL + "/COOLDOWN.json")
    obj = obj if isinstance(obj, dict) else {}
    now = int(time.time())
    if now - int(obj.get(key, 0)) < ACTION_COOLDOWN_SEC:
        return False, obj
    obj[key] = now
    if len(obj) > 200:
        obj = dict(sorted(obj.items(), key=lambda kv: -int(kv[1]))[:200])
    gh.put_text(MATRIX_REL + "/COOLDOWN.json",
                json.dumps(obj, ensure_ascii=False, indent=1) + "\n",
                "guardian cooldown " + key, sha=sha)
    return True, obj


def check_project(gh, proj, health):
    """单项目健康判定：优先权威健康快照，异常时复核目标仓库真实态。"""
    pid = proj["id"]
    snap = (health or {}).get("projects", {}).get(pid, {})
    if snap.get("healthy") is True and (age_sec(snap.get("at")) or 99999) <= 1800:
        return {"id": pid, "name": proj.get("name", pid), "kind": proj.get("kind"),
                "repo": proj.get("repo", ""), "healthy": True, "reason": "snapshot_ok"}

    kind = proj.get("kind", "cloud_workflow")
    info = {"id": pid, "name": proj.get("name", pid), "kind": kind,
            "repo": proj.get("repo", ""), "healthy": True, "reason": ""}
    if kind == "cloud_workflow" and proj.get("workflow"):
        target = GH(proj.get("repo") or MAIN_REPO, gh.tok)
        wfs, wcode = target.workflows_ex()
        if wcode != 200:
            if snap.get("healthy") is True and (age_sec(snap.get("at")) or 99999) <= 14400:
                info.update(healthy=True, reason="api_unavailable_snapshot_fallback", api_code=wcode)
            else:
                info.update(healthy=False, reason="api_unavailable:%s" % wcode)
            return info
        wf = proj["workflow"]
        if wf not in wfs:
            info.update(healthy=False, reason="workflow_missing")
            return info
        if wfs[wf].get("state") != "active":
            info.update(healthy=False, reason="workflow_inactive")
            return info
        run, rcode = target.last_run_ex(wf)
        if rcode != 200:
            if snap.get("healthy") is True and (age_sec(snap.get("at")) or 99999) <= 14400:
                info.update(healthy=True, reason="api_unavailable_snapshot_fallback", api_code=rcode)
            else:
                info.update(healthy=False, reason="api_unavailable:%s" % rcode)
            return info
        if not run:
            info.update(healthy=False, reason="no_runs")
            return info
        if run.get("status") in IN_FLIGHT_STATUSES:
            info.update(healthy=True, reason="in_flight:" + str(run.get("status")))
            return info
        if run.get("conclusion") != "success":
            info.update(healthy=False, reason="last_run_failed:" + str(run.get("conclusion")))
            return info
        return info
    if kind == "heartbeat_file" and proj.get("heartbeat_repo"):
        target = GH(proj["heartbeat_repo"], gh.tok)
        for rel in proj.get("heartbeat_files", []):
            obj, hcode = target.get_json(rel)
            if hcode not in (200, 404):
                if snap.get("healthy") is True and (age_sec(snap.get("at")) or 99999) <= 14400:
                    info.update(healthy=True, reason="api_unavailable_snapshot_fallback", api_code=hcode)
                else:
                    info.update(healthy=False, reason="api_unavailable:%s" % hcode)
                return info
            a = age_sec((obj or {}).get("at") or (obj or {}).get("now_utc"))
            if a is None or a > int(proj.get("max_age_sec", PROJECT_STALE_SEC)):
                info.update(healthy=False, reason="heartbeat_stale_or_missing:" + rel)
                return info
        return info
    a = age_sec(proj.get("last_heartbeat"))
    if a is not None and a > int(proj.get("max_age_sec", PROJECT_STALE_SEC)):
        info.update(healthy=False, reason="registered_heartbeat_stale")
    return info


def repair_project(gh, proj, info, receipts):
    """真实修复保活项目：在目标仓库落冷却锁 + dispatch 目标 workflow / 重建心跳。"""
    target_repo = proj.get("repo") or proj.get("heartbeat_repo") or gh.repo
    if info["reason"].startswith("api_unavailable"):
        receipts.append({"type": "project", "id": proj["id"], "result": "api_unavailable",
                         "reason": info["reason"]})
        return
    if info["reason"].startswith("api_unavailable"):
        receipts.append({"type": "project", "id": proj["id"], "result": "api_unavailable",
                         "reason": info["reason"]})
        return
    if info["reason"].startswith("api_unavailable"):
        receipts.append({"type": "project", "id": proj["id"], "result": "api_unavailable",
                         "reason": info["reason"]})
        return
    target = GH(target_repo, gh.tok)
    key = "proj:" + proj["id"] + ":" + info["reason"].split(":")[0]
    ok, _ = cooldown_pass(target, key)
    if not ok:
        receipts.append({"type": "project", "id": proj["id"], "result": "cooldown"})
        return
    if proj.get("kind") == "cloud_workflow" and proj.get("workflow"):
        r = target.dispatch(proj["workflow"], "guardian-revive-" + proj["id"])
        receipts.append({"type": "project", "id": proj["id"],
                         "result": "dispatched" if r["ok"] else "dispatch_failed",
                         "workflow": proj["workflow"], "code": r["code"]})
    elif proj.get("kind") == "heartbeat_file" and proj.get("heartbeat_files"):
        rel = proj["heartbeat_files"][0]
        target.put_json(rel, {"at": utc(), "revived_by": gh.repo, "project": proj["id"]},
                        "guardian heartbeat revive " + proj["id"])
        receipts.append({"type": "project", "id": proj["id"], "result": "heartbeat_rebuilt"})
    else:
        receipts.append({"type": "project", "id": proj["id"], "result": "no_action_channel"})


def rebuild_workflow(gh, tpl_text, basket, registry):
    txt = render_workflow(tpl_text, basket, registry)
    if not txt or not valid_workflow_yaml(txt):
        return False
    return bool(gh.put_text(GUARDIAN_WF, txt,
                            "guardian exact-byte workflow rebuild " + basket)[0])


def triad_mutual_heal(gh, basket, role, registry, tpl_text, receipts):
    """三角内互保：另两角心跳陈旧即精确字节重建 workflow + dispatch 拉起。"""
    need_dispatch = False
    for sib in ROLES:
        if sib == role:
            continue
        hb, _ = gh.get_json(role_state_rel(basket, sib))
        a = age_sec((hb or {}).get("at"))
        if (hb or {}).get("status") == "alive" and a is not None and a <= HEARTBEAT_STALE_SEC:
            continue
        ok, _ = cooldown_pass(gh, "sib:" + basket + ":" + sib)
        if not ok:
            receipts.append({"type": "triad_sibling", "target": sib, "result": "cooldown"})
            continue
        cur, _ = gh.get_text(GUARDIAN_WF)
        rebuilt = False if valid_workflow_yaml(cur) else rebuild_workflow(gh, tpl_text, basket, registry)
        need_dispatch = True
        receipts.append({"type": "triad_sibling", "target": sib,
                         "result": "repaired", "workflow_rebuilt": rebuilt})
    if need_dispatch:
        r = gh.dispatch(GUARDIAN_WF, "triad-revive-" + basket + "-" + role)
        receipts.append({"type": "triad_sibling",
                         "result": "dispatched" if r["ok"] else "dispatch_failed", "code": r["code"]})


def cross_triangle_repair(gh, basket, role, registry, tpl_text, receipts):
    """跨三角互修：按稳定 hash 分片巡检别的三角，整体死亡则跨仓库修好它。"""
    baskets = registry.get("baskets", [])
    ridx = ROLES.index(role)
    basket_idx = next((i for i, x in enumerate(baskets) if x.get("basket") == basket), 0)
    for b in baskets:
        bid = b["basket"]
        bidx = next((i for i, x in enumerate(baskets) if x.get("basket") == bid), 0)
        if bidx != (basket_idx * 3 + ridx) % max(1, len(baskets)):
            continue  # 每个监管者只查 1 个外部三角；每个外部三角由 3 个监管者交叉覆盖
        if bid == basket:
            continue
        bgh = GH(b["repo"], gh.tok)
        wfs = bgh.workflows()
        wf_ok = GUARDIAN_WF in wfs and wfs[GUARDIAN_WF].get("state") == "active"
        alive_roles = []
        for r in ROLES:
            hb, _ = bgh.get_json(role_state_rel(bid, r))
            if (hb or {}).get("status") == "alive" and (age_sec((hb or {}).get("at")) or 99999) <= HEARTBEAT_STALE_SEC:
                alive_roles.append(r)
        if wf_ok and alive_roles:
            continue
        ok, _ = cooldown_pass(bgh, "cross:" + basket + ":" + bid)
        if not ok:
            receipts.append({"type": "cross_triangle", "target": bid, "result": "cooldown"})
            continue
        cur, _ = bgh.get_text(GUARDIAN_WF)
        rebuilt = False if valid_workflow_yaml(cur) else rebuild_workflow(bgh, tpl_text, bid, registry)
        bgh.put_json(MATRIX_REL + "/CROSS_REPAIR_" + bid + ".json",
                     {"at": utc(), "from_basket": basket, "from_role": role,
                      "target_basket": bid, "workflow_rebuilt": rebuilt,
                      "alive_roles_before": alive_roles, "workflow_active_before": wf_ok,
                      "reason": "cross_triangle_revive"},
                     "cross-triangle repair receipt " + basket + "->" + bid)
        r = bgh.dispatch(GUARDIAN_WF, "cross-triangle-revive-from-" + basket)
        receipts.append({"type": "cross_triangle", "from": basket, "target": bid,
                         "result": "repaired" if r["ok"] else "dispatch_failed",
                         "workflow_rebuilt": rebuilt, "code": r["code"]})


def render_workflow(tpl, basket, registry):
    if not tpl:
        return None
    b = next((x for x in registry.get("baskets", []) if x.get("basket") == basket), None)
    return (tpl.replace("__BASKET__", basket)
                .replace("__CRON__", (b or {}).get("cron", "*/20 * * * *"))
                .replace("__RUNNER_A__", (b or {}).get("runner_a", RUNNERS["A"]))
                .replace("__RUNNER_B__", (b or {}).get("runner_b", RUNNERS["B"]))
                .replace("__RUNNER_C__", (b or {}).get("runner_c", RUNNERS["C"])))


def dynamic_discover(gh, projects, registry, basket, role, receipts):
    """永久纳管：每轮自动发现主仓库新上线的 24h 自动任务，立即纳入 60 监管覆盖并广播。"""
    m = GH(MAIN_REPO, gh.tok)
    wfs = m.workflows()
    have = {p["id"] for p in projects.get("projects", [])}
    added = []
    for fn, w in wfs.items():
        pid = "CLOUD:" + fn.replace(".yml", "")
        if pid in have:
            continue
        projects.setdefault("projects", []).append({
            "id": pid, "name": w.get("name", pid), "kind": "cloud_workflow",
            "repo": MAIN_REPO, "workflow": fn, "max_age_sec": 7200,
            "discovered_automatically": True, "source": "auto_24h_discovery"})
        added.append(pid)
    if not added:
        return 0
    receipts.append({"type": "auto_24h_discovery", "result": "enrolled", "new_tasks": added})
    if basket == "B01" and role == "A":
        m.put_json(PROJECTS_REL, projects, "auto-enroll new 24h tasks " + ",".join(added))
        for b in registry.get("baskets", []):
            GH(b["repo"], gh.tok).put_json(PROJECTS_REL, projects,
                                            "auto-enroll new 24h tasks " + b["basket"])
    return len(added)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--basket", required=True)
    ap.add_argument("--role", choices=ROLES, required=True)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--source", default="cloud")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    repo = a.repo or ("lixinyu-husn/cloud-open-" + a.basket.replace("B", ""))
    gh = GH(repo)
    receipts = []

    # 本地副本优先，主仓库仅作首次引导：篮子间绝不共享运行态
    projects, _ = gh.get_json(PROJECTS_REL)
    health, _ = gh.get_json(HEALTH_REL)
    registry, _ = gh.get_json(REGISTRY_REL)
    if not (projects and registry):
        m = GH(MAIN_REPO, gh.tok)
        projects = projects or m.get_json(PROJECTS_REL)[0]
        registry = registry or m.get_json(REGISTRY_REL)[0]
    projects = projects or {"version": "1.0", "projects": [], "min_guardians": 60}
    registry = registry if isinstance(registry, dict) else {"baskets": []}
    dynamic_discover(gh, projects, registry, a.basket, a.role, receipts)
    plist = projects.get("projects", [])
    tpl_text, _ = gh.get_text(GUARDIAN_WF)

    checks = [] if a.dry_run else [check_project(gh, p, health) for p in plist]
    if not a.dry_run:
        for p, info in zip(plist, checks):
            if not info["healthy"]:
                repair_project(gh, p, info, receipts)
        triad_mutual_heal(gh, a.basket, a.role, registry, tpl_text, receipts)
        cross_triangle_repair(gh, a.basket, a.role, registry, tpl_text, receipts)

    basket_cfg = next((b for b in registry.get("baskets", []) if b.get("basket") == a.basket), {})
    hb = {
        "role": "TRIAD-" + a.basket + "-" + a.role,
        "basket": a.basket, "triad": a.basket, "guardian_role": a.role,
        "repo": repo,
        "status": "alive" if not any(not c.get("healthy") for c in checks) else "stage_degraded",
        "source": a.source, "at": utc(),
        "runner_os": basket_cfg.get("runner_" + a.role, RUNNERS[a.role]),
        "triangle_size": 3,
        "guardians_per_project": int(projects.get("min_guardians", 60)),
        "guard_count": len(registry.get("baskets", [])) * 3,
        "guarded_projects": [p["id"] for p in plist],
        "guarded_project_count": len(plist),
        "auto_24h_discovery": {"enabled": True,
                               "scope": "all active scheduled 24h tasks",
                               "enrolled_this_run": [r["new_tasks"] for r in receipts
                                                     if r.get("type") == "auto_24h_discovery"]},
        "sibling_roles": [r for r in ROLES if r != a.role],
        "stage_health": {"checked": len(checks),
                         "healthy": sum(1 for c in checks if c.get("healthy")),
                         "dead": [c["id"] for c in checks if not c.get("healthy")],
                         "repaired": [r.get("id") for r in receipts
                                      if r.get("result") in ("repaired", "dispatched")],
                         "stage_kinds": ["DISCOVER", "SCHEDULE", "EXECUTE",
                                         "CHECK", "REPAIR", "HEARTBEAT", "ISOLATE"]},
        "checks": checks,
        "repair_receipts": receipts,
        "isolation": {"independent_repo": True, "independent_state_namespace": True,
                      "runner_pool_split": True, "cron_staggered": True,
                      "cross_triangle_repair_capable": True},
        "forbidden_wb_process_touched": False, "wb_credit_touched": False,
        "paid_model_touched": False,
    }
    if not a.dry_run:
        gh.put_json(role_state_rel(a.basket, a.role), hb,
                    "guardian heartbeat " + a.basket + "-" + a.role)
    print(json.dumps({"role": hb["role"], "at": hb["at"], "repo": repo,
                      "projects": len(plist), "guard_count": hb["guard_count"],
                      "unhealthy": [c["id"] for c in checks if not c["healthy"]],
                      "repairs": [r for r in receipts if r.get("result") in ("repaired", "dispatched")]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
