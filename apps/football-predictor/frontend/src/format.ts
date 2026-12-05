export const PLAY_LABELS: Record<string, string> = {
  '1x2': '胜平负',
  handicap: '让球胜平负',
  total_goals: '总进球',
  correct_score: '比分',
  htft: '半全场',
}

const RESULT: Record<string, string> = { H: '胜', D: '平', A: '负' }

export function selectionLabel(play: string, key: string): string {
  if (play === '1x2' || play === 'handicap') return RESULT[key] ?? key
  if (play === 'htft') return key.split('').map((c) => RESULT[c] ?? c).join('')
  if (play === 'correct_score') {
    if (key === 'H_OTHER') return '胜其他'
    if (key === 'D_OTHER') return '平其他'
    if (key === 'A_OTHER') return '负其他'
  }
  return key
}

export function bj(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const s = new Date(d.getTime() + 8 * 3600 * 1000).toISOString()
  return `${s.slice(5, 10)} ${s.slice(11, 16)}`
}

export const pct = (v: unknown, digits = 1) =>
  v == null || Number.isNaN(Number(v)) ? '—' : `${(Number(v) * 100).toFixed(digits)}%`
