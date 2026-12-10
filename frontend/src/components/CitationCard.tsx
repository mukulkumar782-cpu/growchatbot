import type { Citation } from '../lib/types'
import { hostOf } from '../lib/format'

interface CitationCardProps {
  citation: Citation
}

export function CitationCard({ citation }: CitationCardProps) {
  return (
    <a
      href={citation.url}
      target="_blank"
      rel="noopener noreferrer"
      className="group mt-3 flex items-start gap-3 rounded-xl border border-slate-200 bg-white px-3.5 py-3 transition hover:border-brand-300 hover:bg-brand-50/40 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2"
    >
      <span
        className="mt-0.5 grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-brand-50 text-brand-700"
        aria-hidden="true"
      >
        <svg viewBox="0 0 20 20" fill="none" className="h-4 w-4">
          <path
            d="M5.5 2.5h5.7L15 6.3v11.2H5.5V2.5Z"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinejoin="round"
          />
          <path
            d="M11 2.8v3.7h3.6M8 10h4.5M8 13h4.5"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
          />
        </svg>
      </span>

      <span className="min-w-0 flex-1">
        <span className="block text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">
          Official source
        </span>
        <span className="mt-0.5 line-clamp-2 block text-sm font-medium leading-snug text-slate-900 group-hover:text-brand-700">
          {citation.title}
        </span>
        <span className="mt-0.5 block truncate text-xs text-slate-500">
          {hostOf(citation.url)}
        </span>
      </span>

      <svg
        viewBox="0 0 16 16"
        fill="none"
        className="mt-1 h-3.5 w-3.5 shrink-0 text-slate-400 transition group-hover:text-brand-600"
        aria-hidden="true"
      >
        <path
          d="M6.3 9.7 9.7 6.3M7 4h5v5M12 9.5v2.5a1 1 0 0 1-1 1H4.5a1 1 0 0 1-1-1V5.5a1 1 0 0 1 1-1H7"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      <span className="sr-only">(opens on groww.in in a new tab)</span>
    </a>
  )
}
