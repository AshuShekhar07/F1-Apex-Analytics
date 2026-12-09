import { useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { useAuth } from '../auth'
import { Badges, PodiumLine, ShareButton, SignInPanel, driverIndex } from '../components/GameBits'
import { Empty } from '../components/Empty'
import { LightsOut } from '../components/LightsOut'
import { game, gameSeason } from '../game'
import { BADGES, shareText } from '../gameLogic'
import { useAsync } from '../hooks'
import { CardFoot, CardHead } from './PlayPage'

/** /me: the player's season, name, badges, leagues and account. */
export function MePage() {
  const auth = useAuth()
  const season = gameSeason()
  const [version, setVersion] = useState(0)
  const me = useAsync(() => (auth.token ? game.me(season, auth.token) : Promise.resolve(null)), [auth.token, season, version])
  const m = me.data
  // drivers' names for the picks: the latest race page's line-up is enough for codes
  const lineup = useAsync(async () => {
    const id = m?.races[m.races.length - 1]?.race_id ?? m?.waiting[0]?.race_id
    return id ? (await game.race(id, null)).lineup : []
  }, [m?.races.length, m?.waiting.length])
  const drivers = useMemo(() => driverIndex(lineup.data ?? []), [lineup.data])

  return (
    <div className="page">
      <div className="page-title">
        <div>
          <span className="kicker"><b>Prediction game</b> · {season}</span>
          <h1>{m ? m.player.display_name : 'Your season'}</h1>
        </div>
        {m && <Link to={`/wrapped/${season}`} className="btn primary">Season Wrapped</Link>}
      </div>

      {!auth.ready && <LightsOut height={240} />}
      {auth.ready && !auth.token && <SignInPanel title="Sign in to play">Pick each race's podium, start a league with friends, and get your Season Wrapped.</SignInPanel>}
      {me.loading && auth.token && <LightsOut height={240} />}
      {me.error && <p className="error-box">{me.error.message}</p>}
      {m && (
        <div className="grid-main">
          <div className="stack">
            <div className="stat-grid four">
              <div><div className="v">{m.points}</div><div className="k">points</div></div>
              <div><div className="v">{m.races.length}</div><div className="k">races scored</div></div>
              <div><div className="v">{m.races.filter((r) => r.score.winner_right).length}</div><div className="k">winners called</div></div>
              <div><div className="v">{m.jokers_left}</div><div className="k">joker left</div></div>
            </div>
            <section className="panel">
              <div className="panel-head"><h3>Races</h3><Link to="/play" className="aside">make a pick →</Link></div>
              <div className="panel-body">
                {m.races.length === 0 && m.waiting.length === 0 && <Empty title="No picks yet">Your races show here once you pick one.</Empty>}
                <ul className="my-races">
                  {m.waiting.map((w) => (
                    <li key={w.race_id}><Link to={`/play/${w.race_id}`}>R{w.round} {w.track}</Link><PodiumLine pick={w.pick} drivers={drivers} /><span className="muted small">waiting for the result</span></li>
                  ))}
                  {[...m.races].reverse().map((r) => (
                    <li key={r.race_id}>
                      <Link to={`/play/${r.race_id}`}>R{r.round} {r.track}</Link>
                      <PodiumLine pick={r.pick} drivers={drivers} />
                      <span className="pts"><b>{r.score.total}</b>{r.ai_podium_points != null && <small className="muted"> · AI {r.ai_podium_points}</small>}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </section>
            <section className="panel">
              <div className="panel-head"><h3>Badges</h3><span className="aside">{m.badges.length} of {Object.keys(BADGES).length}</span></div>
              <div className="panel-body"><Badges earned={m.badges} all /></div>
            </section>
          </div>
          <div className="stack">
            <section className="panel">
              <div className="panel-head"><h3>Leagues</h3><Link to="/leagues" className="aside">all →</Link></div>
              <div className="panel-body">
                {m.leagues.length === 0 ? <p className="muted small">None yet. <Link to="/leagues">Make one</Link> and invite five friends.</p> : (
                  <ul className="league-list">
                    {m.leagues.map((l) => <li key={l.id}><Link to={`/league/${l.id}`}><b>{l.name}</b><span className="muted small">{l.members} of 6</span></Link></li>)}
                  </ul>
                )}
              </div>
            </section>
            <NameForm current={m.player.display_name} onSaved={() => setVersion((v) => v + 1)} />
            <AccountBox />
          </div>
        </div>
      )}
    </div>
  )
}

function NameForm({ current, onSaved }: { current: string; onSaved: () => void }) {
  const auth = useAuth()
  const [name, setName] = useState(current)
  const [state, setState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  return (
    <form className="panel panel-pad form-card" onSubmit={async (e) => {
      e.preventDefault()
      if (!auth.token) return
      setState('saving')
      try {
        await game.rename(name, auth.token)
        setState('saved')
        onSaved()
      } catch {
        setState('error')
      }
    }}>
      <b>The name your friends see</b>
      <input value={name} maxLength={40} required onChange={(e) => { setName(e.target.value); setState('idle') }} aria-label="Display name" />
      <button type="submit" className="btn" disabled={state === 'saving' || !name.trim() || name.trim() === current}>
        {state === 'saved' ? 'Saved ✓' : 'Save name'}
      </button>
      {state === 'error' && <p className="error-box small">Could not save the name.</p>}
    </form>
  )
}

function AccountBox() {
  const auth = useAuth()
  const navigate = useNavigate()
  const [typed, setTyped] = useState('')
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  return (
    <section className="panel panel-pad account-box">
      <b>Account</b>
      <p className="muted small">Signed in{auth.email ? ` as ${auth.email}` : ''}. <Link to="/privacy">What we keep</Link></p>
      <div className="row-btns">
        <button type="button" className="btn" onClick={() => auth.signOut()}>Sign out</button>
        <button type="button" className="btn ghost danger" onClick={() => setOpen(!open)}>Delete my account</button>
      </div>
      {open && (
        <form className="delete-form" onSubmit={async (e) => {
          e.preventDefault()
          if (!auth.token || typed !== 'DELETE') return
          try {
            await game.deleteMe(auth.token)
            await auth.signOut()
            navigate('/')
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err))
          }
        }}>
          <p className="small">This deletes your picks, points and badges, and takes you out of your leagues (a league you own passes to the next player). It cannot be undone. Type <b>DELETE</b> to confirm.</p>
          <input value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Type DELETE to confirm" className="mono" />
          <button type="submit" className="btn danger" disabled={typed !== 'DELETE'}>Delete everything</button>
          {error && <p className="error-box small">{error}</p>}
        </form>
      )}
    </section>
  )
}

/** /wrapped/:season: the season in numbers, as a story card to share. */
export function WrappedPage() {
  const { season: param } = useParams()
  const season = Number(param) || gameSeason()
  const auth = useAuth()
  const w = useAsync(() => (auth.token ? game.wrapped(season, auth.token) : Promise.resolve(null)), [auth.token, season])
  const ref = useRef<HTMLDivElement>(null)
  const d = w.data

  return (
    <div className="page">
      <div className="page-title">
        <div>
          <span className="kicker"><b>Season Wrapped</b> · {season}</span>
          <h1>Your {season} in picks</h1>
        </div>
        <Link to="/me" className="btn">Your season</Link>
      </div>
      {!auth.ready && <LightsOut height={240} />}
      {auth.ready && !auth.token && <SignInPanel title="Sign in to see your Wrapped" />}
      {w.loading && auth.token && <LightsOut height={320} />}
      {w.error && <p className="error-box">{w.error.message}</p>}
      {d && d.races === 0 && <Empty panel icon="flag" title="Nothing to wrap yet">Your Wrapped fills in as your picks are scored. <Link to="/play">Make a pick</Link>.</Empty>}
      {d && d.races > 0 && (
        <div className="wrapped-layout">
          <div className="share-card story" ref={ref}>
            <CardHead kicker={`Season Wrapped · ${season}`} title={d.player} />
            <div className="story-big"><b>{d.points}</b><span>points from {d.races} race{d.races === 1 ? '' : 's'}</span></div>
            <ul className="story-stats">
              <li><b>{d.winners_called}</b><span>winners called</span></li>
              <li><b>{d.podium_drivers_right}/{d.podium_drivers_picked}</b><span>podium drivers right</span></li>
              <li><b>{d.perfect_podiums}</b><span>perfect podiums</span></li>
              <li><b>{d.bold_calls}</b><span>bold calls</span></li>
            </ul>
            {d.favourite_driver && <p className="story-line">Your driver: <b>{d.favourite_driver.name ?? `#${d.favourite_driver.driver_id}`}</b>, on {d.favourite_driver.picked} of your podiums</p>}
            {d.best_race && <p className="story-line">Best race: <b>{d.best_race.track}</b>, {d.best_race.points} points</p>}
            {d.vs_ai && d.vs_ai.races > 0 && (
              <p className="story-line vs">
                vs the AI: <b>{d.vs_ai.won}</b> won, {d.vs_ai.drawn} level, {d.vs_ai.races - d.vs_ai.won - d.vs_ai.drawn} lost ·
                podium points <b>{d.vs_ai.you}</b> to {d.vs_ai.ai}
              </p>
            )}
            {!!d.badges?.length && <p className="story-badges">{d.badges.map((b) => <span key={b} title={BADGES[b]?.title}>{BADGES[b]?.glyph}</span>)}</p>}
            <CardFoot />
          </div>
          <div className="stack">
            <ShareButton target={ref} fileName={`apex21-wrapped-${season}`} text={shareText('wrapped', { season, points: d.points })} label="Share my Wrapped" />
            <p className="muted small">On a phone this opens the share sheet (WhatsApp, Instagram stories…); on a computer it saves the image.</p>
            {d.worst_race && d.races > 1 && <p className="muted small">Worst race, for honesty: {d.worst_race.track} ({d.worst_race.points} points).</p>}
            <Badges earned={d.badges ?? []} />
          </div>
        </div>
      )}
    </div>
  )
}

/** /privacy: what the game keeps, who sees it, and how to delete it. */
export function PrivacyPage() {
  return (
    <div className="page narrow prose">
      <div className="page-title"><div><span className="kicker"><b>Apex21</b></span><h1>Privacy</h1></div></div>
      <h2>Without signing in</h2>
      <p>The site needs no account. The <Link to="/predict">browser predictions</Link> are saved in your browser only. Nothing is sold or shared, and there is no advertising or tracking.</p>
      <h2>The prediction game</h2>
      <p>To play with friends you sign in with Google or with a link sent to your email. Sign-in is run by Supabase (supabase.com), which keeps your email address (and, with Google, your name) so it can sign you in. We never see or store a password.</p>
      <p>Our database keeps: your account id, the name your friends see (you can change it), your picks for each race, the leagues you are in, and when you last played. Points and badges are worked out from your picks and the race results.</p>
      <h2>Who sees what</h2>
      <ul>
        <li>Members of your leagues see your name, points and badges, and your picks for a race once qualifying has started (never before).</li>
        <li>Everyone sees "what everyone picked" for a race after qualifying starts: shares per driver, with no names.</li>
        <li>An invite link shows the league's name, the owner's name and how many have joined.</li>
        <li>Share cards are made in your browser and go only where you send them.</li>
      </ul>
      <p>Your sign-in is kept in your browser's storage so you stay signed in; signing out removes it.</p>
      <h2>Deleting your account</h2>
      <p>On <Link to="/me">your page</Link>, "Delete my account" removes your picks, your name and your league places straight away (a league you own passes to the next player) and, where the site is set up for it, your sign-in at Supabase too.</p>
      <p className="muted small">Apex21 is an independent fan project, not affiliated with Formula 1, the FIA or any team. The game is free and has no prizes.</p>
    </div>
  )
}
