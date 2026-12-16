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
          {leg.sp_reference != null && (
            <span className="mono"> · 对照 SP {leg.sp_reference}</span>
          )}
          {leg.odds_decimal != null ? (
            <span className="mono"> · SP {leg.odds_decimal}</span>
          ) : leg.sp_reference != null || leg.prob_source ? null : (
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
  const [slateName, setSlateName] = useState('jc_261216')
  const [tab, setTab] = useState<'modes' | 'max_prob' | 'research_ev'>('max_prob')

  const generate = async () => {
    setBusy(true)
    setErr(null)
    try {
      const name = slateName.trim()
      const out = await api.todayPlans(name ? { slate_name: name } : {})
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
        预测结果 + 比赛方案。一律 <span className="badge research">RESEARCH_ONLY</span>
        。页顶方案版本是模型最大概率，盘口只作对照。正式价值门槛仍挡 research_only。
      </p>
      <div className="filters" style={{ gap: 8, flexWrap: 'wrap' }}>
        <label className="muted" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          方案快照
          <input
            value={slateName}
            onChange={(e) => setSlateName(e.target.value)}
            placeholder="留空则用库内场次"
            aria-label="方案快照"
            style={{ width: 140 }}
          />
        </label>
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
          <p>
            快照填 <code>jc_261216</code> 出今天场次方案（主表未挂载或杯赛样本不足时为没有概率）；留空则用已导入场次。研究门没有 SP 方案时，仍走模型最大概率。
          </p>
          <p className="muted">含胜平负、半全场、比分（情景 / 泊松格子）、总进球，以及可跨玩法的最大概率搭配。SP 只作对照。</p>
        </div>
      )}

      {plans && (
        <>
          <div className="banner research-banner" data-testid="research-only-banner">
            <strong>{plans.code}</strong> · {plans.message}
            <div className="muted" style={{ marginTop: 4 }}>
              方案版本 <span className="mono" data-testid="plan-version">{plans.plan_version || '—'}</span>
              {' · '}
              生成于 {bj(plans.generated_at)} · 开球策略：{plans.kickoff_policy}
              {kicked.length > 0 && ` · 已开球 ${kicked.length} 场已排除/标记`}
            </div>
          </div>

          {plans.model_max_plan?.rows && (
            <div className="report-block" data-testid="model-max-plan">
              <h3>模型最大概率 · {plans.model_max_plan.plan_version}</h3>
              <p className="muted">
                RESEARCH。方向不看盘口。比分情景不改泊松数字。半全场未过门禁则为 NOT_AVAILABLE。
              </p>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>对阵</th>
                      <th>开球</th>
                      <th>胜平负</th>
                      <th>半全场</th>
                      <th>比分情景</th>
                      <th>泊松格子</th>
                      <th>总进球</th>
                      <th>本场最大项</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plans.model_max_plan.rows.map((row: any) => (
                      <tr key={row.jc_match_no}>
                        <td className="mono">{row.jc_match_no}</td>
                        <td>{row.match}</td>
                        <td className="mono">{row.kickoff_beijing}</td>
                        <td>{row.one_x_two}</td>
                        <td>{row.htft}</td>
                        <td>{row.score_scenarios}</td>
                        <td>{row.score_poisson}</td>
                        <td>{row.total_goals}</td>
                        <td>{row.best_leg}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <h4>
                最佳搭配 · 合计{' '}
                {plans.model_max_plan.best_combo?.combined_model_prob == null
                  ? '—'
                  : `${(plans.model_max_plan.best_combo.combined_model_prob * 100).toFixed(2)}%`}{' '}
                · RESEARCH
              </h4>
              <LegList legs={plans.model_max_plan.best_combo?.legs || []} />
              {plans.model_max_plan.share_markdown && (
                <details>
                  <summary>可转发表</summary>
                  <pre className="mono" style={{ whiteSpace: 'pre-wrap' }}>
                    {plans.model_max_plan.share_markdown}
                  </pre>
                </details>
              )}
            </div>
          )}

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
                {plans.research_parlays?.message} · 仅胜平负/让球且需已有 SP。这组不作为方案方向，方向见上方模型最大概率。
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
