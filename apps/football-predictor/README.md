# Football Predictor（竞彩足球量化分析平台）

独立应用目录，与仓库根目录 Jekyll/reveal.js 演示模板共存，互不覆盖。

## 定位

- 量化分析平台：概率、爆冷风险、赔率是否值得承担、不值得下注的场次。
- **不是**推荐软件。

## 当前里程碑：M1 + M2 + M3（分析能力）

- **M1**：数据管理 / 溯源 / 完整度 / sandbox。
- **M2**：泊松+DC 预测引擎 / 半全场 / 爆冷。
- **M3**：滚动回测指标、单市场 EV、2/3/6 串、分数凯利资金分配。
- **未实现**：完整六页前端 UI（下一阶段）。

## 本地运行

```bash
cd apps/football-predictor
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn app.main:app --app-dir backend --reload
```

## 结构约定

- `backend/app/adapters`：数据采集（CSV/Excel），与模型分离
- `backend/app/domain`：M1 留空；M2 再放纯数学预测
- `data/imports/live` vs `data/imports/sandbox`：正式与模拟隔离
- `data/fixtures/tests`：仅测试夹具，强制 `simulated`

设计文档在 Project Context `docs/`。
