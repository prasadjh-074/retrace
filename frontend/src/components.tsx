import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { api, download, type Network, type Station } from './api'

export const categories = ['backpack', 'wallet', 'umbrella', 'bottle', 'headphones', 'electronics', 'other']
const labels: Record<string, string> = { other: 'Other item', pending: 'Processing', open: 'Available', failed: 'Failed',
  manual_review: 'Manual review', strong_candidate: 'Strong candidate', no_reliable_match: 'No reliable match',
  claim_approved: 'Claim approved', claim_rejected: 'Claim rejected', claim_released: 'Item collected', candidate: 'Possible match' }
export const human = (value: string) => labels[value] || value.replace(/_/g, ' ').replace(/^./, x => x.toUpperCase())
export const date = (value: string | null) => value ? new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium',
  timeStyle: 'short', timeZone: 'Asia/Kolkata' }).format(new Date(value)) : '—'
export const stationName = (network: Network | null, code: string | null) => network?.stations.find(s => s.code === code)?.name || code || '—'
export const pct = (value: number | null | undefined) => value == null ? '—' : `${(value * 100).toFixed(1)}%`
export const number = (value: number) => value.toLocaleString('en-US')
export const mib = (value: number) => `${(value / 1048576).toFixed(value < 1048576 ? 2 : 1)} MiB`

export function NoticeBox({ message, kind = 'info' }: { message: string; kind?: 'error' | 'info' | 'success' }) {
  const ref = useRef<HTMLParagraphElement>(null)
  useEffect(() => { if (message && kind === 'error') ref.current?.focus() }, [message, kind])
  return message ? <p ref={ref} tabIndex={-1} role={kind === 'error' ? 'alert' : 'status'} className={`notice ${kind}`}>{message}</p> : null
}

export function Badge({ value }: { value: string }) {
  const tone = ['ready', 'open', 'approved', 'released', 'strong_candidate', 'delivered'].includes(value) ? 'good'
    : ['failed', 'rejected', 'degraded', 'expired'].includes(value) ? 'bad'
    : ['pending', 'manual_review', 'submitted', 'queued'].includes(value) ? 'waiting' : 'neutral'
  return <span className={`badge ${tone}`}><i aria-hidden="true" />{human(value)}</span>
}

export function PageTitle({ title, description, children }: { title: string; description?: string; children?: ReactNode }) {
  return <div className="page-title">
    <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {children && <div className="title-actions">{children}</div>}
  </div>
}

export function Panel({ title, detail, children, className = '' }: { title: string; detail?: string; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>
    <header><h2>{title}</h2>{detail && <p>{detail}</p>}</header>{children}
  </section>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
}

export function Stations({ choices, name, selected, required }: { choices: Station[]; name: string; selected?: string | null; required?: boolean }) {
  return <select name={name} defaultValue={selected || ''} required={required}>
    <option value="">{required ? 'Choose a station' : 'Unspecified'}</option>
    {choices.map(s => <option key={s.code} value={s.code}>{s.name}</option>)}
  </select>
}

export function Paged({ offset, count, onChange }: { offset: number; count: number; onChange: (offset: number) => void }) {
  return <div className="button-row">
    <button className="button secondary" disabled={!offset} onClick={() => onChange(Math.max(0, offset - 50))}>Previous</button>
    <button className="button secondary" disabled={count < 50} onClick={() => onChange(offset + 50)}>Next</button>
  </div>
}

export function ProtectedImage({ token, id, url, alt, className }: { token: string; id?: string | null; url?: string;
  alt: string; className?: string }) {
  const [source, setSource] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let blob = ''
    setSource('')
    if (id || url) void (async () => {
      try {
        const path = url || (await api<{ url: string }>(token, `/photos/${id}/link`, { signal: controller.signal })).url
        blob = await download(token, path, controller.signal)
        if (controller.signal.aborted) return URL.revokeObjectURL(blob)
        setSource(blob)
      } catch {
        if (!controller.signal.aborted) setSource('')
      }
    })()
    return () => { controller.abort(); if (blob) URL.revokeObjectURL(blob) }
  }, [token, id, url])
  return source ? <img className={className} src={source} alt={alt} /> : <div className={`image-empty ${className || ''}`}>Preview unavailable</div>
}

export function useResource<T>(token: string, path: string | null, tick = 0) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { setData(null); setError('') }, [token, path])
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    api<T>(token, path, { signal: controller.signal })
      .then(value => { setData(value); setError('') })
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [token, path, tick])
  return { data, error }
}

export function StationMap({ network, compact = false }: { network: Network | null; compact?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [active, setActive] = useState('MAJ')
  const inputId = useId()
  useEffect(() => {
    if (!network || !canvas.current) return
    const surface = canvas.current
    const draw = () => {
      const w = surface.clientWidth, h = surface.clientHeight
      if (!w || !h) return
      const scale = window.devicePixelRatio || 1
      surface.width = w * scale
      surface.height = h * scale
      const ctx = surface.getContext('2d')
      if (!ctx) return
      ctx.scale(scale, scale)
      const station = Object.fromEntries(network.stations.map(s => [s.code, s]))
      const point = (s: Station) => [20 + (w - 40) * s.x / 100, 19 + (h - 38) * s.y / 100] as const
      const shown = network.edges.filter(edge => edge.from_code < edge.to_code)
      for (const edge of shown) {
        if (!station[edge.from_code] || !station[edge.to_code]) continue
        ctx.beginPath()
        ctx.lineWidth = 4
        ctx.strokeStyle = network.routes.find(route => route.code === edge.route_code)?.color ?? '#267967'
        ctx.moveTo(...point(station[edge.from_code]))
        ctx.lineTo(...point(station[edge.to_code]))
        ctx.stroke()
      }
      for (const stop of network.stations) {
        const [x, y] = point(stop)
        ctx.beginPath()
        ctx.arc(x, y, stop.code === active ? 8 : 4.5, 0, Math.PI * 2)
        ctx.lineWidth = 2
        ctx.strokeStyle = '#173839'
        ctx.fillStyle = stop.code === active ? '#eeba52' : '#ffffff'
        ctx.fill()
        ctx.stroke()
        if ((w >= 485 && !compact) || stop.code === active) {
          ctx.fillStyle = '#173839'
          ctx.font = '600 11px system-ui'
          ctx.textAlign = 'center'
          ctx.fillText(stop.code, x, y + 22)
        }
      }
    }
    draw()
    const observer = new ResizeObserver(draw)
    observer.observe(surface)
    return () => observer.disconnect()
  }, [active, compact, network])
  if (!network) return <Empty>Loading station directory…</Empty>
  return <div className="network">
    <div className="network-meta"><span>Simulated network</span><span>{network.stations.length} stops</span></div>
    <canvas ref={canvas} aria-label="Schematic Purple and Green line connection map" role="img" />
    <div className="route-list">{network.routes.map(route => <span key={route.code}><i style={{ background: route.color }} />{route.name}</span>)}</div>
    {!compact && <div className="map-selection"><label htmlFor={inputId}>Inspect station</label>
      <select id={inputId} value={active} onChange={event => setActive(event.target.value)}>
        {network.stations.map(s => <option key={s.code} value={s.code}>{s.name}</option>)}
      </select>
      <small>{network.edges.filter(e => e.from_code === active).map(e => `${stationName(network, e.to_code)} (${e.minutes} min)`).join(' · ') || 'No connected stations'}</small>
    </div>}
  </div>
}
