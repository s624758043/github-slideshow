import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { bj } from '../format'

type TodayPlans = Awaited<ReturnType<typeof api.todayPlans>>

function pct(p?: number | null) {
  if (p == null || Number.isNaN(p)) return '—'
  return `${(p * 100).toFixed(1)}%`
}

function downloadJson(data: unknown, name: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

function LegList({ legs }: { legs: any[] }) {
  return (
    <ol className="plan-legs">
      {legs.map((leg, i) => (
        <li key={`${leg.match_id}-${leg.play_type}-${leg.selection_key}-${i}`}>
          <span className="mono">{leg.jc_match_no}</span> {leg.home_team} vs {leg.away_team}
          {' · '}
          {leg.play_label || leg.play_type} <strong>{leg.selection_label || leg.selection_key}</strong>
          {' · '}
          <span className="mono">{pct(leg.model_prob)}</span>
          {leg.odds_decimal != null ? (
            <span className="mono"> · SP {leg.odds_decimal}</span>
          ) : (
            <span className="badge warn">缺 SP</span>
          )}
          {leg.missing_sp && leg.odds_decimal != null ? <span className="badge warn">缺 SP</span> : null}
        </li>
      ))}
    </ol>
  )
}

/** Dynamic today report: one-click research plans + max-prob combos. */
export default function TodayReportPage() {
  const [plans, setPlans] = useState<TodayPlans | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [tab, setTab] = useState<'modes' | 'max_prob' | 'research_ev'>('max_prob')

  const generate = async () => {
    setBusy(true)
    setErr(null)
    try {
      const out = await api.todayPlans()
      setPlans(out)
      setTab('max_prob')
    } catch (e: any) {
      setErr(String(e?.detail?.message || e?.detail || e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const kicked = useMemo(() => (plans?.matches || []).filter((m) => m.kicked_off), [plans])
  const missing = plans?.missing_sp_summary || []

  return (
    <div className="panel today-report">
      <h2>今日报告 · 研究方案</h2>
      <p className="muted">
        预测结果 + 比赛方案（研究用可行动流程）。一律 <span className="badge research">RESEARCH_ONLY</span>
        ；不写稳胆/购买金额；正式价值门槛仍挡 research_only。
      </p>
      <div className="filters" style={{ gap: 8, flexWrap: 'wrap' }}>
        <button className="primary research-cta" onClick={() => void generate()} disabled={busy} data-testid="gen-today-plans">
          {busy ? '生成中…' : '一键生成今日方案'}
        </button>
        <Link className="text-link" to="/">
          ← 比赛首页
        </Link>
        <Link className="text-link" to="/parlays">
          串关页
        </Link>
        {plans && (
          <button
            type="button"
            onClick={() =>
              downloadJson(plans, `jc_today_plans_${plans.generated_at.replace(/[:]/g, '')}.json`)
            }
          >
            下载 JSON
          </button>
        )}
      </div>
      {err && <div className="banner">{err}</div>}

      {!plans && (
        <div className="empty-hint">
          <p>先在首页导入 <code>jc_261205</code>，再点上方「一键生成今日方案」。</p>
          <p className="muted">含：单场众数、研究 EV 2/3/6 串、各玩法最大概率组合、混合最大概率。</p>
        </div>
      )}

      {plans && (
        <>
          <div className="banner research-banner" data-testid="research-only-banner">
            <strong>{plans.code}</strong> · {plans.message}
            <div className="muted" style={{ marginTop: 4 }}>
              生成于 {bj(plans.generated_at)} · 开球策略：{plans.kickoff_policy}
              {kicked.length > 0 && ` · 已开球 ${kicked.length} 场已排除/标记`}
            </div>
          </div>

          {missing.length > 0 && (
            <details className="report-block" open>
              <summary>缺 SP 明细（不造赔率；最大概率组合仍可用模型）</summary>
              <ul>
                {missing.map((line) => (
                  <li key={line} className="mono">
                    {line}
                  </li>
                ))}
              </ul>
            </details>
          )}

          <div className="filters">
            <button type="button" className={tab === 'max_prob' ? 'primary' : ''} onClick={() => setTab('max_prob')}>
              最大概率组合
            </button>
            <button type="button" className={tab === 'modes' ? 'primary' : ''} onClick={() => setTab('modes')}>
              单场众数
            </button>
            <button
              type="button"
              className={tab === 'research_ev' ? 'primary' : ''}
              onClick={() => setTab('research_ev')}
            >
              研究 EV 串关
            </button>
          </div>

          {tab === 'max_prob' && (
            <div className="report-block">
              <h3>最大概率组合（晚场优先）</h3>
              <p className="muted">各玩法取模型概率最大选项；混合串优先比分/总球/半全场。</p>
              <h4>混合过关</h4>
              {(['2x1', '3x1', '6x1'] as const).map((sz) => {
                const plan = plans.max_prob_combos?.mixed?.[sz]
                if (!plan) return null
                return (
                  <div key={sz} className="mode-card research" style={{ marginBottom: 12 }}>
                    <div className="panel-head">
                      <strong>混合 {sz}</strong>
                      <span className="mono">{pct(plan.combined_model_prob)}</span>
                      {plan.missing_sp && <span className="badge warn">含缺 SP</span>}
                      <span className="badge research">RESEARCH_ONLY</span>
                    </div>
                    {plan.ok ? <LegList legs={plan.legs || []} /> : <p className="muted">{plan.message}</p>}
                  </div>
                )
              })}
              <h4>分玩法最大概率</h4>
              {['1x2', 'handicap', 'correct_score', 'total_goals', 'htft'].map((pt) => {
                const block = plans.max_prob_combos?.by_play?.[pt]
                if (!block) return null
                return (
                  <details key={pt} className="report-block">
                    <summary>
                      {pt === '1x2'
                        ? '胜平负'
                        : pt === 'handicap'
                          ? '让球'
                          : pt === 'correct_score'
                            ? '比分'
                            : pt === 'total_goals'
                              ? '总进球'
                              : '半全场'}
                    </summary>
                    {(['2x1', '3x1', '6x1'] as const).map((sz) => {
                      const plan = block[sz]
                      if (!plan) return null
                      return (
                        <div key={sz} className="mode-card research" style={{ marginBottom: 8 }}>
                          <div className="panel-head">
                            <strong>{sz}</strong>
                            <span className="mono">{pct(plan.combined_model_prob)}</span>
                            {plan.missing_sp && <span className="badge warn">含缺 SP</span>}
                          </div>
                          {plan.ok ? <LegList legs={plan.legs || []} /> : <p className="muted">{plan.message}</p>}
                        </div>
                      )
                    })}
                  </details>
                )
              })}
            </div>
          )}

          {tab === 'modes' && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>开球</th>
                    <th>对阵</th>
                    <th>胜平负</th>
                    <th>让球</th>
                    <th>比分</th>
                    <th>总球</th>
                    <th>半全场</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {plans.single_modes.map((m) => {
                    const cell = (pt: string) => {
                      const p = m.plays?.[pt]
                      if (!p?.available) return <span className="muted">{p?.code || '—'}</span>
                      return (
                        <span>
                          <span className="mono">{p.selection_label || p.selection_key}</span>{' '}
                          <span className="muted">{pct(p.model_prob)}</span>
                          {p.missing_sp && <span className="badge warn">缺SP</span>}
                        </span>
                      )
                    }
                    return (
                      <tr key={m.match_id}>
                        <td className="mono">
                          <Link to={`/matches/${m.match_id}`}>{m.jc_match_no}</Link>
                        </td>
                        <td className="mono">{bj(m.kickoff_at)}</td>
                        <td>
                          {m.home_team} vs {m.away_team}
                        </td>
                        <td>{cell('1x2')}</td>
                        <td>{cell('handicap')}</td>
                        <td>{cell('correct_score')}</td>
                        <td>{cell('total_goals')}</td>
                        <td>{cell('htft')}</td>
                        <td>
                          {m.kicked_off ? <span className="badge">已开球</span> : null}
                          <span className="badge research">研究用</span>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'research_ev' && (
            <div>
              <p className="muted">
                {plans.research_parlays?.message} · 仅胜平负/让球且需已有 SP（研究 EV 路径）。
              </p>
              {(plans.research_parlays?.plans || []).length === 0 && (
                <p className="muted">无 EV 串关腿；请看「最大概率组合」。</p>
              )}
              {(plans.research_parlays?.plans || []).map((p: any, idx: number) => (
                <div key={idx} className="mode-card research" style={{ marginBottom: 10 }}>
                  <div className="panel-head">
                    <strong>
                      #{idx + 1} {p.parlay_type}
                    </strong>
                    <span className="badge research">RESEARCH_ONLY</span>
                    <span className="mono">EV {Number(p.combined_ev).toFixed(3)}</span>
                  </div>
                  <LegList
                    legs={(p.legs || []).map((leg: any) => ({
                      ...leg,
                      play_label: leg.play_type,
                      selection_label: leg.selection_key,
                    }))}
                  />
                </div>
              ))}
            </div>
          )}

          <details className="report-block">
            <summary>说明</summary>
            <ul>
              {(plans.notes || []).map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          </details>
        </>
      )}
    </div>
  )
}
