import { apiFetch } from '../apiClient'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'

type Status = 'open' | 'in_progress' | 'resolved'
type Priority = 'low' | 'medium' | 'high'

type RetentionCase = {
  case_id: string
  customer_id: string
  title: string
  status: Status
  priority: Priority
  version: number
  resolved_at: string | null
}

type Note = {
  note_id: string
  body: string
  created_at: string
}

type Page<T> = {
  items: T[]
  has_more: boolean
}

const PAGE_SIZE = 10

async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await apiFetch(url, options)
  const body = await response.json()

  if (!response.ok) {
    throw new Error(
      typeof body.detail === 'string'
        ? body.detail
        : `Request failed (HTTP ${response.status}). Check the entered values.`,
    )
  }

  return body as T
}

function mutation(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

function Notes({
  caseId,
  version,
}: {
  caseId: string
  version: number
}) {
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page<Note> | null>(null)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({
      limit: String(PAGE_SIZE),
      offset: String(offset),
    })

    void api<Page<Note>>(
      `/api/v1/cases/${caseId}/notes?${params}`,
      { signal: controller.signal },
    ).then((result) => {
      if (!controller.signal.aborted) {
        setPage(result)
        setError('')
      }
    }).catch((caught) => {
      if (!controller.signal.aborted) {
        setError(caught instanceof Error ? caught.message : 'Unable to load notes.')
      }
    })

    return () => controller.abort()
  }, [caseId, version, offset, refresh])

  return (
    <div>
      <h4>Notes — newest first</h4>
      {error ? (
        <div className="form-error" role="alert">
          <p>{error}</p>
          <button type="button" onClick={() => setRefresh((value) => value + 1)}>
            Retry notes
          </button>
        </div>
      ) : !page ? (
        <p role="status">Loading notes…</p>
      ) : page.items.length === 0 ? (
        <p>No notes on this page.</p>
      ) : (
        <ul className="retention-notes">
          {page.items.map((note) => (
            <li key={note.note_id}>
              <time dateTime={note.created_at}>
                {new Date(note.created_at).toLocaleString()}
              </time>
              <p>{note.body}</p>
            </li>
          ))}
        </ul>
      )}
      <div className="pagination">
        <span>Notes page {Math.floor(offset / PAGE_SIZE) + 1}</span>
        <div className="actions">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => {
              setPage(null)
              setOffset(Math.max(0, offset - PAGE_SIZE))
            }}
          >
            Previous
          </button>
          <button
            type="button"
            disabled={!page?.has_more || Boolean(error)}
            onClick={() => {
              setPage(null)
              setOffset(offset + PAGE_SIZE)
            }}
          >
            Next
          </button>
        </div>
      </div>
    </div>
  )
}

function CaseEditor({
  initial,
  onChanged,
  canWrite,
}: {
  initial: RetentionCase
  onChanged: () => void
  canWrite: boolean
}) {
  const [record, setRecord] = useState(initial)
  const [title, setTitle] = useState(initial.title)
  const [status, setStatus] = useState<Status>(initial.status)
  const [priority, setPriority] = useState<Priority>(initial.priority)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [notesRevision, setNotesRevision] = useState(0)

  async function saveCase(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canWrite || busy) return
    setBusy(true)
    setError('')
    setMessage('')

    try {
      const updated = await api<RetentionCase>(
        `/api/v1/cases/${record.case_id}`,
        mutation('PATCH', {
          expected_version: record.version,
          title: title.trim(),
          status,
          priority,
        }),
      )
      setRecord(updated)
      setTitle(updated.title)
      setStatus(updated.status)
      setPriority(updated.priority)
      setMessage('Case updated.')
      onChanged()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to save case.')
    } finally {
      setBusy(false)
    }
  }

  async function addNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canWrite || busy || !note.trim()) return
    setBusy(true)
    setError('')
    setMessage('')

    try {
      const result = await api<{ note: Note; case: RetentionCase }>(
        `/api/v1/cases/${record.case_id}/notes`,
        mutation('POST', {
          expected_version: record.version,
          body: note.trim(),
        }),
      )
      setRecord(result.case)
      setNote('')
      setNotesRevision((value) => value + 1)
      setMessage('Note saved.')
      onChanged()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to save note.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <p className="batch-id">Case ID: {record.case_id}</p>
      <p>Customer: <strong>{record.customer_id}</strong></p>

      {error && (
        <p className="form-error" role="alert">
          {error} If the case changed, copy any unsaved text before selecting
          Reload case.
        </p>
      )}
      {message && <p className="retention-success" role="status">{message}</p>}

      {canWrite && (
        <form onSubmit={(event) => void saveCase(event)}>
          <fieldset disabled={busy || record.status === 'resolved'}>
            <div className="form-grid">
              <label>
                Title
                <input
                  value={title}
                  maxLength={200}
                  required
                  onChange={(event) => setTitle(event.target.value)}
                />
              </label>
              <label>
                Status
                <select
                  value={status}
                  onChange={(event) => setStatus(event.target.value as Status)}
                >
                  <option value="open">Open</option>
                  <option value="in_progress">In progress</option>
                  <option value="resolved">Resolved</option>
                </select>
              </label>
              <label>
                Priority
                <select
                  value={priority}
                  onChange={(event) => setPriority(event.target.value as Priority)}
                >
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                </select>
              </label>
            </div>
            {status === 'resolved' && record.status !== 'resolved' && (
              <p className="form-description">
                Saving will close this case to further edits. You can still add notes.
              </p>
            )}
            <button className="primary" type="submit" disabled={!title.trim()}>
              Save case
            </button>
          </fieldset>
        </form>
      )}

      {!canWrite && (
        <div className="form-grid">
          <p><strong>Title:</strong> {record.title}</p>
          <p><strong>Status:</strong> {record.status.replace('_', ' ')}</p>
          <p><strong>Priority:</strong> {record.priority}</p>
        </div>
      )}

      {record.status === 'resolved' && (
        <p className="form-description">
          This follow-up is resolved. Resolution does not establish whether
          the customer was retained.
        </p>
      )}

      {canWrite && (
        <form className="retention-note-form" onSubmit={(event) => void addNote(event)}>
          <label className="filter">
            Add a follow-up note
            <textarea
              value={note}
              maxLength={5000}
              rows={4}
              required
              disabled={busy}
              placeholder="Record contact attempts, actions, or observed outcomes."
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <button type="submit" disabled={busy || !note.trim()}>
            Add note
          </button>
        </form>
      )}

      <Notes
        key={`${record.case_id}:${notesRevision}`}
        caseId={record.case_id}
        version={record.version}
      />
    </div>
  )
}

function CaseDetail({
  caseId,
  onChanged,
  canWrite,
}: {
  caseId: string
  onChanged: () => void
  canWrite: boolean
}) {
  const [record, setRecord] = useState<RetentionCase | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void api<RetentionCase>(
      `/api/v1/cases/${caseId}`,
      { signal: controller.signal },
    ).then((result) => {
      if (!controller.signal.aborted) setRecord(result)
    }).catch((caught) => {
      if (!controller.signal.aborted) {
        setError(caught instanceof Error ? caught.message : 'Unable to load case.')
      }
    })
    return () => controller.abort()
  }, [caseId])

  if (error) return <p className="form-error" role="alert">{error}</p>
  if (!record) return <p role="status">Loading case…</p>

  return <CaseEditor initial={record} onChanged={onChanged} canWrite={canWrite} />
}

export default function RetentionPanel({
  canWrite,
}: { canWrite: boolean }) {
  const [filter, setFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page<RetentionCase> | null>(null)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [selected, setSelected] = useState('')
  const [detailRevision, setDetailRevision] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({
      limit: String(PAGE_SIZE),
      offset: String(offset),
    })
    if (filter) params.set('status', filter)

    void api<Page<RetentionCase>>(
      `/api/v1/cases?${params}`,
      { signal: controller.signal },
    ).then((result) => {
      if (!controller.signal.aborted) {
        setPage(result)
        setError('')
      }
    }).catch((caught) => {
      if (!controller.signal.aborted) {
        setError(caught instanceof Error ? caught.message : 'Unable to load cases.')
      }
    })

    return () => controller.abort()
  }, [filter, offset, refresh])

  return (
    <section className="panel retention-panel" aria-labelledby="retention-title">
      <div className="toolbar">
        <div>
          <h2 id="retention-title">Retention cases</h2>
          <p>Track customer follow-ups and record actions.</p>
        </div>
        <label className="filter">
          Case status
          <select
            value={filter}
            onChange={(event) => {
              setFilter(event.target.value)
              setOffset(0)
              setPage(null)
            }}
          >
            <option value="">All cases</option>
            <option value="open">Open</option>
            <option value="in_progress">In progress</option>
            <option value="resolved">Resolved</option>
          </select>
        </label>
        <button type="button" onClick={() => setRefresh((value) => value + 1)}>
          Refresh cases
        </button>
      </div>

      {error ? (
        <p className="notice error" role="alert">{error}</p>
      ) : !page ? (
        <p className="notice" role="status">Loading cases…</p>
      ) : page.items.length === 0 ? (
        <p className="notice">No cases match this page and filter.</p>
      ) : (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">Customer retention cases</caption>
            <thead>
              <tr>
                <th scope="col">Customer</th>
                <th scope="col">Title</th>
                <th scope="col">Status</th>
                <th scope="col">Priority</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((item) => (
                <tr key={item.case_id}>
                  <td>{item.customer_id}</td>
                  <td className="retention-title-cell">{item.title}</td>
                  <td>{item.status.replace('_', ' ')}</td>
                  <td>{item.priority}</td>
                  <td>
                    <button type="button" onClick={() => setSelected(item.case_id)}>
                      {selected === item.case_id ? 'Selected' : canWrite ? 'Manage' : 'View'}
                    </button>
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
            onClick={() => {
              setPage(null)
              setOffset(Math.max(0, offset - PAGE_SIZE))
            }}
          >
            Previous
          </button>
          <button
            type="button"
            disabled={!page?.has_more || Boolean(error)}
            onClick={() => {
              setPage(null)
              setOffset(offset + PAGE_SIZE)
            }}
          >
            Next
          </button>
        </div>
      </div>

      {selected && (
        <div className="retention-detail">
          <div className="batch-job-heading">
            <h3>{canWrite ? 'Manage follow-up' : 'View follow-up'}</h3>
            <button
              type="button"
              onClick={() => setDetailRevision((value) => value + 1)}
            >
              Reload case
            </button>
          </div>
          {canWrite && (
            <p className="form-description">
              Reloading discards unsaved edits in this form.
            </p>
          )}
          <CaseDetail
            key={`${selected}:${detailRevision}`}
            caseId={selected}
            canWrite={canWrite}
            onChanged={() => setRefresh((value) => value + 1)}
          />
        </div>
      )}
    </section>
  )
}
