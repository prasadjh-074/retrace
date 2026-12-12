import { StrictMode, useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { api, listen, type Auth, type Network } from './api'
import { Admin, Benchmark } from './admin'
import { Field, NoticeBox, PageTitle, Panel, StationMap, stationName, useResource } from './components'
import { Alerts, PassengerClaims, ReportForm, ReportSearch } from './passenger'
import { Intake, Inventory, Verification } from './staff'
import './style.css'

const menus = {
  passenger: [['report', 'Report an item'], ['search', 'Search and compare'], ['claims', 'Claims'], ['alerts', 'Notifications'], ['network', 'Station network']],
  operator: [['inventory', 'Inventory'], ['intake', 'Register item'], ['claims', 'Claims verification'], ['network', 'Station network']],
  admin: [['overview', 'Overview'], ['inventory', 'Station inventory'], ['claims', 'Claims verification'], ['network', 'Station network'], ['experiments', 'Benchmarks']],
}
const roleNames = { passenger: 'Passenger portal', operator: 'Station operations', admin: 'Administration' }

function Brand() {
  return <div className="brand"><span className="brand-mark" aria-hidden="true"><i /><b /><em /></span><span>RETRACE</span></div>
}

function SignIn({ network, setAuth }: { network: Network | null; setAuth: (auth: Auth) => void }) {
  const [register, setRegister] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const credentials = { email: fields.get('email'), password: fields.get('password') }
    setBusy(true); setError('')
    try {
      if (register) await api('', '/auth/register', { method: 'POST', json: { ...credentials, display_name: fields.get('name') } })
      setAuth(await api<Auth>('', '/auth/login', { method: 'POST', json: credentials }))
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <main className="sign-in">
    <section className="sign-in-intro">
      <Brand />
      <div><p className="eyebrow">Metro lost property</p><h1>Find what you left behind.</h1>
        <p>Report a lost item and search across station inventories. Station staff verify claims and coordinate collection.</p></div>
      <div className="login-map"><StationMap network={network} compact /></div>
    </section>
    <section className="sign-in-form">
      <div className="auth-card">
        <h2>{register ? 'Create a passenger account' : 'Sign in'}</h2>
        <form className="stack compact" onSubmit={submit}>
          <NoticeBox message={error} kind="error" />
          {register && <Field label="Full name"><input name="name" autoComplete="name" required maxLength={80} /></Field>}
          <Field label="Email"><input name="email" type="email" autoComplete="username" required maxLength={254} /></Field>
          <Field label="Password"><input name="password" type="password" autoComplete={register ? 'new-password' : 'current-password'}
            required minLength={register ? 12 : 1} maxLength={128} /></Field>
          <button className="button primary" disabled={busy}>{busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}</button>
          <button type="button" className="button text-button" onClick={() => { setRegister(!register); setError('') }}>
            {register ? 'Back to sign in' : 'Create a passenger account'}
          </button>
        </form>
      </div>
    </section>
  </main>
}

function App() {
  const [auth, setAuth] = useState<Auth | null>(null)
  const [hash, setHash] = useState(window.location.hash.slice(1))
  const [tick, setTick] = useState(0)
  const [live, setLive] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const { data: network, error: networkError } = useResource<Network>('', '/stations')
  useEffect(() => {
    const event = () => setHash(window.location.hash.slice(1))
    window.addEventListener('hashchange', event)
    return () => window.removeEventListener('hashchange', event)
  }, [])
  useEffect(() => {
    if (!auth) return
    const controller = new AbortController()
    void listen(auth.token, controller.signal, () => setTick(current => current + 1), setLive)
    return () => { controller.abort(); setLive(false) }
  }, [auth])
  useEffect(() => {
    if (!auth) return
    const timer = setInterval(() => setTick(current => current + 1), live ? 15000 : 6000)
    return () => clearInterval(timer)
  }, [auth, live])

  if (!auth) return <SignIn network={network} setAuth={value => {
    window.location.hash = menus[value.user.role][0][0]
    setAuth(value)
  }} />
  const { token, user } = auth
  const menu = menus[user.role]
  const [target, reportId = ''] = hash.split('/')
  const page = menu.some(([key]) => key === target) || (user.role === 'admin' && target === 'intake') ? target : menu[0][0]
  const openReport = (id: string) => { window.location.hash = `search/${id}` }
  async function logout() {
    setLogoutError('')
    try {
      await api(token, '/auth/logout', { method: 'POST' })
      setAuth(null)
      window.location.hash = ''
    } catch (e) { setLogoutError((e as Error).message) }
  }

  return <div className="workspace">
    <a className="skip" href="#main-content">Skip to content</a>
    <aside className="rail">
      <Brand />
      <div className="role-name">{roleNames[user.role]}</div>
      <nav aria-label="Portal">
        {menu.map(([key, label]) => <a key={key} href={`#${key}`} aria-current={key === page ? 'page' : undefined}>
          <span aria-hidden="true" />{label}</a>)}
      </nav>
      <div className="rail-footer">Bengaluru Metro</div>
    </aside>
    <div className="workspace-body">
      <header className="topbar">
        <div className="connection"><i className={live ? 'online' : ''} aria-hidden="true" />{live ? 'Live updates' : 'Polling updates'}</div>
        <div className="account"><span><strong>{user.display_name}</strong>
          <small>{user.station_code ? stationName(network, user.station_code) : roleNames[user.role]}</small></span>
          <button className="button secondary" onClick={() => void logout()}>Sign out</button></div>
      </header>
      <main className="content" id="main-content" tabIndex={-1}>
        <NoticeBox message={logoutError || networkError} kind="error" />
        {page === 'report' && <ReportForm token={token} network={network} onReport={openReport} />}
        {page === 'search' && <ReportSearch token={token} network={network} tick={tick} reportId={reportId} chooseReport={openReport} />}
        {page === 'alerts' && <Alerts token={token} tick={tick} select={openReport} />}
        {page === 'claims' && (user.role === 'passenger' ? <PassengerClaims token={token} tick={tick} network={network} />
          : <Verification token={token} tick={tick} network={network} />)}
        {page === 'inventory' && <Inventory token={token} tick={tick} network={network} />}
        {page === 'intake' && <Intake token={token} user={user} network={network} done={() => { window.location.hash = 'inventory' }} />}
        {page === 'overview' && <Admin token={token} network={network} tick={tick} />}
        {page === 'experiments' && <Benchmark token={token} tick={tick} />}
        {page === 'network' && <><PageTitle title="Station network" description="Explore the configured station directory and travel-time estimates." />
          <Panel title="Bengaluru Metro schematic"><StationMap network={network} /></Panel></>}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
