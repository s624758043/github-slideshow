import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import ReactECharts from 'echarts-for-react'
import { api } from '../api'
import { useApp } from '../state'

export default function MatchDetailPage() {
  const { id } = useParams()
  const matchId = Number(id)
  const { env } = useApp()
  const sandbox = env === 'sandbox'
  const [detail, setDetail] = useState<any>(null)
  const [pred, setPred] = useState<any>(null)
  const [value, setValue] = useState<any>(null)
  const [market, setMarket] = useState('jc_sp')
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    if (!matchId) return
    ;(async () => {
      try {
        setErr(null)
        const d = await api.match(matchId)
        setDetail(d)
        const p = await api.predict(matchId, sandbox || d.match.data_tier === 'simulated')
        setPred(p)
        const v = await api.value(matchId, market, sandbox || d.match.data_tier === 'simulated')
        setValue(v)
      } catch (e: any) {
        setErr(String(e?.detail?.message || e?.detail || e.message || e))
      }
    })()
  }, [matchId, sandbox, market])

  const heatOption = useMemo(() => {
    if (!pred?.scores_top) return null
    const data: [number, number, number][] = []
    for (const [k, v] of Object.entries(pred.scores_top)) {
      if (k === 'other') continue
      const [h, a] = k.split('-').map(Number)
      data.push([a, h, Number(v)])
    }
    return {
      tooltip: { formatter: (p: any) => `${p.value[1]}-${p.value[0]}: ${(p.value[2] * 100).toFixed(2)}%` },
      xAxis: { type: 'category', data: [...Array(9).keys()], name: '客' },
      yAxis: { type: 'category', data: [...Array(9).keys()], name: '主' },
      visualMap: { min: 0, max: Math.max(...data.map((d) => d[2]), 0.01), orient: 'horizontal', left: 'center' },
      series: [{ type: 'heatmap', data, label: { show: false } }],
    }
  }, [pred])

  if (err) return <div className="banner">{err}</div>
  if (!detail) return <div className="muted">加载中…</div>
  const m = detail.match
  const comp = detail.completeness

  return (
    <div>
      <p>
        <Link to="/">← 返回列表</Link>
      </p>
      <div className="panel">
        <h2>
          {m.jc_match_no || '无编号'} · {m.home_team} vs {m.away_team}
        </h2>
        <div className="muted mono">
          {m.league_code} · {m.kickoff_at} · 让球 {m.handicap_line ?? '—'} · tier={m.data_tier}
        </div>
        <div className="muted">
          来源 {m.source_name || '缺失'} · 采集 {m.collected_at || '缺失'}
          {m.source_url ? ` · ${m.source_url}` : ''}
        </div>
        <div className="row-actions" style={{ marginTop: 12 }}>
          <select
            value={market}
            onChange={(e) => {
              setValue(null)
              setMarket(e.target.value)
            }}
          >
            <option value="jc_sp">竞彩 SP</option>
            <option value="overseas">海外</option>
            <option value="exchange">交易市场</option>
          </select>
          <button
            className="primary"
            onClick={async () => {
              const blob = (await api.exportAnalysis(matchId, sandbox || m.data_tier === 'simulated')) as Blob
              const url = URL.createObjectURL(blob)
              const a = document.createElement('a')
              a.href = url
              a.download = `analysis_${matchId}.xlsx`
              a.click()
              URL.revokeObjectURL(url)
            }}
          >
            导出 Excel 报告
          </button>
        </div>
      </div>

      <div className="panel">
        <h3>数据完整性</h3>
        {!comp.passed && (
          <div className="banner">数据不完整，不输出下注价值判断（研究用概率仍可展示）。</div>
        )}
        <ul>
          {comp.items?.map((i: any) => (
            <li key={i.key} className={i.ok ? 'chip-ok' : 'chip-missing'}>
              {i.key}: {i.ok ? 'OK' : '缺失'} — {i.detail}
            </li>
          ))}
        </ul>
      </div>

      <div className="grid-2">
        <div className="panel">
          <h3>积分 / 战意相关（有来源才展示）</h3>
          {detail.standings?.length ? (
            <table>
              <thead>
                <tr>
                  <th>队</th>
                  <th>积分</th>
                  <th>排名</th>
                  <th>来源</th>
                  <th>时间</th>
                </tr>
              </thead>
              <tbody>
                {detail.standings.map((s: any, idx: number) => (
                  <tr key={idx}>
                    <td>{s.team_id}</td>
                    <td>{s.points}</td>
                    <td>{s.rank}</td>
                    <td>{s.source_name}</td>
                    <td className="mono">{s.collected_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="muted">无积分快照</div>
          )}
        </div>
        <div className="panel">
          <h3>伤停</h3>
          {detail.injuries?.length ? (
            <table>
              <thead>
                <tr>
                  <th>球员</th>
                  <th>状态</th>
                  <th>确认</th>
                  <th>来源/时间</th>
                </tr>
              </thead>
              <tbody>
                {detail.injuries.map((i: any, idx: number) => (
                  <tr key={idx}>
                    <td>{i.player_name}</td>
                    <td>{i.status}</td>
                    <td>
                      <span className={`badge ${i.confirm_state === 'confirmed' ? 'ok' : 'warn tag-unconfirmed'}`}>
                        {i.confirm_state}
                        {i.confirm_state !== 'confirmed' ? '（未确认）' : ''}
                      </span>
                    </td>
                    <td className="muted">
                      {i.source_name} · {i.collected_at}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="muted">无伤停覆盖数据</div>
          )}
        </div>
      </div>

      {pred && (
        <>
          <div className="panel">
            <h3>预期进球与主客场样本量</h3>
            <div className="grid-3">
              <div className="stat">
                <div className="label">λ home</div>
                <div className="value">{pred.lambda_home?.toFixed(3)}</div>
              </div>
              <div className="stat">
                <div className="label">λ away</div>
                <div className="value">{pred.lambda_away?.toFixed(3)}</div>
              </div>
              <div className="stat">
                <div className="label">样本量 主/客</div>
                <div className="value">
                  {pred.home_sample_size} / {pred.away_sample_size}
                </div>
              </div>
            </div>
            <p className="muted">model_version={pred.model_version} · research_only={String(pred.research_only)}</p>
            {heatOption && <ReactECharts option={heatOption} style={{ height: 320 }} />}
            <p className="muted">尾部 other={pred.scores_top?.other?.toFixed?.(4) ?? pred.scores_top?.other}</p>
          </div>

          <div className="grid-2">
            <div className="panel">
              <h3>胜平负 / 让球 / 总进球</h3>
              {Object.entries(pred.one_x_two || {}).map(([k, v]) => (
                <div key={k}>
                  {k}: {(Number(v) * 100).toFixed(1)}%
                  <div className="prob-bar">
                    <span style={{ width: `${Number(v) * 100}%` }} />
                  </div>
                </div>
              ))}
              <h4>让球</h4>
              <pre className="mono muted">{JSON.stringify(pred.handicap, null, 2)}</pre>
              <h4>总进球</h4>
              <pre className="mono muted">{JSON.stringify(pred.totals, null, 2)}</pre>
            </div>
            <div className="panel">
              <h3>半全场九种 / 爆冷</h3>
              <pre className="mono muted">{JSON.stringify(pred.htft, null, 2)}</pre>
              <h4>爆冷</h4>
              <pre className="mono muted">{JSON.stringify(pred.upset, null, 2)}</pre>
              <p className="muted">热门不胜 = 平局 + 弱队获胜</p>
            </div>
          </div>
        </>
      )}

      <div className="panel">
        <h3>单市场 EV（{market}）</h3>
        {!value ? (
          <div className="muted">加载中…</div>
        ) : (
          <>
            {value.research_only && (
              <div className="banner">研究用 / 非正式价值结论：{value.message}</div>
            )}
            {value.code === 'NO_SUITABLE_OPPORTUNITY' && (
              <div className="empty">没有合适机会</div>
            )}
            <table>
              <thead>
                <tr>
                  <th>选项</th>
                  <th>模型概率</th>
                  <th>赔率</th>
                  <th>Fair Odds</th>
                  <th>EV</th>
                </tr>
              </thead>
              <tbody>
                {(value.quotes || []).map((q: any) => (
                  <tr key={q.selection_key}>
                    <td>{q.selection_key}</td>
                    <td className="mono">{(q.model_prob * 100).toFixed(1)}%</td>
                    <td className="mono">{q.odds_decimal}</td>
                    <td className="mono">{q.fair_odds?.toFixed(3)}</td>
                    <td className="mono">{q.ev?.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </div>
  )
}
