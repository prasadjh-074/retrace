import { useRef, useState, type FormEvent } from 'react'
import { api, upload, type Claim, type Found, type Network, type User } from './api'
import { Badge, date, Empty, Field, human, NoticeBox, PageTitle, Paged, Panel, ProtectedImage, stationName,
  Stations, useResource } from './components'
import { ItemFields, itemFields, localMetroTime } from './passenger'

export function Intake({ token, user, network, done }: { token: string; user: User; network: Network | null; done: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const key = useRef(crypto.randomUUID())
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    setBusy(true); setError('')
    try {
      await api(token, '/found', { method: 'POST', headers: { 'Idempotency-Key': key.current },
        body: upload({ ...itemFields(fields), station: user.station_code || fields.get('station'), counter: fields.get('counter'),
          found_at: localMetroTime(fields.get('found_at')), publish_preview: fields.get('publish_preview') === 'on' },
          (form.elements.namedItem('photos') as HTMLInputElement).files) })
      key.current = crypto.randomUUID()
      done()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <><PageTitle title="Register found property" description="Record where an item was found, photograph it, and assign custody." />
    <Panel title="Intake details" className="form-panel">
      <form className="stack" onSubmit={submit}>
        <NoticeBox message={error} kind="error" />
        <div className="form-grid">
          <Field label="Intake station">{user.station_code ? <input readOnly value={stationName(network, user.station_code)} />
            : <Stations name="station" choices={network?.stations || []} required />}</Field>
          <Field label="Collection counter"><input name="counter" maxLength={60} required /></Field>
          <Field label="Found time (IST)"><input type="datetime-local" name="found_at" required /></Field>
          <Field label="Item photos" hint="Up to four views, including close-ups of visible details.">
            <input type="file" name="photos" required multiple accept="image/jpeg,image/png,image/webp" />
          </Field>
        </div>
        <div className="divider" /><ItemFields />
        <label className="check"><input type="checkbox" name="publish_preview" />I reviewed every photo and removed visible personal information before allowing a passenger preview.</label>
        <button className="button primary self-start" disabled={busy}>{busy ? 'Registering…' : 'Register item'}</button>
      </form>
    </Panel></>
}

type Details = { photos: { id: string; perceptual_hash: string | null; duplicate_hints: number }[];
  attributes: { name: string; source: string; value: unknown }[];
  custody: { action: string; station_code: string; note: string | null; occurred_at: string }[];
  leads: { report_id: string; category: string; state: string; generated_at: string }[] }

export function Inventory({ token, tick, network }: { token: string; tick: number; network: Network | null }) {
  const [selected, setSelected] = useState<Found | null>(null)
  const [offset, setOffset] = useState(0)
  const [local, setLocal] = useState(0)
  const [error, setError] = useState('')
  const items = useResource<Found[]>(token, `/found?offset=${offset}`, tick + local)
  const details = useResource<Details>(token, selected ? `/found/${selected.id}` : null, tick + local)
  async function transfer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected) return
    setError('')
    try {
      await api(token, `/found/${selected.id}/transfer`, { method: 'POST',
        json: Object.fromEntries(new FormData(event.currentTarget)) })
      setSelected(null)
      setLocal(local + 1)
    } catch (e) { setError((e as Error).message) }
  }
  return <><PageTitle title="Station inventory" description="View found belongings and manage their custody."><a href="#intake" className="button primary">Register found item</a></PageTitle>
    <NoticeBox message={items.error || details.error || error} kind="error" />
    <Panel title="Registered items">
      {items.data?.length ? <><div className="table-wrap"><table><thead><tr><th>Inventory ID</th><th>Category</th><th>Custody</th><th>Found</th><th>Status</th><th>Details</th></tr></thead>
        <tbody>{items.data.map(item => <tr key={item.id}><td className="mono">{item.inventory_id}</td><td>{human(item.category)}</td>
          <td>{stationName(network, item.custody_station)} · {item.counter}</td><td>{date(item.found_at)}</td>
          <td><Badge value={item.state} /></td><td><button className="button secondary" onClick={() => setSelected(item)}
            aria-pressed={selected?.id === item.id}>Inspect</button></td></tr>)}</tbody></table></div>
        <Paged offset={offset} count={items.data.length} onChange={setOffset} /></>
        : <Empty>{items.data ? 'There are no items in this inventory.' : 'Loading inventory…'}</Empty>}
    </Panel>
    {selected && <div className="split top-gap">
      <Panel title={selected.inventory_id} detail="Original photographs and custody history">
        <div className="photo-strip">
          {details.data?.photos.map(photo => <ProtectedImage token={token} key={photo.id} id={photo.id} alt="Original inventory photograph" />)}
          <ProtectedImage token={token} url={`/api/found/${selected.id}/qr`} alt={`Inventory QR code for ${selected.inventory_id}`} />
        </div>
        {details.data?.photos.some(photo => photo.duplicate_hints > 0) &&
          <p className="notice">A perceptually matching photo exists in other scoped inventory. Inspect the corresponding items as separate custody records.</p>}
        <h3>Recorded attributes</h3>
        <ul className="activity-list">{details.data?.attributes.map(attr => <li key={attr.name + attr.source}><span>
          <strong>{human(attr.name)} · {human(attr.source)}</strong><small>{typeof attr.value === 'string' ? attr.value || '—'
            : Array.isArray(attr.value) ? attr.value.map(value => typeof value?.score === 'number' ? value.score.toFixed(2) : '—').join(', ') : String(attr.value)}</small></span></li>)}</ul>
        <h3>Custody</h3><ul className="activity-list">{details.data?.custody.map((entry, i) => <li key={i}><span>
          <strong>{human(entry.action)} · {stationName(network, entry.station_code)}</strong><small>{date(entry.occurred_at)} {entry.note}</small></span></li>)}</ul>
        <h3>Possible matches</h3><ul className="activity-list">{details.data?.leads.map(lead => <li key={lead.report_id}><span>
          <strong>{human(lead.category)}</strong><small>{date(lead.generated_at)}</small></span><Badge value={lead.state} /></li>)}</ul>
        {details.data?.leads.length === 0 && <Empty>No open matches for this item.</Empty>}
      </Panel>
      <Panel title="Transfer custody">
        <form className="stack" onSubmit={transfer}>
          <Field label="Receiving station"><Stations name="station" choices={network?.stations || []} required /></Field>
          <Field label="Receiving counter"><input name="counter" maxLength={60} required /></Field>
          <Field label="Transfer record"><textarea name="note" required minLength={3} maxLength={240} /></Field>
          <button className="button primary self-start" disabled={!['open', 'pending', 'failed'].includes(selected.state)}>Record transfer</button>
        </form>
      </Panel>
    </div>}
  </>
}

type Evidence = { id: string; private_text: string | null; photo: boolean; photo_url?: string }

export function Verification({ token, tick, network }: { token: string; tick: number; network: Network | null }) {
  const [active, setActive] = useState<Claim | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const claims = useResource<Claim[]>(token, '/claims', tick + reload)
  const evidence = useResource<Evidence[]>(token, active ? `/claims/${active.id}/evidence` : null)
  const check = useRef<HTMLDivElement>(null)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!active) return
    const fields = new FormData(event.currentTarget)
    const release = active.status === 'approved'
    setBusy(true); setError(''); setMessage('')
    try {
      const result = await api<{ status: string }>(token, `/claims/${active.id}/${release ? 'release' : 'review'}`, {
        method: 'POST', json: release ? { note: fields.get('note'), recipient_verified: fields.get('verified') === 'on' }
          : { note: fields.get('note'), decision: fields.get('decision'), verified_in_person: fields.get('verified') === 'on' },
      })
      setMessage(`Claim ${result.status}.`)
      setActive(null)
      setReload(reload + 1)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <><PageTitle title="Claims verification" description="Review private evidence and record authorized physical handovers." />
    <NoticeBox message={claims.error || evidence.error || error} kind="error" /><NoticeBox message={message} kind="success" />
    <Panel title="Claims queue">
      {claims.data?.length ? <div className="table-wrap"><table><thead><tr><th>Inventory ID</th><th>Station</th><th>Submitted</th><th>Status</th><th>Review</th></tr></thead>
        <tbody>{claims.data.map(claim => <tr key={claim.id}><td className="mono">{claim.inventory_id}</td>
          <td>{stationName(network, claim.custody_station)}</td><td>{date(claim.created_at)}</td>
          <td><Badge value={claim.status} /></td><td><button className="button secondary" onClick={() => {
            setActive(claim); requestAnimationFrame(() => check.current?.focus())
          }}>{claim.status === 'approved' ? 'Open handover' : 'Review claim'}</button></td></tr>)}</tbody></table></div>
        : <Empty>{claims.data ? 'No claims in this queue.' : 'Loading claims…'}</Empty>}
    </Panel>
    {active && <div className="split top-gap" tabIndex={-1} ref={check} key={active.id}>
      <Panel title="Private evidence" detail={active.inventory_id}>
        {!evidence.data?.length && <Empty>{evidence.data ? 'There is no retained evidence.' : 'Loading private evidence…'}</Empty>}
        {evidence.data?.map(record => record.photo
          ? <ProtectedImage key={record.id} token={token} url={record.photo_url} alt="Private receipt or identifying detail" className="evidence-photo" />
          : <blockquote key={record.id}>{record.private_text}</blockquote>)}
      </Panel>
      <Panel title={active.status === 'approved' ? 'Physical handover' : 'Record decision'}>
        {['submitted', 'approved'].includes(active.status) ? <form className="stack" onSubmit={submit}>
          {active.status === 'submitted' && <Field label="Decision"><select name="decision" defaultValue="" required>
            <option value="" disabled>Choose a decision</option><option value="approved">Approve</option><option value="rejected">Reject</option>
          </select></Field>}
          <Field label="Verification note" hint="Record the check performed. Keep private evidence in the evidence panel.">
            <textarea name="note" rows={3} required minLength={10} maxLength={500} />
          </Field>
          <label className="check"><input type="checkbox" name="verified" required={active.status === 'approved'} />
            {active.status === 'approved' ? 'I verified the recipient before physical handover.' : 'I verified the ownership evidence myself.'}</label>
          <button className="button primary self-start" disabled={busy}>{active.status === 'approved' ? 'Record handover' : 'Save decision'}</button>
        </form> : <Badge value={active.status} />}
      </Panel>
    </div>}
  </>
}
