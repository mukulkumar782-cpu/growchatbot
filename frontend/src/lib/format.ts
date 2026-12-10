export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

/**
 * The backend appends "Last updated from sources: YYYY-MM-DD" to factual
 * answers. Split it out so the UI can style it as metadata instead of prose.
 */
export function splitLastUpdated(text: string): {
  body: string
  updated: string | null
} {
  const marker = 'Last updated from sources:'
  const index = text.lastIndexOf(marker)
  if (index === -1) {
    return { body: text.trim(), updated: null }
  }
  return {
    body: text.slice(0, index).trim(),
    updated: text.slice(index + marker.length).trim() || null,
  }
}

export function formatMs(value: number): string {
  return `${Math.round(value)} ms`
}
