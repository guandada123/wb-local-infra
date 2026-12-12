# GPT 试点扩面验收：自动化巡检日报（2026-12-12 启动，同日回滚）

> **结论（2026-12-12 11:0x，取证后判定）：DeepSeek 胜，已回滚。**
> 66 轮实跑数据（62 done / 0 failed，近 10 轮门禁全 PASS）显示 DeepSeek 在该任务上全面占优；
> 关键硬伤是**成本结构性劣势**：DeepSeek 近 5 轮输入 77 万–225 万 tokens、缓存命中 95%–97%，
> 而 GPT 换过来无历史缓存可命中（试点轮缓存仅 35%–54%），每天百万级冷缓存从头计费，
> 按 CatRouter 价差日成本预计 2–4 倍。成本劣势是结构性的，不因 GPT 表现好转而消失，
> 因此无需等 7 天验证。回滚动作：`自动化巡检日报.to: agent-gpt → agent`，快照已回迁并提交。
> 群消息研判（`agent-gpt`）试点保留不变。

## 背景与目标

- 试点起点：`agent-gpt`（gpt-6.2-astra，CatRouter registry 通道）仅 2 轮（1 done / 1 nothing），
  证据量不足以判断能否接手 DeepSeek（`agent`）的调度工作。
- 本轮扩面：把「自动化巡检日报」（cron 10 18 * * *，每日约 1–2 轮）从 `agent` 切到 `agent-gpt`，
  跑 7 天验收。它是**只读 + 生成报告 + 硬门禁**型任务：
  - 执行体跑 `inspection_report.py --json` 取数，模型只做推理与撰写；
  - 产出被 `verify_daily_report.py` 硬校验（PASS/FAIL/INCONCLUSIVE），验收判据自带、无需自编。
- 该规则带 `[[AUTOLOOP_EXTERNAL_REVIEW:claude]]` 标记：最终文本会送 Claude 复核后替换——
  质量兜底仍在，但**执行层（跑脚本/查漏点/写六节）完全由 GPT 承担**，能力验证目标不变。

## 切换记录

- live：`~/.agent-autoloop/rules.json` → `自动化巡检日报.to: agent → agent-gpt`
- 备份：`~/.agent-autoloop/rules.json.bak-20261212-pre-inspection-gpt`
- 仓内快照：`wb-local-infra/autoloop/rules.json` 已回迁，逐字节一致（shasum 8ede21e7…）
- 回滚：`to` 改回 `agent` + 快照回迁 + 提交（改前必先备份）

## 验收判据（7 天窗口，2026-12-12 18:10 首轮到 2026-12-19）

| 维度 | 判据 | 对照基准（agent 近 7 天） |
|---|---|---|
| 完成率 | done 占比 ≥ 90%（含 nothing 不算失败） | agent 486/514 ≈ 94.6% |
| 门禁 | `verify_daily_report.py` PASS ≥ 6/7 天 | agent 历史一致 |
| 重试率 | attempts>1 占比不显著高于 agent | agent 基线待统计 |
| 硬失败 | 无 RegistryError / 通道硬失败 | agent 0 |
| 群推送 | 报告正常进飞书群 | 正常 |
| 成本 | usage 总量 ≤ DeepSeek 同任务 2 倍 | 记录对比 |

### 统计命令（验收日跑，数字以命令输出为准）

```bash
# 完成率与状态分布
sqlite3 -column ~/.agent-autoloop/hub.db \
 "select agent, count(*), sum(state='done'), sum(state='nothing'), sum(state='failed'), sum(state='cancelled')
  from runs where rule='自动化巡检日报' group by agent;"

# GPT 各轮明细（耗时=finished_at-created_at）
sqlite3 -column ~/.agent-autoloop/hub.db \
 "select substr(created_at,1,16) ts, state, attempts, summary, error, usage
  from runs where agent='agent-gpt' and rule='自动化巡检日报' order by created_at desc;"

# 门禁结果（Claw 侧）
python3 /Users/guan/WorkBuddy/Claw/scripts/verify_daily_report.py --date <当天>   # 期望 PASS rc=0
```

## 通过 → 下一步

- 扩面到「项目自动驾驶」（30 10,12,15,19,21,23 * * *，量最大，25 轮/日）——需先确认：
  1. gpt-6.2-astra 400K 上下文 vs DeepSeek 近期单轮 130 万–234 万输入是否可承载
     （试点轮输入仅 5.2 万，长任务未验证）；
  2. 成本：DeepSeek 百万级缓存输入的高频任务转 GPT 系后的积分消耗。
- 复核链（`agent-review` = deepseek-v4-pro）与主写模型正交，切换不破坏「写审分离」。

## 不通过 → 回滚

- `to` 改回 `agent` → 快照回迁 → 提交。判定「GPT 不宜扩面」，保留现有一条规则试点。
