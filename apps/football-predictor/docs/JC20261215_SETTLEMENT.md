# JC20261215 周二 001 结算（另条）

- 结算时间：2026-12-16T02:20:00Z
- 范围：竞彩周二 001，只计 **90 分钟**（含伤停，不含加时/点球）
- 已发预测：`poisson-dc-0.4.2` 冻结快照 `jc_261215/model_slate.json`（`JC261215-POISSON-DC-0.4.2`）——**不改写**
- 生产参数：本条**不调** `poisson_k` / `ρ` / `temperature` / `attack_contrast` / `match_half_life`；任何改参仍须过原门槛（全可评分约 19964 场：log loss 至少降 2×SE 且 0–1/2–3/4+ 命中不低于基线）

## 90 分钟比分

交叉：懂球帝公开赛果/开奖摘要、球迷屋战报、A-Leagues 官网战报、ESPN AU 终场页。半场/全场均为 0-1，无第二套冲突比分。官方 `webapi.sporttery.cn` 未取到正式开奖 SP，官方 SP 栏留空；公开开奖摘要客胜 SP 2.73、总进球 1 球 6.60、半全场负负 4.40、让负(−1) 1.54 仅作对照。

| 编号 | 对阵 | 半场 | 90 分钟 | 胜平负 | 总进球 | 让球线 | 让球实绩 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 周二001 | 阿德莱德联 vs 布里斯班狮吼 | 0-1 | 0-1 | 客 | 1 | 主让 1（−1） | 让负 |

让球结算：`margin = 主进球 − 客进球 + line`；本场 `0 − 1 + (−1) = −2` → 让负。

## 对照已发方向（只读）

已发快照整场为 `NO_PROBABILITY`（澳超主表样本不足门槛），胜平负 / 比分 / 总进球 / 让球 / 半全场均**没有模型方向**可计命中。转载对照价未参与选边。

| 编号 | 1X2 方向 | 命中 | 让球最大项 | 命中 | 比分最大格 | 命中 | 总进球众数 | 命中 | 半全场 | 命中 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 001 | NO_PROBABILITY | — | NO_PROBABILITY | — | NO_PROBABILITY | — | NO_PROBABILITY | — | NO_PROBABILITY | — |

粗计：无可计方向场次。

## 主表

- 目标：`matches_master.csv` 追加 1 行，`source=settlement_append_90min`，`coverage_status=REGULATION_90_STOPPAGE_INCLUDED_NO_ET`
- 本环境**未挂载**共享主表 store（`/cursor/stores/bc-3dc8f946-…`），因此**未能现场写入主表**
- 待追加行已落盘：`data/imports/live/jc_261215/master_append_pending.csv`；赛日包结果：`data/imports/live/jc_261215/results.csv`
- 挂载主表后：按 `(match_date, league, home_team, away_team)` 去重再追加；追加前核对行数前缀不变

## 没做的事

- 不改写 `jc_261215/model_slate.json` 已发「没有概率」结论
- 不改 `model_parameters.csv`，不重搜 k/ρ/T/ε/半衰期
- 不把转载价或官方盘口写进 λ
- 周三场次未开赛，不进本结算
