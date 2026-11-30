import { useEffect, useState } from 'react'
import { api, type MatchRow } from '../api'
import { useApp } from '../state'

export default function ParlaysPage() {
  const { includeSimulated, minEv, riskPref } = useApp()
  const [matches, setMatches] = useState<MatchRow[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const [result, setResult] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    void api.matches(includeSimulated).then(setMatches).catch((e) => setErr(String(e)))
  }, [includeSimulated])

  const toggle = (id: number) => {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const run = async () => {
    setErr(null)
    try {
      const ids = selected.length ? selected : matches.filter((m) => m.completeness_passed).map((m) => m.id)
      const out = await api.parlays(ids, minEv)
      setResult(out)
    } catch (e: any) {
      setErr(String(e?.detail?.message || e.message || e))
    }
  }

  return (
    <div className="panel">
      <h2>串关方案</h2>
      <p className="muted">
        风险偏好：{riskPref}（min EV={minEv}）。仅使用完整度通过且满足 EV 规则的选项；无正期望时显示「没有合适机会」。
      </p>
      <div className="filters">
        {matches.map((m) => (
          <label key={m.id} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="checkbox" checked={selected.includes(m.id)} onChange={() => toggle(m.id)} />
            <span className="mono">{m.jc_match_no || m.id}</span>
          </label>
        ))}
        <button className="primary" onClick={() => void run()}>
          生成 2/3/6 串
        </button>
      </div>
      {err && <div className="banner">{err}</div>}
      {result && (!result.plans || result.plans.length === 0) && (
        <div className="empty">{result.message || '没有合适机会'}</div>
      )}
      {result?.plans?.map((p: any, idx: number) => (
        <div key={idx} className="panel" style={{ background: 'var(--bg1)' }}>
          <h3>
            {p.parlay_type} · 组合赔率 {p.combined_odds?.toFixed?.(3) ?? p.combined_odds} · EV{' '}
            {p.combined_ev?.toFixed?.(3)}
          </h3>
          <p className="muted">联合概率（独立近似）{p.combined_prob?.toFixed?.(5)}</p>
          {p.correlation_risks?.length > 0 && (
            <div className="banner">相关风险：{p.correlation_risks.join('；')}</div>
          )}
          <table>
            <thead>
              <tr>
                <th>编号</th>
                <th>选项</th>
                <th>赔率</th>
                <th>模型概率</th>
              </tr>
            </thead>
            <tbody>
              {p.legs?.map((l: any, i: number) => (
                <tr key={i}>
                  <td className="mono">{l.jc_match_no}</td>
                  <td>
                    {l.play_type}:{l.selection_key}
                  </td>
                  <td className="mono">{l.odds_decimal}</td>
                  <td className="mono">{(l.model_prob * 100).toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}
