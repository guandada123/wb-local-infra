# 备份清单（谁在备份什么、恢复演练到过哪一步）

> 2026-12-03 由全项目审计（2026-12-02）P2-3 整改产出。基线证据：当日只读审计 + 12-01 恢复演练回读。
> 维护约定：每完成一次恢复演练，更新「最近验证」列；任何新数据落盘先在此登记「权威备份」再上线。
> 铁律依据：唯一副本须答「数据在哪、谁备份」；备份优先级 数据 > 配置 > 代码。

## 一、数据类（不可再生，最高优先级）

| 数据 | 位置 | 权威备份 | 离机性 | 最近验证 | 风险标注 |
|---|---|---|---|---|---|
| 模拟盘账本 `simulation/portfolio.json` | Claw/.workbuddy/data/ | **git 远端（GitHub 私有仓）**——唯一离机副本 | ✅ 离机 | 12-02 审计实证（两个定时备份脚本均不覆盖它） | 🔴 单点：git 是唯一离机通道；改备份链路前**禁止出跟踪**（复审 R2 裁定） |
| 实盘账本 `user/portfolio.json` | Claw/.workbuddy/data/user/ | 同上（git 跟踪 + 远端） | ✅ 离机 | 与模拟盘同链路 | 中台代码级硬拦截写入方 |
| 交易记忆 / 辩论结果 `trading_memory.json`、`debate_result.json` | Claw/.workbuddy/data/ | git 跟踪 + 远端（同上链路） | ✅ 离机 | 随批量提交自动化 | — |
| PMF 数据库 | project-monitor-fusion | `pmf-db-snapshot` 每日 03:00 SQL 快照提交进 PMF git 并 push；`pmf-db-snapshot-catchup` 兜底 | ✅ 离机（git push） | **2026-12-01 03:30 恢复演练通过：19 张表行数与快照一致**（launchd 定时器首次自主触发，非 kickstart） | 11-30/12-01 曾连续两天 push 被拒，12-02 catchup 自愈；catchup 有 preflight 自愈（12-02） |
| 用户记忆 MEMORY.md / 规则层 | ~/.workbuddy/user-*/memory/ | 私有仓 `guandada123/workbuddy-user-memory`（main=活历史 + bak-history 快照 + tag），推送挂 wb-liveness | ✅ 离机 | CI 卡口（声明一致性/预算/凭据）+ 推送告警 | 恢复手册 = 仓内 RESTORE.md |

## 二、配置类（半可再生）

| 数据 | 位置 | 权威备份 | 离机性 | 最近验证 | 风险标注 |
|---|---|---|---|---|---|
| launchd 配置（38 个 job） | ~/Library/LaunchAgents | `wb-local-infra/launchd/` 快照（install.sh --plists 可恢复）+ active.txt 清单 | ✅ 离机（私有仓） | 12-02 审计：live ↔ 快照逐字节一致；`agent-autoloop.plist` 漂移已回写（c4270c6） | `com.user.*` 外的 job 已纳入清单（12-02 起） |
| 中台配置/凭据 `~/.agent-autoloop`（feishu.json、rules.json、master.key 等） | ~/.agent-autoloop | `com.user.autoloop-backup` 每日 23:40 → `/Volumes/ZHITAI/backups/agent-autoloop` | ⚠️ **同机异卷**（内盘→外盘），无离机副本 | 12-02 审计确认覆盖关系 | 🔴 无离机副本；master.key/feishu.json 泄漏面受 600 权限保护 |
| WorkBuddy 自动化定义（242 条含已删，93 激活） | ~/.workbuddy/workbuddy.db | `com.user.automation-export` 每周日 00:35 只读导出 JSON → **wb-local-infra 私有仓**（latest + history 滚动 8 份） | ✅ 离机（git push） | 2026-12-03 首跑 242 条已推送（76b6234）；幂等复跑跳过 | 缺口一号已关闭；改动自动化后等周日快照，急时可手动跑脚本 |
| 各仓 `.env`（4 个） | 各仓根 | **无备份（有意）**：凭据类不备份，泄漏面靠 600 权限 + infra-sync-check 每日守 | — | 12-03 infra-sync-check 首跑即抓到 PMF 644 | 丢失需重新申请凭据（可接受） |

## 三、可再生类（脚本重算，不设备份，只设重算入口）

| 数据 | 重算方式 |
|---|---|
| automation_health / macro_data / source_weights / heartbeat / mainboard_scan_pool / inspection_hub registry | 各写入脚本（12-02 已出 git 跟踪，见 Claw 579f4d09） |
| pool_health.json、stock_pool_quotes_cache.json | 股票池体检自动化（周日 23:25） |
| `_archive/INDEX.md`、马厩归档总册 | archive-index.py / majiu-archive-index.py（过期由 infra-sync-check 报） |
| StockInsight `.venv` / `.deps` | requirements.lock 重建（12-03 已建，收集 1896 用例 0 错） |

## 四、已知缺口（按优先级）

1. ~~🔴 WorkBuddy 自动化定义只有 7 天滚动备份且不离机~~ **已关闭（2026-12-03）**：`com.user.automation-export` 每周日 00:35 导出全量 JSON 进 wb-local-infra 私有仓
2. 🟡 `~/.agent-autoloop` 备份为同机异卷、无离机副本。
3. 🟡 `wb-offsite-mirror`（03:20）目标与源同在 /Volumes/ZHITAI 物理卷——**名字叫 offsite，实际不离机**（12-02 审计 N4），它保护的是内盘数据对外盘的副本，不防盘损。
4. ⚪ `每日数据备份 00:10`（WorkBuddy 自动化）的覆盖范围未核实——列入下次审计。
