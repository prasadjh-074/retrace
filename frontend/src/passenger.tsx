import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, upload, type Candidate, type Claim, type Matches, type Network, type Notice, type Report } from './api'
import { Badge, categories, date, Empty, Field, human, NoticeBox, PageTitle, Paged, Panel, pct,
  ProtectedImage, StationMap, stationName, Stations, useResource } from './components'

export function localMetroTime(value: FormDataEntryValue | null) {
  return value ? new Date(`${value}+05:30`).toISOString() : null
}

export function ItemFields() {
  return <div className="form-grid">
    <Field label="Category"><select name="category" defaultValue="other">
      {categories.map(category => <option key={category} value={category}>{human(category)}</option>)}
    </select></Field>
    <Field label="Brand"><input name="brand" maxLength={80} /></Field>
    <Field label="Colour"><input name="color" maxLength={80} /></Field>
    <Field label="Material"><input name="material" maxLength={80} /></Field>
    <div className="span"><Field label="Visible distinctive details">
      <input name="distinctive" maxLength={240} placeholder="For example, a red zipper pull" />
    </Field></div>
  </div>
}

export function itemFields(fields: FormData) {
  return Object.fromEntries(['category', 'brand', 'color', 'material', 'distinctive'].map(key => [key, fields.get(key)]))
}

export function ReportForm({ token, network, onReport }: { token: string; network: Network | null; onReport: (id: string) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const key = useRef(crypto.randomUUID())
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const photos = (form.elements.namedItem('photos') as HTMLInputElement).files
    setBusy(true)
    setError('')
    try {
      const result = await api<{ id: string }>(token, '/reports', {
        method: 'POST', headers: { 'Idempotency-Key': key.current },
        body: upload({ ...itemFields(fields), description: fields.get('description'),
          lost_at: localMetroTime(fields.get('lost_when')), boarding: fields.get('boarding') || null,
          destination: fields.get('destination') || null, direction: fields.get('direction') || null }, photos),
      })
      key.current = crypto.randomUUID()
      onReport(result.id)
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  const choices = network?.stations ?? []
  return <>
    <PageTitle title="Report a lost item" description="Search across station inventories with a description, reference photos, or both." />
    <div className="split">
      <Panel title="Item and journey details">
        <form className="stack" onSubmit={submit}>
          <NoticeBox message={error} kind="error" />
          <Field label="Item description" hint="Write in English, Kannada, or a mix of both.">
            <textarea name="description" rows={3} maxLength={600} placeholder="Describe the item you lost" />
          </Field>
          <ItemFields />
          <div className="divider" />
          <div className="form-grid">
            <Field label="Approximate loss time (IST)"><input type="datetime-local" name="lost_when" /></Field>
            <Field label="Boarding station"><Stations choices={choices} name="boarding" /></Field>
            <Field label="Destination"><Stations choices={choices} name="destination" /></Field>
            <Field label="Direction of travel"><Stations choices={choices} name="direction" /></Field>
          </div>
          <Field label="Reference photos (optional)" hint="Choose up to four JPEG, PNG or WebP files, up to 8 MiB each.">
            <input type="file" name="photos" accept="image/jpeg,image/png,image/webp" multiple />
          </Field>
          <button className="button primary self-start" disabled={busy}>{busy ? 'Submitting report…' : 'Submit and search'}</button>
        </form>
      </Panel>
      <aside className="stack compact">
        <Panel title="Station coverage"><StationMap network={network} compact /></Panel>
        <Panel title="Ownership evidence"><p className="muted">If you find a potential match, you can submit a receipt or identifying detail directly to station staff.</p></Panel>
      </aside>
    </div>
  </>
}

function CandidateCard({ token, candidate, network, selected, onCompare, onClaim }: {
  token: string; candidate: Candidate; network: Network | null; selected: boolean; onCompare: () => void; onClaim: () => void;
}) {
  return <article className="candidate">
    <ProtectedImage token={token} id={candidate.photo_id} alt={`Station photo of a possible ${candidate.category}`} className="candidate-photo" />
    <div className="candidate-body">
      <div className="badge-row"><Badge value={candidate.state} /></div>
      <h3>{human(candidate.category)}</h3>
      {candidate.signals.length > 0 && <p className="muted small">{candidate.signals.join(' · ')}</p>}
      <dl className="facts">
        <div><dt>Found at</dt><dd>{stationName(network, candidate.found_station)}</dd></div>
        <div><dt>Held at</dt><dd>{stationName(network, candidate.custody_station)}</dd></div>
        <div><dt>Found date</dt><dd>{candidate.found_date}</dd></div>
        {candidate.probability !== null && <div><dt>Calibrated match estimate</dt><dd>{pct(candidate.probability)}</dd></div>}
      </dl>
      <div className="button-row"><button className="button secondary" aria-pressed={selected} onClick={onCompare}>
        {selected ? 'Remove' : 'Compare'}</button><button className="button primary" onClick={onClaim}>Start claim</button></div>
    </div>
  </article>
}

export function ReportSearch({ token, network, tick, reportId, chooseReport }: { token: string; network: Network | null;
  tick: number; reportId: string; chooseReport: (id: string) => void }) {
  const [compare, setCompare] = useState<string[]>([])
  const [claim, setClaim] = useState<Candidate | null>(null)
  const [info, setInfo] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [offset, setOffset] = useState(0)
  const reports = useResource<Report[]>(token, `/reports?offset=${offset}`, tick)
  const matches = useResource<Matches>(token, reportId ? `/reports/${reportId}/matches` : null, tick)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => { setCompare([]); setClaim(null); setInfo(''); setError('') }, [reportId])
  async function search() {
    setInfo(''); setError(''); setBusy(true)
    try {
      await api(token, `/reports/${reportId}/search`, { method: 'POST' })
      setInfo('Search queued. Results update when processing finishes.')
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  async function sendClaim(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    if (!claim) return
    setBusy(true); setError('')
    try {
      await api(token, '/claims', { method: 'POST',
        body: upload({ report_id: reportId, item_id: claim.item_id, evidence: fields.get('evidence') },
          (form.elements.namedItem('receipts') as HTMLInputElement).files) })
      setClaim(null); setInfo('Claim submitted. Track the station’s review in Claims.')
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const state = matches.data?.report_state
  const candidates = matches.data?.candidates || []
  const chosen = candidates.filter(candidate => compare.includes(candidate.item_id))
  return <>
    <PageTitle title="Search and compare" description="Review potential matches and track searches for your reports.">
      <a className="button primary" href="#report">New report</a>
    </PageTitle>
    <NoticeBox message={reports.error || matches.error || error} kind="error" />
    <NoticeBox message={info} kind="success" />
    <div className="split search-layout">
      <Panel title="Your reports">
        {reports.data?.length ? <><div className="report-list">{reports.data.map(item =>
          <button key={item.id} aria-pressed={reportId === item.id} onClick={() => chooseReport(item.id)}>
            <strong>{item.description || human(item.category)}</strong>
            <span>{date(item.created_at)}</span><Badge value={item.state === 'open' ? 'indexed' : item.state} />
          </button>)}</div><Paged offset={offset} count={reports.data.length} onChange={setOffset} /></>
          : <Empty>{reports.data ? 'Submit a report to start your first search.' : 'Loading reports…'}</Empty>}
      </Panel>
      <div className="stack compact">
        <Panel title="Potential matches" detail="Station staff verify ownership before any item can be collected.">
          <div className="button-row">
            {state && <Badge value={state === 'open' ? matches.data!.decision : state} />}
            {state === 'open' && <button disabled={busy} className="button secondary" onClick={search}>Refresh matches</button>}
          </div>
          {candidates.length === 0 ? <Empty>{!reportId ? 'Select a report to see its results.' : state === 'pending'
            ? 'Your report is being indexed.' : state === 'failed' ? 'Processing failed. Contact station staff with this report ID.'
            : state === 'open' ? 'No reliable match is currently available.' : 'No active matches for this report.'}</Empty>
            : <div className="candidate-grid">{candidates.map(candidate =>
              <CandidateCard key={candidate.item_id} token={token} network={network} candidate={candidate}
                selected={compare.includes(candidate.item_id)}
                onCompare={() => setCompare(ids => ids.includes(candidate.item_id) ? ids.filter(id => id !== candidate.item_id)
                  : [...ids.slice(-2), candidate.item_id])}
                onClaim={() => { setClaim(candidate); requestAnimationFrame(() => panel.current?.focus()) }} />)}</div>}
        </Panel>
        {chosen.length > 0 && <Panel title="Compare selected candidates"><div className="table-wrap">
          <table><thead><tr><th>Detail</th>{chosen.map(c => <th key={c.item_id}>{human(c.category)} · {c.found_station}</th>)}</tr></thead>
            <tbody><tr><th scope="row">Found date</th>{chosen.map(c => <td key={c.item_id}>{c.found_date}</td>)}</tr>
              <tr><th scope="row">Custody station</th>{chosen.map(c => <td key={c.item_id}>{stationName(network, c.custody_station)}</td>)}</tr>
              <tr><th scope="row">Match assessment</th>{chosen.map(c => <td key={c.item_id}>{human(c.state)}</td>)}</tr>
            </tbody></table></div></Panel>}
        {claim && <div ref={panel} tabIndex={-1}><Panel title="Submit private ownership evidence"
          detail={`Possible ${claim.category} at ${stationName(network, claim.custody_station)}`}>
          <form className="stack" onSubmit={sendClaim}>
            <Field label="Details only you would know" hint="Describe internal contents, a hidden label, or a receipt.">
              <textarea name="evidence" maxLength={2000} rows={3} />
            </Field>
            <Field label="Receipt or label photos"><input type="file" name="receipts" multiple accept="image/jpeg,image/png,image/webp" /></Field>
            <div className="button-row"><button className="button primary" disabled={busy}>Submit claim</button>
              <button type="button" className="button secondary" onClick={() => setClaim(null)}>Cancel</button></div>
          </form></Panel></div>}
      </div>
    </div>
  </>
}

export function PassengerClaims({ token, tick, network }: { token: string; tick: number; network: Network | null }) {
  const { data, error } = useResource<Claim[]>(token, '/claims', tick)
  return <><PageTitle title="Your claims" description="Track review and collection authorization." />
    <NoticeBox message={error} kind="error" /><Panel title="Claim history">
      {data?.length ? <div className="table-wrap"><table><thead><tr><th>Item</th><th>Submitted</th><th>Status</th><th>Collection</th></tr></thead>
        <tbody>{data.map(claim => <tr key={claim.id}><td>{human(claim.category)}</td><td>{date(claim.created_at)}</td>
          <td><Badge value={claim.status} /></td><td>{claim.status === 'approved'
            ? `${stationName(network, claim.custody_station)} · ${claim.counter}` : '—'}</td></tr>)}</tbody></table></div>
        : <Empty>{data ? 'You have not submitted a claim.' : 'Loading claims…'}</Empty>}
    </Panel></>
}

export function Alerts({ token, tick, select }: { token: string; tick: number; select: (id: string) => void }) {
  const [reload, setReload] = useState(0)
  const [error, setError] = useState('')
  const alerts = useResource<Notice[]>(token, '/notifications', tick + reload)
  async function read(note: Notice) {
    setError('')
    try {
      await api(token, `/notifications/${note.id}/read`, { method: 'POST' })
      if (note.report_id) select(note.report_id)
      setReload(current => current + 1)
    } catch (e) { setError((e as Error).message) }
  }
  return <><PageTitle title="Notifications" description="Updates on possible matches, claim decisions, and collection." />
    <NoticeBox message={error || alerts.error} kind="error" /><Panel title="Recent updates">
      {alerts.data?.length ? <ul className="activity-list">{alerts.data.map(note => <li key={note.id}>
        <span><strong>{human(note.kind)}</strong><small>{date(note.created_at)}</small></span>
        <button className="button secondary" onClick={() => void read(note)}>{note.read_at ? 'Open' : 'View update'}</button>
      </li>)}</ul> : <Empty>{alerts.data ? 'No updates yet.' : 'Loading updates…'}</Empty>}
    </Panel></>
}
