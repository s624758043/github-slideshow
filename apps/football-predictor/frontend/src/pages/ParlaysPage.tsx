import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type MatchRow } from '../api'
import { useApp } from '../state'
import { PLAY_LABELS, pct, selectionLabel } from '../format'

const JC_MAX: Record<string, number> = { '1x2': 8, handicap: 8, total_goals: 6, correct_score: 4, htft: 4 }

function MixedParlay() {
  const { cart, removeLeg, updateLegOdds, clearCart } = useApp()
  const [sizes, setSizes] = useState<number[]>([2])
  const [multiplier, setMultiplier] = useState(1)
  const [result, setResult] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)
  const nMatches = new Set(cart.map((l) => l.match_id)).size
  const maxLegs = cart.length ? Math.min(8, ...cart.map((l) => JC_MAX[l.play_type] ?? 8)) : 8

  const run = async () => {
    setErr(null)
    setResult(null)
    try {
      setResult(await api.mixedParlay({ legs: cart, sizes, stake_per_ticket: 2, multiplier }))
    } catch (e: any) {
      setErr(String(e?.detail?.message || e?.detail || e.message || e))
    }
  }

  return (
    <div className="panel">
      <h2>自选混合过关（M串1）</h2>
      <p className="muted">
        在比赛深度页把任意玩法的选项「加入过关」。同场可多选（复式拆成不同注）。竞彩最多关数：胜平负/让球 8、总进球 6、比分/半全场 4；混合时取最小值。
        系统不替你挑选项，只算注数、组合 SP、独立近似概率和期望。
      </p>
      {cart.length === 0 ? (
        <div className="empty">
          过关单为空。去 <Link to="/">比赛首页</Link> 打开深度分析添加选项。
        </div>
      ) : (
        <>
          <table>
            <thead>
              <tr>
                <th>选项</th>
                <th>玩法</th>
                <th>手填 SP（导入里没有时必填）</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {cart.map((l) => (
                <tr key={`${l.match_id}-${l.play_type}-${l.selection_key}`}>
                  <td>{l.label || `${l.match_id} ${selectionLabel(l.play_type, l.selection_key)}`}</td>
                  <td>{PLAY_LABELS[l.play_type]}</td>
                  <td>
                    <input
                      type="number"
                      step="0.01"
                      min="1.01"
                      placeholder="留空=用导入 SP"
                      value={l.odds_decimal ?? ''}
                      onChange={(e) => updateLegOdds(l, e.target.value ? Number(e.target.value) : null)}
                      style={{ width: 130 }}
                    />
                  </td>
                  <td>
                    <button onClick={() => removeLeg(l)}>移除</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="filters" style={{ marginTop: 10 }}>
            <span className="muted">
              {nMatches} 场 · 本单最多 {maxLegs} 关 · 过关方式：
            </span>
            {[2, 3, 4, 5, 6, 7, 8].map((n) => (
              <label key={n} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                <input
                  type="checkbox"
                  disabled={n > nMatches || n > maxLegs}
                  checked={sizes.includes(n)}
                  onChange={() => setSizes((s) => (s.includes(n) ? s.filter((x) => x !== n) : [...s, n]))}
                />
                {n}串1
              </label>
            ))}
            <label>
              倍数{' '}
              <input
                type="number"
                min={1}
                value={multiplier}
                onChange={(e) => setMultiplier(Math.max(1, Number(e.target.value) || 1))}
                style={{ width: 70 }}
              />
            </label>
            <button className="primary" disabled={!sizes.length || nMatches < 2} onClick={() => void run()}>
              计算过关
            </button>
            <button onClick={clearCart}>清空</button>
          </div>
        </>
      )}
      {err && <div className="banner">{err}</div>}
      {result && (
        <div style={{ marginTop: 12 }}>
          {result.leg_errors?.length > 0 && (
            <div className="banner">
              以下选项未计入：
              {result.leg_errors.map((e: any) => `${e.match_id} ${PLAY_LABELS[e.play_type] || e.play_type}:${e.selection_key} → ${e.code} ${e.message}`).join('；')}
            </div>
          )}
          {!result.ok ? (
            <div className="empty">{result.message}</div>
          ) : (
            <>
              {(result.code === 'RESEARCH_ONLY' || result.research_only) && (
                <div className="banner">
                  {result.code === 'RESEARCH_ONLY' ? 'RESEARCH_ONLY · ' : ''}
                  {result.message || '研究用：含外部 λ / 手填 SP / 数据不完整，不构成正式价值结论。'}
                  正 EV 仅作研究数字，不以绿色可行动样式展示。
                </div>
              )}
              {result.code === 'NO_POSITIVE_EV' && <div className="empty">{result.message}</div>}
              {(result.warnings || []).length > 0 && (
                <div className="banner">
                  {(result.warnings as string[]).map((w: string) => (
                    <div key={w}>{w}</div>
                  ))}
                </div>
              )}
              <div className="grid-3" style={{ margin: '10px 0' }}>
                <div className="stat">
                  <div className="label">注数 / 总投入</div>
                  <div className="value">
                    {result.summary.n_tickets} 注 / ¥{result.summary.total_stake.toFixed(0)}
                  </div>
                </div>
                <div className="stat">
                  <div className="label">
                    模型期望回报 / 期望盈亏{result.research_only ? '（研究用）' : ''}
                  </div>
                  <div className="value">
                    ¥{result.summary.expected_return.toFixed(2)} / {result.summary.expected_profit.toFixed(2)}
                  </div>
                </div>
                <div className="stat">
                  <div className="label">单注最高奖金</div>
                  <div className="value">¥{result.summary.max_single_return.toFixed(2)}</div>
                </div>
              </div>
              {result.summary.skipped?.length > 0 && (
                <p className="muted">未出注：{result.summary.skipped.join('；')}</p>
              )}
              {result.correlation_risks?.length > 0 && (
                <div className="banner">相关风险：{result.correlation_risks.join('；')}</div>
              )}
              <table>
                <thead>
                  <tr>
                    <th>关数</th>
                    <th>组合</th>
                    <th>组合 SP</th>
                    <th>模型概率（独立近似）</th>
                    <th>EV{result.research_only ? '（研究用）' : ''}</th>
                    <th>中奖奖金</th>
                  </tr>
                </thead>
                <tbody>
                  {result.tickets.slice(0, 200).map((t: any, i: number) => (
                    <tr key={i}>
                      <td>{t.size}串1</td>
                      <td style={{ fontSize: 12 }}>{t.legs.join(' × ')}</td>
                      <td className="mono">{t.combined_odds.toFixed(2)}</td>
                      <td className="mono">{pct(t.combined_prob, 2)}</td>
                      <td
                        className="mono"
                        style={{
                          color:
                            !result.research_only && t.ev > 0 ? 'var(--ok)' : undefined,
                        }}
                      >
                        {t.ev.toFixed(3)}
                      </td>
                      <td className="mono">¥{t.return_if_win.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {result.tickets.length > 200 && <p className="muted">仅显示前 200 注（按 EV 排序）。</p>}
              <ul className="muted" style={{ fontSize: 12 }}>
                {result.notes?.map((n: string) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  )
}

function AutoParlays() {
  const { includeSimulated, minEv, riskPref } = useApp()
  const [matches, setMatches] = useState<MatchRow[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const [result, setResult] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const research = Boolean(result?.research_only || result?.code === 'RESEARCH_ONLY')

  useEffect(() => {
    void api.matches(includeSimulated).then(setMatches).catch((e) => setErr(String(e)))
  }, [includeSimulated])

  const toggle = (id: number) => {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const run = async (researchMode: boolean) => {
    setErr(null)
    setLoading(true)
    try {
      const ids = selected.length
        ? selected
        : researchMode
          ? matches.map((m) => m.id)
          : matches.filter((m) => m.completeness_passed).map((m) => m.id)
      if (!ids.length) {
        setResult({
          plans: [],
          code: researchMode ? 'RESEARCH_ONLY' : 'NO_SUITABLE_OPPORTUNITY',
          research_only: researchMode,
          message: researchMode
            ? '无研究方案：当前无场次。请先在首页导入赛日包 jc_261205。'
            : '没有合适机会：无完整度通过的场次',
        })
        return
      }
      setResult(await api.parlays(ids, minEv, researchMode))
    } catch (e: any) {
      setErr(String(e?.detail?.message || e.message || e))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="panel" data-testid="auto-parlays">
      <h2>自动筛选串关（2/3/6）</h2>
      <p className="muted">风险偏好：{riskPref}（min EV={minEv}）。勾选场次可选；不勾选则正式=完整度通过场，研究用=全部已导入场。</p>
      <div className="mode-compare">
        <div className="mode-card formal">
          <h3>正式门槛</h3>
          <ul className="muted">
            <li>完整度通过 · 非模拟 · 非外部 λ</li>
            <li>五玩法正 EV</li>
            <li>今天 16 场通常出不了方案</li>
          </ul>
          <button onClick={() => void run(false)} disabled={loading}>
            生成 2/3/6 串（正式）
          </button>
        </div>
        <div className="mode-card research">
          <h3>
            研究用 <span className="badge research">RESEARCH_ONLY</span>
          </h3>
          <ul className="muted">
            <li>允许研究用场次</li>
            <li>仅胜平负/让球<strong>已有 SP</strong>（缺则跳过，不造赔率）</li>
            <li>非正式价值 · 不写稳胆/购买金额 · 非绿色可行动</li>
          </ul>
          <button
            className="research-cta"
            data-testid="generate-research-parlays"
            onClick={() => void run(true)}
            disabled={loading}
          >
            生成研究用 2/3/6 串
          </button>
        </div>
      </div>
      <div className="filters match-pick">
        {matches.map((m) => (
          <label key={m.id} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="checkbox" checked={selected.includes(m.id)} onChange={() => toggle(m.id)} />
            <span className="mono">{m.jc_match_no || m.id}</span>
            {m.research_only && <span className="badge research">研究</span>}
          </label>
        ))}
      </div>
      {err && <div className="banner">{err}</div>}
      {result && (result.code === 'RESEARCH_ONLY' || result.research_only) && (
        <div className="banner research-banner">
          RESEARCH_ONLY · {result.message || '研究计算，非正式价值结论。'} 不以绿色可行动样式展示；不写稳胆/购买金额。
        </div>
      )}
      {result?.skipped?.length > 0 && (
        <p className="muted" style={{ fontSize: 12 }}>
          跳过：{(result.skipped as string[]).slice(0, 12).join('；')}
          {result.skipped.length > 12 ? '…' : ''}
        </p>
      )}
      {result && (!result.plans || result.plans.length === 0) && (
        <div className="empty">{result.message || '没有合适机会'}</div>
      )}
      <div className={`plan-list ${research ? 'plan-list-research' : ''}`}>
        {result?.plans?.map((p: any, idx: number) => (
          <div key={idx} className={`panel plan-card ${research ? 'research-plan' : ''}`}>
            <h3>
              {research && <span className="badge research">研究用</span>}{' '}
              {p.parlay_type} · 组合 SP {p.combined_odds?.toFixed?.(3)}
              {research ? ` · 研究 EV ${p.combined_ev?.toFixed?.(3)}` : ` · EV ${p.combined_ev?.toFixed?.(3)}`}
            </h3>
            <p className="muted">
              联合概率（独立近似）{pct(p.combined_prob)}
              {research ? ' · 研究计算，非正式价值' : ''}
            </p>
            {p.correlation_risks?.length > 0 && (
              <div className="banner">相关风险：{p.correlation_risks.join('；')}</div>
            )}
            <ul className="leg-readable">
              {p.legs?.map((l: any, i: number) => (
                <li key={i}>
                  <span className="mono leg-no">{l.jc_match_no}</span>
                  <span className="leg-sel">
                    {PLAY_LABELS[l.play_type] || l.play_type}:{selectionLabel(l.play_type, l.selection_key)}
                  </span>
                  <span className="mono muted">SP {l.odds_decimal}</span>
                  <span className="mono">P {pct(l.model_prob)}</span>
                  {research && l.ev != null && <span className="mono muted">EV {Number(l.ev).toFixed(3)}</span>}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {result?.notes?.length > 0 && (
        <ul className="muted" style={{ fontSize: 12 }}>
          {(result.notes as string[]).map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

export default function ParlaysPage() {
  return (
    <div>
      <MixedParlay />
      <AutoParlays />
    </div>
  )
}
