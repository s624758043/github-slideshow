import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type MatchRow } from '../api'
import { useApp } from '../state'
import { bj } from '../format'

const FALLBACK_LIVE_BUNDLE = 'jc_261205'

type BundleOpt = { name: string; tier: string; path: string; has_matches?: boolean }

export default function MatchesPage() {
  const { includeSimulated, env } = useApp()
  const [rows, setRows] = useState<MatchRow[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [league, setLeague] = useState('')
  const [completeness, setCompleteness] = useState<'all' | 'pass' | 'fail'>('all')
  const [oddsMax, setOddsMax] = useState('')
  const [kickoffFrom, setKickoffFrom] = useState('')
  const [upsetRisk, setUpsetRisk] = useState<'all' | 'high' | 'mid'>('all')
  const [bundles, setBundles] = useState<BundleOpt[]>([])
  const [bundleName, setBundleName] = useState(FALLBACK_LIVE_BUNDLE)
  const [importing, setImporting] = useState(false)
  const [importMsg, setImportMsg] = useState<string | null>(null)

  useEffect(() => {
    void api
      .bundles()
      .then((b) => {
        const live = b.filter((x) => x.tier === 'live')
        setBundles(live)
        if (live.length) {
          const preferred =
            live.find((x) => x.name === FALLBACK_LIVE_BUNDLE) || live[live.length - 1]
          setBundleName(preferred.name)
        } else {
          setBundleName(FALLBACK_LIVE_BUNDLE)
        }
      })
      .catch(() => {
        setBundles([])
        setBundleName(FALLBACK_LIVE_BUNDLE)
      })
  }, [])

  const load = async () => {
    setLoading(true)
    setErr(null)
    try {
      setRows(await api.matches(includeSimulated))
    } catch (e: any) {
      setErr(String(e?.detail?.message || e.message || e))
      setRows([])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [includeSimulated])

  const importSelected = async () => {
    const name = bundleName.trim() || FALLBACK_LIVE_BUNDLE
    setImporting(true)
    setImportMsg(null)
    try {
      const out = await api.importNamed(name, 'live')
      const r = out.result
      setImportMsg(
        `已导入 ${out.name}：比赛 ${r.matches}，SP ${r.odds}，外部λ ${r.external_lambdas}，联赛半场先验 ${r.league_ht_priors}` +
          (r.deduplicated ? `，去重 ${r.deduplicated}` : '') +
          (r.conflicts ? `，冲突拒收 ${r.conflicts}` : ''),
      )
      await load()
    } catch (e: any) {
      setImportMsg(`导入失败：${String(e?.detail?.message || e?.detail || e.message || e)}`)
    } finally {
      setImporting(false)
    }
  }

  const filtered = useMemo(() => {
    return rows
      .filter((r) => !league || r.league_code === league)
      .filter((r) => {
        if (completeness === 'pass') return r.completeness_passed
        if (completeness === 'fail') return !r.completeness_passed
        return true
      })
      .filter((r) => {
        if (!oddsMax) return true
        const h = r.odds_1x2?.H
        return h == null || h <= Number(oddsMax)
      })
      .filter((r) => !kickoffFrom || new Date(r.kickoff_at) >= new Date(kickoffFrom))
      .filter((r) => {
        if (upsetRisk === 'all') return true
        const vals = [r.odds_1x2?.H, r.odds_1x2?.A].filter((x): x is number => x != null)
        if (!vals.length) return false
        const fav = Math.min(...vals)
        if (upsetRisk === 'high') return fav <= 1.6
        return fav <= 2.0
      })
      .sort((a, b) => a.kickoff_at.localeCompare(b.kickoff_at))
  }, [rows, league, completeness, oddsMax, kickoffFrom, upsetRisk])

  const leagues = Array.from(new Set(rows.map((r) => r.league_code).filter(Boolean))) as string[]
  const selectOptions =
    bundles.length > 0
      ? bundles
      : [{ name: FALLBACK_LIVE_BUNDLE, tier: 'live', path: '', has_matches: true }]

  return (
    <div>
      <div className="import-strip" data-testid="import-strip">
        <div className="import-strip-label">
          <strong>导入赛日包</strong>
          <span className="muted">live 空列表时从这里导入；默认 jc_261205（周六 16 场，截图已核验）</span>
        </div>
        <div className="import-strip-actions">
          <select
            value={bundleName}
            onChange={(e) => setBundleName(e.target.value)}
            title="data/imports/live 下的赛日包"
            aria-label="选择赛日包"
          >
            {selectOptions.map((b) => (
              <option key={b.name} value={b.name}>
                {b.name}
              </option>
            ))}
          </select>
          <button className="primary" onClick={() => void importSelected()} disabled={importing}>
            {importing ? '导入中…' : '一键导入'}
          </button>
          {env === 'sandbox' && (
            <button
              onClick={async () => {
                await api.bootstrapSandbox()
                await load()
              }}
            >
              加载 sandbox 夹具
            </button>
          )}
        </div>
      </div>
      {importMsg && <div className="banner">{importMsg}</div>}

      <div className="panel">
        <h2>比赛首页</h2>
        <p className="muted">按开赛时间浏览场次与完整度。空列表表示当前环境无数据，不会填充假比赛。</p>
        <div className="filters">
          <select value={league} onChange={(e) => setLeague(e.target.value)}>
            <option value="">全部联赛</option>
            {leagues.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
          <select value={completeness} onChange={(e) => setCompleteness(e.target.value as any)}>
            <option value="all">完整度：全部</option>
            <option value="pass">齐全</option>
            <option value="fail">不完整</option>
          </select>
          <input
            type="datetime-local"
            title="开球时间起"
            value={kickoffFrom}
            onChange={(e) => setKickoffFrom(e.target.value)}
          />
          <input
            placeholder="主胜赔率上限"
            value={oddsMax}
            onChange={(e) => setOddsMax(e.target.value)}
            style={{ width: 140 }}
          />
          <select value={upsetRisk} onChange={(e) => setUpsetRisk(e.target.value as any)}>
            <option value="all">爆冷风险：全部</option>
            <option value="high">高（热门≤1.60）</option>
            <option value="mid">中高（热门≤2.00）</option>
          </select>
          <button onClick={() => void load()} disabled={loading}>
            刷新
          </button>
        </div>
        {err && <div className="banner">{err}</div>}
        {!loading && filtered.length === 0 ? (
          <div className="empty">
            <p>当前环境无比赛数据。</p>
            <p className="muted">live：上方选 jc_261205 后点「一键导入」；sandbox：可加载演示夹具。</p>
            <button className="primary" onClick={() => void importSelected()} disabled={importing}>
              {importing ? '导入中…' : `导入 ${bundleName || FALLBACK_LIVE_BUNDLE}`}
            </button>
          </div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>编号</th>
                <th>联赛</th>
                <th>开球（北京时间）</th>
                <th>对阵</th>
                <th>胜平负赔率</th>
                <th>赛程核验</th>
                <th>完整度</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((r) => (
                <tr key={r.id} style={{ opacity: r.data_tier === 'simulated' ? 0.85 : 1 }}>
                  <td className="mono">
                    <button
                      onClick={() => navigator.clipboard?.writeText(r.jc_match_no || '')}
                      title="复制编号"
                    >
                      {r.jc_match_no || '—'}
                    </button>
                  </td>
                  <td>{r.league_code || '—'}</td>
                  <td className="mono">{bj(r.kickoff_at)}</td>
                  <td>
                    {r.home_team} vs {r.away_team}
                    {r.data_tier === 'simulated' && <span className="badge sandbox">simulated</span>}
                  </td>
                  <td className="mono">
                    {r.odds_1x2?.H ?? '—'} / {r.odds_1x2?.D ?? '—'} / {r.odds_1x2?.A ?? '—'}
                  </td>
                  <td>
                    <span
                      className={`badge ${r.fixture_verify_status?.startsWith('VERIFIED') ? 'ok' : 'danger'}`}
                      title={r.fixture_ref || ''}
                    >
                      {r.fixture_verify_status?.startsWith('VERIFIED') ? '已核验' : '未核验'}
                    </span>
                  </td>
                  <td>
                    <span className={`badge ${r.completeness_passed ? 'ok' : 'danger'}`}>
                      {r.completeness_passed ? '齐全' : '不完整'}
                    </span>
                  </td>
                  <td>
                    <Link to={`/matches/${r.id}`}>深度分析</Link>
                    {!r.completeness_passed && (
                      <div className="muted" style={{ fontSize: 12 }}>
                        数据不完整，不输出下注价值判断
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}
