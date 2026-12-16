# Football Predictor（竞彩足球量化分析平台）

独立应用目录，与仓库根目录 Jekyll/reveal.js 演示模板共存，互不覆盖。

## 定位

- 量化分析平台：概率、爆冷风险、赔率是否值得承担、不值得下注的场次。
- **不是**推荐软件：不替你挑选项、不凑预算；没有正期望就显示「没有合适机会」。

## 本地启动（今天就能用）

需要 Python ≥ 3.11、Node ≥ 20.19。

```bash
cd apps/football-predictor
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cd frontend && npm ci && npm run build && cd ..   # 只需构建一次
uvicorn app.main:app --app-dir backend --port 8000
```

浏览器打开 <http://127.0.0.1:8000>：

1. 顶栏环境选 `live`。比赛首页**顶部绿色条**始终显示「导入赛日包」：下拉默认最新的 live 赛日包（当前是 `jc_261216`，周三 001–007；周二包 `jc_261215`、周一包 `jc_261214` 仍在），点 **一键导入**（成功后自动刷新列表）。这是 live 空列表时的主入口。
2. 点某场的 **深度分析**：看各玩法概率 / SP / EV；需要的选项点 **加入过关**；开球前可点 **赛前冻结（主版本）**。
3. 左栏 **串关方案** → 自选混合过关：截图里没有的 SP（比分、总进球、半全场）在表格里手填，勾选 2串1/3串1… 后点 **计算过关**。
4. **今天 16 场全是研究用时**：首页/今日报告点 **一键生成今日方案**（`POST /api/plans/today`）：单场众数 + **最大概率组合**（比分/总球/半全场/混合，缺 SP 仍出并标记）+ 研究 EV 2/3/6 串；一律 `RESEARCH_ONLY`，不写稳胆/购买金额。串关页仍可单独生成研究串；深度页琥珀色 **加入研究过关**。

也可用 curl 导入（与前端同一路径）：

```bash
# 推荐：按短名导入 data/imports/live/jc_261205（前端「一键导入」走此接口）
curl -sS -X POST http://127.0.0.1:8000/api/import/named \
  -H 'Content-Type: application/json' \
  -d '{"name":"jc_261205","tier":"live"}'

# 等价：按目录路径
curl -sS -X POST http://127.0.0.1:8000/api/import/bundle \
  -H 'Content-Type: application/json' \
  -d '{"path":"data/imports/live/jc_261205"}'

# 比分/总球/半全场等 OCR SP 合并（对阵校验，冲突拒收）后再入库
curl -sS -X POST http://127.0.0.1:8000/api/import/sp-pack \
  -H 'Content-Type: application/json' \
  -d '{"bundle_name":"jc_261205","tier":"live","then_import_bundle":true}'
```

玩法 SP 自动导入（Windows 落盘 → 云端校验）见 Project Context `docs/AUTO_SP_IMPORT.md`；本期截图导入明细见 `docs/JC261205_SCORE_SP_IMPORT.md`。

数据库默认写在当前目录 `football_predictor_m1.db`（可用 `FP_DATABASE_URL` 改）。旧库会自动补新列，不丢数据。
开发模式：另开终端 `cd frontend && npm run dev`，访问 <http://127.0.0.1:5173>（`/api` 代理到 8000）。

## 可用玩法

| 玩法 | 概率 | SP / EV | 混合过关最多关数 |
| --- | --- | --- | --- |
| 胜平负 | 原始联合分布边际；温度校准结果另栏展示 | 赛日包已含截图 SP | 8 |
| 让球胜平负 | 按本场让球数从比分矩阵结算 | 赛日包已含截图 SP | 8 |
| 总进球 0–7+ | 比分矩阵求和 | 需手填或导入 | 6 |
| 比分（31 项，含胜/平/负其他） | 比分矩阵 | 需手填或导入 | 4 |
| 半全场（9 项） | 同联赛带半场比分样本 ≥ 30 才建模，否则 `NOT_AVAILABLE` | 需手填或导入 | 4 |

混合过关时同场可以多选（复式拆成不同注，同一注不含同场两个选项），系统输出注数、总投入、每注组合 SP、独立近似概率、EV，以及同日/同队/同联赛相关风险。

## 规则与限制（必须知道）

- **赛程必须核验**：比赛要带 `fixture_ref`（截图文件 + sha256 或官方赛事 ID）和 `VERIFIED_SCREENSHOT` / `VERIFIED_OFFICIAL`，否则完整度不通过；赛日包生成器直接拒收未核验行、同编号不同对阵的冲突行、以及与对阵不符的 λ。
- **不跨联赛凑样本**：球队样本、联赛先验、半场占比都只取同联赛；不够就是 `NO_PROBABILITY`（附原因），不回退其他联赛或同义键。
- **原始联合分布 vs 校准胜平负**：比分、总进球、胜平负(原始)、EV 来自同一 Dixon-Coles `full_grid`。让球用 0–8 截断网格 + 尾部代理 (9,9)，相对 full_grid 可有约 0.1–0.3pp 差。半全场是同 λ 的独立半场+下半场模型，不是主矩阵边际（全场边际差约 ≤1pp）。温度默认 T=1（未校准占位），栏目标为「未校准（T=1，占位）」；只有 T≠1 才写「温度校准后」。
- **研究用防护**：全部腿为研究用时，混合过关返回 `code=RESEARCH_ONLY`，`actionable_positive_ev=0`；价值接口研究用时 `code=RESEARCH_ONLY` 且 `actionable=false`，界面不以绿色展示正 EV。模型与去水市场单项差 >0.20 标 `MODEL_MARKET_DIVERGENCE`；外部 λ 最近完场距开球 >60 天标 `STALE_LAMBDA`。
- **外部 λ**：261205 包用统计侧冻结的泊松 λ（`stats-poisson-261205-screenshot-verified`），本系统未回测，所以这 16 场全部标「研究用」，不出正式价值结论；本系统用 ρ=-0.05 的 Dixon-Coles 从 λ 推导各玩法，数值会与统计侧报告略有差别。
- **半全场**：261205 包里只有西甲、意甲、德甲、法甲有半场先验（开放赛果汇总，个人非商用），日职 / 日乙 / 澳超 / 葡超 / 荷甲为 `NOT_AVAILABLE`。
- **完整度**：261205 包没有积分和伤停数据，完整度显示不完整；伤停缺失是 UNKNOWN，不代表无伤停。
- **赛前冻结**：每场只允许一个主冻结（primary），其余只能登记为对照（control）；开球后拒绝冻结。
- **多源导入**：同联赛 + 同主客队 + 同开球日视为同一场，强制去重；比分冲突的那条拒收并记录。
- 过关概率按跨场独立相乘近似；实际奖金以出票 SP 为准，竞彩单注奖金另有上限。

## 新一期赛日包

1. 复制 `data/imports/live/jc_261205/source/` 到 `data/imports/live/jc_<期号>/source/`，按 `fixtures.csv` 同样的列填写（北京时间开球、SP、`fixture_verify_status`、`fixture_ref`）；有外部 λ 就填 `lambdas.csv`（编号 + 中文主客队名必须与赛程一致）。
2. 生成并检查：

   ```bash
   python3 scripts/build_jingcai_bundle.py data/imports/live/jc_<期号> --collected-at 2026-12-06T02:00:00Z
   ```

   输出 `conflict` 不为 0 时退出码为 1，需要先人工处理。
3. 页面刷新后在下拉里选新包导入。

## 测试

```bash
PYTHONPATH=backend python3 -m pytest -q
cd frontend && npm run build
python3 scripts/generate_demo_fixtures.py   # 重新生成模拟夹具（sandbox / 测试，全部 simulated）
```

## 结构约定

- `backend/app/adapters`：数据采集（CSV/Excel），与模型分离
- `backend/app/domain`：纯数学预测与分析，UI 不重写模型
- `frontend/`：React 界面（非荐单文案）
- `data/imports/live` vs `data/imports/sandbox`：正式与模拟隔离
- `data/fixtures/tests`：仅测试夹具，强制 `simulated`

设计文档在 Project Context `docs/`。
