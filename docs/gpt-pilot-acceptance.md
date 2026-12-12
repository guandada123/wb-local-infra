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

## 2026-12-12 11:1x 补充：项目自动驾驶已切 GPT（另一对话 ecb1b24，本段为风险基线）

> 本文档原「通过→下一步」把项目自动驾驶列为「需先确认 400K 上下文 / 成本倍率」的候选；
> 11:11 另一对话已直接切换（`项目自动驾驶.to: agent → agent-gpt`，提交 `ecb1b24`）。
> 本段补齐**当时未量化的风险基线**与**回滚触发条件**，供 12-19 前后判定。判定权在另一对话。

### 真实基线（hub.db 实测，2026-12-12 11:1x）

| 指标 | 实测 | 对 GPT 切换的含义 |
|---|---|---|
| 历史轮次 | 300（全 agent/DeepSeek） | 无任何 GPT 轮次可参照 |
| 平均输入 | 3.1M tokens/轮 | 远超市面主流上下文窗口 |
| 峰值输入 | 7.4M tokens/轮 | 超窗口即被 API 拒绝 |
| 缓存命中 | 平均 97% | GPT 冷缓存启动，前几轮全价计费 |
| 单轮耗时 | 均值 177s，max 846s，50 轮中 13 轮超 180s | `agent-gpt` 的 `AUTOLOOP_TIMEOUT=180` 硬超时 → 超时重试/失败概率显著 |
| 状态 | 280 done / 0 failed | DeepSeek 稳定性基线高 |

### 结构性风险（三项叠加，非「观察看看」级别）

1. **上下文**：单轮输入均值 3.1M / 峰值 7.4M tokens，gpt-6.2-astra 上下文窗口约 400K（待 API 实证），
   输入侧每轮**只带 prompt + 首轮事实包、无历史消息累计**（执行体 messages 单轮重放），
   但 3.1M 均值本身已超 400K 一个量级 → 高频下大概率被 API 拒绝（400/413）。
2. **成本**：DeepSeek 缓存命中 97% 是结构性优势（同 prompt 跨轮命中）；
   GPT 冷缓存（参照群消息研判 GPT 轮 cached 35%）下，百万级输入全价计费 → 单轮成本 2–4 倍，
   且项目自动驾驶量级是巡检日报的 ~10 倍/日。
3. **超时**：agent-gpt 固定 `AUTOLOOP_TIMEOUT=180`；历史 13/50 轮超 180s → 挂起/重试频率上升。

### 回滚触发条件（满足任一即回滚 `to: agent-gpt → agent`）

- 连续 2 轮 `failed` / `cancelled`（通道拒绝、超时、RegistryError）；
- 24h 内 done 占比 < 70%（DeepSeek 基线 93%）；
- 单日积分消耗 > 历史同任务 2 倍；
- 外部闸门 `verify_autopilot_round.py` 连续 2 日非 PASS。

### 观察点（不改路由，只记录）

- 首轮失败率与失败原因（400/413 vs 超时 vs 通道）；
- 冷缓存期长度（几轮后 cached 占比爬升）；
- Claude 复核链（`agent-review` = claude-sonnet-5-5）与主写 GPT 的正交性是否保持。

### 不重复建设的确认

- `autoloop-claude`（247B 包装器）已部署 live 且与仓内 byte-identical，`agent-autoloop check` 通过，110 passed；
- 补丁 `rules-20261212-1059-uncommitted.patch` 中的「Claude 复核 / 切 GPT」变更已被 ecb1b24 吸收，可归档。
