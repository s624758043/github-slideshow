import { useMemo, useState } from 'react'
import { api } from '../api'
import { useApp } from '../state'

export default function StakingPage() {
  const { bankroll, reserve, minEv } = useApp()
  const [kellyQ, setKellyQ] = useState(0.25)
  const [maxPct, setMaxPct] = useState(0.05)
  const [result, setResult] = useState<any>(null)
  const [raw, setRaw] = useState(
    JSON.stringify(
      [
        { key: 'demo-H', prob: 0.55, odds_decimal: 2.1, ev: 0.155, match_id: 1, kickoff_day: '2025-11-30' },
        { key: 'demo-A', prob: 0.2, odds_decimal: 2.0, ev: -0.6, match_id: 2, kickoff_day: '2025-11-30' },
      ],
      null,
      2,
    ),
  )

  const deployable = useMemo(() => Math.max(0, bankroll - reserve), [bankroll, reserve])

  const run = async () => {
    const opportunities = JSON.parse(raw)
    const out = await api.staking({
      opportunities,
      bankroll,
      reserve,
      max_stake_pct: maxPct,
      kelly_fraction_q: kellyQ,
      max_per_day: bankroll * 0.15,
    })
    setResult(out.result)
  }

  const expected = useMemo(() => {
    if (!result?.allocations?.length) return 0
    // rough: sum stake * ev estimate not stored; show stake total only
    return result.total_stake
  }, [result])

  return (
    <div className="panel">
      <h2>资金分配</h2>
      <p className="muted">分数凯利默认不满仓；无正 EV 时明确提示，不会为花完预算加入低价值选项。minEv 参考={minEv}</p>
      <div className="grid-3">
        <div className="stat">
          <div className="label">总资金</div>
          <div className="value">{bankroll}</div>
        </div>
        <div className="stat">
          <div className="label">备用金</div>
          <div className="value">{reserve}</div>
        </div>
        <div className="stat">
          <div className="label">可投入</div>
          <div className="value">{deployable}</div>
        </div>
      </div>
      <div className="filters">
        <label>
          凯利分数 q{' '}
          <input type="number" step="0.05" value={kellyQ} onChange={(e) => setKellyQ(Number(e.target.value))} />
        </label>
        <label>
          单注上限占比{' '}
          <input type="number" step="0.01" value={maxPct} onChange={(e) => setMaxPct(Number(e.target.value))} />
        </label>
        <button className="primary" onClick={() => void run()}>
          计算分配
        </button>
      </div>
      <textarea value={raw} onChange={(e) => setRaw(e.target.value)} rows={8} style={{ width: '100%' }} />
      {result?.warning_code === 'NO_POSITIVE_EV' && (
        <div className="empty">{result.message || '没有合适机会 / 无正期望，不建议分配仓位'}</div>
      )}
      {result && (
        <>
          <div className="grid-3" style={{ marginTop: 12 }}>
            <div className="stat">
              <div className="label">实际投入</div>
              <div className="value">{result.total_stake?.toFixed?.(2) ?? result.total_stake}</div>
            </div>
            <div className="stat">
              <div className="label">风险敞口</div>
              <div className="value">{((result.total_stake || 0) / bankroll * 100).toFixed(1)}%</div>
            </div>
            <div className="stat">
              <div className="label">方案注数</div>
              <div className="value">{result.allocations?.length || 0}</div>
            </div>
          </div>
          <table>
            <thead>
              <tr>
                <th>key</th>
                <th>注额</th>
                <th>全凯利</th>
                <th>分数凯利</th>
              </tr>
            </thead>
            <tbody>
              {(result.allocations || []).map((a: any) => (
                <tr key={a.key}>
                  <td>{a.key}</td>
                  <td className="mono">{a.stake?.toFixed?.(2)}</td>
                  <td className="mono">{a.kelly_full?.toFixed?.(3)}</td>
                  <td className="mono">{a.kelly_fractional?.toFixed?.(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">预期收益需结合各选 EV；此处展示投入规模={expected}</p>
        </>
      )}
    </div>
  )
}
