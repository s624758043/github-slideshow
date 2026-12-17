# RC 0.5.0 来源证据（Phase 2）

这一侧车不会登记正式来源、写台账、产生预测、设置排程或打开正式采集。`configs/sources/v050-rc-sources.v1.json` 是候选登记，不是正式 triple 授权；十项均为 `blocked`。使用 Python 3.11+ 和本应用依赖，从 `apps/football-predictor` 运行。

```sh
export PYTHONPATH=backend
python3 scripts/v050_rc_sources.py registry
python3 scripts/v050_rc_sources.py capture-jleague 32528 32521
python3 scripts/v050_rc_sources.py smoke --inbox /tmp/rc050-source-smoke
python3 scripts/v050_rc_sources.py verify \
  /tmp/rc050-source-smoke/jleague_data_site/synthetic-source-smoke/evidence/manifest.json \
  --allow-synthetic --linked
```

`capture-jleague` 一次最多八个明确的官方 `match_card_id`，仅访问固定 HTTPS 卡片路径，不跟随重定向，不循环、不重试、不查体彩。默认仅返回字段、UTC 捕获时刻、URL 和原始响应体 SHA‑256，响应体不落盘。确有原文留存依据时，可指定 `--inbox <path> --receipt-id <id> --retention-reference <依据>`：本工具保存引用，不替代权利判定。

多个留存 receipt 用 `inspect-jleague <manifest-1> <manifest-2> ...`。它先核对 SHA‑256，再按官方 `match_card_id`、UTC 捕获时刻归组，分别列出 HT、规时 FT 和同版 HT+FT 的最早**留存观察**，不是赛后原始发布时间。页面模板噪声不造成新的比分版本，观察到比分往返更正则保留新版本，缺字段不填零；杯赛/未能证明两半规时结果的比分不作为规时 FT。支持已核验卡片版式和同型常规 J 联赛，不假定所有年份或特殊赛制相同。球队键是官方俱乐部 profile slug，非 Data Site 搜索表数字登记键。完成时钟始终缺失：该卡片不提供可信规时实际终场 UTC，不使用抓取时间、`90'` 或开球加时长。此命令不会为真实 J.League 比赛生成 `FINAL_90` 或其他归一化文件。2,307 条旧档统一登记为 `legacy_unverified_provenance`，无回填和重写。

## 布局与核对

```text
<capture-inbox>/<source_name>/<receipt_id>/
  evidence/manifest.json     # rc050-evidence-v1
  evidence/raw/<sha256>      # 原始响应主体，未经转码、重新序列化或解压替换
  fixtures/manifest.json     # 可选：rc050-local-v1, kind=fixtures
  history/manifest.json      # 可选：rc050-local-v1, kind=results
  results/manifest.json      # 可选：rc050-local-v1, kind=results
```

证据 Schema：`configs/sources/rc050-evidence-v1.schema.json`。实际校验还要求 UTC、来源及方法一致、文件名对应正文 SHA‑256、文件长度和 SHA‑256 正确、不接受未来捕获或同一 URL 同一时刻多个观察。正文对象按 SHA‑256 去重，跨时点重复捕获可用同一对象，但必须分别保留各自的 `collected_at`。本地暂存校验后发布新 receipt，目标存在时不覆盖。CSV 清单遵循 `README-rc050.md`；归一化包内可复制同一原始对象（`rc050-local-v1` 不读越界路径），每个 artifact 按 SHA‑256、`source_name`、URL、UTC `collected_at` 和 `capture_method` 对应证据清单的同一记录。`history` 用 `kind: results`。同一 CSV 清单内遵循 Phase 1 原始 SHA‑256 唯一约束。

合成 `smoke` 输出三个子包各一行，只有显式 `--allow-synthetic` 才能验证，不能用于正式路径。`verify` 校验正文，`verify --linked` 可验证合成包与原文对应关系，并调用 Phase 1 CSV 校验（包括时间顺序和字段）。正式归一化联接调用 `rc050_source_bridge.verify_linked(..., authorized_sources=...)`，由运行链路传入已授权的 `(country, league_id) -> source_name`；不从候选登记、CSV、SHA 或 receipt 自动授权。缺可信 HT、FT、终场或版本时间，不能生成正规化 `FINAL_90`。其他审计来源（包括 DFL 的获授权历史档）不属于此版 receipt 采集适配器，不产正式归一化，也不修改 Phase 1 allowlist。

## 体彩：Windows 本地采集与离线同步

1. 在获授权的 Windows 本机，从官方正常渠道捕获原始响应主体和**原始捕获** UTC，保留实际 HTTPS URL。无法取得响应或仅有赛程外壳就记录 blocked；不要重新保存浏览器渲染后的 DOM 来冒充原始响应。工具不请求此站；`pack-windows` 只在 Windows 打包已经获得的文件。
2. 在原始文件同目录写 `capture-index.json`（UTF‑8 JSON 数组，每项只有 `file`、`source_url`、`collected_at`；`file` 是同目录文件名，时钟带 `Z` 或 `+00:00`）。在 PowerShell 执行：

   ```powershell
   $env:PYTHONPATH = 'backend'
   py -3 scripts/v050_rc_sources.py pack-windows C:\capture\capture-index.json `
     --inbox C:\staging --receipt-id win-001 --retention-reference $env:RC050_RETENTION_REFERENCE
   Get-FileHash -Algorithm SHA256 C:\staging\sporttery_windows\win-001\evidence\manifest.json
   ```

3. 经已获授权的传输渠道同步完整 `evidence` 到暂存区；**独立的授权记录**提供对应清单 SHA‑256（以小写传入），不能信任包自附校验和或在云端重新计算一个 hash 作为信任来源。收件侧只做本地校验/发布：

   ```sh
   python3 scripts/v050_rc_sources.py accept-windows /staging/win-001/evidence/manifest.json \
     --expected-manifest-sha256 "$TRUSTED_MANIFEST_SHA256" --inbox /capture-inbox --receipt-id win-001
   ```

同步不接收 normalized 子包；存在已合规的归一化文件时另由运行链路核对证据和正式映射。来源真实性及可信时间的人工复核不由哈希替代。没有提供真实授权的 Windows 原始赛果，本轮仅用合成文件测试完整性/坏包拒绝，不视作已运行 Windows 正式采集。
