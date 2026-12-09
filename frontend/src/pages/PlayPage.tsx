import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { useAuth } from '../auth'
import {
  Badges, DriverTag, PodiumLine, ScoreBreakdown, ShareButton, SignInPanel, driverIndex, teamColour, type Drivers,
} from '../components/GameBits'
import { Empty } from '../components/Empty'
import { LightsOut } from '../components/LightsOut'
import { game, gameSeason, type Calendar, type LineupDriver, type Pick, type RaceGame } from '../game'
import { RULES, SLOTS, podiumComplete, shareText, tapDriver, timeLeft, type PodiumPick, type Slot } from '../gameLogic'
import { pct } from '../format'
import { useAsync } from '../hooks'
import { driverCode } from '../names'
import { readPick, writePick } from '../storage'

function useNow(every = 30_000): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), every)
    return () => window.clearInterval(t)
  }, [every])
  return now
}

const lockText = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

/** This season's calendar, or last season's while the new one is not loaded yet. */
async function loadCalendar(): Promise<Calendar> {
  const season = gameSeason()
  const cal = await game.calendar(season)
  return cal.races.length ? cal : game.calendar(season - 1)
}

export function PlayPage() {
  const { raceId } = useParams()
  const auth = useAuth()
  const cal = useAsync(loadCalendar, [])
  const races = cal.data?.races ?? []
  const chosen = raceId ? Number(raceId) : cal.data ? (cal.data.next_race_id ?? races[races.length - 1]?.race_id) : undefined
  const [version, setVersion] = useState(0)
  const race = useAsync(
    () => (chosen ? game.race(chosen, auth.token) : Promise.resolve(undefined)),
    [chosen, auth.token, auth.ready, version],
  )
  const r = race.data

  return (
    <div className="page play">
      <div className="page-title">
        <div>
          <span className="kicker"><b>{r ? `Round ${r.round}` : 'Prediction game'}</b>{r ? ` · ${r.season}` : ''}</span>
          <h1>{r ? `Pick the podium: ${r.track}` : 'Pick the podium'}</h1>
        </div>
        {r && <LockBadge race={r} />}
      </div>
      <p className="muted lede">
        Call the top three, the pole sitter and whether the Safety Car comes out. Picks lock when qualifying starts;
        points come in 1–3 hours after the flag. Play against your friends in a <Link to="/leagues">league</Link>, and against the Apex21 model.
      </p>

      {cal.error && <p className="error-box">{cal.error.message}</p>}
      {races.length > 0 && <RoundStrip races={races} current={chosen} />}
      {cal.data && races.length === 0 && <Empty panel icon="lights" title="No calendar yet">The new season's races appear here once its calendar is out.</Empty>}

      {race.loading && <LightsOut height={320} />}
      {race.error && <p className="error-box">{race.error.message}</p>}
      {r && (r.locked
        ? <LockedRace race={r} />
        : <PickBuilder key={`${r.race_id}-${auth.token ? 'in' : 'out'}`} race={r} onSaved={() => setVersion((v) => v + 1)} />)}

      <details className="panel rules">
        <summary>How points work</summary>
        <ul className="list-rows">
          {RULES.map(([k, v]) => <li key={k}><span>{k}</span><b className="mono">{v}</b></li>)}
        </ul>
        <p className="muted small">
          The Apex21 AI plays every race too: its podium is the model's three most likely winners, frozen before
          qualifying, scored on the podium rules. Beat it on podium points over the season for the badge.
        </p>
        <Badges earned={[]} all />
      </details>
    </div>
  )
}

function LockBadge({ race }: { race: RaceGame }) {
  const now = useNow()
  const left = timeLeft(new Date(race.locks_at), now)
  if (race.result) return <span className="badge high">Results in</span>
  if (race.locked || !left) return <span className="badge low">Locked</span>
  return <span className="badge medium" title={`Picks lock ${lockText(race.locks_at)}`}>Locks in {left}</span>
}

function RoundStrip({ races, current }: { races: Calendar['races']; current: number | undefined }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    ref.current?.querySelector('.on')?.scrollIntoView({ block: 'nearest', inline: 'center' })
  }, [current])
  return (
    <div className="round-strip" ref={ref} role="list" aria-label="Rounds">
      {races.map((x) => (
        <Link key={x.race_id} to={`/play/${x.race_id}`} role="listitem"
              className={`${x.race_id === current ? 'on' : ''} ${x.has_results ? 'done' : x.locked ? 'locked' : 'open'}`}
              title={`${x.track}: ${x.has_results ? 'results in' : x.locked ? 'locked' : `open until ${lockText(x.locks_at)}`}`}>
          <b>R{x.round}</b>
          <span>{x.track}</span>
        </Link>
      ))}
    </div>
  )
}

interface Draft extends PodiumPick {
  pole: number | null
  safety_car: boolean | null
  joker: boolean
}

const draftKey = (raceId: number) => `game-draft:${raceId}`

function PickBuilder({ race, onSaved }: { race: RaceGame; onSaved: () => void }) {
  const auth = useAuth()
  const now = useNow()
  const mine = race.my_pick
  // a pick made before signing in survives the trip to Google or the email link
  const [draft, setDraft] = useState<Draft>(() => mine ?? readPick<Draft>(draftKey(race.race_id))
    ?? { p1: null, p2: null, p3: null, pole: null, safety_car: null, joker: false })
  const [active, setActive] = useState<Slot | null>(() => SLOTS.find((s) => (mine ?? draft)[s] == null) ?? null)
  const [state, setState] = useState<'idle' | 'saving' | 'saved' | 'error'>(mine ? 'saved' : 'idle')
  const [error, setError] = useState('')
  const cardRef = useRef<HTMLDivElement>(null)
  const drivers = useMemo(() => driverIndex(race.lineup), [race.lineup])
  const teams = useMemo(() => groupByTeam(race.lineup), [race.lineup])
  const ready = podiumComplete(draft)
  const jokerFree = (race.jokers_left ?? 1) > 0 || !!mine?.joker
  const left = timeLeft(new Date(race.locks_at), now)

  const change = (next: Draft) => {
    setDraft(next)
    setState('idle')
    writePick(draftKey(race.race_id), next)
  }
  const tap = (id: number) => {
    const step = tapDriver(draft, id, active)
    change({ ...draft, ...step.pick })
    setActive(step.next)
  }
  const save = async () => {
    if (!auth.token || !ready) return
    setState('saving')
    try {
      await game.savePick(race.race_id, draft as Pick, auth.token)
      writePick(draftKey(race.race_id), null)
      setState('saved')
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setState('error')
    }
  }

  return (
    <div className="grid-main play-grid">
      <div className="stack">
        <section className="panel">
          <div className="panel-head"><h3>Your podium</h3><span className="aside">tap a place, then a driver</span></div>
          <div className="panel-body">
            <div className="slots">
              {SLOTS.map((s, i) => {
                const id = draft[s]
                const d = id != null ? drivers.get(id) : undefined
                return (
                  <button key={s} type="button" className={`slot p${i + 1} ${active === s ? 'active' : ''} ${id != null ? 'filled' : ''}`}
                          onClick={() => setActive(s)} style={d ? { ['--c' as string]: teamColour(d.color_hex) } : undefined}
                          aria-label={`P${i + 1}: ${d?.name ?? 'empty'}`}>
                    <em>P{i + 1}</em>
                    {d ? <><b>{driverCode(d.name)}</b><span>{d.name}</span></> : <span className="muted">Pick a driver</span>}
                  </button>
                )
              })}
            </div>
            <div className="driver-picker">
              {teams.map(([team, list]) => (
                <div key={team} className="team-pair" style={{ ['--c' as string]: teamColour(list[0]?.color_hex) }}>
                  <span className="team-label">{team}</span>
                  {list.map((d) => {
                    const at = SLOTS.findIndex((s) => draft[s] === d.driver_id)
                    return (
                      <button key={d.driver_id} type="button" className={`pick-driver ${at >= 0 ? 'chosen' : ''}`} onClick={() => tap(d.driver_id)}
                              aria-pressed={at >= 0}>
                        <b>{driverCode(d.name)}</b>
                        <span>{d.name.split(' ').slice(-1)[0]}</span>
                        {at >= 0 && <em>P{at + 1}</em>}
                      </button>
                    )
                  })}
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head"><h3>Bonus calls</h3><span className="aside">optional</span></div>
          <div className="panel-body bonus">
            <label>
              <span>Pole sitter <small className="muted">+5</small></span>
              <select className="select" value={draft.pole ?? ''} onChange={(e) => change({ ...draft, pole: e.target.value ? Number(e.target.value) : null })}>
                <option value="">No call</option>
                {race.lineup.map((d) => <option key={d.driver_id} value={d.driver_id}>{d.name}</option>)}
              </select>
            </label>
            <div className="bonus-row">
              <span>Safety Car in the race? <small className="muted">+3</small></span>
              <div className="tabs">
                {([[true, 'Yes'], [false, 'No'], [null, 'No call']] as const).map(([v, label]) => (
                  <button key={label} type="button" className={draft.safety_car === v ? 'on' : ''} onClick={() => change({ ...draft, safety_car: v })}>{label}</button>
                ))}
              </div>
            </div>
            <label className="joker">
              <input type="checkbox" checked={draft.joker} disabled={!jokerFree} onChange={(e) => change({ ...draft, joker: e.target.checked })} />
              <span>Play my joker: this race counts double <small className="muted">{race.jokers_left == null ? 'one a season' : jokerFree ? 'one a season, still yours' : 'already played this season'}</small></span>
            </label>
          </div>
        </section>
      </div>

      <div className="stack">
        {!auth.token ? (
          <SignInPanel title="Sign in to save your pick">Your pick stays here while you sign in.</SignInPanel>
        ) : (
          <section className="panel panel-pad save-box">
            <button type="button" className={`btn primary big-btn ${state === 'saved' ? 'saved' : ''}`} disabled={!ready || state === 'saving' || state === 'saved'} onClick={save}>
              {state === 'saving' ? 'Saving…' : state === 'saved' ? 'Pick saved ✓' : mine ? 'Save changes' : 'Lock in my pick'}
            </button>
            <p className="muted small">
              {!ready ? 'Pick three different drivers for the podium first.'
                : `You can change it until qualifying starts${left ? `, in ${left}` : ''} (${lockText(race.locks_at)}).`}
            </p>
            {state === 'error' && <p className="error-box small">{error}</p>}
          </section>
        )}

        {ready && (
          <section className="panel">
            <div className="panel-head"><h3>Pre-race card</h3><span className="aside">share it before the lights</span></div>
            <div className="panel-body">
              <div className="share-card pick-card" ref={cardRef}>
                <CardHead kicker={`Round ${race.round} · ${race.season}`} title={race.track} />
                <span className="card-label">My podium</span>
                <ol className="card-podium">
                  {SLOTS.map((s, i) => {
                    const d = drivers.get(draft[s] as number)
                    return (
                      <li key={s} style={{ ['--c' as string]: teamColour(d?.color_hex) }}>
                        <em>P{i + 1}</em><b>{d ? d.name.split(' ').slice(-1)[0] : '?'}</b><span>{d?.team}</span>
                      </li>
                    )
                  })}
                </ol>
                <div className="card-extras">
                  {draft.pole != null && <span>Pole <b>{driverCode(drivers.get(draft.pole)?.name ?? '?')}</b></span>}
                  {draft.safety_car != null && <span>Safety Car <b>{draft.safety_car ? 'Yes' : 'No'}</b></span>}
                  {draft.joker && <span className="joker-tag">Joker ×2</span>}
                </div>
                <CardFoot />
              </div>
              <div className="card-actions">
                <ShareButton target={cardRef} fileName={`apex21-pick-${race.track}`}
                             text={shareText('pick', { track: race.track, podium: SLOTS.map((s) => driverCode(drivers.get(draft[s] as number)?.name ?? '?')) })} />
              </div>
            </div>
          </section>
        )}
      </div>
    </div>
  )
}

function groupByTeam(lineup: LineupDriver[]): [string, LineupDriver[]][] {
  const out = new Map<string, LineupDriver[]>()
  for (const d of lineup) {
    const team = d.team ?? 'Other'
    out.set(team, [...(out.get(team) ?? []), d])
  }
  return [...out.entries()]
}

export function CardHead({ kicker, title }: { kicker: string; title: string }) {
  return (
    <div className="card-head">
      <span className="card-brand">APEX<b>21</b></span>
      <span className="card-kicker">{kicker}</span>
      <h2>{title}</h2>
    </div>
  )
}

export function CardFoot() {
  return <div className="card-foot"><span>apex21 · F1 prediction game</span><span>pick yours</span></div>
}

function LockedRace({ race }: { race: RaceGame }) {
  const auth = useAuth()
  const drivers = useMemo(() => driverIndex(race.lineup), [race.lineup])
  const cardRef = useRef<HTMLDivElement>(null)
  const mine = race.my_pick
  const score = race.my_score
  const ai = race.ai
  const result = race.result
  const vsAi = score && ai?.score ? score.podium_points - ai.score.podium_points : null

  return (
    <div className="grid-main play-grid">
      <div className="stack">
        {result ? (
          <section className="panel">
            <div className="panel-head"><h3>Result</h3><span className="aside">podium, pole, Safety Car</span></div>
            <div className="panel-body result-line">
              <PodiumLine pick={{ p1: result.podium[0], p2: result.podium[1], p3: result.podium[2], pole: null, safety_car: null, joker: false }} drivers={drivers} />
              <span className="result-extras">
                <span>Pole <DriverTag id={result.pole} drivers={drivers} /></span>
                <span>Safety Car <b>{result.safety_car == null ? '—' : result.safety_car ? 'Yes' : 'No'}</b></span>
              </span>
            </div>
          </section>
        ) : (
          <p className="notice">Picks are locked: qualifying has started. Points come in 1–3 hours after the chequered flag.</p>
        )}

        <section className="panel">
          <div className="panel-head"><h3>Your pick</h3>{score && <span className="aside">{score.total} points</span>}</div>
          <div className="panel-body">
            {!auth.token && <SignInPanel title="Sign in to see your pick" />}
            {auth.token && !mine && <p className="muted">You did not pick this race.</p>}
            {mine && (
              <div className="my-locked">
                <PodiumLine pick={mine} drivers={drivers} />
                <span className="result-extras">
                  {mine.pole != null && <span>Pole <DriverTag id={mine.pole} drivers={drivers} /></span>}
                  {mine.safety_car != null && <span>Safety Car <b>{mine.safety_car ? 'Yes' : 'No'}</b></span>}
                  {mine.joker && <span className="joker-tag">Joker ×2</span>}
                </span>
                {score && <ScoreBreakdown score={score} />}
              </div>
            )}
          </div>
        </section>

        {ai && (
          <section className="panel ai-panel">
            <div className="panel-head"><h3>Beat the AI</h3><span className="aside">the model's three most likely winners</span></div>
            <div className="panel-body">
              <PodiumLine pick={ai.pick} drivers={drivers} />
              {ai.score && <p className="ai-points">AI podium points: <b>{ai.score.podium_points}</b></p>}
              {vsAi != null && (
                <p className={`verdict ${vsAi > 0 ? 'win' : vsAi < 0 ? 'loss' : ''}`}>
                  {vsAi > 0 ? `You beat the AI by ${vsAi} podium points` : vsAi < 0 ? `The AI beat you by ${-vsAi} podium points` : 'Dead heat with the AI'}
                </p>
              )}
            </div>
          </section>
        )}
      </div>

      <div className="stack">
        {race.crowd && <CrowdPanel crowd={race.crowd} drivers={drivers} />}
        {mine && score && (
          <section className="panel">
            <div className="panel-head"><h3>Result card</h3></div>
            <div className="panel-body">
              <div className="share-card result-card" ref={cardRef}>
                <CardHead kicker={`Round ${race.round} · ${race.season}`} title={race.track} />
                <div className="card-points"><b>{score.total}</b><span>points</span></div>
                <ol className="card-podium compact">
                  {([mine.p1, mine.p2, mine.p3] as number[]).map((id, i) => {
                    const d = drivers.get(id)
                    const exact = result?.podium[i] === id
                    const on = !exact && !!result?.podium.includes(id)
                    return (
                      <li key={i} style={{ ['--c' as string]: teamColour(d?.color_hex) }}>
                        <em>P{i + 1}</em><b>{d ? d.name.split(' ').slice(-1)[0] : '?'}</b>
                        <span className={exact ? 'hit' : on ? 'near' : 'miss'}>{exact ? '✓ +10' : on ? '~ +5' : '✗'}</span>
                      </li>
                    )
                  })}
                </ol>
                {vsAi != null && <p className="card-vs">{vsAi > 0 ? `Beat the AI by ${vsAi}` : vsAi < 0 ? `AI won by ${-vsAi}` : 'Level with the AI'}</p>}
                <CardFoot />
              </div>
              <div className="card-actions">
                <ShareButton target={cardRef} fileName={`apex21-result-${race.track}`} text={shareText('result', { track: race.track, points: score.total })} />
              </div>
            </div>
          </section>
        )}
      </div>
    </div>
  )
}

function CrowdPanel({ crowd, drivers }: { crowd: NonNullable<RaceGame['crowd']>; drivers: Drivers }) {
  const top = crowd.drivers.slice(0, 8)
  return (
    <section className="panel">
      <div className="panel-head"><h3>What everyone picked</h3><span className="aside">{crowd.players} player{crowd.players === 1 ? '' : 's'}</span></div>
      <div className="panel-body">
        {top.length === 0 ? <p className="muted small">Nobody picked this race.</p> : (
          <ul className="crowd">
            {top.map((d) => (
              <li key={d.driver_id}>
                <DriverTag id={d.driver_id} drivers={drivers} />
                <span className="crowd-bar" title={`On the podium in ${pct(d.podium_share)} of picks, to win in ${pct(d.win_share)}`}>
                  <i className="podium" style={{ width: `${d.podium_share * 100}%`, background: teamColour(drivers.get(d.driver_id)?.color_hex) }} />
                  <i className="win" style={{ width: `${d.win_share * 100}%` }} />
                </span>
                <span className="mono small">{pct(d.podium_share)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="muted small">Bar: share of players with the driver on their podium; white line: picked to win.</p>
      </div>
    </section>
  )
}
