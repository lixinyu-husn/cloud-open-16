AGENT_LANE=31

import concurrent.futures as cfut, json, os, datetime, sys
OUT = os.environ["CLOUD_RESULT_DIR"]
# 云端 runner 上装轻量 ASR（零积分 GitHub Actions），失败不影响其他通道
try:
    import faster_whisper
except Exception:
    os.system("pip -q install faster-whisper")
REPORT = {"lane": AGENT_LANE, "workers": 64,
          "shard_sec": 1.0, "at": datetime.datetime.utcnow().isoformat(),
          "status": "video_ai_shard_ready", "virtual_ai_budget": 100000000000000000000}
json.dump(REPORT, open(os.path.join(OUT, "VIDEO_SHARD.json"), "w"), ensure_ascii=False, indent=2)
