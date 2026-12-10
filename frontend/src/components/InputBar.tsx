import { useEffect } from 'react'
import type { KeyboardEvent, RefObject } from 'react'

interface InputBarProps {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  isStreaming: boolean
  textareaRef: RefObject<HTMLTextAreaElement | null>
}

export function InputBar({
  value,
  onChange,
  onSubmit,
  isStreaming,
  textareaRef,
}: InputBarProps) {
  useEffect(() => {
    const element = textareaRef.current
    if (!element) return
    element.style.height = '0px'
    element.style.height = `${Math.min(element.scrollHeight, 128)}px`
  }, [value, textareaRef])

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey) return
    if (event.nativeEvent.isComposing) return
    event.preventDefault()
    onSubmit()
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit()
      }}
    >
      <div className="flex items-end gap-2 rounded-2xl border border-slate-300 bg-white p-1.5 pl-4 shadow-card transition focus-within:border-brand-400 focus-within:ring-4 focus-within:ring-brand-500/10">
        <textarea
          ref={textareaRef}
          value={value}
          rows={1}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Ask a factual question about HDFC mutual funds…"
          aria-label="Your question"
          className="max-h-32 min-h-6 w-full flex-1 resize-none bg-transparent py-2 text-[15px] leading-6 text-slate-900 outline-none placeholder:text-slate-400"
        />
        <button
          type="submit"
          disabled={!value.trim() || isStreaming}
          aria-label={isStreaming ? 'Waiting for an answer' : 'Send question'}
          className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand-600 text-white shadow-sm transition hover:bg-brand-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400 disabled:shadow-none"
        >
          {isStreaming ? (
            <svg
              viewBox="0 0 20 20"
              fill="none"
              className="h-4 w-4 animate-spin"
              aria-hidden="true"
            >
              <circle
                cx="10"
                cy="10"
                r="7"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeDasharray="24 20"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 20 20" fill="none" className="h-4 w-4" aria-hidden="true">
              <path
                d="M10 15V5M6 9l4-4 4 4"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          )}
        </button>
      </div>

      <div className="mt-2 flex items-center justify-between gap-3 px-1 text-[11px] leading-4 text-slate-500">
        <span>
          Don&apos;t share PAN, Aadhaar, OTP, account, email or phone.
        </span>
        <span className="hidden shrink-0 sm:inline">
          Enter to send · Shift+Enter for a new line
        </span>
      </div>
    </form>
  )
}
