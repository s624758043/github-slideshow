# Domain（M2）

纯数学预测包：`strength` / `poisson` / `settlement` / `markets` / `htft` / `upset` / `hashing` / `league_scope`。

联赛共用数据库，不共用拟合参数。`league_scope` 拒绝把一个联赛的已拟合参数套到另一个联赛。J1 主场优势、J2 主客场、K League 1 半全场、K League 2 爆冷四个模型位尚未拟合。描述性的半场反转比例不能写进参数。

**禁止**依赖 `app.adapters` 或数据库会话。正式路径禁止主观打分→胜率映射，禁止默认半场平局刷量。
