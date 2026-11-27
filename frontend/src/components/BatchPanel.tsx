import { apiFetch } from '../apiClient'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

type JobStatus = {
  job_id: string
  filename: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  total_rows: number
  processed_rows: number
  succeeded_rows: number
  failed_rows: number
  pending_rows: number
  error_message: string | null
}

type BatchRow = {
  row_number: number
  customer_id: string | null
  status: 'pending' | 'succeeded' | 'failed'
  error_message: string | null
  prediction: {
    churn_probability: number
    risk_level: string
    prediction: 0 | 1
  } | null
}

type RowPage = {
  items: BatchRow[]
  has_more: boolean
}

type Props = {
  onFinished: () => void
}

const PAGE_SIZE = 10
const STORAGE_KEY = 'retention-last-batch'
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await apiFetch(url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const message =
      typeof body?.detail === 'string'
        ? body.detail
        : `Request failed (HTTP ${response.status}).`
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

function rememberedJob(): string {
  try {
    const value = localStorage.getItem(STORAGE_KEY) ?? ''
    return UUID_PATTERN.test(value) ? value : ''
  } catch {
    return ''
  }
}

function BatchMonitor({
  jobId,
  onFinished,
}: Props & { jobId: string }) {
  const [job, setJob] = useState<JobStatus | null>(null)
  const [page, setPage] = useState<RowPage | null>(null)
  const [filter, setFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const notified = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined

    async function poll() {
      try {
        const status = await request<JobStatus>(
          `/api/v1/batch-jobs/${jobId}`,
          { signal: controller.signal },
        )

        const params = new URLSearchParams({
          limit: String(PAGE_SIZE),
          offset: String(offset),
        })
        if (filter) params.set('status', filter)

        const rows = await request<RowPage>(
          `/api/v1/batch-jobs/${jobId}/rows?${params}`,
          { signal: controller.signal },
        )

        if (controller.signal.aborted) return

        setJob(status)
        setPage(rows)
        setError('')

        const finished =
          status.status === 'completed' || status.status === 'failed'

        if (finished && !notified.current) {
          notified.current = true
          onFinished()
        }

        if (!finished) timer = setTimeout(() => void poll(), 2000)
      } catch (caught) {
        if (controller.signal.aborted) return
        setError(
          caught instanceof Error ? caught.message : 'Unable to load batch.',
        )
        timer = setTimeout(() => void poll(), 5000)
      }
    }

    void poll()

    return () => {
      controller.abort()
      if (timer) clearTimeout(timer)
    }
  }, [jobId, filter, offset, refresh, onFinished])

  function changePage(nextOffset: number) {
    setOffset(nextOffset)
    setPage(null)
  }

  return (
    <div className="batch-monitor">
      <div className="batch-job-heading">
        <div>
          <h3>{job?.filename ?? 'Loading batch…'}</h3>
          <p className="batch-id">Job ID: {jobId}</p>
        </div>
        <button
          type="button"
          onClick={() => {
            setError('')
            setRefresh((value) => value + 1)
          }}
        >
          Refresh batch
        </button>
      </div>

      {error && (
        <p className="form-error" role="alert">
          {error} Retrying in a few seconds. Previously shown results may be stale.
        </p>
      )}

      {job && (
        <>
          <div className="batch-summary" aria-live="polite">
            <strong>Status: {job.status}</strong>
            <span>{job.processed_rows} / {job.total_rows} processed</span>
            <span>{job.succeeded_rows} successful</span>
            <span>{job.failed_rows} invalid</span>
            <span>{job.pending_rows} pending</span>
          </div>

          <progress
            className="batch-progress"
            value={job.processed_rows}
            max={job.total_rows}
            aria-label="Customer rows processed"
          />

          {job.status === 'queued' && (
            <p className="form-description">Waiting for processing to begin.</p>
          )}
          {job.status === 'completed' && job.failed_rows > 0 && (
            <p className="form-description">
              Processing finished with row errors. Select Failed to review them.
            </p>
          )}
          {job.error_message && (
            <p className="form-error" role="alert">{job.error_message}</p>
          )}
        </>
      )}

      {job && (job.status === 'completed' || job.status === 'failed') && (
        <p>
          <a
            className="batch-download"
            href={`/api/v1/batch-jobs/${jobId}/results.csv`}
            download
          >
            Download all results (CSV)
          </a>
        </p>
      )}

      <div className="batch-results-heading">
        <h3>Row results</h3>
        <label className="filter">
          Row status
          <select
            value={filter}
            onChange={(event) => {
              setFilter(event.target.value)
              setOffset(0)
              setPage(null)
            }}
          >
            <option value="">All rows</option>
            <option value="succeeded">Successful</option>
            <option value="failed">Failed</option>
            <option value="pending">Pending</option>
          </select>
        </label>
      </div>

      {!page ? (
        <p className="notice" role="status">Loading rows…</p>
      ) : page.items.length === 0 ? (
        <p className="notice" role="status">No rows match this page and filter.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">Batch prediction results</caption>
            <thead>
              <tr>
                <th scope="col">Row</th>
                <th scope="col">Customer</th>
                <th scope="col">Status</th>
                <th scope="col">Churn probability</th>
                <th scope="col">Risk</th>
                <th scope="col">Error</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((row) => (
                <tr key={row.row_number}>
                  <td>{row.row_number}</td>
                  <td>{row.customer_id ?? 'Unassigned'}</td>
                  <td>{row.status}</td>
                  <td>
                    {row.prediction
                      ? `${(row.prediction.churn_probability * 100).toFixed(1)}%`
                      : '—'}
                  </td>
                  <td>
                    {row.prediction ? (
                      <span
                        className={`badge ${row.prediction.risk_level
                          .split(' ')[0].toLowerCase()}`}
                      >
                        {row.prediction.risk_level}
                      </span>
                    ) : '—'}
                  </td>
                  <td className="batch-error-cell">
                    {row.error_message ?? '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="pagination">
        <span>Page {Math.floor(offset / PAGE_SIZE) + 1}</span>
        <div className="actions">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => changePage(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            type="button"
            disabled={!page?.has_more}
            onClick={() => changePage(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      </div>
    </div>
  )
}

export default function BatchPanel({
  onFinished,
  canWrite,
}: Props & { canWrite: boolean }) {
  const [jobId, setJobId] = useState(rememberedJob)
  const [jobInput, setJobInput] = useState(jobId)
  const [file, setFile] = useState<File | null>(null)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')

  function openJob(value: string) {
    setJobId(value)
    setJobInput(value)
    try {
      localStorage.setItem(STORAGE_KEY, value)
    } catch {
      // The interface still works if browser storage is unavailable.
    }
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canWrite || uploading) return
    setError('')

    if (!file || !file.name.toLowerCase().endsWith('.csv')) {
      setError('Choose a CSV file.')
      return
    }
    if (file.size > 5 * 1024 * 1024) {
      setError('Choose a CSV no larger than 5 MiB.')
      return
    }

    setUploading(true)
    const body = new FormData()
    body.append('file', file)

    try {
      const accepted = await request<{ job_id: string }>(
        '/api/v1/batch-jobs',
        { method: 'POST', body },
      )
      openJob(accepted.job_id)
    } catch (caught) {
      setError(
        caught instanceof Error ? caught.message : 'Upload failed.',
      )
    } finally {
      setUploading(false)
    }
  }

  return (
    <section className="panel batch-panel" aria-labelledby="batch-title">
      <div className="toolbar">
        <div>
          <h2 id="batch-title">Batch predictions</h2>
          <p>Upload customers, track progress, and review individual results.</p>
        </div>
      </div>

      <div className="batch-controls">
        {canWrite && (
          <>
            <form className="batch-upload" onSubmit={(event) => void upload(event)}>
              <label className="filter">
                Customer CSV
                <input
                  type="file"
                  accept=".csv,text/csv"
                  disabled={uploading}
                  required
                  onChange={(event) => {
                    setFile(event.target.files?.[0] ?? null)
                    setError('')
                  }}
                />
              </label>
              <button className="primary" type="submit" disabled={uploading || !file}>
                {uploading ? 'Uploading…' : 'Upload and predict'}
              </button>
            </form>

            <p className="form-description">
              UTF-8 CSV · Up to 5 MiB and 10,000 rows · Customer features only,
              without the Churn label. Blank TotalCharges values are supported.
            </p>
          </>
        )}

        <form
          className="batch-open"
          onSubmit={(event) => {
            event.preventDefault()
            const value = jobInput.trim()
            if (!UUID_PATTERN.test(value)) {
              setError('Enter a valid job ID.')
              return
            }
            setError('')
            openJob(value)
          }}
        >
          <label className="filter">
            Open a saved job
            <input
              type="text"
              value={jobInput}
              placeholder="Paste a job ID"
              maxLength={36}
              required
              disabled={uploading}
              onChange={(event) => setJobInput(event.target.value)}
            />
          </label>
          <button type="submit" disabled={uploading}>Open job</button>
        </form>

        {error && <p className="form-error" role="alert">{error}</p>}
      </div>

      {jobId && (
        <BatchMonitor key={jobId} jobId={jobId} onFinished={onFinished} />
      )}
    </section>
  )
}
