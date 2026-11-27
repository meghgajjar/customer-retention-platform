import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'

import { apiFetch, SESSION_EXPIRED_EVENT } from '../apiClient'

type User = {
  user_id: string
  username: string
  role: 'analyst' | 'viewer'
}

type Props = {
  children: (user: User) => ReactNode
}

export default function AuthGate({ children }: Props) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()

    async function checkSession() {
      try {
        const response = await apiFetch('/api/v1/auth/me', {
          signal: controller.signal,
        })

        if (response.status === 401) {
          if (!controller.signal.aborted) setUser(null)
          return
        }

        if (!response.ok) {
          throw new Error('Unable to check your session. Check the API server.')
        }

        const body = await response.json()
        if (!controller.signal.aborted) setUser(body.user)
      } catch (caught) {
        if (!controller.signal.aborted) {
          setLoadError(
            caught instanceof Error ? caught.message : 'Connection failed.',
          )
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }

    void checkSession()
    return () => controller.abort()
  }, [retry])

  useEffect(() => {
    function sessionExpired() {
      setUser(null)
      setPassword('')
      setError('')
      setNotice('Your session ended. Please sign in again.')
    }

    window.addEventListener(SESSION_EXPIRED_EVENT, sessionExpired)
    return () => {
      window.removeEventListener(SESSION_EXPIRED_EVENT, sessionExpired)
    }
  }, [])

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    setNotice('')

    try {
      const response = await apiFetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      })
      const body = await response.json()

      if (!response.ok) {
        throw new Error(
          typeof body.detail === 'string'
            ? body.detail
            : `Sign-in failed (HTTP ${response.status}).`,
        )
      }

      setPassword('')
      setUser(body.user)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to sign in.')
    } finally {
      setBusy(false)
    }
  }

  async function signOut() {
    if (busy) return
    setBusy(true)
    setError('')

    try {
      const response = await apiFetch('/api/v1/auth/logout', {
        method: 'POST',
      })

      if (!response.ok && response.status !== 401) {
        throw new Error('Sign-out failed. Please try again.')
      }

      setUser(null)
      setPassword('')
      setNotice('You have signed out.')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to sign out.')
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return <main className="shell"><p role="status">Checking your session…</p></main>
  }

  if (loadError) {
    return (
      <main className="shell">
        <div className="form-error" role="alert">{loadError}</div>
        <button
          type="button"
          onClick={() => {
            setLoadError('')
            setLoading(true)
            setRetry((value) => value + 1)
          }}
        >
          Retry connection
        </button>
      </main>
    )
  }

  if (user) {
    return (
      <>
        <div className="auth-bar">
          <span>
            Signed in as <strong>{user.username}</strong> · {user.role}
          </span>
          <button type="button" disabled={busy} onClick={() => void signOut()}>
            {busy ? 'Signing out…' : 'Sign out'}
          </button>
        </div>
        {error && <p className="form-error" role="alert">{error}</p>}
        {user.role === 'viewer' && (
          <p className="auth-viewer-notice">
            Read-only account: you can view and download results.
            Creating predictions and changing cases require an analyst account.
          </p>
        )}
        {children(user)}
      </>
    )
  }

  return (
    <main className="auth-shell">
      <section className="panel auth-card" aria-labelledby="login-title">
        <p className="eyebrow">CUSTOMER RETENTION</p>
        <h1 id="login-title">Sign in</h1>
        <p className="subtitle">Access customer predictions and follow-up cases.</p>

        {notice && <p role="status">{notice}</p>}
        {error && <p className="form-error" role="alert">{error}</p>}

        <form onSubmit={(event) => void signIn(event)}>
          <fieldset disabled={busy}>
            <label>
              Username
              <input
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                minLength={3}
                maxLength={50}
                required
              />
            </label>
            <label>
              Password
              <input
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="current-password"
                maxLength={128}
                required
              />
            </label>
            <button className="primary" type="submit">
              {busy ? 'Signing in…' : 'Sign in'}
            </button>
          </fieldset>
        </form>
      </section>
    </main>
  )
}
