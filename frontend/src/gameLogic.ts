/**
 * The prediction game's rules as the website shows them (scoring itself happens on the API,
 * prediction_game_v1.py): badges, the pick being built, lock countdowns and share text.
 * Pure: no imports, so the tests run in plain Node.
 */

export interface PodiumPick {
  p1: number | null
  p2: number | null
  p3: number | null
}

export const SLOTS = ['p1', 'p2', 'p3'] as const
export type Slot = (typeof SLOTS)[number]

/** A driver tapped in the grid: taken out if already picked, else put in the active slot (or the
    first empty one). Returns the new podium and the slot to fill next. */
export function tapDriver(pick: PodiumPick, driver: number, active: Slot | null): { pick: PodiumPick; next: Slot | null } {
  const at = SLOTS.find((s) => pick[s] === driver)
  if (at) {
    const cleared = { ...pick, [at]: null }
    return { pick: cleared, next: at }
  }
  const slot = active && pick[active] === null ? active : SLOTS.find((s) => pick[s] === null) ?? active ?? 'p3'
  const placed = { ...pick, [slot]: driver }
  return { pick: placed, next: SLOTS.find((s) => placed[s] === null) ?? null }
}

export function podiumComplete(pick: PodiumPick): boolean {
  return pick.p1 !== null && pick.p2 !== null && pick.p3 !== null && new Set([pick.p1, pick.p2, pick.p3]).size === 3
}

/** "2d 4h", "3h 12m", "8m": time left until `at`; "" once it has passed. */
export function timeLeft(at: Date, now: Date): string {
  const minutes = Math.floor((at.getTime() - now.getTime()) / 60_000)
  if (minutes < 0) return ''
  const d = Math.floor(minutes / 1440)
  const h = Math.floor((minutes % 1440) / 60)
  const m = minutes % 60
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${m}m`
  return `${Math.max(m, 1)}m`
}

export interface BadgeInfo {
  title: string
  text: string
  glyph: string
}

/** Same keys and order as BADGES in prediction_game_v1.py. */
export const BADGES: Record<string, BadgeInfo> = {
  first_pick: { title: 'First pick', text: 'Played a race', glyph: '1' },
  winner: { title: 'Called it', text: 'Picked the winner', glyph: 'P1' },
  perfect: { title: 'Perfect podium', text: 'All three in the right place', glyph: '3/3' },
  bold: { title: 'Bold caller', text: 'A podium driver the model gave under 20%', glyph: '!' },
  streak3: { title: 'Hat-trick', text: 'Picked the winner three races running', glyph: '×3' },
  beat_ai: { title: 'Beat the AI', text: 'More podium points than the model over the season', glyph: 'AI' },
  joker: { title: 'Joker', text: 'A doubled race worth 30 or more', glyph: '×2' },
}

export const RULES: [string, string][] = [
  ['Right driver, right place', '10'],
  ['Right driver on the podium, other place', '5'],
  ['Perfect podium (all three in place)', '+10'],
  ['Bold call: a podium driver the model gave under 20%', '+3 each'],
  ['Pole sitter', '5'],
  ['Safety Car: yes or no, right', '3'],
  ['Joker (once a season)', 'race ×2'],
]

/** One line for a message under a shared card. */
export function shareText(kind: 'pick' | 'result' | 'wrapped', o: { track?: string; points?: number; season?: number; podium?: string[] }): string {
  if (kind === 'pick') return `My podium for ${o.track}: ${(o.podium ?? []).join(' · ')}. Think you know better? Pick yours on Apex21.`
  if (kind === 'result') return `${o.points} points at ${o.track} on Apex21. Beat that.`
  return `My ${o.season} F1 prediction season on Apex21: ${o.points} points.`
}

/** The link a friend opens to join a league. */
export function inviteUrl(origin: string, code: string): string {
  return `${origin.replace(/\/$/, '')}/join/${code}`
}

/** Places for a sorted league table: equal points share a place ("1, 2, 2, 4"). */
export function places(points: number[]): number[] {
  return points.map((p, i) => (i > 0 && points[i - 1] === p ? -1 : i + 1)).reduce<number[]>((out, v, i) => {
    out.push(v === -1 ? out[i - 1] : v)
    return out
  }, [])
}
