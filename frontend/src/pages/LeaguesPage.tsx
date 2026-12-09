import { useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { useAuth } from '../auth'
import { DriverTag, PodiumLine, ShareButton, SignInPanel, driverIndex } from '../components/GameBits'
import { LightsOut } from '../components/LightsOut'
import { game, gameSeason, type League } from '../game'
import { BADGES, inviteUrl, places } from '../gameLogic'
import { useAsync } from '../hooks'
import { shareLink } from '../share'
import { CardFoot, CardHead } from './PlayPage'

/** /leagues: the player's leagues, make one, or join with a code. */
export function LeaguesPage() {
  const auth = useAuth()
  const navigate = useNavigate()
  const season = gameSeason()
  const me = useAsync(() => (auth.token ? game.me(season, auth.token) : Promise.resolve(null)), [auth.token, season])
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!auth.token) return
    setBusy(true)
    try {
      const made = await game.createLeague(name.trim(), season, auth.token)
      navigate(`/league/${made.id}?new=1`)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  return (
    <div className="page">
      <div className="page-title">
        <div>
          <span className="kicker"><b>Prediction game</b> · {season}</span>
          <h1>Leagues</h1>
        </div>
        <Link to="/play" className="btn">Make your picks</Link>
      </div>
      <p className="muted lede">A league is you and up to five friends. Share the invite link, everyone picks each race, and the table shows who reads F1 best, with the Apex21 AI alongside.</p>

      {!auth.ready && <LightsOut height={200} />}
      {auth.ready && !auth.token && <SignInPanel title="Sign in to make or join a league" />}
      {auth.token && (
        <div className="grid-main">
          <section className="panel">
            <div className="panel-head"><h3>Your leagues</h3><span className="aside">{me.data?.leagues.length ?? 0} of 10</span></div>
            <div className="panel-body">
              {me.loading && <LightsOut height={120} />}
              {me.error && <p className="error-box">{me.error.message}</p>}
              {me.data && me.data.leagues.length === 0 && <p className="muted">No leagues yet: make one and send the link to your friends.</p>}
              <ul className="league-list">
                {me.data?.leagues.map((l) => (
                  <li key={l.id}>
                    <Link to={`/league/${l.id}`}>
                      <b>{l.name}</b>
                      <span className="muted small">{l.members} of 6 players{l.mine ? ' · yours' : ''}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          </section>
          <div className="stack">
            <form className="panel panel-pad form-card" onSubmit={create}>
              <b>Make a league</b>
              <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} required placeholder="League name, e.g. Sunday Paddock" aria-label="League name" />
              <button className="btn primary" type="submit" disabled={busy || !name.trim()}>Create</button>
            </form>
            <form className="panel panel-pad form-card" onSubmit={(e) => { e.preventDefault(); navigate(`/join/${code.trim().toUpperCase()}`) }}>
              <b>Join with a code</b>
              <input value={code} onChange={(e) => setCode(e.target.value)} maxLength={12} required placeholder="8-letter code" aria-label="Invite code" className="mono" />
              <button className="btn" type="submit" disabled={code.trim().length < 4}>Join</button>
            </form>
            {error && <p className="error-box small">{error}</p>}
          </div>
        </div>
      )}
    </div>
  )
}

/** /join/:code: what the invite is, then join (signing in first if needed). */
export function JoinPage() {
  const { code = '' } = useParams()
  const auth = useAuth()
  const navigate = useNavigate()
  const invite = useAsync(() => game.invite(code), [code])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const i = invite.data

  const join = async () => {
    if (!auth.token) return
    setBusy(true)
    try {
      const joined = await game.join(code, auth.token)
      navigate(`/league/${joined.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  return (
    <div className="page narrow">
      {invite.loading && <LightsOut height={240} />}
      {invite.error && <p className="error-box">{invite.error.message}</p>}
      {i && (
        <div className="panel panel-pad invite-card">
          <span className="kicker"><b>League invite</b> · {i.season_year}</span>
          <h1 className="h1">{i.name}</h1>
          <p className="muted"><b>{i.owner}</b> invited you to pick F1 podiums against them: {i.members} of {i.max_members} players so far.</p>
          {i.members >= i.max_members ? <p className="notice">This league is full.</p> : auth.token ? (
            <button type="button" className="btn primary big-btn" onClick={join} disabled={busy}>{busy ? 'Joining…' : 'Join the league'}</button>
          ) : auth.ready ? <SignInPanel title="Sign in to join">You come back here after signing in.</SignInPanel> : null}
          {error && <p className="error-box small">{error}</p>}
        </div>
      )}
    </div>
  )
}

/** /league/:id: the table (with the AI) and one race side by side. */
export function LeaguePage() {
  const { id = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const raceId = params.get('race') ? Number(params.get('race')) : null
  const auth = useAuth()
  const league = useAsync(
    () => (auth.token ? game.league(Number(id), raceId, auth.token) : Promise.resolve(null)),
    [id, raceId, auth.token],
  )
  const l = league.data

  return (
    <div className="page">
      {!auth.ready && <LightsOut height={240} />}
      {auth.ready && !auth.token && <SignInPanel title="Sign in to see this league" />}
      {league.loading && auth.token && <LightsOut height={240} />}
      {league.error && <p className="error-box">{league.error.message}</p>}
      {l && (
        <>
          <div className="page-title">
            <div>
              <span className="kicker"><b>League</b> · {l.season} · {l.table.length} of {l.max_members}</span>
              <h1>{l.name}</h1>
            </div>
            <InviteButton league={l} />
          </div>
          {params.get('new') && <p className="notice">League made. Send the invite link to up to five friends: they join with one tap.</p>}
          <div className="grid-main">
            <div className="stack">
              <LeagueTable league={l} />
              {l.race && <LeagueRace league={l} onRace={(r) => setParams({ race: String(r) })} />}
            </div>
            <div className="stack">
              <LeagueCard league={l} />
              <LeaveButton league={l} />
            </div>
          </div>
        </>
      )}
    </div>
  )
}

function InviteButton({ league }: { league: League }) {
  const [note, setNote] = useState('')
  const url = inviteUrl(window.location.origin, league.invite_code)
  const full = league.table.length >= league.max_members
  return (
    <span className="invite-btn">
      <button type="button" className="btn primary" disabled={full}
              onClick={async () => {
                const how = await shareLink(url, `Join my F1 prediction league "${league.name}" on Apex21:`)
                setNote(how === 'copied' ? 'Link copied' : '')
              }}>
        {full ? 'League full' : 'Invite friends'}
      </button>
      <small className="muted mono">code {league.invite_code}{note ? ` · ${note}` : ''}</small>
    </span>
  )
}

function LeagueTable({ league }: { league: League }) {
  const pos = places(league.table.map((t) => t.points))
  return (
    <section className="panel">
      <div className="panel-head"><h3>Table</h3><span className="aside">season points</span></div>
      <div className="table-wrap">
        <table className="timing league-table">
          <thead>
            <tr><th className="c">Pos</th><th>Player</th><th className="r">Points</th><th className="r">Races</th><th className="r">Winners</th><th className="r" title="Podium points: what the AI is compared on">Podium pts</th><th>Badges</th></tr>
          </thead>
          <tbody>
            {league.table.map((t, i) => (
              <tr key={t.user_id} className={t.you ? 'you' : ''}>
                <td className="pos-cell c">{pos[i]}</td>
                <td><b>{t.name}</b>{t.you && <span className="you-tag">you</span>}</td>
                <td className="r num"><b>{t.points}</b></td>
                <td className="r num">{t.races}</td>
                <td className="r num">{t.winners_called}</td>
                <td className={`r num ${league.ai.races ? (t.podium_points > league.ai.podium_points ? 'beat' : '') : ''}`}>{t.podium_points}</td>
                <td className="badge-glyphs">{t.badges.map((b) => <span key={b} title={BADGES[b]?.title}>{BADGES[b]?.glyph}</span>)}</td>
              </tr>
            ))}
            <tr className="ai-row">
              <td className="pos-cell c">AI</td>
              <td><b>Apex21 model</b></td>
              <td className="r num muted">—</td>
              <td className="r num">{league.ai.races}</td>
              <td className="r num muted">—</td>
              <td className="r num"><b>{league.ai.podium_points}</b></td>
              <td className="muted small">podium picks only</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div className="panel-foot">The AI plays the races any member picked. Beat its podium points to get the badge.</div>
    </section>
  )
}

function LeagueRace({ league, onRace }: { league: League; onRace: (raceId: number) => void }) {
  const race = league.race!
  const drivers = useMemo(() => driverIndex([], race.names), [race.names])
  return (
    <section className="panel">
      <div className="panel-head">
        <h3>Race by race</h3>
        <select className="select" value={race.race_id} onChange={(e) => onRace(Number(e.target.value))} aria-label="Race">
          {league.races.map((r) => <option key={r.race_id} value={r.race_id}>R{r.round} {r.track}</option>)}
        </select>
      </div>
      <div className="panel-body">
        {race.result && (
          <div className="league-result"><span className="label">Result</span>
            <PodiumLine pick={{ p1: race.result.podium[0], p2: race.result.podium[1], p3: race.result.podium[2], pole: null, safety_car: null, joker: false }} drivers={drivers} />
          </div>
        )}
        {!race.locked && <p className="muted small">Picks show here once qualifying starts; until then you only see who has picked.</p>}
        <ul className="side-by-side">
          {race.players.map((p) => (
            <li key={p.user_id} className={p.you ? 'you' : ''}>
              <b>{p.name}</b>
              {p.pick ? <PodiumLine pick={p.pick} drivers={drivers} /> : <span className="muted small">{p.picked ? 'Picked ✓ (hidden until qualifying)' : 'No pick yet'}</span>}
              {p.pick?.joker && <span className="joker-tag">×2</span>}
              <span className="mono pts">{p.score ? p.score.total : ''}</span>
            </li>
          ))}
          {race.ai && (
            <li className="ai-row">
              <b>Apex21 AI</b>
              <PodiumLine pick={race.ai.pick} drivers={drivers} />
              <span className="mono pts">{race.ai.score ? race.ai.score.podium_points : ''}</span>
            </li>
          )}
        </ul>
        {race.result?.pole != null && <p className="muted small">Pole: <DriverTag id={race.result.pole} drivers={drivers} /> · Safety Car: {race.result.safety_car == null ? '—' : race.result.safety_car ? 'yes' : 'no'}</p>}
      </div>
    </section>
  )
}

function LeagueCard({ league }: { league: League }) {
  const ref = useRef<HTMLDivElement>(null)
  const pos = places(league.table.map((t) => t.points))
  return (
    <section className="panel">
      <div className="panel-head"><h3>Standings card</h3></div>
      <div className="panel-body">
        <div className="share-card league-card" ref={ref}>
          <CardHead kicker={`League · ${league.season}`} title={league.name} />
          <ol className="card-table">
            {league.table.map((t, i) => (
              <li key={t.user_id}><em>{pos[i]}</em><b>{t.name}</b><span>{t.points}</span></li>
            ))}
            <li className="ai"><em>AI</em><b>Apex21 model</b><span>{league.ai.podium_points} podium</span></li>
          </ol>
          <CardFoot />
        </div>
        <div className="card-actions">
          <ShareButton target={ref} fileName={`apex21-league-${league.name}`} text={`The ${league.name} table on Apex21.`} label="Share table" />
        </div>
      </div>
    </section>
  )
}

function LeaveButton({ league }: { league: League }) {
  const auth = useAuth()
  const navigate = useNavigate()
  const [sure, setSure] = useState(false)
  return (
    <div className="leave">
      {!sure ? (
        <button type="button" className="btn ghost" onClick={() => setSure(true)}>Leave league</button>
      ) : (
        <span className="confirm">
          <span className="small">{league.owner ? 'You own it: it passes to the next player.' : 'Your picks stay yours.'} Leave?</span>
          <button type="button" className="btn" onClick={async () => {
            if (!auth.token) return
            await game.leave(league.id, auth.token)
            navigate('/leagues')
          }}>Yes, leave</button>
          <button type="button" className="btn ghost" onClick={() => setSure(false)}>No</button>
        </span>
      )}
    </div>
  )
}
