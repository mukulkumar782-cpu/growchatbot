import { useCallback, useEffect, useRef, useState } from 'react'
import { ChatWindow } from './components/ChatWindow'
import { DisclaimerBar } from './components/DisclaimerBar'
import { InputBar } from './components/InputBar'
import { fetchExamples, fetchHealth, postChat, streamChat } from './lib/api'
import type { ChatMessage, ChatResponse, Health } from './lib/types'

const FALLBACK_EXAMPLES = [
  'What is the lock-in period for HDFC ELSS Tax Saver Fund?',
  'What is the expense ratio of HDFC Large Cap Fund?',
  'How do I download my capital gains statement?',
]

const NETWORK_ERROR =
  "I couldn't reach the assistant just now. Check that the backend is running and try again."

type HealthState =
  | { state: 'loading' }
  | { state: 'online'; data: Health }
  | { state: 'offline' }

let messageCounter = 0

function nextId(prefix: string): string {
  messageCounter += 1
  return `${prefix}_${Date.now().toString(36)}_${messageCounter}`
}

function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [examples, setExamples] = useState<string[]>(FALLBACK_EXAMPLES)
  const [input, setInput] = useState('')
  const [isStreaming, setIsStreaming] = useState(false)
  const [health, setHealth] = useState<HealthState>({ state: 'loading' })

  const busyRef = useRef(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    let cancelled = false

    fetchExamples()
      .then((questions) => {
        if (!cancelled && questions.length > 0) {
          setExamples(questions.slice(0, 3))
        }
      })
      .catch(() => {
        // Fallback examples keep the empty state useful while the API boots.
      })

    fetchHealth()
      .then((data) => {
        if (!cancelled) setHealth({ state: 'online', data })
      })
      .catch(() => {
        if (!cancelled) setHealth({ state: 'offline' })
      })

    return () => {
      cancelled = true
    }
  }, [])

  const patchAssistant = useCallback(
    (id: string, patch: (message: ChatMessage) => ChatMessage) => {
      setMessages((previous) =>
        previous.map((message) => (message.id === id ? patch(message) : message)),
      )
    },
    [],
  )

  const sendQuestion = useCallback(
    async (raw: string) => {
      const question = raw.trim()
      if (!question || busyRef.current) return

      busyRef.current = true
      setIsStreaming(true)
      setInput('')

      const userId = nextId('user')
      const assistantId = nextId('assistant')

      setMessages((previous) => [
        ...previous,
        {
          id: userId,
          role: 'user',
          text: question,
          streaming: false,
          response: null,
        },
        {
          id: assistantId,
          role: 'assistant',
          text: '',
          streaming: true,
          response: null,
          question,
        },
      ])

      const finishWith = (response: ChatResponse) => {
        patchAssistant(assistantId, (message) => ({
          ...message,
          text: response.answer,
          response,
          streaming: false,
          error: response.type === 'error',
        }))
      }

      let completed = false
      try {
        await streamChat(question, {
          onDelta: (text) => {
            patchAssistant(assistantId, (message) => ({
              ...message,
              text: message.text + text,
            }))
          },
          onFinal: (response) => {
            completed = true
            finishWith(response)
          },
        })
        if (!completed) throw new Error('Stream ended early')
      } catch {
        if (!completed) {
          try {
            finishWith(await postChat(question))
          } catch {
            patchAssistant(assistantId, (message) => ({
              ...message,
              text: NETWORK_ERROR,
              streaming: false,
              response: null,
              error: true,
            }))
          }
        }
      } finally {
        busyRef.current = false
        setIsStreaming(false)
        requestAnimationFrame(() => textareaRef.current?.focus())
      }
    },
    [patchAssistant],
  )

  const handleExample = useCallback(
    (question: string) => {
      void sendQuestion(question)
    },
    [sendQuestion],
  )

  const handleSubmit = useCallback(() => {
    void sendQuestion(input)
  }, [input, sendQuestion])

  const handleNewChat = useCallback(() => {
    if (busyRef.current) return
    setMessages([])
    setInput('')
    textareaRef.current?.focus()
  }, [])

  const healthLabel =
    health.state === 'online'
      ? `${health.data.collection_count} docs`
      : health.state === 'offline'
        ? 'Offline'
        : 'Connecting'

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-slate-50">
      <div className="shrink-0">
        <header className="border-b border-slate-200/80 bg-white/85 backdrop-blur">
          <div className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-3 px-4 py-3 sm:px-6">
            <div className="flex min-w-0 items-center gap-2.5">
              <span
                aria-hidden="true"
                className="grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-brand-600 text-sm font-bold text-white shadow-sm"
              >
                G
              </span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold leading-tight text-slate-900">
                  HDFC Mutual Fund FAQ
                </p>
                <p className="truncate text-[11px] text-slate-500">
                  Facts-only · Groww official pages
                </p>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {messages.length > 0 ? (
                <button
                  type="button"
                  onClick={handleNewChat}
                  disabled={isStreaming}
                  aria-label="Start a new chat"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 transition hover:border-brand-300 hover:text-brand-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 sm:px-2.5"
                >
                  <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                    <path
                      d="M8 3v10M3 8h10"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                    />
                  </svg>
                  <span className="hidden sm:inline">New chat</span>
                </button>
              ) : null}

              <span
                title={
                  health.state === 'online'
                    ? `${health.data.collection_count} vector documents indexed`
                    : health.state === 'offline'
                      ? 'Backend API is offline'
                      : 'Checking backend status'
                }
                className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[10px] font-medium text-slate-500"
              >
                <span
                  aria-hidden="true"
                  className={`h-1.5 w-1.5 rounded-full ${
                    health.state === 'online'
                      ? 'bg-emerald-500'
                      : health.state === 'offline'
                        ? 'bg-amber-500'
                        : 'animate-pulse bg-slate-300'
                  }`}
                />
                {healthLabel}
              </span>
            </div>
          </div>
        </header>

        <DisclaimerBar />
      </div>

      <main className="min-h-0 flex-1">
        <ChatWindow
          messages={messages}
          examples={examples}
          onExample={handleExample}
          onRetry={handleExample}
          isStreaming={isStreaming}
        />
      </main>

      <div className="shrink-0 border-t border-slate-200/80 bg-white/90 backdrop-blur">
        <div className="mx-auto w-full max-w-[760px] px-4 py-3 sm:px-6">
          <InputBar
            value={input}
            onChange={setInput}
            onSubmit={handleSubmit}
            isStreaming={isStreaming}
            textareaRef={textareaRef}
          />
        </div>
      </div>
    </div>
  )
}

export default App
