import { useState, type ReactNode, type RefObject } from 'react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth'
import { BADGES } from '../gameLogic'
import type { LineupDriver, Pick, Score } from '../game'
import { driverCode } from '../names'
import { shareCard } from '../share'
import { glowColour, normaliseHex } from '../theme/color'

export const teamColour = (hex: string | null | undefined) => glowColour(normaliseHex(hex, '#888888'))

export type DriverInfo = Partial<LineupDriver> & { name: string }
export type Drivers = Map<number, DriverInfo>

/** Sign in with Google or an emailed link. Comes back to this page afterwards. */
export function SignInPanel({ title = 'Sign in to play', children }: { title?: string; children?: ReactNode }) {
  const auth = useAuth()
  const [email, setEmail] = useState('')
  const [state, setState] = useState<'idle' | 'sending' | 'sent' | 'error'>('idle')
  const [error, setError] = useState('')

  if (!auth.enabled) {
    return (
      <div className="panel panel-pad signin">
        <b className="signin-title">{title}</b>
        <p className="muted small">Sign-in is not set up on this copy of the site yet (VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY, see DEPLOY.md).</p>
      </div>
    )
  }

  const send = async (e: React.FormEvent) => {
    e.preventDefault()
    setState('sending')
    try {
      await auth.sendLink(email.trim())
      setState('sent')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setState('error')
    }
  }

  return (
    <div className="panel panel-pad signin">
      <b className="signin-title">{title}</b>
      {children && <p className="muted small">{children}</p>}
      <button type="button" className="btn google-btn" onClick={() => auth.signInWithGoogle().catch((err) => { setError(String(err.message ?? err)); setState('error') })}>
        <svg viewBox="0 0 24 24" aria-hidden="true" width="16" height="16"><path fill="#fff" d="M21.6 12.2c0-.7-.1-1.4-.2-2H12v3.8h5.4a4.6 4.6 0 0 1-2 3v2.5h3.2c1.9-1.7 3-4.3 3-7.3z" /><path fill="#fff" opacity=".8" d="M12 22c2.7 0 5-.9 6.6-2.5l-3.2-2.5c-.9.6-2 1-3.4 1-2.6 0-4.8-1.8-5.6-4.1H3.1v2.6A10 10 0 0 0 12 22z" /><path fill="#fff" opacity=".6" d="M6.4 13.9a6 6 0 0 1 0-3.8V7.5H3.1a10 10 0 0 0 0 9z" /><path fill="#fff" opacity=".9" d="M12 6c1.5 0 2.8.5 3.8 1.5l2.9-2.9A10 10 0 0 0 3.1 7.5l3.3 2.6C7.2 7.8 9.4 6 12 6z" /></svg>
        Continue with Google
      </button>
      <div className="signin-or"><span>or get a sign-in link by email</span></div>
      {state === 'sent' ? (
        <p className="notice">Check your inbox: we sent a sign-in link to <b>{email}</b>. Open it on this device.</p>
      ) : (
        <form className="signin-email" onSubmit={send}>
          <input type="email" required placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)}
                 aria-label="Email address" autoComplete="email" />
          <button type="submit" className="btn" disabled={state === 'sending'}>{state === 'sending' ? 'Sending…' : 'Email me a link'}</button>
        </form>
      )}
      {state === 'error' && <p className="error-box small">{error}</p>}
      <p className="muted small">No password. We keep your account id, the name your friends see and your picks: <Link to="/privacy">privacy</Link>.</p>
    </div>
  )
}

/** A driver as on the timing screen: team stripe, three-letter code, surname. */
export function DriverTag({ id, drivers, big = false, muted = false }: {
  id: number | null | undefined
  drivers: Drivers
  big?: boolean
  muted?: boolean
}) {
  if (id == null) return <span className="dtag empty">—</span>
  const d = drivers.get(id)
  const name = d?.name ?? `#${id}`
  return (
    <span className={`dtag ${big ? 'big' : ''} ${muted ? 'muted' : ''}`} title={d?.team ? `${name}, ${d.team}` : name}>
      <i style={{ background: teamColour(d?.color_hex) }} />
      <b>{driverCode(name)}</b>
      {big && <span>{name.split(' ').slice(-1)[0]}</span>}
    </span>
  )
}

export function driverIndex(list: DriverInfo[] | undefined, names: Record<string, string> = {}): Drivers {
  const out: Drivers = new Map()
  for (const [id, name] of Object.entries(names)) out.set(Number(id), { name })
  for (const d of list ?? []) if (d.driver_id != null) out.set(d.driver_id, d)
  return out
}

export function PodiumLine({ pick, drivers }: { pick: Pick; drivers: Drivers }) {
  return (
    <span className="podium-line">
      {[pick.p1, pick.p2, pick.p3].map((id, i) => (
        <span key={i}><em>P{i + 1}</em><DriverTag id={id} drivers={drivers} /></span>
      ))}
    </span>
  )
}

/** Where a race's points came from. */
export function ScoreBreakdown({ score }: { score: Score }) {
  const rows: [string, string, boolean][] = [
    [`Right place ×${score.exact}`, `${score.exact * 10}`, score.exact > 0],
    [`On the podium ×${score.on_podium}`, `${score.on_podium * 5}`, score.on_podium > 0],
    ['Perfect podium', '+10', score.perfect],
    [`Bold call${score.bold_calls.length > 1 ? 's' : ''} ×${score.bold_calls.length}`, `+${score.bold_calls.length * 3}`, score.bold_calls.length > 0],
    ['Pole sitter', score.pole_right ? '+5' : score.pole_right === false ? '0' : '—', score.pole_right === true],
    ['Safety Car call', score.safety_car_right ? '+3' : score.safety_car_right === false ? '0' : '—', score.safety_car_right === true],
  ]
  return (
    <div className="score-box">
      <ul className="score-rows">
        {rows.map(([k, v, on]) => <li key={k} className={on ? 'on' : ''}><span>{k}</span><b className="mono">{v}</b></li>)}
        {score.joker && <li className="on joker"><span>Joker: race doubled</span><b className="mono">×2</b></li>}
      </ul>
      <div className="score-total"><span>Points</span><b>{score.total}</b></div>
    </div>
  )
}

export function Badges({ earned, all = false }: { earned: string[]; all?: boolean }) {
  const keys = all ? Object.keys(BADGES) : earned
  if (!keys.length) return <p className="muted small">No badges yet: they come with your first scored race.</p>
  return (
    <ul className="badge-grid">
      {keys.map((k) => {
        const b = BADGES[k]
        if (!b) return null
        const on = earned.includes(k)
        return (
          <li key={k} className={on ? 'on' : ''} title={b.text}>
            <span className="glyph">{b.glyph}</span>
            <b>{b.title}</b>
            <small>{b.text}</small>
          </li>
        )
      })}
    </ul>
  )
}

/** Share or download the card in `target` as an image. */
export function ShareButton({ target, fileName, text, label = 'Share card' }: {
  target: RefObject<HTMLElement | null>
  fileName: string
  text: string
  label?: string
}) {
  const [state, setState] = useState<'idle' | 'busy' | 'done' | 'error'>('idle')
  const [note, setNote] = useState('')
  const go = async () => {
    if (!target.current) return
    setState('busy')
    try {
      const outcome = await shareCard(target.current, fileName, text)
      setNote(outcome === 'downloaded' ? 'Saved as an image: post it anywhere' : outcome === 'shared' ? 'Shared' : '')
      setState('done')
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err))
      setState('error')
    }
  }
  return (
    <span className="share-btn">
      <button type="button" className="btn primary" onClick={go} disabled={state === 'busy'}>
        <svg viewBox="0 0 24 24" aria-hidden="true" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2"><path d="M12 3v13M7 8l5-5 5 5M5 14v6h14v-6" /></svg>
        {state === 'busy' ? 'Making image…' : label}
      </button>
      {note && <small className={state === 'error' ? 'err' : 'muted'}>{note}</small>}
    </span>
  )
}
