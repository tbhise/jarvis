// Mirrors api/schemas.py exactly. Keep the two in sync by hand - there is no
// codegen step, and the shapes are small enough that this stays cheap.

export interface CatalogEntry {
  key: string
  data: Record<string, unknown>
  aliases: string[]
  enabled: boolean
}

export interface CatalogEntryInput {
  data: Record<string, unknown>
  aliases: string[]
  enabled: boolean
}

export interface CommandDefinition {
  name: string
  patterns: string[]
  description: string
  defaults: Record<string, string>
  type: string | null
  enabled: boolean
}

export interface CommandInput {
  patterns: string[]
  description: string
  defaults: Record<string, string>
  type: string | null
  enabled: boolean
}

export interface SettingsSection {
  section: string
  data: Record<string, unknown>
}

export interface AssistantIdentity {
  data: Record<string, unknown>
}

export interface Reminder {
  id: string
  message: string
  interval_seconds: number
  retry_seconds: number
  created_at: string
  due_at: string
  awaiting_ack: boolean
  fire_count: number
  spoken_description: string
}

export interface ReminderCreate {
  message: string
  interval_seconds: number
  retry_seconds?: number | null
}

export interface HistoryEntry {
  time: string
  command: string
  success: boolean
  intent: string
  duration: number
  detail: string
}

export interface DiagnosticsCheck {
  name: string
  ok: boolean
  detail: string
}

export interface DiagnosticsReport {
  healthy: boolean
  checks: DiagnosticsCheck[]
}

export interface HomeStatus {
  assistant_name: string
  running: boolean
  /** idle | listening | thinking | executing | speaking | offline */
  state: string
  /** Last transcribed utterance; set once per turn when decoding finishes. */
  transcript: string
  /** Interim text from a streaming recogniser; "" for one-shot backends. */
  partial: string
  /** Accepting follow-up commands without the wake word. */
  conversation: boolean
  voice_engine: string
  speech_engine: string
  planner: string
  cpu_percent: number
  ram_percent: number
  recent_commands: HistoryEntry[]
  upcoming_reminders: Reminder[]
  /** True while the dashboard window is on screen - the overlay hides itself when this is true. */
  dashboard_visible: boolean
}

export type CatalogKind =
  | 'applications'
  | 'folders'
  | 'projects'
  | 'websites'
  | 'workspaces'
  | 'drives'

export interface Note {
  id: number
  text: string
  created_at: string
  updated_at: string
}

export interface Conversation {
  time: string
  transcript: string
  response: string
  intent: string
}

export interface Preference {
  key: string
  value: string
}

export interface Fact {
  key: string
  value: string
  category: string
  created_at: string
  updated_at: string
}

export interface MemoryDiagnostics {
  conversation_count: number
  note_count: number
  memory_count: number
  storage_bytes: number
  indexes_ok: boolean
}

export interface LearningEvent {
  kind: string
  key: string
  value: string
  created_at: string
}

export interface LearningDiagnostics {
  enabled: boolean
  counts: Record<string, number>
  total: number
}

export interface Voice {
  path: string
  name: string
  display: string
  /** False when the companion .onnx.json is missing - Piper needs both. */
  usable: boolean
  selected: boolean
}
