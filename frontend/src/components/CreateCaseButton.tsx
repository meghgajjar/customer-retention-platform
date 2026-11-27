import { apiFetch } from '../apiClient'
import { useState } from 'react'

type Props = {
  predictionId: string
  customerId: string | null
  riskLevel: string
  onCreated?: (caseId: string) => void
}

export default function CreateCaseButton({
  predictionId,
  customerId,
  riskLevel,
  onCreated,
}: Props) {
  const [saving, setSaving] = useState(false)
  const [caseId, setCaseId] = useState('')
  const [error, setError] = useState('')

  async function createCase() {
    if (!customerId || saving || caseId) return

    setSaving(true)
    setError('')

    const priority =
      riskLevel === 'High Risk'
        ? 'high'
        : riskLevel === 'Medium Risk'
          ? 'medium'
          : 'low'

    try {
      const response = await apiFetch('/api/v1/cases', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source_prediction_id: predictionId,
          title: `Follow up with ${customerId}`,
          priority,
        }),
      })

      const body = await response.json()

      if (!response.ok) {
        throw new Error(
          typeof body.detail === 'string'
            ? body.detail
            : `Could not create follow-up (HTTP ${response.status}).`,
        )
      }

      setCaseId(body.case_id)
      onCreated?.(body.case_id)
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : 'Unable to create follow-up.',
      )
    } finally {
      setSaving(false)
    }
  }

  if (!customerId) {
    return <span className="case-muted">Customer ID required</span>
  }

  return (
    <div className="case-action">
      <button
        type="button"
        disabled={saving || Boolean(caseId)}
        onClick={() => void createCase()}
      >
        {saving ? 'Creating…' : caseId ? 'Follow-up created' : 'Create follow-up'}
      </button>

      {caseId && (
        <p className="case-action-message" role="status">
          Case ID: <span className="identifier">{caseId}</span>
        </p>
      )}

      {error && (
        <p className="case-action-message case-action-error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
