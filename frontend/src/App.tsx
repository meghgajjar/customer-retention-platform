import AuthGate from './components/AuthGate'
import { apiFetch } from './apiClient'
import RetentionPanel from './components/RetentionPanel'
import CreateCaseButton from './components/CreateCaseButton'
import BatchPanel from './components/BatchPanel'
import PredictionForm from './components/PredictionForm'
import { useEffect, useState } from 'react'

type RiskLevel = 'Low Risk' | 'Medium Risk' | 'High Risk'

type Prediction = {
  customer_id: string | null
  prediction_id: string
  model_version: string
  created_at: string
  churn_probability: number
  prediction: 0 | 1
  risk_level: RiskLevel
}

type PredictionPage = {
  items: Prediction[]
  limit: number
  offset: number
  has_more: boolean
}

type HistoryProps = {
  canWrite: boolean
  customerId: string
  risk: string
  offset: number
  onPageChange: (offset: number) => void
}

const PAGE_SIZE = 10

function HistoryTable({ risk, offset, customerId, onPageChange, canWrite }: HistoryProps) {
  const [page, setPage] = useState<PredictionPage | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({
      limit: String(PAGE_SIZE),
      offset: String(offset),
    })

    if (risk) params.set('risk_level', risk)
    if (customerId) params.set('customer_id', customerId)

    async function loadHistory() {
      try {
        const response = await apiFetch(`/api/v1/predictions?${params}`, {
          signal: controller.signal,
        })

        if (!response.ok) {
          throw new Error(`History request failed (HTTP ${response.status}).`)
        }

        const data: PredictionPage = await response.json()

        if (!controller.signal.aborted) {
          setPage(data)
        }
      } catch (caught) {
        if (!controller.signal.aborted) {
          setError(
            caught instanceof Error ? caught.message : 'Unable to load history.',
          )
        }
      }
    }

    void loadHistory()
    return () => controller.abort()
  }, [risk, offset, customerId])

  if (error) {
    return (
      <div className="notice error" role="alert">
        <strong>Could not load predictions</strong>
        <p>{error} Check that the backend is running, then select Refresh.</p>
      </div>
    )
  }

  if (!page) {
    return <div className="notice" role="status">Loading predictions…</div>
  }

  return (
    <>
      {page.items.length === 0 ? (
        <div className="notice" role="status">
          No predictions found for this page and filter.
        </div>
      ) : (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">Saved customer churn predictions</caption>
            <thead>
              <tr>
                <th scope="col">Customer ID</th>
                <th scope="col">Prediction ID</th>
                <th scope="col">Created</th>
                <th scope="col">Churn probability</th>
                <th scope="col">Risk level</th>
                <th scope="col">Prediction</th>
                <th scope="col">Model</th>
                {canWrite && <th scope="col">Follow-up</th>}
              </tr>
            </thead>
            <tbody>
              {page.items.map((item) => (
                <tr key={item.prediction_id}>
                  <td>{item.customer_id ?? "Unassigned"}</td>
                  <td className="identifier">{item.prediction_id}</td>
                  <td>
                    <time dateTime={item.created_at}>
                      {new Date(item.created_at).toLocaleString()}
                    </time>
                  </td>
                  <td>
                    <strong>{(item.churn_probability * 100).toFixed(1)}%</strong>
                  </td>
                  <td>
                    <span className={`badge ${item.risk_level.split(' ')[0].toLowerCase()}`}>
                      {item.risk_level}
                    </span>
                  </td>
                  <td>{item.prediction === 1 ? 'Likely to churn' : 'Unlikely to churn'}</td>
                  <td>{item.model_version}</td>
                  {canWrite && (
                    <td>
                      <CreateCaseButton
                        predictionId={item.prediction_id}
                        customerId={item.customer_id}
                        riskLevel={item.risk_level}
                      />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <footer className="pagination">
        <span>
          Page {Math.floor(offset / PAGE_SIZE) + 1}
          {' · '}{page.items.length} results on this page
        </span>
        <div className="actions">
          <button
            disabled={offset === 0}
            onClick={() => onPageChange(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            disabled={!page.has_more}
            onClick={() => onPageChange(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      </footer>
    </>
  )
}

function Dashboard({ canWrite }: { canWrite: boolean }) {
  const [query, setQuery] = useState({
    risk: '',
    offset: 0,
    customerId: '',
  })
  const [customerSearch, setCustomerSearch] = useState('')
  const [refresh, setRefresh] = useState(0)

  return (
    <main className="shell">
      <header className="page-header">
        <div>
          <p className="eyebrow">CUSTOMER RETENTION</p>
          <h1>Prediction history</h1>
          <p className="subtitle">
            Review saved churn predictions and prioritize customer follow-up.
          </p>
        </div>
        <button
          className="primary"
          onClick={() => setRefresh((value) => value + 1)}
        >
          Refresh
        </button>
      </header>

      {canWrite && (
        <PredictionForm
          onSaved={() => {
            setQuery({ risk: '', offset: 0, customerId: '' })
            setCustomerSearch('')
            setRefresh((value) => value + 1)
          }}
        />
      )}

      <BatchPanel canWrite={canWrite} onFinished={() => setRefresh((value) => value + 1)} />

      <section className="panel" aria-label="Prediction history">
        <div className="toolbar">
          <div>
            <h2>Saved predictions</h2>
            <p>Newest first · Dates shown in your local time</p>
          </div>
          <form
            className="customer-search"
            onSubmit={(event) => {
              event.preventDefault()
              setQuery((current) => ({
                ...current,
                customerId: customerSearch.trim(),
                offset: 0,
              }))
            }}
          >
            <label className="filter">
              Customer ID (exact match)
              <input
                type="text"
                maxLength={64}
                placeholder="e.g. DEMO-001"
                value={customerSearch}
                onChange={(event) => setCustomerSearch(event.target.value)}
              />
            </label>
            <button type="submit">Apply</button>
            <button
              type="button"
              onClick={() => {
                setCustomerSearch('')
                setQuery((current) => ({
                  ...current,
                  customerId: '',
                  offset: 0,
                }))
              }}
            >
              Clear
            </button>
          </form>

          <label className="filter">
            Risk level
            <select
              value={query.risk}
              onChange={(event) =>
                setQuery((current) => ({
                  ...current,
                  risk: event.target.value,
                  offset: 0,
                }))
              }
            >
              <option value="">All risk levels</option>
              <option value="High Risk">High Risk</option>
              <option value="Medium Risk">Medium Risk</option>
              <option value="Low Risk">Low Risk</option>
            </select>
          </label>
        </div>

        <HistoryTable
          canWrite={canWrite}
          key={`${query.customerId}:${query.risk}:${query.offset}:${refresh}`}
          customerId={query.customerId}
          risk={query.risk}
          offset={query.offset}
          onPageChange={(offset) =>
            setQuery((current) => ({ ...current, offset }))
          }
        />
      </section>

      <RetentionPanel canWrite={canWrite} />

      <p className="footnote">
        Risk categories: Low below 35%, Medium from 35% to below 65%,
        High at 65% or above. The binary prediction uses a separate 50% threshold.
      </p>
    </main>
  )
}


export default function App() {
  return (
    <AuthGate>
      {(user) => <Dashboard canWrite={user.role === 'analyst'} />}
    </AuthGate>
  )
}
