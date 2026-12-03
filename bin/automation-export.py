#!/usr/bin/env python3
"""automation-export.py：WorkBuddy 自动化定义离机备份（2026-12-03 审计缺口一号）。

93 条自动化 prompt 是多年积累，此前只有 7 天本机滚动备份、不离机。
本脚本只读 sqlite（mode=ro），导出全部自动化定义（含 prompt）为 JSON，
落 wb-local-infra/automations/（私有仓）：
  - automations-latest.json   最新快照（幂等：内容不变则跳过提交）
  - automations/history/automations-YYYYMMDD.json  滚动历史，保留 EXPORT_KEEP 天
有变化才 commit+push；无变化只写日志。

安全边界：
  - sqlite 只读 URI 打开，绝不写库（改自动化必须走平台工具）
  - 导出文件含 prompt 原文 → 只进私有仓 wb-local-infra
  - 失败 fail-closed：任何异常 rc!=0 并写日志，不静默
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path.home()
DB = HOME / ".workbuddy/workbuddy.db"
REPO = Path(__file__).resolve().parent.parent  # wb-local-infra/
OUT_DIR = REPO / "automations"
HISTORY_DIR = OUT_DIR / "history"
LOG = HOME / ".agent-autoloop/logs/automation-export.log"
KEEP_DAYS = 14
EXPORT_KEEP = 8  # history 最多保留份数

FIELDS = [
    "id", "name", "status", "schedule_type", "rrule", "scheduled_at",
    "valid_from", "valid_until", "next_run_at", "last_run_at",
    "model_id", "model_is_thinking", "reasoning_effort",
    "expert_id", "expert_marketplace", "workspace_scope",
    "cwds", "skills_json", "connector_ids_json", "plugin_ids_json",
    "push_to_wechat", "created_at", "updated_at", "deleted_at",
    "prompt",
]


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def export_rows() -> list[dict]:
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        cur = conn.execute(
            f"SELECT {', '.join(FIELDS)} FROM automations ORDER BY created_at"
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        conn.close()


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=120
    )


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    rows = export_rows()
    latest = OUT_DIR / "automations-latest.json"
    # 幂等判据 = 业务内容（rows），不含 exported_at 时间戳（否则永远「有变化」）
    rows_text = json.dumps(rows, ensure_ascii=False, indent=1)
    if latest.exists():
        try:
            prev = json.loads(latest.read_text(encoding="utf-8"))
            if json.dumps(prev.get("automations"), ensure_ascii=False, indent=1) == rows_text:
                log(f"内容无变化（{len(rows)} 条），跳过提交")
                return 0
        except Exception:
            pass  # 旧格式/损坏文件 → 视为有变化，重建
    payload = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "source_db": str(DB),
        "count": len(rows),
        "active": sum(1 for r in rows if r.get("status") == "ACTIVE"),
        "paused": sum(1 for r in rows if r.get("status") == "PAUSED"),
        "automations": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=1)

    latest.write_text(text, encoding="utf-8")
    stamp = datetime.now().strftime("%Y%m%d")
    (HISTORY_DIR / f"automations-{stamp}.json").write_text(text, encoding="utf-8")

    # 滚动清理过期历史（按文件名日期，防无限堆积）
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    removed = 0
    for h in sorted(HISTORY_DIR.glob("automations-*.json")):
        d = h.stem.replace("automations-", "")
        if d < cutoff and len(list(HISTORY_DIR.glob("automations-*.json"))) - removed > EXPORT_KEEP:
            h.unlink()
            removed += 1

    r1 = git(REPO, "add", "automations")
    r2 = git(REPO, "commit", "-m", f"chore(automations): 快照 {stamp}（{len(rows)} 条，变更备份）")
    if r2.returncode == 0:
        r3 = git(REPO, "push", "origin", "main")
        if r3.returncode != 0:
            log(f"ERROR: push 失败 {r3.stderr[-200:]}")
            return 1
        log(f"✅ 导出 {len(rows)} 条（active={payload['active']} paused={payload['paused']}），已提交并推送；清理过期历史 {removed} 份")
    else:
        log(f"WARN: commit 无变更或失败 {r2.stdout[-120:]}{r2.stderr[-120:]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # fail-closed
        log(f"ERROR: {type(exc).__name__}: {exc}")
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
