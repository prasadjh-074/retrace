import { useEffect, useState } from 'react'
import type { Network } from './api'
import { Badge, date, Empty, Field, human, mib, NoticeBox, number, PageTitle, Panel, pct, StationMap, useResource } from './components'

type Overview = {
  health: Record<string, string>; queue: { queued: number; dead: number; processed: number; oldest_seconds: number };
  inventory: { state: string; n: number }[]; stations: { code: string; name: string; available: number; processing: number; collected: number }[];
  alerts: { state: string; n: number }[]; pending_claims: number;
  snapshots: { kind: string; space: string; revision: number; algorithm: string; vector_count: number; byte_count: number }[];
  embeddings: { kind: string; space: string; vectors: number; raw_bytes: number }[];
  activity: { id: number; action: string; station_code: string | null; occurred_at: string }[];
  ingestion: { hour: string; embeddings: number }[];
  dead_letters: { id: number; topic: string; attempts: number; error_kind: string; dead_at: string }[];
}
type SystemRow = { algorithm: string; records: number; latency_ms?: { p50: number; p95: number; p99: number };
  ann_recall_at_10?: number; serialized_bytes?: number; queries_per_second?: number; training_seconds?: number;
  construction_seconds?: number; insertions_per_second?: number; compression_vs_exact?: number; skipped?: string;
  exact_refinement?: { shortlist: number; latency_ms: { p95: number }; recall_at_10: number; float_store_bytes: number } | null }
type SystemRun = { results: SystemRow[]; complete: boolean }
type QualityRow = { queries: number; recall_at_1: number | null; recall_at_5: number | null; recall_at_10: number | null;
  mrr: number | null; ndcg_at_10: number | null; brier?: number; ece?: number; no_match_rejection: number | null;
  reliability?: { mean_prediction: number; observed_fraction: number; count: number }[] }
type Quality = { dataset: string; context: string; identity_count: number; photo_count: number;
  results: Record<string, QualityRow>; language: Record<string, QualityRow>; ablation: Record<string, QualityRow>;
  robustness: Record<string, QualityRow>; hard_negatives: Record<string, QualityRow>; failed_experiments: string[] }
type Experiments = { systems?: SystemRun; 'systems-million'?: SystemRun; 'systems-refined'?: SystemRun; quality?: Quality }

export function Admin({ token, network, tick }: { token: string; network: Network | null; tick: number }) {
  const [poll, setPoll] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setPoll(n => n + 1), 20000)
    return () => clearInterval(id)
  }, [])
  const { data, error } = useResource<Overview>(token, '/ops/overview', tick + poll)
  const ingested = data?.ingestion.reduce((sum, row) => sum + row.embeddings, 0)
  return <><PageTitle title="Operations overview" description="Monitor station inventory, processing activity, and pending claims.">
    <a href="#experiments" className="button secondary">View benchmarks</a>
  </PageTitle>
    <NoticeBox message={error} kind="error" />
    <div className="health" aria-label="Service status">{data ? Object.entries(data.health).map(([key, state]) =>
      <div key={key}><span>{human(key)}</span><Badge value={state} /></div>) : <span>Loading system health…</span>}</div>
    <div className="metrics-grid">
      {([{ label: 'Available inventory', value: data?.inventory.find(row => row.state === 'open')?.n ?? (data ? 0 : null) },
        { label: 'Indexed in 24 hours', value: ingested }, { label: 'Pending claims', value: data?.pending_claims },
        { label: 'Queued events', value: data?.queue.queued }]).map(metric =>
        <div className="metric" key={metric.label}><span>{metric.label}</span><strong>{metric.value == null ? '—' : number(metric.value)}</strong></div>)}
    </div>
    <div className="split dashboard-grid">
      <Panel title="Station network" detail="Configured routes and transfer stations."><StationMap network={network} /></Panel>
      <Panel title="Live event activity" detail="Recent custody, claims, and index events.">
        {data?.activity.length ? <ul className="activity-list scroll-list">{data.activity.map(event => <li key={event.id}>
          <span><strong>{human(event.action.replace('.', ' '))}</strong><small>{date(event.occurred_at)}</small></span>
          <span className="mono">{event.station_code || '—'}</span>
        </li>)}</ul> : <Empty>No events reported yet.</Empty>}
      </Panel>
      <Panel title="Station inventory"><div className="table-wrap"><table>
        <thead><tr><th>Station</th><th>Available</th><th>Processing</th><th>Collected</th></tr></thead>
        <tbody>{data?.stations.map(s => <tr key={s.code}><td>{s.name}</td><td>{s.available}</td><td>{s.processing}</td><td>{s.collected}</td></tr>)}</tbody></table></div>
      </Panel>
      <div className="stack compact">
        <Panel title="Delivery and queues"><dl className="facts">
          <div><dt>Oldest queued event</dt><dd>{data ? `${Math.floor(data.queue.oldest_seconds)} s` : '—'}</dd></div>
          <div><dt>Dead letters</dt><dd>{data?.queue.dead ?? '—'}</dd></div>
          {data?.alerts.map(alert => <div key={alert.state}><dt>{human(alert.state)} alerts</dt><dd>{alert.n}</dd></div>)}
        </dl></Panel>
        <Panel title="Vector indexes">
          {data?.snapshots.length ? <ul className="activity-list">{data.snapshots.map(run => <li key={run.kind + run.space}>
            <span><strong>{human(run.kind)} · {human(run.space)}</strong><small>{human(run.algorithm)} · Revision {run.revision}</small></span>
            <span>{mib(run.byte_count)}</span></li>)}</ul> : <Empty>No main-index snapshots published.</Empty>}
          {data?.embeddings.map(row => <p key={row.kind + row.space} className="muted small">
            {human(row.kind)} · {row.space} · {number(row.vectors)} active vectors · {mib(row.raw_bytes)} raw embeddings
          </p>)}
        </Panel>
      </div>
      {Boolean(data?.dead_letters.length) && <Panel title="Dead-letter events" className="span">
        <div className="table-wrap"><table><thead><tr><th>Job</th><th>Attempts</th><th>Failure type</th><th>Dead-lettered</th></tr></thead>
          <tbody>{data?.dead_letters.map(job => <tr key={job.id}><td>{job.topic}</td><td>{job.attempts}</td><td>{job.error_kind}</td><td>{date(job.dead_at)}</td></tr>)}</tbody></table></div>
      </Panel>}
    </div>
  </>
}

const experimentNames: Record<string, string> = { semantic: 'OpenCLIP semantic', visual: 'DINOv2 visual',
  multimodal: 'Multimodal', context: 'Multimodal + context', lambdarank_calibrated: 'LambdaRank + calibration',
  en_original: 'English', kn_original: 'Kannada, original', kn_translated: 'Kannada, translated',
  mixed_original: 'Mixed language, original', mixed_translated: 'Mixed language, translated' }

function QualityTable({ rows }: { rows: Record<string, QualityRow> }) {
  return <div className="table-wrap"><table>
    <thead><tr><th>Experiment</th><th>Queries</th><th>Recall@1</th><th>Recall@5</th><th>Recall@10</th><th>nDCG@10</th><th>No-match rejection</th></tr></thead>
    <tbody>{Object.entries(rows).map(([name, row]) => <tr key={name}><td>{experimentNames[name] || human(name)}</td><td>{row.queries}</td>
      <td>{pct(row.recall_at_1)}</td><td>{pct(row.recall_at_5)}</td><td>{pct(row.recall_at_10)}</td>
      <td>{row.ndcg_at_10?.toFixed(3) ?? '—'}</td><td>{pct(row.no_match_rejection)}</td></tr>)}</tbody>
  </table></div>
}

export function Benchmark({ token, tick }: { token: string; tick: number }) {
  const [poll, setPoll] = useState(0)
  const [size, setSize] = useState(100000)
  useEffect(() => {
    const id = setInterval(() => setPoll(n => n + 1), 8000)
    return () => clearInterval(id)
  }, [])
  const { data, error } = useResource<Experiments>(token, '/ops/experiments', poll + tick)
  const rows = [...(data?.systems?.results || []), ...(data?.['systems-million']?.results || [])]
  const sizes = [...new Set(rows.map(row => row.records))]
  const selected = sizes.includes(size) ? size : sizes[0]
  const current = rows.filter(row => row.records === selected)
  const max = Math.max(1, ...current.map(row => row.latency_ms?.p95 || 0))
  const refinement = data?.['systems-refined']?.results.find(row => row.exact_refinement)?.exact_refinement
  const quality = data?.quality
  const learned = quality?.results.lambdarank_calibrated
  return <><PageTitle title="Benchmark laboratory" description="Measured index performance and held-out retrieval experiments." />
    <NoticeBox message={error} kind="error" />
    <div className="stack compact">
      <Panel title="FAISS index comparison" detail="Synthetic vectors · systems benchmark">
        {rows.length ? <>
          <Field label="Vector count"><select value={selected} onChange={event => setSize(Number(event.target.value))}>
            {sizes.map(value => <option key={value} value={value}>{number(value)} vectors</option>)}</select></Field>
          <div className="latency-bars" aria-label="p95 single-query latency">{current.map(row => <div className="latency-row" key={row.algorithm}>
            <strong>{row.algorithm.toUpperCase()}</strong><div className="bar-track" aria-hidden="true">
              <div style={{ width: `${(row.latency_ms?.p95 || 0) / max * 100}%` }} /></div>
            <span>{row.latency_ms ? `${row.latency_ms.p95.toFixed(2)} ms` : '—'}</span>
          </div>)}</div>
          <div className="table-wrap"><table><thead><tr><th>Index</th><th>p50</th><th>p99</th><th>ANN Recall@10</th><th>Index file</th><th>Compression</th><th>QPS</th><th>Build time</th></tr></thead>
            <tbody>{current.map(row => <tr key={row.algorithm}><td className="mono">{row.algorithm.toUpperCase()}</td>
              <td>{row.latency_ms ? `${row.latency_ms.p50.toFixed(2)} ms` : '—'}</td>
              <td>{row.latency_ms ? `${row.latency_ms.p99.toFixed(2)} ms` : '—'}</td><td>{pct(row.ann_recall_at_10)}</td>
              <td>{row.serialized_bytes ? mib(row.serialized_bytes) : '—'}</td><td>{row.compression_vs_exact?.toFixed(1) ?? '—'}×</td>
              <td>{row.queries_per_second?.toFixed(0) ?? '—'}</td><td>{row.construction_seconds?.toFixed(1) ?? '—'} s</td></tr>)}</tbody></table></div>
          {current.filter(row => row.skipped).map(row => <p className="muted" key={row.algorithm}>{row.algorithm.toUpperCase()} skipped · {row.skipped}</p>)}
          {([data?.systems, data?.['systems-million']].some(run => run && !run.complete)) && <p role="status">A benchmark run is still writing results.</p>}
        </> : <Empty>No system benchmark artifacts are available.</Empty>}
      </Panel>
      {refinement && <Panel title="Exact shortlist refinement" detail="Synthetic million-vector IVF-PQ run">
        <dl className="facts">
          <div><dt>Shortlist size</dt><dd>{number(refinement.shortlist)}</dd></div>
          <div><dt>ANN Recall@10 after refinement</dt><dd>{pct(refinement.recall_at_10)}</dd></div>
          <div><dt>Refinement path p95</dt><dd>{refinement.latency_ms.p95.toFixed(2)} ms</dd></div>
          <div><dt>Retained float store</dt><dd>{mib(refinement.float_store_bytes)}</dd></div>
        </dl>
      </Panel>}
      <Panel title="Retrieval quality" detail={quality ? `${quality.dataset} · ${quality.identity_count} identities, ${quality.photo_count} photographs · ${quality.context}` : undefined}>
        {quality ? <QualityTable rows={quality.results} /> : <Empty>No retrieval-quality artifact is available.</Empty>}
      </Panel>
      {quality && <>
        <div className="split dashboard-grid">
          <Panel title="Language performance"><QualityTable rows={quality.language} /></Panel>
          <Panel title="Visual robustness"><QualityTable rows={quality.robustness} /></Panel>
          <Panel title="Hard negatives"><QualityTable rows={quality.hard_negatives} /></Panel>
          <Panel title="Feature ablation"><QualityTable rows={quality.ablation} /></Panel>
        </div>
        {learned && <Panel title="Top-candidate confidence" detail={`Brier ${learned.brier?.toFixed(3) ?? '—'} · ECE ${learned.ece?.toFixed(3) ?? '—'}`}>
          {learned.reliability?.length ? <div className="table-wrap"><table>
            <thead><tr><th>Mean predicted</th><th>Observed correct</th><th>Queries</th></tr></thead><tbody>
              {learned.reliability.map((bin, index) => <tr key={index}><td>{pct(bin.mean_prediction)}</td>
                <td>{pct(bin.observed_fraction)}</td><td>{bin.count}</td></tr>)}</tbody></table></div> : <Empty>No calibration bins.</Empty>}
        </Panel>}
        {quality.failed_experiments.map(failure => <NoticeBox message={failure} kind="error" key={failure} />)}
      </>}
    </div>
  </>
}
