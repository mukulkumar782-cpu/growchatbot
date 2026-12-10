export function DisclaimerBar() {
  return (
    <div className="border-b border-amber-100 bg-amber-50/80">
      <div className="mx-auto flex max-w-[760px] items-center justify-center gap-2 px-4 py-1.5 text-center text-[11px] font-medium text-amber-800 sm:text-xs">
        <svg
          viewBox="0 0 16 16"
          fill="none"
          className="h-3.5 w-3.5 shrink-0"
          aria-hidden="true"
        >
          <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.3" />
          <path
            d="M8 7.2v3.4M8 5.2v.1"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
          />
        </svg>
        <span>Facts-only. No investment advice.</span>
        <span className="hidden text-amber-700/70 sm:inline">
          · Answers come only from approved official pages.
        </span>
      </div>
    </div>
  )
}
