import type { ChatMessage } from '../lib/types'
import { splitLastUpdated } from '../lib/format'
import { CitationCard } from './CitationCard'
import { PipelineTrace } from './PipelineTrace'

interface MessageBubbleProps {
  message: ChatMessage
  onRetry: (question: string) => void
}

type Tone = 'answer' | 'refusal' | 'no_answer' | 'error' | 'neutral'

const CARD_TONE: Record<Tone, string> = {
  answer: 'border-slate-200 bg-white shadow-card',
  refusal: 'border-amber-200 bg-amber-50/70',
  no_answer: 'border-slate-200 bg-slate-50',
  error: 'border-rose-200 bg-rose-50/80',
  neutral: 'border-slate-200 bg-white shadow-card',
}

const PILL_TONE: Record<Tone, string> = {
  answer: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  refusal: 'border-amber-200 bg-amber-50 text-amber-700',
  no_answer: 'border-slate-200 bg-white text-slate-600',
  error: 'border-rose-200 bg-rose-50 text-rose-700',
  neutral: 'border-slate-200 bg-white text-slate-600',
}

const REASON_LABELS: Record<string, string> = {
  advice: 'Advice request',
  pii: 'Personal data',
  performance: 'Returns & performance',
}

function describe(message: ChatMessage): { label: string; tone: Tone } {
  if (message.streaming) return { label: 'Searching sources', tone: 'neutral' }
  if (message.error) return { label: 'Connection issue', tone: 'error' }

  const response = message.response
  if (!response) return { label: 'Thinking', tone: 'neutral' }

  switch (response.type) {
    case 'answer':
      return { label: 'Grounded answer', tone: 'answer' }
    case 'refusal':
      return {
        label: REASON_LABELS[response.reason ?? ''] ?? 'Outside scope',
        tone: 'refusal',
      }
    case 'no_answer':
      return { label: 'Not in sources', tone: 'no_answer' }
    case 'error':
      return { label: 'Something went wrong', tone: 'error' }
  }
}

export function MessageBubble({ message, onRetry }: MessageBubbleProps) {
  if (message.role === 'user') {
    return (
      <div className="flex justify-end pl-8">
        <div className="max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-brand-600 px-4 py-2.5 text-[15px] leading-relaxed text-white shadow-sm">
          {message.text}
        </div>
      </div>
    )
  }

  const { label, tone } = describe(message)
  const { body, updated } = splitLastUpdated(message.text)
  const response = message.response
  const showCitation =
    response !== null &&
    response.citation !== null &&
    (response.type === 'answer' ||
      response.type === 'no_answer' ||
      response.type === 'refusal')

  return (
    <article className="flex items-start gap-2.5 sm:gap-3">
      <span
        aria-hidden="true"
        className="mt-1 grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-brand-600 text-xs font-bold text-white shadow-sm"
      >
        G
      </span>

      <div className="min-w-0 flex-1">
        <div
          className={`rounded-2xl rounded-tl-md border px-4 py-3 ${CARD_TONE[tone]}`}
        >
          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${PILL_TONE[tone]}`}
            >
              {message.streaming ? (
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" aria-hidden="true" />
              ) : null}
              {label}
            </span>
            {response?.last_updated ? (
              <span className="text-[10px] text-slate-400">
                {response.last_updated}
              </span>
            ) : null}
          </div>

          {message.streaming && !message.text ? (
            <div
              role="status"
              className="mt-3 flex items-center gap-2 text-sm text-slate-500"
            >
              <span className="flex items-end gap-0.5" aria-hidden="true">
                {[0, 1, 2].map((index) => (
                  <span
                    key={index}
                    className="h-1 w-1 animate-bounce rounded-full bg-brand-500"
                    style={{ animationDelay: `${index * 120}ms` }}
                  />
                ))}
              </span>
              Searching the official pages…
            </div>
          ) : (
            <p className="mt-2 whitespace-pre-wrap break-words text-[15px] leading-relaxed text-slate-800">
              {body}
              {message.streaming ? (
                <span
                  aria-hidden="true"
                  className="ml-0.5 inline-block h-4 w-0.5 animate-pulse rounded bg-brand-500 align-middle"
                />
              ) : null}
            </p>
          )}

          {updated ? (
            <p className="mt-3 flex items-center gap-1.5 text-xs text-slate-500">
              <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.3" />
                <path
                  d="M8 4.6V8l2.3 1.5"
                  stroke="currentColor"
                  strokeWidth="1.3"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              Last updated from sources: {updated}
            </p>
          ) : null}

          {message.error && message.question ? (
            <button
              type="button"
              onClick={() => onRetry(message.question as string)}
              className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2"
            >
              <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                <path
                  d="M13 8a5 5 0 1 1-1.6-3.7M13 2.5V5.2h-2.7"
                  stroke="currentColor"
                  strokeWidth="1.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              Try again
            </button>
          ) : null}

          {showCitation && response?.citation ? (
            <CitationCard citation={response.citation} />
          ) : null}

          {response?.trace ? <PipelineTrace trace={response.trace} /> : null}
        </div>
      </div>
    </article>
  )
}
