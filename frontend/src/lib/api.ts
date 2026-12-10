import type { ChatResponse, Health } from './types'

interface StreamHandlers {
  onDelta: (text: string) => void
  onFinal: (response: ChatResponse) => void
}

export async function fetchExamples(): Promise<string[]> {
  const response = await fetch('/api/examples')
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  const data = (await response.json()) as { questions?: unknown }
  if (
    !Array.isArray(data.questions) ||
    !data.questions.every((question) => typeof question === 'string')
  ) {
    throw new Error('Malformed examples payload')
  }
  return data.questions
}

export async function fetchHealth(): Promise<Health> {
  const response = await fetch('/api/health')
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return (await response.json()) as Health
}

export async function postChat(message: string): Promise<ChatResponse> {
  const response = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return (await response.json()) as ChatResponse
}

interface ParsedEvent {
  event: string
  data: string
}

function parseEvent(raw: string): ParsedEvent {
  let event = 'message'
  const data: string[] = []

  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      event = line.slice('event:'.length).trim()
    } else if (line.startsWith('data:')) {
      data.push(line.slice('data:'.length).trimStart())
    }
  }

  return { event, data: data.join('\n') }
}

function drainEvents(
  buffer: string,
  dispatch: (event: ParsedEvent) => void,
): string {
  const boundary = /\r?\n\r?\n/
  let match = boundary.exec(buffer)

  while (match !== null) {
    const raw = buffer.slice(0, match.index)
    buffer = buffer.slice(match.index + match[0].length)
    if (raw.trim()) dispatch(parseEvent(raw))
    match = boundary.exec(buffer)
  }

  return buffer
}

/**
 * POST to the SSE endpoint and incrementally surface answer text. The citation
 * and trace are only taken from the structured `final` event, never from prose.
 */
export async function streamChat(
  message: string,
  handlers: StreamHandlers,
): Promise<void> {
  const response = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ message }),
  })

  if (!response.ok) throw new Error(`HTTP ${response.status}`)

  const contentType = response.headers.get('content-type') ?? ''
  if (!contentType.includes('text/event-stream')) {
    throw new Error('Unexpected stream content type')
  }
  if (!response.body) throw new Error('Missing response body')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let sawFinal = false

  const dispatch = ({ event, data }: ParsedEvent) => {
    if (!data) return
    if (event === 'delta') {
      try {
        const payload = JSON.parse(data) as { text?: unknown }
        if (typeof payload.text === 'string') handlers.onDelta(payload.text)
      } catch {
        // Ignore a malformed delta; the final event still carries the answer.
      }
      return
    }
    if (event === 'final') {
      const final = JSON.parse(data) as ChatResponse
      sawFinal = true
      handlers.onFinal(final)
    }
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      buffer = drainEvents(buffer, dispatch)
    }
    buffer += decoder.decode()
    drainEvents(buffer, dispatch)
  } finally {
    reader.releaseLock()
  }

  if (!sawFinal) throw new Error('Stream ended without a final event')
}
