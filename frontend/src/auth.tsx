/**
 * Sign-in for the prediction game: Supabase Auth with Google or a link sent by email. The site
 * keeps the session in this browser (Supabase's own storage) and sends its token to our API;
 * the API checks it and never sees a password. Without VITE_SUPABASE_URL and
 * VITE_SUPABASE_ANON_KEY the site works as before and the game pages say sign-in is not set up.
 */

import { createClient, type Session, type SupabaseClient } from '@supabase/supabase-js'
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

const URL_ = import.meta.env.VITE_SUPABASE_URL as string | undefined
const KEY = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined

const supabase: SupabaseClient | null = URL_ && KEY
  ? createClient(URL_, KEY, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true } })
  : null

export interface Auth {
  /** Sign-in is configured for this site. */
  enabled: boolean
  /** The stored session has been read (false only for a moment on page load). */
  ready: boolean
  session: Session | null
  token: string | null
  email: string | null
  name: string | null
  signInWithGoogle: () => Promise<void>
  sendLink: (email: string) => Promise<void>
  signOut: () => Promise<void>
}

const AuthContext = createContext<Auth | null>(null)

/** Back to the page the player was on after Google or the email link. */
const here = () => window.location.href.split('#')[0]

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [ready, setReady] = useState(!supabase)

  useEffect(() => {
    if (!supabase) return
    let live = true
    supabase.auth.getSession().then(({ data }) => {
      if (!live) return
      setSession(data.session)
      setReady(true)
    })
    const { data } = supabase.auth.onAuthStateChange((_event, next) => {
      setSession(next)
      setReady(true)
    })
    return () => {
      live = false
      data.subscription.unsubscribe()
    }
  }, [])

  const value = useMemo<Auth>(() => {
    const meta = (session?.user.user_metadata ?? {}) as Record<string, unknown>
    const name = [meta.full_name, meta.name].find((v): v is string => typeof v === 'string' && v.trim() !== '') ?? null
    return {
      enabled: !!supabase,
      ready,
      session,
      token: session?.access_token ?? null,
      email: session?.user.email ?? null,
      name,
      signInWithGoogle: async () => {
        if (!supabase) throw new Error('Sign-in is not set up on this site yet')
        const { error } = await supabase.auth.signInWithOAuth({ provider: 'google', options: { redirectTo: here() } })
        if (error) throw error
      },
      sendLink: async (email: string) => {
        if (!supabase) throw new Error('Sign-in is not set up on this site yet')
        const { error } = await supabase.auth.signInWithOtp({ email, options: { emailRedirectTo: here() } })
        if (error) throw error
      },
      signOut: async () => {
        if (supabase) await supabase.auth.signOut()
        setSession(null)
      },
    }
  }, [session, ready])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth outside AuthProvider')
  return auth
}
