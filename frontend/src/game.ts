/** The prediction game's API (/game, app/routers/game.py). Signed-in calls carry the player's
    Supabase sign-in token; the API never sees a password. */

import { fetchWithRetry } from './net'

const BASE = import.meta.env.VITE_API_BASE ?? '/api'

export class GameError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function call<T>(path: string, token: string | null, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const response = await fetchWithRetry(`${BASE}/game${path}`, { ...init, headers })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* not JSON */
    }
    throw new GameError(response.status, detail)
  }
  return response.json() as Promise<T>
}

const send = <T>(method: string, path: string, token: string | null, body?: unknown) =>
  call<T>(path, token, { method, body: body === undefined ? undefined : JSON.stringify(body) })

export interface CalendarRace {
  race_id: number
  round: number
  track: string
  race_date: string
  locks_at: string
  locked: boolean
  has_results: boolean
}

export interface Calendar {
  season: number
  next_race_id: number | null
  races: CalendarRace[]
}

export interface LineupDriver {
  driver_id: number
  name: string
  car_number: number | null
  team: string | null
  color_hex: string | null
}

export interface Pick {
  p1: number
  p2: number
  p3: number
  pole: number | null
  safety_car: boolean | null
  joker: boolean
}

export interface Score {
  total: number
  podium_points: number
  exact: number
  on_podium: number
  perfect: boolean
  bold_calls: number[]
  pole_right: boolean | null
  safety_car_right: boolean | null
  joker: boolean
  winner_right: boolean
}

export interface Result {
  podium: number[]
  pole: number | null
  safety_car: boolean | null
}

export interface Crowd {
  players: number
  drivers: { driver_id: number; win_share: number; podium_share: number }[]
}

export interface RaceGame {
  race_id: number
  season: number
  round: number
  track: string
  race_date: string
  locks_at: string
  locked: boolean
  lineup: LineupDriver[]
  result: Result | null
  ai: { pick: Pick; score: Score | null } | null
  crowd: Crowd | null
  my_pick: Pick | null
  my_score: Score | null
  jokers_left: number | null
}

export interface MyRace {
  race_id: number
  round: number
  track: string
  pick: Pick
  score: Score
  ai_podium_points: number | null
}

export interface MyLeague {
  id: number
  name: string
  invite_code: string
  mine: boolean
  members: number
}

export interface Me {
  player: { user_id: string; display_name: string }
  season: number
  points: number
  races: MyRace[]
  waiting: { race_id: number; round: number; track: string; pick: Pick }[]
  badges: string[]
  jokers_left: number
  leagues: MyLeague[]
}

export interface Wrapped {
  races: number
  points?: number
  winners_called?: number
  podium_drivers_right?: number
  podium_drivers_picked?: number
  perfect_podiums?: number
  bold_calls?: number
  best_race?: { race_id: number; track: string; points: number }
  worst_race?: { race_id: number; track: string; points: number }
  favourite_driver?: { driver_id: number; name: string | null; picked: number }
  vs_ai?: { races: number; won: number; drawn: number; you: number; ai: number }
  badges?: string[]
  player: string
  season: number
}

export interface Invite {
  id: number
  name: string
  season_year: number
  owner: string
  members: number
  max_members: number
}

export interface LeagueRow {
  user_id: string
  name: string
  you: boolean
  points: number
  races: number
  winners_called: number
  podium_points: number
  badges: string[]
}

export interface LeagueRacePlayer {
  user_id: string
  name: string
  you: boolean
  picked: boolean
  pick: Pick | null
  score: Score | null
}

export interface League {
  id: number
  name: string
  invite_code: string
  season: number
  owner: boolean
  max_members: number
  table: LeagueRow[]
  ai: { podium_points: number; races: number }
  races: { race_id: number; round: number; track: string }[]
  race: {
    race_id: number
    round: number
    track: string
    locked: boolean
    result: Result | null
    players: LeagueRacePlayer[]
    ai: { pick: Pick; score: Score | null } | null
    names: Record<string, string>
  } | null
}

export const game = {
  calendar: (season: number) => call<Calendar>(`/calendar?season=${season}`, null),
  race: (raceId: number, token: string | null) => call<RaceGame>(`/race/${raceId}`, token),
  savePick: (raceId: number, pick: Pick, token: string) => send<{ saved: boolean }>('PUT', `/race/${raceId}/pick`, token, pick),
  me: (season: number, token: string) => call<Me>(`/me?season=${season}`, token),
  rename: (name: string, token: string) => send<{ display_name: string }>('PATCH', '/me', token, { display_name: name }),
  deleteMe: (token: string) => send<{ deleted: boolean; sign_in_deleted: boolean }>('DELETE', '/me', token),
  wrapped: (season: number, token: string) => call<Wrapped>(`/me/wrapped?season=${season}`, token),
  createLeague: (name: string, season: number, token: string) =>
    send<{ id: number; name: string; invite_code: string }>('POST', '/leagues', token, { name, season }),
  invite: (code: string) => call<Invite>(`/invite/${encodeURIComponent(code)}`, null),
  join: (code: string, token: string) => send<{ id: number; name: string; joined: boolean }>('POST', '/leagues/join', token, { code }),
  leave: (leagueId: number, token: string) => send<{ left: boolean }>('DELETE', `/leagues/${leagueId}/membership`, token),
  league: (leagueId: number, raceId: number | null, token: string) =>
    call<League>(`/leagues/${leagueId}${raceId ? `?race_id=${raceId}` : ''}`, token),
}

/** The game's season: this year's, or last year's in the weeks before a new calendar is loaded. */
export function gameSeason(now = new Date()): number {
  return now.getUTCFullYear()
}
