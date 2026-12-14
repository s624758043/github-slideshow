import { NavLink, Route, Routes } from 'react-router-dom'
import { useApp } from './state'
import MatchesPage from './pages/MatchesPage'
import MatchDetailPage from './pages/MatchDetailPage'
import ParlaysPage from './pages/ParlaysPage'
import StakingPage from './pages/StakingPage'
import BacktestsPage from './pages/BacktestsPage'
import DataQualityPage from './pages/DataQualityPage'
import TodayReportPage from './pages/TodayReportPage'

export default function App() {
  const { env, setEnv, modelVersion, riskPref, setRiskPref, bankroll, setBankroll, reserve, setReserve } =
    useApp()

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">竞彩足球量化分析</div>
        <div className="brand-sub">概率 · 价值 · 风险 —— 量化分析<br />不是荐单软件</div>
        <nav className="nav">
          <NavLink to="/" end>
            比赛首页
          </NavLink>
          <NavLink to="/today-report">今日报告</NavLink>
          <NavLink to="/parlays">串关方案</NavLink>
          <NavLink to="/staking">资金分配</NavLink>
          <NavLink to="/backtests">历史回测</NavLink>
          <NavLink to="/data-quality">数据质量</NavLink>
        </nav>
      </aside>
      <main className="main">
        <div className="topbar">
          <label>
            环境{' '}
            <select value={env} onChange={(e) => setEnv(e.target.value as 'live' | 'sandbox')}>
              <option value="live">live</option>
              <option value="sandbox">sandbox</option>
            </select>
          </label>
          <span className={`badge ${env === 'sandbox' ? 'sandbox' : 'ok'}`}>{env}</span>
          <span className="muted mono" data-testid="model-version">
            model: {modelVersion || '…'}
          </span>
          <label>
            风险偏好{' '}
            <select value={riskPref} onChange={(e) => setRiskPref(e.target.value as any)}>
              <option>稳健</option>
              <option>平衡</option>
              <option>适度激进</option>
              <option>高赔率博冷</option>
            </select>
          </label>
          <label>
            总资金{' '}
            <input
              type="number"
              value={bankroll}
              onChange={(e) => setBankroll(Number(e.target.value))}
              style={{ width: 110 }}
            />
          </label>
          <label>
            备用金{' '}
            <input
              type="number"
              value={reserve}
              onChange={(e) => setReserve(Number(e.target.value))}
              style={{ width: 100 }}
            />
          </label>
        </div>
        {env === 'sandbox' && (
          <div className="banner">演示数据，非分析结论。Sandbox 结果不可作为正式价值判断或官方校准。</div>
        )}
        <Routes>
          <Route path="/" element={<MatchesPage />} />
          <Route path="/today-report" element={<TodayReportPage />} />
          <Route path="/matches/:id" element={<MatchDetailPage />} />
          <Route path="/parlays" element={<ParlaysPage />} />
          <Route path="/staking" element={<StakingPage />} />
          <Route path="/backtests" element={<BacktestsPage />} />
          <Route path="/data-quality" element={<DataQualityPage />} />
        </Routes>
      </main>
    </div>
  )
}
