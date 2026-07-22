import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import './App.css'
import Campaign from './Campaign'
import { api, ApiError, type Settings, type TestNumber, type User } from './api'

function LoginForm({ onLoggedIn }: { onLoggedIn: (user: User) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const user = await api.login(username, password)
      onLoggedIn(user)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Login failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="login-form" onSubmit={submit}>
      <h1>Bale Message Sender</h1>
      <label>
        Username
        <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
      </label>
      <label>
        Password
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
      </label>
      {error && <p className="error">{error}</p>}
      <button type="submit" disabled={busy}>
        {busy ? 'Signing in…' : 'Sign in'}
      </button>
    </form>
  )
}

function SettingsPanel() {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [apiKey, setApiKey] = useState('')
  const [status, setStatus] = useState<string | null>(null)

  const load = () => api.getSettings().then(setSettings)
  useEffect(() => {
    load()
  }, [])

  if (!settings) return <p>Loading settings…</p>

  const save = async (patch: Partial<Settings> & { api_key?: string }) => {
    setStatus(null)
    const updated = await api.updateSettings(patch)
    setSettings(updated)
    setApiKey('')
    setStatus('Saved.')
  }

  return (
    <section className="panel">
      <h2>Bale API settings</h2>
      <div className="field-row">
        <label>
          Bot ID
          <input
            value={settings.bot_id ?? ''}
            onChange={(e) => setSettings({ ...settings, bot_id: e.target.value })}
            onBlur={() => save({ bot_id: settings.bot_id ?? '' })}
          />
        </label>
        <label>
          API key {settings.has_api_key && <span className="badge">set</span>}
          <input
            type="password"
            placeholder={settings.has_api_key ? '••••••••' : 'not set'}
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            onBlur={() => apiKey && save({ api_key: apiKey })}
          />
        </label>
      </div>
      {status && <p className="hint">{status}</p>}
    </section>
  )
}

function TestNumbersPanel() {
  const [numbers, setNumbers] = useState<TestNumber[]>([])
  const [phone, setPhone] = useState('')
  const [error, setError] = useState<string | null>(null)

  const load = () => api.listTestNumbers().then(setNumbers)
  useEffect(() => {
    load()
  }, [])

  const add = async (event: FormEvent) => {
    event.preventDefault()
    setError(null)
    try {
      await api.addTestNumber(phone)
      setPhone('')
      load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not add number')
    }
  }

  const remove = async (id: number) => {
    await api.deleteTestNumber(id)
    load()
  }

  return (
    <section className="panel">
      <h2>Test numbers</h2>
      <p className="hint">Every real send goes to these numbers first, as a sanity check.</p>
      <ul>
        {numbers.map((n) => (
          <li key={n.id}>
            {n.phone} <button onClick={() => remove(n.id)}>remove</button>
          </li>
        ))}
        {numbers.length === 0 && <li className="hint">No test numbers yet.</li>}
      </ul>
      <form onSubmit={add} className="field-row">
        <input
          placeholder="09123456789"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
        />
        <button type="submit">Add</button>
      </form>
      {error && <p className="error">{error}</p>}
    </section>
  )
}

function Dashboard({ user, onLoggedOut }: { user: User; onLoggedOut: () => void }) {
  const logout = async () => {
    await api.logout()
    onLoggedOut()
  }

  return (
    <div className="dashboard">
      <header>
        <h1>Bale Message Sender</h1>
        <span>
          {user.username} · <button onClick={logout}>Sign out</button>
        </span>
      </header>
      <Campaign />
      <details>
        <summary>Bale API settings &amp; test numbers</summary>
        <SettingsPanel />
        <TestNumbersPanel />
      </details>
    </div>
  )
}

export default function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined)

  useEffect(() => {
    api
      .me()
      .then(setUser)
      .catch(() => setUser(null))
  }, [])

  if (user === undefined) return <p className="hint">Loading…</p>
  if (user === null) return <LoginForm onLoggedIn={setUser} />
  return <Dashboard user={user} onLoggedOut={() => setUser(null)} />
}
