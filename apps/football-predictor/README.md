# Football Predictor（竞彩足球量化分析平台）

独立应用目录，与仓库根目录 Jekyll/reveal.js 演示模板共存，互不覆盖。

## 定位

- 量化分析平台：概率、爆冷风险、赔率是否值得承担、不值得下注的场次。
- **不是**推荐软件。

## 当前里程碑：M1 + M2

- **M1**：SQLite 核心表、`CsvExcelAdapter`、溯源校验、完整度门禁、live/sandbox 隔离、质量 API。
- **M2**：主客场指数（贝叶斯平滑+样本量）、泊松+Dixon-Coles、比分矩阵、胜平负/总进球/让球、爆冷、半全场独立建模、`model_version`/`input_hash`。
- **未实现（M3）**：EV 产品化、串关、资金、回测。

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
