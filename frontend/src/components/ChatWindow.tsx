import { useEffect, useRef } from 'react'
import type { ChatMessage } from '../lib/types'
import { ExampleChips } from './ExampleChips'
import { MessageBubble } from './MessageBubble'

interface ChatWindowProps {
  messages: ChatMessage[]
  examples: string[]
  onExample: (question: string) => void
  onRetry: (question: string) => void
  isStreaming: boolean
}

export function ChatWindow({
  messages,
  examples,
  onExample,
  onRetry,
  isStreaming,
}: ChatWindowProps) {
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const element = scrollRef.current
    if (!element || messages.length === 0) return
    element.scrollTo({
      top: element.scrollHeight,
      behavior: isStreaming ? 'auto' : 'smooth',
    })
  }, [messages, isStreaming])

  return (
    <div
      ref={scrollRef}
      role="log"
      aria-live="polite"
      aria-busy={isStreaming}
      aria-label="Conversation"
      className="scrollbar-thin h-full overflow-y-auto"
    >
      {messages.length === 0 ? (
        <section className="mx-auto flex w-full max-w-[760px] flex-col px-4 pb-10 pt-9 sm:px-6 sm:pt-14">
          <p className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-brand-700">
            <span className="h-1.5 w-1.5 rounded-full bg-brand-500" aria-hidden="true" />
            Official sources · HDFC Mutual Fund
          </p>

          <h1 className="mt-3.5 text-[2rem] font-semibold leading-[1.12] tracking-tight text-slate-900 sm:text-[2.6rem]">
            What would you like to know?
          </h1>

          <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-slate-600">
            Ask about expense ratio, exit load, ELSS lock-in, minimum SIP, AUM,
            risk or benchmark. Every answer is pulled from five approved Groww
            pages — with its source attached.
          </p>

          <div className="mt-7">
            <div className="flex items-center justify-between gap-3">
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-500">
                Try an example
              </p>
              <span className="text-[11px] text-slate-400">
                {examples.length} questions
              </span>
            </div>
            <div className="mt-2.5">
              <ExampleChips
                questions={examples}
                onSelect={onExample}
                disabled={isStreaming}
              />
            </div>
          </div>

          <p className="mt-6 max-w-xl text-xs leading-relaxed text-slate-500">
            The assistant cannot answer questions about returns, comparisons or
            anything outside the approved pages. It will say so instead of
            guessing.
          </p>
        </section>
      ) : (
        <div className="mx-auto w-full max-w-[760px] space-y-5 px-4 pb-8 pt-6 sm:px-6">
          {messages.map((message) => (
            <MessageBubble key={message.id} message={message} onRetry={onRetry} />
          ))}
        </div>
      )}
    </div>
  )
}
