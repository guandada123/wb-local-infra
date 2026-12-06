#!/usr/bin/env python3
"""majiu-archive-index.py —— 生成《马厩归档总册》（台账 + 成果档案 + 归档区 + 遗留）。

背景：马厩（工作空间治理）的归纳分三层——台账（STALL_LOG.md）、归档区（_archive/）、
成果档案（archive/<日期>-conversation/）。三层分散在三处，找东西要翻。
本脚本把它们汇成一份可直接上传资料库的总册，避免每次手写内联代码（那版逻辑只活在会话里，不可复跑）。

用法：
    python3 majiu-archive-index.py                        # 打印到 stdout
    python3 majiu-archive-index.py --out 总册.md          # 落盘
    python3 majiu-archive-index.py --check 总册.md        # 比对（0 一致 / 1 过期 / 2 文件不存在 / 3 无法比对）
    python3 majiu-archive-index.py --with-library         # 额外实读资料库「00 对话成果档案」清单

生成模式自描述：总册头部写 `> 生成模式：…`，`--check` 按**文件自己声明的模式**重建再比对。
（2026-11-22 修：此前 --check 恒按本机模式重建，对 --with-library 生成的总册必然判「过期」——
一个刚生成的文件被判过期，闸门就等于永远假红，挂到每日检查只会制造噪音。）

设计约束：
- 只读，不改任何源数据；台账/档案/归档区都只读。
- 本机部分零外部依赖（纯 stdlib）；--with-library 才调腾讯文档无关的 library space_api.py，
  失败只在对应小节标注「未取」并给出原因，不中断生成。
- 数字一律现算（不写死），因此不会随档案增减而失真。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()

# 资料库「00 对话成果档案」（2026-11-22 实读确认：space/d/{id} 的父空间即此 space）
LIB_SPACE = "YHKOkiUC0ilqsTpMOwxtYw"
LIB_FOLDER = "NO8kdWuj4SS5PizPfbZEjh"
# 「99 临时与测试」——隔离区。资料库没有删除接口，移入这里即可下线且随时可移回。
# 2026-12-05 发布新版总册时，旧版会被移到这里当版本历史。
LIB_QUARANTINE = "ogcKsWpBNRdCxFfe5VSjlX"
# 云端总册标题。三处用到（查旧版 / 新建 / 复核定位），抽常量避免改一处漏两处。
LEDGER_TITLE = "马厩归档总册"
LIB_SKILL = (
    "/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/resources/"
    "plugins/workbuddy-builtin/skills/library/space_api.py"
)

# 遗留项（长期文本；变更时改这里，总册随之更新）
TODO_ROWS = [
    ("L1", "3 条 prompt 耦合自动化", "已裁定不动"),
    ("L2", "`_archive` 清理", "**已执行 2026-11-22**：mbox 251MB + exe 237MB 移废纸篓；562MB → 75MB"),
    ("L3", "废纸篓 3.8GB", "待手动清倒"),
    ("L4", "StockInsight 公开仓跟踪持仓明细", "**已执行 2026-11-22**：`模拟盘.json`、`全链路精选组合.json` 均 `git rm --cached`（本地文件保留，程序产物）"),
    ("L5", "QTS 模块拆分", "暂缓（缺模块级 tests）"),
    ("L6", "`_archive/知识库/` 原件", "保留"),
    ("L7", "每日检查五类（脚本 / plist / 索引 / 锚点 / 总册）", "运行中"),
    ("L8", "`STALL_LOG.md` 不入 git（.gitignore:210）", "现状接受（资料库有云端副本）"),
    ("L9", "云端档案分两处", "已汇总：主库 41 份；腾讯文档旁支 4 份（历史未迁）"),
]

# 生成模式标记（自描述）：--check 按文件这一行决定用什么模式重建
MODE_LIB = "--with-library"
MODE_LOCAL = "本机三层"


def parse_stall_log(path: Path) -> list[list[str]]:
    """解析台账「栏位记录」表格，返回 [#, 名称, kind, 状态, 开始, 结束]。"""
    if not path.exists():
        return []
    rows, in_table = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## 栏位记录"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if in_table and re.match(r"^\| \d+ \|", line):
            cells = [c.strip() for c in line.strip("|").split("|")]
            rows.append(cells[:6])
    return rows


def find_ledgers(workbuddy: Path) -> list[tuple[str, Path]]:
    """全部台账：主厩 Claw + 各会话工作区 + _workspaces（排除 _archive/_snapshots）。

    2026-12-05：此前只读 `Claw/STALL_LOG.md` 一份，导致其他工作区收尾的台账
    永远进不了总册（实测 4 份台账只读了 1 份，7 条 vs 实际 9 条）。
    """
    found: list[tuple[str, Path]] = []
    claw = workbuddy / "Claw" / "STALL_LOG.md"
    if claw.exists():
        found.append(("Claw", claw))
    # 主厩已在上面单独登记，这里跳过它，也跳过归档区与快照区
    skip = {"Claw", "_archive", "_snapshots", "wb-local-infra"}
    for p in sorted(workbuddy.glob("*/STALL_LOG.md")):
        if p.parent.name not in skip:
            found.append((p.parent.name, p))
    for p in sorted(workbuddy.glob("_workspaces/*/STALL_LOG.md")):
        found.append((f"_workspaces/{p.parent.name}", p))
    return found


def _date_key(dirname: str) -> str:
    """从 conversation 目录名提取 `YYYY-MM-DD` 形式的日期键。

    2026-12-06 修：归档包补录区存在非标准目录名（如 `20261116-claw-maintenance`，
    漏连字符且带后缀）。原来直接 `split("-conversation")[0]` 再取前 10 字符，
    会得到 `20261116-c` 这种脏值，把总册的时间跨度写成「…→20261116-c」。
    这里统一归一化，标准名与非标准名都得到同一形态。
    """
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", dirname)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return dirname.split("-conversation")[0]


def _archive_files(d: Path) -> list[Path]:
    """列出一个 conversation 目录内的全部成果档案文件；没有则返回空列表。

    2026-12-06 修：历史命名不统一，且**同一目录可能有多份**。
    实测写法有四种：`成果档案.md`、`对话成果档案_YYYYMMDD_*.md`、
    `成果档案-2-*.md`、`成果档案_*.md`。原实现硬编码 `d / "成果档案.md"` 且每目录只取一份，
    导致 4 份真档案被静默漏统计（`成果档案-2-CI门禁假绿…` 与标准名同目录故被顶掉）。

    判据：文件名含「档案」的 md。**不用「首行含档案」判据** —— 那需读文件，
    且 `新对话开场.md`、`vibecoding-tutorial-apply-guide.md` 这类非档案文件在
    conversation 目录内但不含「档案」二字，文件名判据正好排除。
    """
    return sorted(p for p in d.glob("*.md") if "档案" in p.name)


def find_local_archives(workbuddy: Path) -> list[tuple[str, str]]:
    """本机成果档案：Claw 内嵌归档、会话工作区、_workspaces、以及归档包补录区。"""
    found = []
    roots = [
        (workbuddy / "Claw" / ".workbuddy" / "archive", "*-conversation"),
        (workbuddy, "2026-*/archive/*-conversation"),
        # 2026-12-05 补：_workspaces 下的工作区同样有归档（实测漏了 system-maintenance 1 份）。
        # 注意不扫 _archive/**：那里是已归档栏位本体，含同内容重复副本（md5 相同）。
        (workbuddy / "_workspaces", "*/archive/*-conversation"),
        # 2026-12-06 补：唯一例外 —— 从 11-20 归档包提取的补录区。
        # 它是「本机已有但被压缩」的档案，提取时已按 md5 剔除与活目录重复的副本，
        # 故不违反上面「不扫 _archive」的理由。精确指定子目录，不用 `_archive/*` 通配。
        (workbuddy / "_archive" / "会话档案补录", "*/archive/*"),
    ]
    for base, pattern in roots:
        if not base.exists():
            continue
        for d in sorted(base.glob(pattern)):
            for f in _archive_files(d):
                found.append((_date_key(d.name), str(f)))
    return found


def archive_summary(workbuddy: Path) -> tuple[int, float] | None:
    """归档区：从 _archive/INDEX.md 数条目与总大小。

    读不到（文件缺失 / 格式变化）返回 None——**绝不返回 (0, 0.0)**：
    那会在总册里显示「0 项 / 0MB」这种假事实，比不显示更危险。
    """
    idx = workbuddy / "_archive" / "INDEX.md"
    if not idx.exists():
        return None
    text = idx.read_text(encoding="utf-8", errors="ignore")
    # 兼容「共 N 项」与「N 项」两种写法
    m = re.search(r"(?:共\s*)?(\d+)\s*项\s*/\s*\*\*([\d.]+)\s*([MGT]?B)\*\*", text)
    if not m:
        return None
    size = float(m.group(2))
    unit = m.group(3)
    size *= {"B": 1 / 1024 / 1024, "KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1024 * 1024}[unit]
    return int(m.group(1)), size


def library_docs() -> tuple[list[str], str]:
    """实读资料库「00 对话成果档案」。返回 (标题列表, 错误说明)。

    MAJIU_LIB_DOCS_FILE 指向一个 JSON（标题数组或 {"titles": [...]}）时走该文件当替身，
    用于离线测试与排障——真实调用要网络+登录，测试里跑不了。
    """
    stub = os.environ.get("MAJIU_LIB_DOCS_FILE")
    if stub:
        try:
            data = json.loads(Path(stub).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return [], f"替身文件不可读（{type(exc).__name__}）"
        titles = data.get("titles", []) if isinstance(data, dict) else data
        if not isinstance(titles, list):
            return [], "替身文件格式不对（需标题数组）"
        return sorted(str(t) for t in titles), ""

    py = HOME / ".workbuddy/binaries/python/envs/default/bin/python"
    exe = str(py) if py.exists() else sys.executable
    if not Path(LIB_SKILL).exists():
        return [], "未找到资料库脚本（非 WorkBuddy 桌面端环境）"
    cmd = [exe, LIB_SKILL, "space.workspace.list-nodes",
           "--space-id", LIB_SPACE, "--parent-node-id", LIB_FOLDER, "--limit", "200"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return [], f"调用失败: {type(exc).__name__}"
    # 2026-12-05：改用统一的 parse_space_response，让带 code 的业务错误原样透出。
    # 此前这里是 json.loads(...)["data"]["nodes"]，遇到 {"error": "code=..."} 只会抛 KeyError，
    # 被笼统报成「返回不可解析」——行为不错（不静默当空），但真因被掩盖。
    data, err = parse_space_response(r.stdout)
    if err:
        return [], err
    if data is None or "nodes" not in data:
        return [], "list-nodes 未返回 nodes 字段（可能未登录或空间不可达）"
    return sorted(n["title"] for n in data["nodes"] if n.get("kind") == "doc"), ""


def build(workbuddy: Path, with_library: bool) -> tuple[str, str]:
    """生成总册正文。返回 (正文, 云端实读错误说明为空即成功)。"""
    ledger_src = find_ledgers(workbuddy)
    parsed = [(name, parse_stall_log(path)) for name, path in ledger_src]
    # 编号全局重排：多厩各自的 #1 不能并列出现在同一张表里
    flat = [(name, row) for name, rows in parsed for row in rows]
    ledger = [[str(i), name, *row[1:6]] for i, (name, row) in enumerate(flat, 1)]
    empty_ledgers = [name for name, rows in parsed if not rows]
    local = find_local_archives(workbuddy)
    arc = archive_summary(workbuddy)
    cloud, cloud_err = library_docs() if with_library else ([], "未启用 --with-library")

    mode = MODE_LIB if with_library else MODE_LOCAL
    out: list[str] = [
        "# 马厩归档总册", "",
        "> 本册由 `wb-local-infra/bin/majiu-archive-index.py` 生成，**不手工维护**。",
        f"> 生成模式：{mode}（`--check` 按此行选择重建口径）",
        "> 马厩（工作空间治理）把归纳分三层存放，本册是资料库侧的汇总入口。", "",
        "| 层 | 内容 | 位置 |", "|---|---|---|",
        "| ① 台账 | 任务生命周期：出栏日期、产物落点、失败模式 | 各厩 `STALL_LOG.md`（Claw + 会话工作区 + `_workspaces`）+ 资料库 `马厩台账_STALL_LOG` |",
        "| ② 归档区 | 被归档的栏位本体与历史文件 | `Claw/_archive/`、`~/WorkBuddy/_archive/` |",
        "| ③ 成果档案 | 每次收尾的产出 / 结论 / 资产索引 / 遗留 | 本机 `archive/<日期>-conversation/` + 资料库「00 对话成果档案」 |",
        "",
        f"## 一、台账（{len(ledger)} 个栏位 / {len(parsed)} 份台账）", "",
    ]
    if ledger:
        out += ["| # | 厩 | 任务名 | kind | 状态 | 开始 | 结束 |", "|---|---|---|---|---|---|---|"]
        out += ["| " + " | ".join(r) + " |" for r in ledger]
        out += ["", "> 产物位置与失败模式原文见各厩台账末两列。"]
        # 对账：让缺口可见，而不是假装登记完整
        files_total = len(cloud) if cloud else len(local)
        files_src = "云端" if cloud else "本机"
        if files_total == 0:
            # 0 份不等于「没有」——可能只是没扫到。按本脚本「不显示假事实」的一贯原则如实标注。
            out += [f"> 对账：档案 0 份（{files_src}口径，未扫到），无法与台账 {len(ledger)} 条对账"]
        else:
            # 2026-12-05 修正：初版写「差额 N 份无台账记录」，暗示「该记没记」。
            # 实测二者本就不同源：有台账而无档案（产出即代码，如记忆工具链收口）、
            # 有档案而无台账（自动化产出或不走初始化的厩）都属正常，数量不可互相推导。
            ledger_dates = [x for r in ledger for x in (r[4], r[6]) if x and x.startswith("20")]
            file_dates = [k[:10] for k, _ in local if k[:4].isdigit()]

            def span(ds: list[str]) -> str:
                ds = sorted(set(ds))
                return f"{ds[0]}→{ds[-1]}" if ds else "无"

            out += [
                f"> 对账：成果档案 {files_total} 份（{files_src}口径，覆盖 {span(file_dates or [k[:10] for k in cloud])}）"
                f" vs 台账 {len(ledger)} 条（覆盖 {span(ledger_dates)}）。",
                "> 二者**不同源、不可互相推导**：台账记「任务生命周期与状态」，档案记「每次收尾的产出」。"
                "有台账无档案（产出即代码）、有档案无台账（自动化产出或不走初始化的厩）都属正常。",
                "> 查历史**产出**看第二、三节；查任务**状态与失败模式**看本节。",
            ]
        if empty_ledgers:
            # 2026-12-05 实测：这两份「空台账」各自都有 1 份归档，属「有产出未记账」而非空厩。
            with_out = [n for n in empty_ledgers
                        if any((workbuddy / n / "archive").glob("*-conversation"))]
            tail = (f"；其中 {len(with_out)} 份有归档产出，属「有产出未记账」" if with_out else "")
            out += [f"> 空台账 {len(empty_ledgers)} 份（建了但无栏位）："
                    + "、".join(empty_ledgers) + tail]
    else:
        out += ["台账未读到（各厩 `STALL_LOG.md` 均不存在或无「栏位记录」表）。"]

    out += ["", f"## 二、成果档案（资料库「00 对话成果档案」）", ""]
    if cloud:
        out += [f"实读 **{len(cloud)} 份**：", "", "| # | 档案 |", "|---|---|"]
        out += [f"| {i} | {t} |" for i, t in enumerate(cloud, 1)]
        out += ["", "> 2026-11-22 归位动作：13 份此前散落在资料库根目录的档案已全部移入本文件夹"
                    "（`move-node` 13/13），根目录 doc 归零。"]
    else:
        out += [f"未实读（{cloud_err}）。运行加 `--with-library` 可拉取实际清单。"]

    out += ["", f"## 三、本机原件（{len(local)} 份）", "",
            "**本机是云端的子集，不是互为副本**：本机只保留仍有 `archive/<日期>-conversation/` 目录的那批，"
            "其余档案随会话工作区清理后**仅云端留存**。找历史档案以云端为准，本机路径只便于脚本读取。", ""]
    if local:
        out += ["| 日期 | 本机路径 |", "|---|---|"]
        out += [f"| {d} | `{p.replace(str(HOME) + '/', '~/')}` |" for d, p in sorted(local)]
    else:
        out += ["未找到 `archive/*-conversation/成果档案.md`。"]

    arc_title = f"{arc[0]} 项 / {arc[1]:.0f}MB" if arc else "未读到索引"
    if arc is None:
        note = ["", "> ⚠️ `~/WorkBuddy/_archive/INDEX.md` 未读到或格式变化 —— 先跑 `archive-index.py` 重建。"]
    else:
        note = []
    out += ["", f"## 四、归档区（{arc_title}）", ""] + note + [
            "完整清单与处置结论见 `~/WorkBuddy/_archive/INDEX.md`（由 `archive-index.py` 重建）。要点：", "",
            "| 项 | 大小 | 处置 |", "|---|---|---|",
            "| `cron-mail-spool-20261012.mbox` | 250MB | 356,687 封中 99.99% 是两 watchdog 重复输出；有效 36 封已抽出 → 建议删 |",
            "| `XtItClient_...exe` | 236MB | QMT Windows 安装包，官网可重下 → 建议删 |",
            "| `workspace-session-dirs-20261120.tgz` | 19MB | 148 个历史会话目录，逐目录 diff 验过 → 保留 |",
            "| 项目归档（marvis / wechat / 会话包） | ~23MB | 不可再生 → 保留 |",
            "| `知识库/` | 13KB | 仅初始化过；2 样独有已抽到 Claw docs → 原件留档 |",
            "", "## 五、遗留", "", "| # | 事项 | 状态 |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in TODO_ROWS]

    out += ["", "## 六、怎么用", "",
            "1. **要看某次做成了什么** → 资料库按日期找 `对话成果档案_YYYYMMDD_*`；",
            "2. **要看任务状态与各次收尾的失败模式** → `马厩台账_STALL_LOG`（各厩台账的聚合视图）；",
            "3. **要找某次归档的文件** → `~/WorkBuddy/_archive/INDEX.md`；",
            "4. **新收尾后** → 本机写完 `archive/<日期>-conversation/` → 上传资料库 → 重跑本脚本更新总册。", "",
            "## 七、一句话", "",
            "台账记「谁出栏了」，归档区存「栏位本体」，成果档案记「这次做成了什么」——本册把三层在云端汇到一处。", ""]
    return "\n".join(out), cloud_err


def detect_mode(text: str) -> str:
    """读总册自己声明的生成模式；无标记（旧版手写总册）→ 按本机模式。"""
    m = re.search(r"^> 生成模式：(.+?)（", text, re.M)
    return m.group(1).strip() if m else MODE_LOCAL


def normalize(text: str) -> str:
    """比对时忽略「生成时间」类易变行。"""
    return "\n".join(l for l in text.splitlines() if "本册由" not in l).strip()


def parse_space_response(stdout: str) -> tuple[dict | None, str]:
    """解析 space_api.py 的 stdout，返回 (data, 错误说明)。

    2026-12-05 实测确认的缺陷根因：资料库 API 用 **HTTP 200 + {"error": "code=19901; msg=..."}**
    表达业务失败。早期实现只取 `.get("data")`，于是「合法 JSON 但没有 data」时返回 `(None, "")`，
    调用方误判为「成功但无数据」。两条受影响路径：
      · `cloud_nodes()` 静默返回空列表 → `publish_cloud()` 的 `if err` 守卫失效
        → 继续 create-doc 且不移动旧版 → **云端出现两份同名总册**
        （正是 11-25「同名新建造重复」的复现路径）
      · `cloud_fingerprint()` 把「清单读取失败」误报成「云端未找到《马厩归档总册》」，掩盖真因

    所以 error 字段必须优先判为失败。`data` 显式为 null 且无 error 时仍返回 `(None, "")`，
    由调用方按自己的语义判断「空结果是否合法」。
    """
    try:
        j = json.loads(stdout)
    except json.JSONDecodeError:
        return None, "返回不可解析（可能未登录或网络不可达）"
    if not isinstance(j, dict):
        return None, "返回不是 JSON 对象"
    if "error" in j:
        return None, str(j["error"])[:160]
    return j.get("data"), ""


def space_call(api: str, *args: str,
               stdin_payload: dict[str, object] | None = None) -> tuple[dict | None, str]:
    """调用资料库 API，返回 (data, 错误说明)。错误统一成一句话，便于上层组装提示。"""
    if not Path(LIB_SKILL).exists():
        return None, "未找到资料库脚本（非 WorkBuddy 桌面端环境）"
    py = HOME / ".workbuddy/binaries/python/envs/default/bin/python"
    exe = str(py) if py.exists() else sys.executable
    cmd = [exe, LIB_SKILL, api, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                           input=json.dumps(stdin_payload) if stdin_payload is not None else None)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return None, f"调用 {api} 失败: {type(exc).__name__}"
    data, err = parse_space_response(r.stdout)
    if err:
        detail = (r.stderr or "").strip()[:120]
        # 非 JSON 时 stderr 常有线索（未登录、网络）；业务错误本身已足够清楚
        return None, f"{api} {err}" + (f"：{detail}" if detail and "不可解析" in err else "")
    return data, ""


def cloud_nodes() -> tuple[list[dict], str]:
    """列出「00 对话成果档案」下的节点。读取失败必须返回非空错误，不可静默当空列表。"""
    data, err = space_call("space.workspace.list-nodes", "--space-id", LIB_SPACE,
                           "--parent-node-id", LIB_FOLDER, "--limit", "200")
    if err:
        return [], err
    if data is None:
        # 双保险：即便 API 返回了合法 JSON 但无 data，也不能当成「云端没有节点」
        return [], "list-nodes 未返回 data（可能未登录或空间不可达）"
    return data.get("nodes", []), ""


def _quarantine_title(base: str, stamp: str) -> str:
    """隔离副本的标注标题。纯函数，便于自检。

    2026-12-06 修：`--publish-cloud` 原先只 move 不改名，隔离区里积了 4 个标题相同的
    「马厩归档总册」无法分辨哪个是第几版。加时间戳标注后一眼可辨。
    """
    return f"{base}（旧版·隔离于{stamp}）"


def publish_cloud(workbuddy: Path) -> tuple[int, str]:
    """把本机总册发布到云端：新建同名 → 旧版移入隔离区 → 返回新 node id。

    2026-12-05 实测走通的路径。为什么不是原地改：云端总册 732 个块，
    submit-doc-edit 要逐块生成 Mark diff，不现实且易残缺；create+move 只有 2 步。
    可逆：旧版只是被移入「99 临时与测试」，随时可移回。
    """
    local = workbuddy / "马厩归档总册.md"
    if not local.exists():
        return 2, f"本机总册不存在：{local}"
    md = local.read_text(encoding="utf-8")

    nodes, err = cloud_nodes()
    if err:
        return 3, f"读取云端清单失败：{err}"
    olds = [n["id"] for n in nodes if n.get("title") == LEDGER_TITLE]

    data, err = space_call("space.importer.create-doc", "--stdin",
                           "--space-id", LIB_SPACE, "--parent-id", LIB_FOLDER,
                           "--title", LEDGER_TITLE, stdin_payload={"markdown": md})
    if err:
        return 3, f"新建云端总册失败（旧版未动）：{err}"
    new_id = (data or {}).get("nodeBlockId", "")
    if not new_id:
        return 3, "新建返回无 nodeBlockId（旧版未动）"

    moved, failed, unnamed = [], [], []
    stamp = time.strftime("%Y%m%d-%H%M")
    for oid in olds:
        _, err = space_call("space.workspace.move-node", "--node-id", oid,
                            "--target-parent-id", LIB_QUARANTINE)
        if err:
            failed.append(oid)
            continue
        moved.append(oid)
        # 2026-12-06 修：原先只移动不改名，隔离区里多个「马厩归档总册」标题相同无法分辨
        # （实测积到 4 个无标注的）。改名失败不影响隔离本身，单列出来提示。
        _, rerr = space_call("space.workspace.rename-node", "--node-id", oid,
                             "--title", _quarantine_title(LEDGER_TITLE, stamp))
        if rerr:
            unnamed.append(oid)

    msg = [f"已发布新版：{new_id}", f"旧版移入隔离区 {len(moved)}/{len(olds)} 份"]
    if unnamed:
        msg.append(f"其中 {len(unnamed)} 份改名失败（{', '.join(unnamed)}）—— "
                   "位置已隔离，仅标题未标注，可手工改")
    if failed:
        msg.append(f"⚠️ 有 {len(failed)} 份旧版移动失败（{', '.join(failed)}），"
                   "云端可能存在同名重复，需手工处理")
    return (1 if failed else 0), "；".join(msg)


def fingerprint(text: str) -> dict[str, object]:
    """从总册正文提取「漂移指纹」——只取结构化事实，抗导出格式差异。

    为什么不能全文比对（2026-12-05 实测）：云端 doc 导出为 markdown 后，
    标题会重复一次、表格分隔符从 `|---|` 变 `| --- |`、下划线被转义成 `\\_`。
    字节比对会把这些格式差异全部误判成「内容过期」，从而永远假红。

    指纹三项都来自正文现算，不做任何写死：
      台账栏位数  取「## 一、台账（N 个栏位」，反映聚合了多少条
      档案份数    取「实读 **N 份**」，反映云端那一侧的档案总数
      有厩列      反映总册是否已是多厩聚合版式
    """
    m = re.search(r"## 一、台账（(\d+) 个栏位", text)
    d = re.search(r"实读\s*\*\*(\d+)\s*份\*\*", text)
    return {
        "台账栏位数": int(m.group(1)) if m else None,
        "档案份数": int(d.group(1)) if d else None,
        "有厩列": bool(re.search(r"\|\s*厩\s*\|", text)),
    }


def compare_fingerprints(local_fp: dict[str, object],
                         cloud_fp: dict[str, object]) -> list[str]:
    """返回差异说明列表；空列表 = 一致。"""
    diffs: list[str] = []
    for key in ("台账栏位数", "档案份数", "有厩列"):
        a, b = local_fp.get(key), cloud_fp.get(key)
        if a != b:
            diffs.append(f"{key}: 本机 {a} ≠ 云端 {b}")
    return diffs


def cloud_fingerprint(timeout_s: int = 120) -> tuple[dict[str, object] | None, str]:
    """只读拉取云端《马厩归档总册》并提指纹。返回 (指纹, 错误说明)。

    不改云端任何内容：export-node 只导出。签名下载链接含凭据，**不落日志、不回显**。
    """
    import time as _time
    import urllib.request

    nodes, err = cloud_nodes()
    if err:
        return None, err
    node_id = next((n["id"] for n in nodes if n.get("title") == LEDGER_TITLE), "")
    if not node_id:
        return None, "云端「00 对话成果档案」里未找到《马厩归档总册》"

    exp, err = space_call("space.manage.export-node", "--node-id", node_id, "--kind", "doc")
    if err:
        return None, err
    task = (exp or {}).get("taskId", "")
    if not task:
        return None, "export-node 未返回 taskId"

    deadline = _time.time() + timeout_s
    while _time.time() < deadline:
        prog, err = space_call("space.manage.query-export-progress", "--task-id", task)
        if err:
            return None, err
        status = (prog or {}).get("status")
        if status == "done":
            url = (prog or {}).get("cosUrl", "")
            if not url:
                return None, "导出完成但无下载地址"
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:
                    text = resp.read().decode("utf-8", errors="ignore")
            except (OSError, ValueError) as exc:
                return None, f"下载导出件失败: {type(exc).__name__}"
            return fingerprint(text), ""
        if status in ("failed", "error"):
            return None, f"云端导出失败（status={status}）"
        _time.sleep(2)
    return None, f"导出超时（{timeout_s}s 内未完成）"


def check_file(p: Path, workbuddy: Path) -> tuple[int, str]:
    """比对既有总册与当前重建结果。返回 (rc, 说明)。

    rc：0 一致 ｜ 1 过期 ｜ 2 文件不存在 ｜ 3 无法比对
    抽成函数是为了让 --self-test 直接覆盖这四态（2026-12-05）。
    """
    if not p.exists():
        return 2, f"无法比对：{p} 不存在"
    old = p.read_text(encoding="utf-8")
    # 按文件声明的模式重建，否则 --with-library 生成的总册永远被判过期（假红）
    with_lib = detect_mode(old) == MODE_LIB
    text, cloud_err = build(workbuddy, with_lib)
    if with_lib and cloud_err:
        # 读不到云端清单 ≠ 总册过期：这是「比对没做成」，必须与 1 区分开
        return 3, f"无法比对：{p} 声明了资料库实读，但本次未读到（{cloud_err}）"
    if normalize(old) == normalize(text):
        return 0, f"总册最新：{p}"
    return 1, f"总册已过期：{p} 与当前台账/档案不一致 —— 重跑本脚本并加 --out {p}"


def self_test() -> int:
    """自带回归：多厩聚合、_archive 排除、四态判据、对账三分支。

    全部在临时目录内构造，不读写真实台账与总册（防「自校验套件写它校验的资产」）。
    """
    import tempfile

    checks: list[tuple[str, bool, str]] = []

    def ck(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))

    ledger_body = (
        "# STALL_LOG\n\n## 栏位记录\n\n"
        "| # | 任务名(=文件夹) | kind | 状态 | 开始 | 结束 | 产出位置 | 失败模式/备注 |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| 1 | {name} | task | 出栏 | 2026-01-01 | 2026-01-02 | /x | 无 |\n"
    )
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for rel, name in (("Claw/STALL_LOG.md", "甲"), ("ws-a/STALL_LOG.md", "乙"),
                          ("_workspaces/ws-b/STALL_LOG.md", "丙"),
                          ("_archive/old/STALL_LOG.md", "不该出现")):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(ledger_body.format(name=name), encoding="utf-8")

        text, _ = build(root, False)
        ck("聚合三厩台账", text.count("| 1 | ") + text.count("| 2 | ") + text.count("| 3 | ") >= 3,
           f"台账节选异常")
        ck("聚合识别 3 份台账", "3 份台账" in text, text.splitlines()[11] if len(text.splitlines()) > 11 else "")
        ck("排除 _archive 干扰项", "不该出现" not in text, "归档区台账被误收")
        ck("空档案不判缺口", "未扫到" in text, "0 份档案时应标「未扫到」而非「无缺口」")

        # 四态
        f = root / "总册.md"
        rc, msg = check_file(f, root)
        ck("态2 文件不存在 → 2", rc == 2, f"{rc} {msg}")
        f.write_text(text, encoding="utf-8")
        rc, msg = check_file(f, root)
        ck("态0 一致 → 0", rc == 0, f"{rc} {msg}")
        (root / "ws-a" / "STALL_LOG.md").write_text(
            ledger_body.format(name="乙改") + "| 2 | 新增 | task | 在厩 | 2026-02-01 | — | /y | 无 |\n",
            encoding="utf-8")
        rc, msg = check_file(f, root)
        ck("态1 台账变动 → 1", rc == 1, f"{rc} {msg}")
        f.write_text(text.replace(MODE_LOCAL, MODE_LIB), encoding="utf-8")
        old_stub = os.environ.get("MAJIU_LIB_DOCS_FILE")
        os.environ["MAJIU_LIB_DOCS_FILE"] = str(root / "no-such.json")
        try:
            rc, msg = check_file(f, root)
            ck("态3 云端不可读 → 3", rc == 3, f"{rc} {msg}")
        finally:
            if old_stub is None:
                os.environ.pop("MAJIU_LIB_DOCS_FILE", None)
            else:
                os.environ["MAJIU_LIB_DOCS_FILE"] = old_stub

        # 对账三分支
        arc = root / "Claw" / ".workbuddy" / "archive" / "2026-01-01-conversation"
        arc.mkdir(parents=True, exist_ok=True)
        (arc / "成果档案.md").write_text("# 甲档案\n", encoding="utf-8")
        text2, _ = build(root, False)
        ck("对账·点明两清单不同源", "不可互相推导" in text2, "对账行应说明台账与档案不同源")
        ck("对账·给出双方时间跨度", text2.count("覆盖 ") >= 2, "应分别给出档案与台账的时间跨度")

        # 指纹与比对：纯函数，不依赖网络；专门覆盖「导出格式差异不应误判为漂移」
        fp_a = fingerprint("## 一、台账（9 个栏位 / 5 份台账）\n\n| # | 厩 | 任务名 |\n\n实读 **65 份**：")
        ck("指纹·提取栏位数", fp_a["台账栏位数"] == 9, str(fp_a))
        ck("指纹·提取档案份数", fp_a["档案份数"] == 65, str(fp_a))
        ck("指纹·识别厩列", fp_a["有厩列"] is True, str(fp_a))
        messy = ("# 马厩归档总册\n\n# 马厩归档总册\n\n## 一、台账（7 个栏位）\n\n"
                 "| --- | --- | --- |\n| 1 | 清理\\_x\\_20260921 |\n\n实读 **61 份**：")
        fp_b = fingerprint(messy)
        ck("指纹·抗导出格式差异",
           fp_b["台账栏位数"] == 7 and fp_b["档案份数"] == 61 and fp_b["有厩列"] is False, str(fp_b))
        ck("比对·能判漂移", len(compare_fingerprints(fp_a, fp_b)) == 3,
           str(compare_fingerprints(fp_a, fp_b)))
        ck("比对·同指纹无差异", compare_fingerprints(fp_a, dict(fp_a)) == [], "同指纹不应报差异")

        # 回归（2026-12-05 实测缺陷）：API 用 HTTP 200 + {"error": ...} 表达业务失败，
        # 早期只取 .get("data") 会把「读取失败」吞成 (None, "")，使 publish 守卫失效、诊断误导
        d, e = parse_space_response('{"error":"code=19901; msg=文档正在导出，请稍后再试"}')
        ck("解析·error 必须当失败", d is None and "19901" in e, f"{d!r} {e!r}")
        d, e = parse_space_response('{"data":{"nodes":[]}}')
        ck("解析·正常取 data", d == {"nodes": []} and e == "", f"{d!r} {e!r}")
        d, e = parse_space_response('not json at all')
        ck("解析·非 JSON 报错", d is None and e != "", f"{d!r} {e!r}")
        d, e = parse_space_response('{"data":null}')
        ck("解析·data 为 null 无 error 不算失败", d is None and e == "",
           "空结果应由调用方判断，不在此层报错")

        # 回归（2026-12-06）：隔离副本标题必须带时间戳，否则隔离区多个同名总册无法分辨
        ck("隔离标题·带时间戳", _quarantine_title("马厩归档总册", "20261206-1151")
           == "马厩归档总册（旧版·隔离于20261206-1151）",
           _quarantine_title("马厩归档总册", "20261206-1151"))

        # 回归（2026-12-06 实测缺陷）：档案文件名不统一，且同目录可能多份。
        # 原硬编码「成果档案.md」且每目录只取一份，实测漏统计 4 份。
        # 四个用例覆盖：标准名、非标准名、同目录多份、非档案文件不误收。
        b1 = root / "2026-03-01-00-00-00" / "archive"
        for sub, fnames in (("2026-03-02-conversation", ["对话成果档案_20260302_甲.md"]),
                            ("2026-03-03-conversation", ["成果档案.md"]),
                            ("2026-03-04-conversation", ["vibecoding-tutorial-apply-guide.md"]),
                            ("2026-03-05-conversation", ["成果档案.md", "成果档案-2-乙.md"])):
            dd = b1 / sub
            dd.mkdir(parents=True, exist_ok=True)
            for fn in fnames:
                (dd / fn).write_text("# 也许\n", encoding="utf-8")
        pairs = find_local_archives(root)
        got = {Path(p).parent.name for _, p in pairs}
        ck("档案·非标准命名可识别", "2026-03-02-conversation" in got, str(sorted(got)))
        ck("档案·标准命名可识别", "2026-03-03-conversation" in got, str(sorted(got)))
        ck("档案·非档案名不误收", "2026-03-04-conversation" not in got,
           "教程类文件不应被当成成果档案")
        multi = [p for k, p in pairs if Path(p).parent.name == "2026-03-05-conversation"]
        ck("档案·同目录多份都计入", len(multi) == 2, f"{len(multi)} 份: {[Path(x).name for x in multi]}")

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))
    print(f"\n{passed}/{len(checks)} 通过")
    return 0 if passed == len(checks) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="生成马厩归档总册")
    ap.add_argument("--workbuddy-home", default=str(HOME / "WorkBuddy"))
    ap.add_argument("--out", help="写入该路径")
    ap.add_argument("--check", metavar="PATH", help="与既有文件比对：0 一致 / 1 过期 / 2 不存在 / 3 无法比对")
    ap.add_argument("--with-library", action="store_true", help="实读资料库「00 对话成果档案」清单")
    ap.add_argument("--self-test", dest="self_test", action="store_true",
                    help="内置回归：多厩聚合 / _archive 排除 / 四态判据 / 对账三分支（临时目录，不碰真实数据）")
    ap.add_argument("--check-cloud", dest="check_cloud", action="store_true",
                    help="只读比对云端总册与本机的漂移指纹（0 一致 / 1 漂移 / 3 取不到）；不写云端")
    ap.add_argument("--publish-cloud", dest="publish_cloud", action="store_true",
                    help="把本机总册发布到云端（新建同名 → 旧版移入隔离区，可逆）；0 成功 / 2 无本机总册 / 3 失败")
    a = ap.parse_args()

    if a.self_test:
        return self_test()

    if a.publish_cloud:
        rc, msg = publish_cloud(Path(a.workbuddy_home))
        print(msg)
        if rc == 0:
            cloud_fp, err = cloud_fingerprint()
            local_fp = fingerprint((Path(a.workbuddy_home) / "马厩归档总册.md")
                                   .read_text(encoding="utf-8"))
            if err:
                print(f"发布后复核未做成（{err}）；请稍后跑 --check-cloud 确认")
            elif compare_fingerprints(local_fp, cloud_fp):
                print("⚠️ 发布后指纹仍不一致，需核对：" + "；".join(compare_fingerprints(local_fp, cloud_fp)))
            else:
                print(f"发布后复核通过：{cloud_fp}")
        return rc

    if a.check_cloud:
        local_path = Path(a.workbuddy_home) / "马厩归档总册.md"
        if a.out:
            local_path = Path(a.out)
        if not local_path.exists():
            print(f"本机总册不存在：{local_path}")
            return 2
        local_fp = fingerprint(local_path.read_text(encoding="utf-8"))
        cloud_fp, cloud_err = cloud_fingerprint()
        if cloud_err:
            print(f"无法比对云端：{cloud_err}")
            return 3
        diffs = compare_fingerprints(local_fp, cloud_fp)
        if not diffs:
            print(f"云端与本地一致：{cloud_fp}")
            return 0
        print("云端与本地不一致（漂移）：")
        for d in diffs:
            print(f"  - {d}")
        print(f"本机指纹：{local_fp}")
        print(f"云端指纹：{cloud_fp}")
        print("修法：重生成总册后按 archive-conversation SKILL §4 上传覆盖云端《马厩归档总册》")
        return 1

    if a.check:
        rc, msg = check_file(Path(a.check), Path(a.workbuddy_home))
        print(msg)
        return rc

    text, _ = build(Path(a.workbuddy_home), a.with_library)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"已写入 {a.out}（{len(text)} 字符）")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
