import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import ReactECharts from 'echarts-for-react'
import { api } from '../api'
import { useApp } from '../state'
import { PLAY_LABELS, bj, pct, selectionLabel } from '../format'

const PLAY_ORDER = ['1x2', 'handicap', 'total_goals', 'correct_score', 'htft'] as const

function ProbTable({ probs, play }: { probs: Record<string, number>; play: string }) {
  return (
    <table>
      <tbody>
        {Object.entries(probs).map(([k, v]) => (
          <tr key={k}>
            <td style={{ width: 90 }}>{selectionLabel(play, k)}</td>
            <td className="mono" style={{ width: 70 }}>
              {pct(v)}
            </td>
            <td>
              <div className="prob-bar">
                <span style={{ width: `${Math.min(Number(v) * 100, 100)}%` }} />
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export default function MatchDetailPage() {
  const { id } = useParams()
  const matchId = Number(id)
  const { env, cart, addLeg, removeLeg } = useApp()
  const sandbox = env === 'sandbox'
  const [detail, setDetail] = useState<any>(null)
  const [mk, setMk] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)
  const [freezeMsg, setFreezeMsg] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!matchId) return
    try {
      setErr(null)
      const d = await api.match(matchId)
      setDetail(d)
      setMk(await api.markets(matchId, sandbox || d.match.data_tier === 'simulated'))
    } catch (e: any) {
      setErr(String(e?.detail?.message || e?.detail || e.message || e))
    }
  }, [matchId, sandbox])

  useEffect(() => {
    void load()
  }, [load])

  const pred = mk?.prediction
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
  const sel = pred?.param_selection || {}
  const inCart = (play: string, key: string) =>
    cart.some((l) => l.match_id === matchId && l.play_type === play && l.selection_key === key)
  const primary = (mk?.freezes || []).find((f: any) => f.role === 'primary')

  const doFreeze = async (role: 'primary' | 'control') => {
    setFreezeMsg(null)
    try {
      const out = await api.freeze(matchId, role)
      setFreezeMsg(`已冻结（${out.role}）sha256=${out.payload_sha256.slice(0, 12)}… · ${out.frozen_at}`)
      await load()
    } catch (e: any) {
      setFreezeMsg(String(e?.detail?.message || e?.detail || e.message || e))
    }
  }

  const modeScore =
    pred?.scores_top &&
    Object.entries(pred.scores_top as Record<string, number>)
      .filter(([k]) => k !== 'other')
      .sort((a, b) => Number(b[1]) - Number(a[1]))[0]
  const publishedPoisson = pred?.published?.poisson as
    | {
        max_cell: { score: string; probability: number }
        second_cell: { score: string; probability: number }
        gap_percentage_points: number
        top_cells: { score: string; probability: number }[]
      }
    | undefined
  const publishedTotals = pred?.published?.poisson?.total_goals as
    | {
        p: Record<string, number>
        band_0_1: number
        band_2_3: number
        band_4_plus: number
        expectation: number
        mode: number
      }
    | undefined
  const publishedTail = pred?.published?.negative_binomial as
    | {
        max_cell: { score: string; probability: number }
        total_goals: { band_4_plus: number }
        max_cell_in_1_1_1_0_2_1?: boolean
      }
    | undefined
  const totals = pred?.totals as Record<string, number> | undefined
  const band = (keys: string[]) =>
    totals ? keys.reduce((s, k) => s + (Number(totals[k]) || 0), 0) : null
  const totalBands = totals
    ? {
        low: band(['0', '1']),
        mid: band(['2', '3']),
        high: band(['4', '5', '6', '7+']),
      }
    : null
  const researchMatch = Boolean(pred?.research_only)
  const jumpResearch = () => {
    document.getElementById('play-markets')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <div className="detail-page">
      <p className="crumb">
        <Link to="/">← 返回列表</Link>
        {' · '}
        <Link to="/today-report">今日报告</Link>
        {' · '}
        <Link to="/parlays">串关方案</Link>
      </p>
      <div className="panel">
        <h2>
          {m.jc_match_no || '无编号'} · {m.home_team} vs {m.away_team}{' '}
          {researchMatch && <span className="badge research">研究用 RESEARCH_ONLY</span>}
        </h2>
        <div className="muted mono">
          {m.league_code} · 北京时间 {bj(m.kickoff_at)} · 让球 {m.handicap_line ?? '—'} · tier={m.data_tier}
        </div>
        <div className="muted">
          赛程核验：
          <span className={`badge ${m.fixture_verify_status?.startsWith('VERIFIED') ? 'ok' : 'danger'}`}>
            {m.fixture_verify_status || '未核验'}
          </span>{' '}
          <span className="mono" style={{ fontSize: 12 }}>
            {m.fixture_ref || '无截图/官方 ID'}
          </span>
        </div>
        <div className="row-actions" style={{ marginTop: 12 }}>
          <button className="primary" disabled={!!primary} onClick={() => void doFreeze('primary')}>
            {primary ? '已有主冻结' : '赛前冻结（主版本）'}
          </button>
          <button onClick={() => void doFreeze('control')}>登记对照版本</button>
          <button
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
          {researchMatch && (
            <button className="research-cta" type="button" onClick={jumpResearch}>
              加入研究过关 ↓
            </button>
          )}
        </div>
        {freezeMsg && <div className="banner">{freezeMsg}</div>}
        {primary && (
          <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            主冻结：{primary.frozen_at} · {primary.model_version} · sha256 {primary.payload_sha256.slice(0, 16)}…
            （每场只允许一个主冻结；其他版本只能登记为对照）
          </div>
        )}
      </div>

      {pred?.probability_status === 'OK' && (
        <details className="panel brief-panel" open>
          <summary>
            <strong>本场简报</strong>
            <span className="muted"> · λ / 比分分布 / 总进球尾部 / 分歧</span>
          </summary>
          <div className="grid-3" style={{ marginTop: 10 }}>
            <div className="stat">
              <div className="label">λ 主 / 客（{sel.lambda_source === 'external' ? '外部' : '本系统'}）</div>
              <div className="value">
                {pred.lambda_home?.toFixed(2)} / {pred.lambda_away?.toFixed(2)}
              </div>
            </div>
            <div className="stat">
              <div className="label">最大格（不是推荐比分）</div>
              <div className="value" style={{ fontSize: '1rem' }}>
                {publishedPoisson
                  ? `${publishedPoisson.max_cell.score}（${pct(publishedPoisson.max_cell.probability)}）`
                  : modeScore
                    ? `${modeScore[0]}（${pct(Number(modeScore[1]))}）`
                    : '—'}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {publishedPoisson
                  ? `次格 ${publishedPoisson.second_cell.score}（${pct(publishedPoisson.second_cell.probability)}），差 ${Number(publishedPoisson.gap_percentage_points).toFixed(2)} 个百分点`
                  : '整张分布未返回'}
              </div>
            </div>
            <div className="stat">
              <div className="label">总球 0–1 / 2–3 / 4+</div>
              <div className="value" style={{ fontSize: '1rem' }}>
                {publishedTotals
                  ? `${pct(publishedTotals.band_0_1)} / ${pct(publishedTotals.band_2_3)} / ${pct(publishedTotals.band_4_plus)}`
                  : totalBands
                    ? `${pct(totalBands.low!)} / ${pct(totalBands.mid!)} / ${pct(totalBands.high!)}`
                    : '—'}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {publishedTotals
                  ? `P(0)…P(5+) ${['0', '1', '2', '3', '4', '5+'].map((k) => pct(publishedTotals.p[k])).join('/')} · 期望 ${Number(publishedTotals.expectation).toFixed(2)} · 众数 ${publishedTotals.mode}`
                  : '尾部未返回'}
              </div>
            </div>
          </div>
          {publishedPoisson && (
            <p className="muted" style={{ marginTop: 8, fontSize: 13 }}>
              泊松高格：
              {publishedPoisson.top_cells.map((cell) => `${cell.score} ${pct(cell.probability)}`).join('、')}
              。
              {publishedTail
                ? `负二项最大格 ${publishedTail.max_cell.score} ${pct(publishedTail.max_cell.probability)}，4+ ${pct(publishedTail.total_goals.band_4_plus)}，不替换泊松。`
                : ''}
              {pred?.published?.max_cell_left_cluster === false ? ' 最大格仍在 1-1 / 1-0 / 2-1。' : ''}
            </p>
          )}
          <p className="muted" style={{ marginTop: 8, fontSize: 13 }}>
            {sel.lambda_reason || '—'}
            {(pred.warnings || []).length > 0 ? ` · 分歧/警告：${(pred.warnings as string[]).join('；')}` : ' · 无额外分歧警告'}
            {researchMatch ? ' · 研究用，非正式价值' : ''}
          </p>
        </details>
      )}

      {researchMatch && (
        <div className="sticky-research-bar" data-testid="sticky-research-bar">
          <span>
            <span className="badge research">研究用</span> 本场非正式价值结论
          </span>
          <button className="research-cta" type="button" onClick={jumpResearch}>
            加入研究过关
          </button>
          <Link to="/parlays">去串关页生成研究用方案 →</Link>
        </div>
      )}

      <div className="panel">
        <h3>数据完整性</h3>
        {!comp.passed && (
          <div className="banner">数据不完整，不输出正式下注价值判断（研究用概率仍可展示）。</div>
        )}
        <ul>
          {comp.items?.map((i: any) => (
            <li key={i.key} className={i.ok ? 'chip-ok' : 'chip-missing'}>
              {i.key}: {i.ok ? 'OK' : '缺失'} — {i.detail}
            </li>
          ))}
        </ul>
      </div>

      {!pred ? (
        <div className="muted">计算中…</div>
      ) : pred.probability_status !== 'OK' ? (
        <div className="panel">
          <h3>概率</h3>
          <div className="banner">NO_PROBABILITY：{pred.probability_reason}</div>
          <p className="muted">样本池：{sel.reason}</p>
        </div>
      ) : (
        <>
          <div className="panel">
            <h3>λ 来源与样本</h3>
            <div className="grid-3">
              <div className="stat">
                <div className="label">λ 主 / 客</div>
                <div className="value">
                  {pred.lambda_home?.toFixed(3)} / {pred.lambda_away?.toFixed(3)}
                </div>
              </div>
              <div className="stat">
                <div className="label">λ 来源</div>
                <div className="value" style={{ fontSize: '1rem' }}>
                  {sel.lambda_source === 'external' ? `外部冻结 λ（${sel.external_model_tag}）` : '本系统同联赛模型'}
                </div>
              </div>
              <div className="stat">
                <div className="label">同联赛样本 主场/客场</div>
                <div className="value">
                  {pred.home_sample_size} / {pred.away_sample_size}
                </div>
              </div>
            </div>
            <p className="muted">λ：{sel.lambda_reason}</p>
            <p className="muted">样本池：{sel.reason}</p>
            {pred.research_only && (
              <div className="banner">
                研究用（RESEARCH_ONLY）：数字仅供参考，不构成正式价值结论。
                {(pred.notes || []).join('；')}
              </div>
            )}
            {(pred.warnings || []).length > 0 && (
              <div className="banner">
                {(pred.warnings as string[]).map((w) => (
                  <div key={w}>{w}</div>
                ))}
              </div>
            )}
          </div>

          <div className="grid-2">
            <div className="panel">
              <h3>原始联合分布（Dixon-Coles 比分矩阵）</h3>
              <p className="muted" style={{ fontSize: 12 }}>{pred.distribution_basis}</p>
              {heatOption && <ReactECharts option={heatOption} style={{ height: 300 }} />}
              <h4>胜平负 · 原始边际</h4>
              <ProbTable probs={pred.one_x_two} play="1x2" />
              <h4>让球胜平负（{pred.handicap_line}）</h4>
              <p className="muted" style={{ fontSize: 12 }}>
                {pred.handicap_note ||
                  '让球：0–8 截断网格 + 尾部代理 (9,9)；相对 full_grid 可有约 0.1–0.3pp 差'}
              </p>
              <ProbTable probs={pred.handicap} play="handicap" />
              <h4>总进球</h4>
              <ProbTable probs={pred.totals} play="total_goals" />
            </div>
            <div className="panel">
              <h3>
                {pred.one_x_two_calibrated?.calibrated
                  ? pred.one_x_two_calibrated?.label || '温度校准后胜平负（只作用于三项）'
                  : '未校准（T=1，占位）'}
              </h3>
              <p className="muted" style={{ fontSize: 12 }}>
                {pred.one_x_two_calibrated?.calibrated
                  ? `方法 temperature · T=${pred.one_x_two_calibrated?.temperature} · 只改胜平负三项，不改比分格；EV 仍用左栏原始联合分布。`
                  : '当前未拟合温度（T=1），本栏与左栏原始胜平负相同，仅作占位；不是已经校准过的结果。EV 用左栏原始联合分布。'}
              </p>
              {pred.one_x_two_calibrated?.calibrated ? (
                <ProbTable probs={pred.one_x_two_calibrated?.probs || {}} play="1x2" />
              ) : (
                <p className="muted" style={{ fontSize: 12 }}>
                  与左栏「胜平负 · 原始边际」一致，此处不重复展示。
                </p>
              )}
              <h3 style={{ marginTop: 16 }}>半全场</h3>
              <p className="muted" style={{ fontSize: 12 }}>
                {pred.htft_model_note ||
                  '半全场：同 λ 的独立半场+下半场模型，不是主比分矩阵边际'}
              </p>
              {pred.htft_status === 'OK' ? (
                <>
                  <p className="muted" style={{ fontSize: 12 }}>
                    半场进球占比 α={sel.alpha_ht?.toFixed(3)}（{sel.ht_source}，{sel.ht_samples} 场）
                  </p>
                  <ProbTable probs={pred.htft} play="htft" />
                </>
              ) : (
                <div className="banner htft-unavailable">
                  <strong>半全场 NOT_AVAILABLE</strong>
                  <div>
                    {pred.htft_reason ||
                      '同联赛带半场比分样本不足（门槛通常 ≥30），无法建模；日职/日乙/澳超/葡超/荷甲本期无先验。'}
                  </div>
                </div>
              )}
              <h4>爆冷</h4>
              <table>
                <tbody>
                  <tr>
                    <td>热门方</td>
                    <td>{pred.upset?.favorite_side}</td>
                  </tr>
                  <tr>
                    <td>弱队直接取胜</td>
                    <td className="mono">{pct(pred.upset?.underdog_win)}</td>
                  </tr>
                  <tr>
                    <td>热门不胜（平+负）</td>
                    <td className="mono">{pct(pred.upset?.favorite_not_win)}</td>
                  </tr>
                  <tr>
                    <td>让球爆冷</td>
                    <td className="mono">{pct(pred.upset?.handicap_upset)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {mk && (
        <div className="panel" id="play-markets">
          <h3>各玩法 SP / 模型概率 / EV</h3>
          <p className="muted">
            分区：胜平负 · 让球 · 比分 · 总进球 · 半全场。无 SP 可加入后手填（不造赔率）。研究用正 EV 不以绿色可行动样式展示。
          </p>
          {pred?.research_only && (
            <div className="banner research-banner">
              本场研究用。琥珀色「加入研究过关」固定可用；串关页也可「生成研究用 2/3/6 串」（仅胜平负/让球已有 SP）。
            </div>
          )}
          {PLAY_ORDER.map((play) => {
            const v = mk.plays?.[play]
            if (!v) return null
            const quoteBy: Record<string, any> = Object.fromEntries((v.quotes || []).map((q: any) => [q.selection_key, q]))
            const keys = Object.keys(v.probs || {})
            const showGreen = !v.research_only && v.actionable
            const researchPlay = Boolean(v.research_only || pred?.research_only)
            const withSp = keys.filter((k) => quoteBy[k]?.odds_decimal != null)
            const bestKey =
              withSp
                .map((k) => ({ k, ev: Number(quoteBy[k]?.ev ?? -999) }))
                .sort((a, b) => b.ev - a.ev)[0]?.k ?? keys[0]
            const quickAdd = () => {
              if (!bestKey) return
              const q = quoteBy[bestKey]
              addLeg({
                match_id: matchId,
                play_type: play,
                selection_key: bestKey,
                odds_decimal: q?.odds_decimal ?? null,
                label: `${m.jc_match_no} ${m.home_team}vs${m.away_team} ${PLAY_LABELS[play]}:${selectionLabel(play, bestKey)}`,
              })
            }
            const unavailable = v.code === 'NOT_AVAILABLE' || (!keys.length && v.code)
            return (
              <section key={play} data-play={play} className={`play-section ${researchPlay ? 'play-research' : ''}`}>
                <div className="play-section-head">
                  <h4>
                    {PLAY_LABELS[play]}{' '}
                    {v.research_only && <span className="badge research">研究用</span>}{' '}
                    {v.code && <span className="badge">{v.code}</span>}
                  </h4>
                  {researchPlay && !unavailable && keys.length > 0 && (
                    <div className="research-add-row">
                      {inCart(play, bestKey) ? (
                        <button
                          onClick={() =>
                            removeLeg({
                              match_id: matchId,
                              play_type: play,
                              selection_key: bestKey,
                            })
                          }
                        >
                          移出研究过关
                        </button>
                      ) : (
                        <button
                          className="research-cta"
                          data-testid={`add-research-${play}`}
                          onClick={quickAdd}
                          title={
                            quoteBy[bestKey]?.odds_decimal != null
                              ? `带入已有 SP ${quoteBy[bestKey].odds_decimal}`
                              : '无 SP：加入后请在串关页手填'
                          }
                        >
                          加入研究过关
                          {bestKey ? `（${selectionLabel(play, bestKey)}）` : ''}
                        </button>
                      )}
                    </div>
                  )}
                </div>
                {play === 'htft' && v.code === 'NOT_AVAILABLE' && (
                  <p className="htft-reason">
                    原因：{v.prob_reason || v.message || pred?.htft_reason || '同联赛半场样本不足，无法输出半全场概率。'}
                  </p>
                )}
                {(v.warnings || []).length > 0 && (
                  <div className="banner" style={{ fontSize: 12 }}>
                    {(v.warnings as string[]).join('；')}
                  </div>
                )}
                {!keys.length ? (
                  <div className="muted">{v.prob_reason || v.message}</div>
                ) : (
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>选项</th>
                          <th>模型概率</th>
                          <th>SP</th>
                          <th>Fair Odds</th>
                          <th>EV{v.research_only ? '（研究用）' : ''}</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        {keys.map((k) => {
                          const q = quoteBy[k]
                          const leg = {
                            match_id: matchId,
                            play_type: play,
                            selection_key: k,
                            odds_decimal: q?.odds_decimal ?? null,
                            label: `${m.jc_match_no} ${m.home_team}vs${m.away_team} ${PLAY_LABELS[play]}:${selectionLabel(play, k)}`,
                          }
                          return (
                            <tr key={k}>
                              <td>{selectionLabel(play, k)}</td>
                              <td className="mono">{pct(v.probs[k])}</td>
                              <td className="mono">{q?.odds_decimal ?? '—'}</td>
                              <td className="mono">{(1 / Number(v.probs[k])).toFixed(2)}</td>
                              <td className="mono" style={{ color: showGreen && q && q.ev > 0 ? 'var(--ok)' : undefined }}>
                                {q ? q.ev.toFixed(3) : '—'}
                              </td>
                              <td>
                                {inCart(play, k) ? (
                                  <button onClick={() => removeLeg(leg)}>移出过关</button>
                                ) : (
                                  <button
                                    className={researchPlay ? 'research' : undefined}
                                    onClick={() => addLeg(leg)}
                                  >
                                    {researchPlay ? '加入研究过关' : '加入过关'}
                                  </button>
                                )}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}

      <div className="grid-2">
        <div className="panel">
          <h3>积分（有来源才展示）</h3>
          {detail.standings?.length ? (
            <table>
              <tbody>
                {detail.standings.map((s: any, idx: number) => (
                  <tr key={idx}>
                    <td>{s.team_id}</td>
                    <td>{s.points}</td>
                    <td>{s.rank}</td>
                    <td className="muted">
                      {s.source_name} · {s.collected_at}
                    </td>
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
              <tbody>
                {detail.injuries.map((i: any, idx: number) => (
                  <tr key={idx}>
                    <td>{i.player_name}</td>
                    <td>{i.status}</td>
                    <td>
                      <span className={`badge ${i.confirm_state === 'confirmed' ? 'ok' : 'warn tag-unconfirmed'}`}>
                        {i.confirm_state}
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
            <div className="muted">无伤停覆盖数据（UNKNOWN，不代表无伤停）</div>
          )}
        </div>
      </div>
    </div>
  )
}
