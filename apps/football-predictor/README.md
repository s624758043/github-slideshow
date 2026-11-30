# Football Predictor（竞彩足球量化分析平台）

独立应用目录，与仓库根目录 Jekyll/reveal.js 演示模板共存，互不覆盖。

## 定位

- 量化分析平台：概率、爆冷风险、赔率是否值得承担、不值得下注的场次。
- **不是**推荐软件。

## 里程碑

1. **M1** 数据管理系统
2. **M2** 核心预测引擎（泊松 / 比分矩阵 / 胜平负 / 让球 / 爆冷 / 半全场）
3. **M3** EV、串关、资金、回测（先扎实 M1+M2）

## 结构约定

- `backend/adapters`：数据采集（CSV/Excel 等），与模型分离
- `backend/domain`：纯数学预测，不依赖适配器
- `data/imports/live` vs `data/imports/sandbox`：正式与模拟隔离

设计文档在 Project Context `docs/`（见 design-overview.md）。

本目录当前为骨架占位；业务实现按 M1→M2 迭代。
