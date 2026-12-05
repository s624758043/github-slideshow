import { useState } from 'react'
import ReactECharts from 'echarts-for-react'
import { api } from '../api'
import { useApp } from '../state'

export default function BacktestsPage() {
  const { env, modelVersion } = useApp()
  const [result, setResult] = useState<any>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const run = async () => {
    setLoading(true)
    setErr(null)
    try {
      if (env === 'sandbox') {
        await api.bootstrapSandbox()
      }
      const out = await api.backtest()
      setResult(out)
    } catch (e: any) {
      setErr(String(e?.detail?.message || e.message || e))
    } finally {
      setLoading(false)
    }
  }

  const overall = result?.metrics?.overall
  const chart = overall
    ? {
        tooltip: {},
        xAxis: { type: 'category', data: ['Brier', 'LogLoss', 'HitRate', 'ROI'] },
        yAxis: { type: 'value' },
        series: [
          {
            type: 'bar',
            data: [
              overall.brier ?? 0,
              overall.log_loss ?? 0,
              overall.hit_rate ?? 0,
              overall.roi ?? 0,
            ],
          },
        ],
      }
    : null

  return (
    <div className="panel">
      <h2>历史回测</h2>
      <p className="muted">model_version={modelVersion}。校准与价值未达标前，不自动提高模型复杂度。</p>
      <button className="primary" disabled={loading} onClick={() => void run()}>
        运行滚动回测
      </button>
      {err && <div className="banner">{err}</div>}
      {result?.data_tier_note?.includes('simulated') || result?.metrics?.disclaimer ? (
        <div className="banner">
          免责声明：当前回测含 simulated / 演示夹具数据，<strong>不能写成官方校准</strong>。
          {result.metrics?.disclaimer ? ` ${result.metrics.disclaimer}` : ''}
        </div>
      ) : null}
      {overall && (
        <>
          <div className="grid-3" style={{ marginTop: 12 }}>
            <div className="stat">
              <div className="label">样本量 n</div>
              <div className="value">{overall.n}</div>
            </div>
            <div className="stat">
              <div className="label">命中率</div>
              <div className="value">{(overall.hit_rate * 100).toFixed(1)}%</div>
            </div>
            <div className="stat">
              <div className="label">ROI</div>
              <div className="value">{overall.roi == null ? '—' : overall.roi.toFixed(3)}</div>
            </div>
          </div>
          {chart && <ReactECharts option={chart} style={{ height: 280 }} />}
          <h3>分联赛</h3>
          <pre className="mono muted">{JSON.stringify(result.metrics.by_league, null, 2)}</pre>
          <h3>分主客场视角</h3>
          <pre className="mono muted">{JSON.stringify(result.metrics.by_venue, null, 2)}</pre>
          <h3>分赔率区间</h3>
          <pre className="mono muted">{JSON.stringify(result.metrics.by_odds_band, null, 2)}</pre>
          <div className="banner">复杂度门禁：{JSON.stringify(result.metrics.complexity_gate)}</div>
        </>
      )}
    </div>
  )
}
