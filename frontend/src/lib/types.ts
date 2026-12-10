export type ResponseType = 'answer' | 'refusal' | 'no_answer' | 'error'
export type GuardrailVerdict = 'allow' | 'pii' | 'advice' | 'performance'

export interface Citation {
  title: string
  url: string
}

export interface ChunkTrace {
  section: string
  distance: number
  source_url: string
}

export interface Timings {
  guardrail: number
  retrieval: number
  generation: number
  validation: number
}

export interface Trace {
  guardrail: GuardrailVerdict
  scheme_filter: string | null
  chunks: ChunkTrace[]
  timings_ms: Timings
}

export interface ChatResponse {
  id: string
  type: ResponseType
  answer: string
  citation: Citation | null
  last_updated: string | null
  reason: string | null
  trace: Trace | null
}

export interface Health {
  status: string
  collection_count: number
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  streaming: boolean
  response: ChatResponse | null
  /** Set when the request never reached the pipeline (network / server error). */
  error?: boolean
  /** The question this assistant message answers (used by retry). */
  question?: string
}
