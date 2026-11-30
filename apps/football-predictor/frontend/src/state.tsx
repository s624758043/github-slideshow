import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'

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
}

const AppCtx = createContext<Ctx | null>(null)

export function AppProvider({ children }: { children: ReactNode }) {
  const [env, setEnv] = useState<EnvMode>('sandbox')
  const [modelVersion, setModelVersion] = useState('poisson-dc-0.3.0')
  const [riskPref, setRiskPref] = useState<RiskPref>('平衡')
  const [bankroll, setBankroll] = useState(10000)
  const [reserve, setReserve] = useState(2000)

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
    }
  }, [env, modelVersion, riskPref, bankroll, reserve])

  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>
}

export function useApp() {
  const ctx = useContext(AppCtx)
  if (!ctx) throw new Error('AppProvider missing')
  return ctx
}
