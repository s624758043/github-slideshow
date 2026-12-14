import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, type ParlayLeg } from './api'

export type EnvMode = 'live' | 'sandbox'
export type RiskPref = '稳健' | '平衡' | '适度激进' | '高赔率博冷'

type Ctx = {
  env: EnvMode
  setEnv: (e: EnvMode) => void
  modelVersion: string
  setModelVersion: (v: string) => void
  riskPref: RiskPref
  setRiskPref: (r: RiskPref) => void
  bankroll: number
  setBankroll: (n: number) => void
  reserve: number
  setReserve: (n: number) => void
  includeSimulated: boolean
  minEv: number
  cart: ParlayLeg[]
  addLeg: (leg: ParlayLeg) => void
  removeLeg: (leg: ParlayLeg) => void
  updateLegOdds: (leg: ParlayLeg, odds: number | null) => void
  clearCart: () => void
}

const sameLeg = (a: ParlayLeg, b: ParlayLeg) =>
  a.match_id === b.match_id && a.play_type === b.play_type && a.selection_key === b.selection_key

const AppCtx = createContext<Ctx | null>(null)

export function AppProvider({ children }: { children: ReactNode }) {
  const [env, setEnv] = useState<EnvMode>('live')
  const [modelVersion, setModelVersion] = useState('')
  useEffect(() => {
    let cancelled = false
    void api
      .health()
      .then((h) => {
        if (!cancelled && h.model_version) setModelVersion(h.model_version)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])
  const [riskPref, setRiskPref] = useState<RiskPref>('平衡')
  const [bankroll, setBankroll] = useState(10000)
  const [reserve, setReserve] = useState(2000)
  const [cart, setCart] = useState<ParlayLeg[]>(() => {
    try {
      return JSON.parse(localStorage.getItem('parlay-cart') || '[]')
    } catch {
      return []
    }
  })
  useEffect(() => {
    localStorage.setItem('parlay-cart', JSON.stringify(cart))
  }, [cart])

  const value = useMemo<Ctx>(() => {
    const minEv =
      riskPref === '稳健' ? 0.05 : riskPref === '平衡' ? 0.02 : riskPref === '适度激进' ? 0.0 : -0.02
    return {
      env,
      setEnv,
      modelVersion,
      setModelVersion,
      riskPref,
      setRiskPref,
      bankroll,
      setBankroll,
      reserve,
      setReserve,
      includeSimulated: env === 'sandbox',
      minEv,
      cart,
      addLeg: (leg) => setCart((c) => (c.some((x) => sameLeg(x, leg)) ? c : [...c, leg])),
      removeLeg: (leg) => setCart((c) => c.filter((x) => !sameLeg(x, leg))),
      updateLegOdds: (leg, odds) =>
        setCart((c) => c.map((x) => (sameLeg(x, leg) ? { ...x, odds_decimal: odds } : x))),
      clearCart: () => setCart([]),
    }
  }, [env, modelVersion, riskPref, bankroll, reserve, cart])

  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>
}

export function useApp() {
  const ctx = useContext(AppCtx)
  if (!ctx) throw new Error('AppProvider missing')
  return ctx
}
