import type { GuardrailVerdict, Trace } from '../lib/types'
import { formatMs, hostOf } from '../lib/format'

interface PipelineTraceProps {
  trace: Trace
}

const GUARDRAIL_LABELS: Record<GuardrailVerdict, string> = {
  allow: 'allow',
  pii: 'pii blocked',
  advice: 'advice blocked',
  performance: 'performance blocked',
}

export function PipelineTrace({ trace }: PipelineTraceProps) {
  const timings = [
    { label: 'Guardrail', value: trace.timings_ms.guardrail },
    { label: 'Retrieval', value: trace.timings_ms.retrieval },
    { label: 'Generation', value: trace.timings_ms.generation },
    { label: 'Validation', value: trace.timings_ms.validation },
  ]
  const totalMs = timings.reduce((sum, item) => sum + item.value, 0)
  const chunkCount = trace.chunks.length
  const guardrailTone =
    trace.guardrail === 'allow'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
      : 'border-amber-200 bg-amber-50 text-amber-700'

  return (
    <details className="group mt-3 rounded-xl border border-slate-200 bg-slate-50/70">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-xs font-medium text-slate-600 transition hover:text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 [&::-webkit-details-marker]:hidden">
        <span className="flex items-center gap-1.5">
          <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
            <path
              d="M2.5 4h11M2.5 8h11M2.5 12h7"
              stroke="currentColor"
              strokeWidth="1.4"
              strokeLinecap="round"
            />
          </svg>
          Pipeline trace
        </span>
        <span className="flex items-center gap-2 text-[11px] text-slate-500">
          <span>
            {chunkCount} chunk{chunkCount === 1 ? '' : 's'} · {formatMs(totalMs)}
          </span>
          <svg
            viewBox="0 0 16 16"
            fill="none"
            className="h-3.5 w-3.5 transition group-open:rotate-180"
            aria-hidden="true"
          >
            <path
              d="m4.5 6 3.5 3.5L11.5 6"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
      </summary>

      <div className="space-y-3 border-t border-slate-200/80 px-3.5 py-3 text-xs">
        <dl className="grid gap-2 sm:grid-cols-2">
          <div className="flex items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-2 sm:block">
            <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
              Guardrail
            </dt>
            <dd className="mt-1">
              <span
                className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${guardrailTone}`}
              >
                {GUARDRAIL_LABELS[trace.guardrail]}
              </span>
            </dd>
          </div>
          <div className="flex items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-2 sm:block">
            <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
              Scheme filter
            </dt>
            <dd className="mt-1 truncate text-slate-700" title={trace.scheme_filter ?? 'none'}>
              {trace.scheme_filter ?? 'none detected'}
            </dd>
          </div>
        </dl>

        <div>
          <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Retrieved chunks
          </p>
          {chunkCount === 0 ? (
            <p className="rounded-lg bg-white px-2.5 py-2 text-slate-500">
              {trace.guardrail === 'allow'
                ? 'No chunks retrieved.'
                : 'Retrieval skipped — the guardrail short-circuited the pipeline.'}
            </p>
          ) : (
            <ol className="space-y-1.5">
              {trace.chunks.map((chunk, index) => (
                <li
                  key={`${chunk.source_url}-${index}`}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-2"
                >
                  <div className="flex items-center justify-between gap-2 text-[10px] font-medium text-slate-500">
                    <span className="font-mono">#{index + 1}</span>
                    <span className="font-mono">distance {chunk.distance.toFixed(3)}</span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-slate-700">
                    {chunk.section}
                  </p>
                  <a
                    href={chunk.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="mt-1 inline-block max-w-full truncate text-[10px] text-brand-700 underline-offset-2 hover:underline"
                  >
                    {hostOf(chunk.source_url)}
                  </a>
                </li>
              ))}
            </ol>
          )}
        </div>

        <div>
          <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Stage timings
          </p>
          <dl className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
            {timings.map((item) => (
              <div
                key={item.label}
                className="rounded-lg border border-slate-200 bg-white px-2 py-1.5"
              >
                <dt className="text-[10px] text-slate-500">{item.label}</dt>
                <dd className="font-mono text-[11px] font-medium text-slate-800">
                  {formatMs(item.value)}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </details>
  )
}
