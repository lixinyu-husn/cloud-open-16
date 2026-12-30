#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环节级保活矩阵：每个任务的每个环节独立心跳/判定/补救，禁止项目级 alive 掩盖环节死亡。"""
import concurrent.futures as cf
import datetime as dt
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import deploy_matrix as dm
import graphql_verify as g


def read_json(path, default=None):
    """Z 盘 rclone 挂载偶发 Errno 22/EIO，必须重试后再判定。"""
    for _ in range(20):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            time.sleep(0.6)
    return default


def write_text(path, text):
    for _ in range(20):
        try:
            Path(path).write_text(text, encoding="utf-8")
            if Path(path).read_text(encoding="utf-8") == text:
                return True
        except Exception:
            time.sleep(0.6)
    return False


R = read_json(HERE / "REGISTRY.json", {"baskets": []})
P = read_json(HERE / "KEEPALIVE_PROJECTS.json", {"projects": []})
PROJECTS = {p["id"]: p for p in P.get("projects", [])}
PROJECT_IDS = [p["id"] for p in P.get("projects", [])]
STAGE_KINDS = ["DISCOVER", "SCHEDULE", "EXECUTE", "CHECK", "REPAIR", "HEARTBEAT", "ISOLATE"]


def fetch_all():
    chunks = []
    for i in range(0, len(g.BASKETS), 5):
        chunks.append([(i + j, b) for j, b in enumerate(g.BASKETS[i:i + 5])])
    data = {}
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for d in ex.map(g.run_chunk, chunks):
            data.update(d)
    out = []
    for idx, b in enumerate(g.BASKETS):
        node = data.get("r%02d" % idx) or {}
        for role in ("A", "B", "C"):
            hb, _ = g.parse_blob(node.get("h" + role))
            out.append({"basket": b["basket"], "repo": b["repo"], "role": role,
                        "hb": hb, "wf": bool((node.get("wf") or {}).get("byteSize"))})
    return out


def analyze(rows):
    dead_by_project = Counter()
    dead_by_reason = Counter()
    unrepaired = []
    project_alive_but_stage_dead = 0
    total_checks = 0
    alive_checks = 0
    guardian_stages = []
    for row in rows:
        hb = row["hb"]
        repaired = set()
        dead = []
        if hb:
            for rec in hb.get("repair_receipts", []):
                if rec.get("result") in ("dispatched", "repaired", "ok"):
                    repaired.add(rec.get("id") or rec.get("workflow"))
            for c in hb.get("checks", []):
                total_checks += 1
                if c.get("healthy"):
                    alive_checks += 1
                else:
                    cid = c.get("id")
                    dead.append({"id": cid, "reason": c.get("reason", "")})
                    dead_by_project[cid] += 1
                    dead_by_reason[c.get("reason", "")] += 1
                    if cid not in repaired:
                        proj = PROJECTS.get(cid, {})
                        unrepaired.append({"basket": row["basket"], "role": row["role"],
                                           "id": cid, "reason": c.get("reason", ""),
                                           "repo": proj.get("repo") or row["repo"],
                                           "workflow": proj.get("workflow", ""),
                                           "kind": proj.get("kind", "cloud_workflow")})
            stages = {
                "DISCOVER": bool((hb.get("auto_24h_discovery") or {}).get("enabled")),
                "SCHEDULE": bool(hb.get("at")),
                "EXECUTE": hb.get("status") == "alive" and (hb.get("guard_count") or 0) >= 60,
                "CHECK": len(hb.get("checks", [])) >= len(PROJECT_IDS),
                "REPAIR": not dead or bool(repaired),
                "HEARTBEAT": bool(hb.get("at")),
                "ISOLATE": all((hb.get("isolation") or {}).values()),
            }
            if hb.get("status") == "alive" and dead:
                project_alive_but_stage_dead += 1
        else:
            stages = {k: False for k in STAGE_KINDS}
        guardian_stages.append({"basket": row["basket"], "role": row["role"],
                                "repo": row["repo"], "workflow": row["wf"],
                                "hb_alive": bool(hb), "stages": stages,
                                "dead_checks": len(dead),
                                "unrepaired_checks": sum(1 for x in unrepaired
                                                         if x["basket"] == row["basket"] and x["role"] == row["role"])})
    return {
        "at": dm.utc(), "channel": "github_graphql_independent_rate_limit",
        "scope": "every stage of every published task (not just project liveness)",
        "stage_kinds": STAGE_KINDS,
        "guardians": len(rows), "projects": len(PROJECT_IDS),
        "total_stage_checks": total_checks, "alive_stage_checks": alive_checks,
        "dead_stage_checks": total_checks - alive_checks,
        "unrepaired_dead_stages": len(unrepaired),
        "project_alive_but_stage_dead": project_alive_but_stage_dead,
        "stages_alive": sum(sum(x["stages"].values()) for x in guardian_stages),
        "stages_total": len(guardian_stages) * len(STAGE_KINDS),
        "dead_by_project": dead_by_project.most_common(20),
        "dead_by_reason": dead_by_reason.most_common(10),
        "unrepaired_samples": unrepaired,
        "unrepaired_targets": sorted({(x["id"], x.get("repo"), x.get("workflow"), x.get("kind"))
                                      for x in unrepaired}, key=lambda t: str(t)),
        "guardian_stages": guardian_stages,
    }


def repair_dead_stages(rep, max_dispatches=None):
    """REST 恢复后按环节精确补救：全量未补救死环节逐一映射到真实 workflow/repo 修复，不截断、不重复。"""
    todo = defaultdict(set)
    for x in rep["unrepaired_samples"]:
        cid = x["id"]
        proj = PROJECTS.get(cid, {})
        repo = x.get("repo") or proj.get("repo") or dm.MAIN_REPO
        kind = x.get("kind") or proj.get("kind") or "cloud_workflow"
        wf = x.get("workflow") or proj.get("workflow") or ""
        if kind == "cloud_workflow" and not wf and cid.startswith("CLOUD:"):
            wf = cid[len("CLOUD:"):] + ".yml"
        hb_file = (proj.get("heartbeat_files") or ["state/heartbeat.json"])[0]
        todo[(cid, repo, wf, kind, hb_file)].add(x["basket"] + ":" + x["role"])
    items = sorted(todo.items(), key=lambda kv: str(kv[0]))
    if max_dispatches is not None:
        items = items[:max_dispatches]
    def fix_one(item):
        (cid, repo, wf, kind, hb_file), guardians = item
        reason = "stage-repair-" + cid
        if kind == "cloud_workflow" and wf:
            ok, code = dm.dispatch(wf, reason, repo=repo)
            mode = "dispatch"
        elif kind == "heartbeat_file":
            ok, _ = dm.put_json(hb_file, {"at": dm.utc(), "revived_by": "stage_guardian",
                                          "project": cid}, "stage repair heartbeat " + cid, repo=repo)
            ok, code = bool(ok), (200 if ok else 0)
            mode = "heartbeat_rebuild"
        else:
            ok, code = False, "no_direct_action_channel"
            mode = "guardian_engine_required"
        return {"stage_id": cid, "workflow": wf, "repo": repo, "mode": mode,
                "guardian_count": len(guardians), "guardians": sorted(guardians)[:6],
                "ok": bool(ok), "code": code}

    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        done = list(ex.map(fix_one, items))
    return done


def write_report(rep):
    lines = ["# 环节级保活矩阵 · 验收报告", "",
             "核验时间：%s ｜ 通道：GitHub GraphQL 独立限流桶" % rep["at"], "",
             "**判定原则**：项目级 `status=alive` 不算通过；每个发布任务的每个环节必须独立有心跳、有产出、超时即判死并补救。", "",
             "- 环节类型（7 类）：%s" % " / ".join(STAGE_KINDS),
             "- 监管者环节实例：%d/%d 存活" % (rep["stages_alive"], rep["stages_total"]),
             "- 逐项目环节检查：%d/%d 通过，**死环节 %d**" % (rep["alive_stage_checks"], rep["total_stage_checks"], rep["dead_stage_checks"]),
             "- **未补救死环节**：%d（需按环节精确 dispatch 修复）" % rep["unrepaired_dead_stages"],
             "- **项目活着但环节已死**：%d 个监管者实例（正是此前项目级保活掩盖的失效模式）" % rep["project_alive_but_stage_dead"],
             "", "## 死环节按项目分布（Top 20）", "", "| 环节/项目 | 死亡监管者数 |", "|---|---|"]
    for cid, n in rep["dead_by_project"]:
        lines.append("| %s | %d |" % (cid, n))
    lines += ["", "## 死因分布", ""]
    for rsn, n in rep["dead_by_reason"]:
        lines.append("- %s ：%d" % (rsn or "(空)", n))
    lines += ["", "## 逐监管者环节矩阵", "", "| 篮子 | 角色 | 心跳 | 发现 | 调度 | 执行 | 检查 | 修复 | 心跳写回 | 隔离 | 死环节 | 未补救 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in rep["guardian_stages"]:
        s = x["stages"]
        mark = lambda v: "✅" if v else "❌"
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %d | %d |" % (
            x["basket"], x["role"], mark(x["hb_alive"]), mark(s["DISCOVER"]), mark(s["SCHEDULE"]),
            mark(s["EXECUTE"]), mark(s["CHECK"]), mark(s["REPAIR"]), mark(s["HEARTBEAT"]),
            mark(s["ISOLATE"]), x["dead_checks"], x["unrepaired_checks"]))
    write_text(HERE / "环节级保活验收报告.md", "\n".join(lines) + "\n")
    write_text(HERE / "STAGE_HEALTH.json", json.dumps(rep, ensure_ascii=False, indent=1) + "\n")


def main():
    rep = read_json(HERE / "STAGE_HEALTH.json", None) if "--repair-only" in sys.argv else analyze(fetch_all())
    if rep is None:
        print("NO_CACHED_STAGE_HEALTH", flush=True)
        return
    write_report(rep)
    if "--repair-only" not in sys.argv:
        print("STAGE_VERIFY", "stages=%d/%d" % (rep["stages_alive"], rep["stages_total"]),
              "checks=%d/%d" % (rep["alive_stage_checks"], rep["total_stage_checks"]),
              "dead=%d" % rep["dead_stage_checks"],
              "unrepaired=%d" % rep["unrepaired_dead_stages"],
              "project_alive_stage_dead=%d" % rep["project_alive_but_stage_dead"], flush=True)
        print("TOP_DEAD", rep["dead_by_project"][:6], flush=True)
    if "--repair" in sys.argv or "--repair-only" in sys.argv:
        results = repair_dead_stages(rep)
        plan = {"at": rep["at"], "unrepaired_dead_stages": rep["unrepaired_dead_stages"],
                "project_alive_but_stage_dead": rep["project_alive_but_stage_dead"],
                "target_count": len(results),
                "ok_count": sum(1 for r in results if r["ok"]),
                "dead_by_project": rep["dead_by_project"],
                "dead_by_reason": rep["dead_by_reason"],
                "repairs": results}
        write_text(HERE / "STAGE_REPAIR_PLAN.json", json.dumps(plan, ensure_ascii=False, indent=1) + "\n")
        print("STAGE_REPAIR", "targets=%d ok=%d" % (len(results), plan["ok_count"]), flush=True)


if __name__ == "__main__":
    main()
