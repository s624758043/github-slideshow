import { useEffect, useState } from 'react'
import { api } from '../api'
import { useApp } from '../state'

export default function DataQualityPage() {
  const { env } = useApp()
  const [q, setQ] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)

  const load = async () => {
    try {
      setErr(null)
      setQ(await api.quality())
    } catch (e: any) {
      setErr(String(e?.detail?.message || e.message || e))
    }
  }

  useEffect(() => {
    void load()
  }, [])

  return (
    <div className="panel">
      <h2>数据质量</h2>
      <p className="muted">
        当前环境：{env}。live 与 sandbox 隔离；测试夹具强制 simulated。展示来源时效、缺失与可信度统计。
      </p>
      <div className="row-actions">
        <button onClick={() => void load()}>刷新质量</button>
        {env === 'sandbox' && (
          <button
            className="primary"
            onClick={async () => {
              await api.bootstrapSandbox()
              await load()
            }}
          >
            加载 sandbox 夹具后刷新
          </button>
        )}
      </div>
      {err && <div className="banner">{err}</div>}
      {!q ? (
        <div className="muted">加载中…</div>
      ) : (
        <>
          <div className="grid-3" style={{ marginTop: 12 }}>
            <div className="stat">
              <div className="label">比赛数</div>
              <div className="value">{q.match_count}</div>
            </div>
            <div className="stat">
              <div className="label">完整度通过</div>
              <div className="value">{q.completeness_pass}</div>
            </div>
            <div className="stat">
              <div className="label">完整度失败</div>
              <div className="value">{q.completeness_fail}</div>
            </div>
          </div>
          <h3>按 data_tier（可信度分层）</h3>
          <pre className="mono muted">{JSON.stringify(q.by_tier, null, 2)}</pre>
          <h3>覆盖</h3>
          <ul>
            <li>有竞彩编号：{q.with_jc_no}</li>
            <li>有竞彩 SP：{q.with_jc_sp}</li>
            <li>未解析实体：{q.unresolved_entities}</li>
            <li>最近采集时间：{q.latest_collected_at || '—'}</li>
          </ul>
          <div className="banner">
            隔离说明：`data/imports/live`（可进正式结论）与 `sandbox` / `fixtures/tests`（强制 simulated）分离。
          </div>
        </>
      )}
    </div>
  )
}
