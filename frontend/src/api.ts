export type User = { id: string; display_name: string; role: 'passenger' | 'operator' | 'admin'; station_code: string | null }
export type Station = { code: string; name: string; x: number; y: number }
export type Network = { stations: Station[]; routes: { code: string; name: string; color: string; simulated: boolean }[];
  edges: { route_code: string; from_code: string; to_code: string; minutes: number }[] }
export type Claim = { id: string; report_id: string; item_id: string; status: string; category: string; inventory_id: string;
  custody_station: string; counter: string; created_at: string; reviewed_at: string | null }
export type Report = { id: string; category: string; description: string; state: string; created_at: string;
  boarding: string | null; destination: string | null; lost_at: string | null }
export type Candidate = { item_id: string; category: string; found_station: string; custody_station: string;
  found_date: string; generated_at: string; state: string; photo_id: string | null; score: number; probability: number | null;
  signals: string[] }
export type Matches = { report_state: string; decision: string; candidates: Candidate[] }
export type Found = { id: string; inventory_id: string; state: string; category: string; found_station: string;
  custody_station: string; counter: string; found_at: string; photo_id: string | null }
export type Notice = { id: string; kind: string; report_id: string | null; created_at: string; read_at: string | null }
export type Auth = { token: string; user: User }

type Init = RequestInit & { json?: unknown }

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

export async function api<T>(token: string, path: string, options: Init = {}): Promise<T> {
  const { json, ...init } = options
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (json !== undefined) headers.set('Content-Type', 'application/json')
  const response = await fetch(`/api${path}`, { ...init, headers, body: json === undefined ? init.body : JSON.stringify(json) })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const message = Array.isArray(detail) ? detail.map(x => x.msg).join(' ') : typeof detail === 'string'
      ? detail : 'Unable to complete the request. Please try again.'
    throw new ApiError(message, response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export function upload(metadata: unknown, photos: FileList | null) {
  const form = new FormData()
  form.set('metadata', JSON.stringify(metadata))
  for (const photo of Array.from(photos || [])) form.append('photos', photo)
  return form
}

export async function download(token: string, url: string, signal?: AbortSignal) {
  if (!url.startsWith('/api/') || url.startsWith('//')) throw new Error('Invalid image link.')
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` }, signal })
  if (!response.ok) throw new Error('Image unavailable.')
  return URL.createObjectURL(await response.blob())
}

export async function listen(token: string, signal: AbortSignal, onUpdate: () => void, status: (ok: boolean) => void) {
  while (!signal.aborted) {
    try {
      const response = await fetch('/api/events', { headers: { Authorization: `Bearer ${token}` }, signal })
      if (response.status === 401) return status(false)
      if (!response.ok || !response.body) throw new Error('Live connection unavailable')
      status(true)
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffered = ''
      while (!signal.aborted) {
        const { value, done } = await reader.read()
        if (done) break
        buffered += value
        let end = buffered.indexOf('\n\n')
        while (end >= 0) {
          if (buffered.slice(0, end).startsWith('event: update')) onUpdate()
          buffered = buffered.slice(end + 2)
          end = buffered.indexOf('\n\n')
        }
      }
    } catch {
      if (signal.aborted) return
      status(false)
      await new Promise(resolve => setTimeout(resolve, 2500))
    }
  }
}
