interface ExampleChipsProps {
  questions: string[]
  onSelect: (question: string) => void
  disabled: boolean
}

export function ExampleChips({
  questions,
  onSelect,
  disabled,
}: ExampleChipsProps) {
  return (
    <div className="grid gap-2 sm:gap-2.5">
      {questions.map((question) => (
        <button
          key={question}
          type="button"
          disabled={disabled}
          onClick={() => onSelect(question)}
          className="group flex w-full items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-left text-sm font-medium text-slate-700 shadow-sm transition hover:border-brand-300 hover:text-brand-800 hover:shadow-card focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <span className="min-w-0 flex-1">{question}</span>
          <svg
            viewBox="0 0 16 16"
            fill="none"
            className="h-3.5 w-3.5 shrink-0 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-brand-600"
            aria-hidden="true"
          >
            <path
              d="M3 8h9.5M9 4.5 12.5 8 9 11.5"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      ))}
    </div>
  )
}
