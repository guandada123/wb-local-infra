#!/usr/bin/env python3
"""ci-wheelhouse-refresh —— 刷新 self-hosted runner 的 CI 依赖 wheelhouse（P0-B，2026-12-04）。

为什么：claw-ci.yml 的 setup-python + pip install 实测最长 12m50s（pip 缓存恢复失败 → 全量下载）。
预置 wheelhouse 后 CI 走 `pip install --no-index --find-links` 离线安装，降到秒级；
wheelhouse 缺失或版本对不上时 CI 自动回退在线安装（不会因此变红）。

口径（与 CI 一致）：
  · 依赖真源 = Claw/.workbuddy/requirements.lock（确切版本）
  · 额外补 psycopg2（CI 单独装，不在 lock 里）
  · 用 runner tool-cache 的 Python 3.13（arm64）下载，保证 wheel 的 ABI/平台与 CI 一致

幂等：全量下到临时目录，成功后原子替换；失败保留旧 wheelhouse（CI 仍可离线装旧包，
      版本对不上时 CI 的回退分支走在线安装）。

TCC：launchd 后台任务读外置卷（lock 在 ZHITAI）必须由授权 python 执行本脚本；
     其派生的 pip 子进程继承授权。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HOME = Path.home()
REPO = Path(os.environ.get("CLAW_REPO", "/Volumes/ZHITAI/WorkBuddy/Claw"))
LOCK = REPO / ".workbuddy" / "requirements.lock"
DEST = HOME / ".local" / "share" / "ci-wheelhouse"
LOG = HOME / ".agent-autoloop" / "logs" / "ci-wheelhouse.log"
PY = Path(
    os.environ.get(
        "CI_WHEELHOUSE_PY",
        str(HOME / "actions-runner" / "_work" / "_tool" / "Python" / "3.13.17" / "arm64" / "bin" / "python3"),
    )
)


def py_version(py: Path) -> str:
    try:
        r = subprocess.run([str(py), "-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or "?"
    except Exception:  # noqa: BLE001
        return "?"


def py_version(py: Path) -> str:
    try:
        r = subprocess.run([str(py), "-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or "?"
    except Exception:  # noqa: BLE001
        return "?"


def say(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> int:
    if not LOCK.is_file():
        say(f"FAIL: lock 不存在 {LOCK}")
        return 1
    py = PY
    if not py.is_file():
        # 2026-12-05 审计 P2：tool-cache 路径会变（setup-python 解析到别的补丁版本 / 缓存被清）。
        # 兜底用当前解释器（授权 python，cp313 arm64，与 CI 的 3.13 同 ABI）；
        # 万一 ABI 不匹配，CI 侧离线安装会失败并自动回退在线——不会因此变红，只失去提速。
        py = Path(sys.executable)
        say(f"WARN: tool-cache Python 不存在（{PY}），改用当前解释器 {py}（{py_version(py)}）")
    say(f"使用 Python: {py}（{py_version(py)}）")

    tmp = Path(tempfile.mkdtemp(prefix="ci-wh-"))
    try:
        say(f"构建/下载 lock 依赖 wheel 到 {tmp}")
        # 用 pip wheel 而非 pip download：lock 里 jsonpath 等只有 sdist，
        # 离线安装会现编译且无索引必失败（2026-12-04 实测）；pip wheel 预编译成 wheel 后离线可装。
        r = subprocess.run(
            [str(py), "-m", "pip", "wheel", "-q", "--wheel-dir", str(tmp), "-r", str(LOCK)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            say(f"FAIL: pip wheel lock 失败（保留旧 wheelhouse）\n{r.stderr[-400:]}")
            return 1
        say("构建/下载 psycopg2 wheel（需 pg_config，已在本机验证可用）")
        r2 = subprocess.run(
            [str(py), "-m", "pip", "wheel", "-q", "--wheel-dir", str(tmp), "psycopg2"],
            capture_output=True, text=True,
        )
        if r2.returncode != 0:
            say("WARN: psycopg2 wheel 构建失败（CI 会回退在线装该包）")

        prev = DEST.with_suffix(".prev")
        if prev.exists():
            shutil.rmtree(prev)
        if DEST.exists():
            DEST.rename(prev)
        tmp.rename(DEST)
        # 2026-12-04 第二轮升级：写 lock 指纹，供 ci_install_deps.sh 判断 wheelhouse 是否与
        # 当前 lock 对应。指纹不一致时 CI 直接走在线安装，不浪费一次注定失败的离线尝试。
        import hashlib
        digest = hashlib.sha256(LOCK.read_bytes()).hexdigest()
        (DEST / ".lock_sha256").write_text(digest + "\n", encoding="utf-8")
        n = len([f for f in DEST.iterdir() if f.is_file() and f.suffix == ".whl"])
        size = sum(f.stat().st_size for f in DEST.iterdir() if f.is_file()) / 1024 / 1024
        say(f"OK: wheelhouse 已刷新（{n} 个 wheel, {size:.0f}MB, lock_sha256={digest[:12]}…）")
        return 0
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
