import { apiFetch } from '../apiClient'
import { useState } from 'react'
import type { FormEvent } from 'react'

const selectFields = [
  { name: 'gender', label: 'Gender', options: ['Female', 'Male'] },
  { name: 'SeniorCitizen', label: 'Senior citizen', options: ['0', '1'] },
  { name: 'Partner', label: 'Partner', options: ['Yes', 'No'] },
  { name: 'Dependents', label: 'Dependents', options: ['Yes', 'No'] },
  { name: 'PhoneService', label: 'Phone service', options: ['Yes', 'No'] },
  { name: 'MultipleLines', label: 'Multiple lines', options: ['No', 'Yes', 'No phone service'] },
  { name: 'InternetService', label: 'Internet service', options: ['DSL', 'Fiber optic', 'No'] },
  { name: 'OnlineSecurity', label: 'Online security', options: ['No', 'Yes', 'No internet service'] },
  { name: 'OnlineBackup', label: 'Online backup', options: ['No', 'Yes', 'No internet service'] },
  { name: 'DeviceProtection', label: 'Device protection', options: ['No', 'Yes', 'No internet service'] },
  { name: 'TechSupport', label: 'Technical support', options: ['No', 'Yes', 'No internet service'] },
  { name: 'StreamingTV', label: 'Streaming TV', options: ['No', 'Yes', 'No internet service'] },
  { name: 'StreamingMovies', label: 'Streaming movies', options: ['No', 'Yes', 'No internet service'] },
  { name: 'Contract', label: 'Contract', options: ['Month-to-month', 'One year', 'Two year'] },
  { name: 'PaperlessBilling', label: 'Paperless billing', options: ['Yes', 'No'] },
  {
    name: 'PaymentMethod',
    label: 'Payment method',
    options: [
      'Electronic check',
      'Mailed check',
      'Bank transfer (automatic)',
      'Credit card (automatic)',
    ],
  },
] as const

type SelectKey = (typeof selectFields)[number]['name']
type Selections = Record<SelectKey, string>

const internetFields: SelectKey[] = [
  'OnlineSecurity', 'OnlineBackup', 'DeviceProtection',
  'TechSupport', 'StreamingTV', 'StreamingMovies',
]

const numericFields = [
  { name: 'tenure', label: 'Tenure (months)', step: '1', required: true },
  { name: 'MonthlyCharges', label: 'Monthly charges', step: '0.01', required: true },
  { name: 'TotalCharges', label: 'Total charges (optional)', step: '0.01', required: false },
] as const

type NumericKey = (typeof numericFields)[number]['name']

type PredictionResult = {
  prediction_id: string
  churn_probability: number
  risk_level: 'Low Risk' | 'Medium Risk' | 'High Risk'
}

type ApiError = {
  detail?: string | { loc: (string | number)[]; msg: string }[]
}

export default function PredictionForm({ onSaved }: { onSaved: () => void }) {
  const [selections, setSelections] = useState<Selections>({
    gender: 'Female',
    SeniorCitizen: '0',
    Partner: 'Yes',
    Dependents: 'No',
    PhoneService: 'No',
    MultipleLines: 'No phone service',
    InternetService: 'DSL',
    OnlineSecurity: 'No',
    OnlineBackup: 'Yes',
    DeviceProtection: 'No',
    TechSupport: 'No',
    StreamingTV: 'No',
    StreamingMovies: 'No',
    Contract: 'Month-to-month',
    PaperlessBilling: 'Yes',
    PaymentMethod: 'Electronic check',
  })

  const [numbers, setNumbers] = useState<Record<NumericKey, string>>({
    tenure: '1',
    MonthlyCharges: '29.85',
    TotalCharges: '29.85',
  })
  const [customerId, setCustomerId] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<PredictionResult | null>(null)

  function updateSelection(name: SelectKey, value: string) {
    setSelections((current) => {
      const next = { ...current, [name]: value }

      if (name === 'PhoneService') {
        next.MultipleLines = value === 'No' ? 'No phone service' : 'No'
      }

      if (name === 'InternetService') {
        for (const field of internetFields) {
          if (value === 'No') {
            next[field] = 'No internet service'
          } else if (next[field] === 'No internet service') {
            next[field] = 'No'
          }
        }
      }

      return next
    })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return

    setSubmitting(true)
    setError('')
    setResult(null)

    const payload = {
      customer_id: customerId.trim() || null,
      ...selections,
      SeniorCitizen: Number(selections.SeniorCitizen),
      tenure: Number(numbers.tenure),
      MonthlyCharges: Number(numbers.MonthlyCharges),
      TotalCharges: numbers.TotalCharges.trim() === ''
        ? null
        : Number(numbers.TotalCharges),
    }

    try {
      const response = await apiFetch('/api/v1/predictions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })

      if (!response.ok) {
        const body: ApiError | null = await response.json().catch(() => null)
        let message = `Prediction request failed (HTTP ${response.status}).`

        if (typeof body?.detail === 'string') {
          message = body.detail
        } else if (Array.isArray(body?.detail)) {
          message = body.detail.map((item) => {
            const field = item.loc.filter((part) => part !== 'body').join('.')
            return `${field || 'Customer details'}: ${item.msg}`
          }).join(' ')
        }

        throw new Error(message)
      }

      const saved: PredictionResult = await response.json()
      setResult(saved)
      onSaved()
    } catch (caught) {
      setError(
        caught instanceof Error ? caught.message : 'Unable to submit prediction.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <details className="panel prediction-form">
      <summary>Create a new prediction</summary>
      <form onSubmit={submit}>
        <p className="form-description">
          Prefilled with a sample customer. Change the details as needed.
          Leave total charges blank if unknown.
        </p>

        <fieldset disabled={submitting}>
          <legend className="sr-only">Customer details</legend>
          <div className="form-grid">
            <label>
              Customer ID (optional)
              <input
                type="text"
                maxLength={64}
                value={customerId}
                placeholder="e.g. DEMO-001"
                onChange={(event) => setCustomerId(event.target.value)}
                aria-describedby="customer-id-help"
              />
              <small id="customer-id-help">
                Reuse the same ID for this customer.
                Start with a letter or number; use letters, numbers,
                hyphens, or underscores.
              </small>
            </label>
            {selectFields.map((field) => {
              const isInternetField = internetFields.includes(field.name)
              const disabled =
                (field.name === 'MultipleLines' && selections.PhoneService === 'No') ||
                (isInternetField && selections.InternetService === 'No')

              const options = field.options.filter((option) => {
                if (field.name === 'MultipleLines' && selections.PhoneService === 'Yes') {
                  return option !== 'No phone service'
                }
                if (isInternetField && selections.InternetService !== 'No') {
                  return option !== 'No internet service'
                }
                return true
              })

              return (
                <label key={field.name}>
                  {field.label}
                  <select
                    value={selections[field.name]}
                    disabled={disabled}
                    onChange={(event) =>
                      updateSelection(field.name, event.target.value)
                    }
                  >
                    {options.map((option) => (
                      <option key={option} value={option}>
                        {field.name === 'SeniorCitizen'
                          ? option === '1' ? 'Yes' : 'No'
                          : option}
                      </option>
                    ))}
                  </select>
                </label>
              )
            })}

            {numericFields.map((field) => (
              <label key={field.name}>
                {field.label}
                <input
                  type="number"
                  min="0"
                  step={field.step}
                  required={field.required}
                  value={numbers[field.name]}
                  onChange={(event) =>
                    setNumbers((current) => ({
                      ...current,
                      [field.name]: event.target.value,
                    }))
                  }
                />
              </label>
            ))}
          </div>

          <button className="primary" type="submit">
            {submitting ? 'Saving prediction…' : 'Predict and save'}
          </button>
        </fieldset>

        {error && <p className="form-error" role="alert">{error}</p>}

        {result && (
          <div className="form-success" role="status">
            <strong>
              Saved: {(result.churn_probability * 100).toFixed(1)}% churn probability
              {' · '}{result.risk_level}
            </strong>
            <p>Prediction ID: {result.prediction_id}</p>
          </div>
        )}
      </form>
    </details>
  )
}
