export const SESSION_EXPIRED_EVENT = 'retention-session-expired'

function csrfToken(): string | null {
  const entry = document.cookie
    .split('; ')
    .find((value) => value.startsWith('retention_csrf='))

  if (!entry) return null

  try {
    return decodeURIComponent(entry.substring('retention_csrf='.length))
  } catch {
    return null
  }
}

export async function apiFetch(
  url: string,
  options: RequestInit = {},
): Promise<Response> {
  if (!url.startsWith('/api/')) {
    throw new Error('API requests must use a local /api/ path.')
  }

  const headers = new Headers(options.headers)
  headers.set('X-Requested-With', 'customer-retention')

  const method = (options.method ?? 'GET').toUpperCase()
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const token = csrfToken()
    if (token) headers.set('X-CSRF-Token', token)
  }

  const response = await fetch(url, {
    ...options,
    headers,
    credentials: 'same-origin',
    mode: 'same-origin',
  })

  if (response.status === 401 && !url.startsWith('/api/v1/auth/')) {
    window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT))
  }

  return response
}
