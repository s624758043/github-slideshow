const API_BASE = import.meta.env.VITE_API_BASE ?? ''

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!res.ok) {
    let detail: unknown = await res.text()
    try {
      detail = JSON.parse(String(detail))
    } catch {
      /* keep text */
    }
    throw Object.assign(new Error('API error'), { status: res.status, detail })
  }
  if (res.status === 204) return undefined as T
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) return res.json()
  return res.blob() as Promise<T>
}

export type MatchRow = {
  id: number
  jc_match_no?: string
  kickoff_at: string
  home_team: string
  away_team: string
  league_code?: string
  handicap_line?: number
  data_tier: string
  source_name?: string
  collected_at?: string
  odds_1x2: Record<string, number>
  fixture_ref?: string
  fixture_verify_status?: string
  completeness_passed: boolean
  completeness_items: { key: string; ok: boolean; detail: string }[]
  research_only?: boolean
  has_external_lambda?: boolean
}

export type ParlayLeg = {
  match_id: number
  play_type: string
  selection_key: string
  odds_decimal?: number | null
  label?: string
}

export const api = {
  markets: (id: number, sandbox: boolean) => req<any>(`/api/markets/${id}?sandbox=${sandbox}`),
  mixedParlay: (body: { legs: ParlayLeg[]; sizes: number[]; stake_per_ticket: number; multiplier: number }) =>
    req<any>('/api/parlays/mixed', {
      method: 'POST',
      body: JSON.stringify({
        ...body,
        legs: body.legs.map(({ label: _label, ...l }) => ({ ...l, odds_decimal: l.odds_decimal || null })),
      }),
    }),
  freeze: (id: number, role: 'primary' | 'control', note?: string) =>
    req<any>(`/api/freeze/${id}`, { method: 'POST', body: JSON.stringify({ role, note }) }),
  bundles: () =>
    req<{ name: string; tier: string; path: string; has_matches?: boolean }[]>('/api/import/bundles'),
  importBundle: (path: string) =>
    req<any>('/api/import/bundle', { method: 'POST', body: JSON.stringify({ path }) }),
  importNamed: (name: string, tier: 'live' | 'sandbox' = 'live') =>
    req<any>('/api/import/named', { method: 'POST', body: JSON.stringify({ name, tier }) }),
  health: () => req<{ status: string; milestone: string; model_version?: string }>('/api/health'),
  matches: (includeSimulated: boolean) =>
    req<MatchRow[]>(`/api/matches?include_simulated=${includeSimulated}`),
  match: (id: number) => req<any>(`/api/matches/${id}`),
  predict: (id: number, sandbox: boolean) =>
    req<any>(`/api/predict/${id}`, {
      method: 'POST',
      body: JSON.stringify({ sandbox }),
    }),
  value: (id: number, marketType: string, sandbox: boolean) =>
    req<any>(`/api/value/${id}`, {
      method: 'POST',
      body: JSON.stringify({ market_type: marketType, sandbox, play_type: '1x2' }),
    }),
  parlays: (matchIds: number[], riskMinEv: number, researchMode = false) =>
    req<any>('/api/parlays/generate', {
      method: 'POST',
      body: JSON.stringify({
        match_ids: matchIds,
        market_type: 'jc_sp',
        parlay_types: ['2x1', '3x1', '6x1'],
        min_ev: riskMinEv,
        research_mode: researchMode,
      }),
    }),
  todayPlans: (body?: {
    match_ids?: number[]
    include_kicked_off?: boolean
    research_min_ev?: number
    slate_name?: string
  }) =>
    req<{
      code: string
      message: string
      research_only: boolean
      generated_at: string
      kickoff_policy: string
      plan_version?: string
      exit?: string
      slate_id?: string | null
      model_max_plan?: any
      matches: any[]
      single_modes: any[]
      research_parlays: any
      max_prob_combos: any
      notes: string[]
      missing_sp_summary: string[]
    }>('/api/plans/today', {
      method: 'POST',
      body: JSON.stringify(body || {}),
    }),
  staking: (body: Record<string, unknown>) =>
    req<any>('/api/staking/allocate', { method: 'POST', body: JSON.stringify(body) }),
  backtest: () =>
    req<any>('/api/backtests', {
      method: 'POST',
      body: JSON.stringify({
        require_official_for_calibration: false,
        market_type_for_roi: 'jc_sp',
      }),
    }),
  quality: () => req<any>('/api/data-quality'),
  bootstrapSandbox: () =>
    req<any>('/api/bootstrap/sandbox', { method: 'POST', body: '{}' }),
  modelVersions: () => req<any[]>('/api/model-versions'),
  exportAnalysis: async (id: number, sandbox: boolean) => {
    const blob = await req<Blob>(
      `/api/export/analysis/${id}?sandbox=${sandbox}&market_type=jc_sp`,
      { method: 'POST' },
    )
    return blob
  },
}
