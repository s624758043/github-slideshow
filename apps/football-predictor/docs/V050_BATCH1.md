# 0.5.0 第一批：黄金基准和概率接口

核对时间：北京时间 2026-12-17。这一批不合并拉取请求，不改 `PredictMatch`，不改已发出的预测，不改 V3.4.18 / V3.4.19。前一轮单旋钮网格不是这一批的完成标志。

预检全文在 `/cursor/stores/bc-3dc8f946-d45c-4e51-b014-41b848a980e7/internal/v050-backtest-readiness.md`。主表 SHA-256 `952b29012168f02f423d8abf769d62984cc1c4e1473aba953ea578869a12a684`，**44833** 行。

## 预检对接口的约束

主表没有 `completed_at`。可直接验证完场钟点的行是 **0**。`collected_at` 是批量采集时间，不能回填成完场时刻。开球钟、开球加 90 分钟、开球加 120 分钟、`match_date` 和 `match_status=completed` 都不能充当当时已知的完场。

国家列为空 **4658** 行。半场两列都缺 **3309** 行。没有独立球队 ID，也没有场地时区。`kickoff_time_basis` 里不能可靠解释日界的有：`source_time_timezone_unspecified` **17270** 行，`CET_minus_1_convention_source_not_UTC` **4614** 行，`open_matchday_time_not_relabeled` **106** 行。这些行的时钟不参加严格完场判断。

至 2026-08-31 的合格场、2026-09-01 至 2026-12-06 的合格场，以及更早的训练和验证切分，都已经进过选择、确认或报告。没有可以称为初次封存的测试集。以后在这张主表上的回放标成探索性，不以历史重放宣布新版胜出。19,964 场只作 0.4.4 的回归参考。

## 报告口径和服务口径

0.4.4 服务 `PredictMatch` 按数据库 `league_id` 取历史。`League` 没有国家列。同名联赛代码会进同一个池。截止是这场的 `match_date`，同一天不论钟点都不进 λ。攻防把主客场都算进去。胜平负来自 Dixon-Coles 的 0 到 20 全表。让球用 0 到 8 的格子，尾部整块记到代理比分 9-9。半场 α 用该联赛全部更早的半场，不足 30 场时服务还可能改读 `LeagueHtPrior`。服务不算 Elo。

走表和已发报告不是这条路径。走表的键是 `(country, league)`，空国家不并。报告脚本 `blank_merge` 还会按队名交集合并一部分空国家，并且主队只计主场、客队只计客场。Elo 的 K=20、主场分 60、平局底和平局斜率来自 `football-backtest-2025-2026/models/elo_model.py` 的 `raw_probs`，不在 `PredictMatch` 里。

## 这一批的接口

文件：`apps/football-predictor/backend/app/domain/probability_api.py`。

`predict(match, historical_data)` 不接收赔率、金额、投注选择，也不接收本场赛果。`experiment=None` 时走 0.4.4 的日期回放：`match_date` 更早才进入，权重 `2^(-t/270)`。`experiment_id` 不能写成 `poisson-dc-0.4.4`。

库内回放只用这个日期口径。严格完场是独立实验 `strict_completed`。它只在调用方另行给出带时区的 `completed_at`，并且该时刻早于本场带时区的开球时，才收进同一天，权重为 1。`completed_at` 若等于该行自己的开球，或正好是开球加 90 或 120 分钟，视为用开球假装完场，排除。无时区或两边时区不一致的日界排除。没有完场钟点时，严格模式退回更早的比赛日，不猜。

泊松和 Dixon-Coles 各自从全表取胜平负，不做平均。`predict` 在同一批过滤后的历史上做独立 Elo 回放；两队都有赛前评分时给出评分和胜平负，有一队没打过则该项为空。`PredictMatch` 仍不输出 Elo。`structural_elo_probs` 与 `elo_model.raw_probs` 同形。`evaluate(prediction, actual_result)` 单独接受赛果，不重算 λ。

让球的服务口径仍把尾部记到 9-9，字段是 `handicap_service`。`handicap_full_grid` 按全表每一格自己的比分结算，不拿代理格决定胜平负。0 到 20 的表在现有函数里已经归一，`tail` 是其中 0 到 8 展示格之外的剩余，不是 20 球以外的未归一质量。这个差别写在返回值的 `compatibility` 里，不改旧函数。

## 黄金基准

输入由 `apps/football-predictor/scripts/build_v050_golden.py` 的 `build_case` 构造：虚构队名 `Side0` 到 `Side7`，联赛 `Synthetic League`。不是主表行。输出锁在 `apps/football-predictor/tests/fixtures/v050_golden_output.json`。默认 `predict` 必须和这份输出一致。同一天那一行带有独立的完场钟点，只供严格模式的合成测试；默认日期回放不收它。

`adjunct_not_from_service.elo` 是结构 Elo，来源标明不是服务输出。
