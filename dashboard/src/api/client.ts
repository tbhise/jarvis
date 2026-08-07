// A thin fetch wrapper. Every request goes to the local Friday API - never
// to SQLite, never anywhere remote.

import type {
  AssistantIdentity,
  CatalogEntry,
  CatalogEntryInput,
  CatalogKind,
  CommandDefinition,
  CommandInput,
  Conversation,
  DiagnosticsReport,
  Fact,
  HistoryEntry,
  HomeStatus,
  LearningDiagnostics,
  LearningEvent,
  MemoryDiagnostics,
  Note,
  Preference,
  Reminder,
  ReminderCreate,
  SettingsSection,
  TurnResult,
  Voice,
} from './types'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail ?? detail
    } catch {
      // response had no JSON body
    }
    throw new ApiError(res.status, typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

const json = (body: unknown): RequestInit => ({ method: 'PUT', body: JSON.stringify(body) })

export const api = {
  home: () => request<HomeStatus>('/api/home'),

  diagnostics: () => request<DiagnosticsReport>('/api/diagnostics'),

  assistant: {
    get: () => request<AssistantIdentity>('/api/assistant'),
    set: (data: Record<string, unknown>) =>
      request<AssistantIdentity>('/api/assistant', json({ data })),
    running: () => request<{ running: boolean }>('/api/assistant/running'),
    /** Run a typed command. Resolves once the turn is finished. */
    command: (text: string) =>
      request<TurnResult>('/api/assistant/command', {
        method: 'POST',
        body: JSON.stringify({ text }),
      }),
  },

  settings: {
    list: () => request<SettingsSection[]>('/api/settings'),
    get: (section: string) => request<SettingsSection>(`/api/settings/${section}`),
    set: (section: string, data: Record<string, unknown>) =>
      request<SettingsSection>(`/api/settings/${section}`, json({ data })),
    export: (targetDir: string) =>
      request<{ message: string }>('/api/settings/export', {
        method: 'POST',
        body: JSON.stringify({ target_dir: targetDir }),
      }),
    import: (sourceDir: string) =>
      request<{ message: string }>('/api/settings/import', {
        method: 'POST',
        body: JSON.stringify({ source_dir: sourceDir }),
      }),
  },

  catalog: (kind: CatalogKind) => ({
    list: () => request<CatalogEntry[]>(`/api/${kind}`),
    get: (key: string) => request<CatalogEntry>(`/api/${kind}/${encodeURIComponent(key)}`),
    upsert: (key: string, body: CatalogEntryInput) =>
      request<CatalogEntry>(`/api/${kind}/${encodeURIComponent(key)}`, json(body)),
    remove: (key: string) =>
      request<{ deleted: boolean }>(`/api/${kind}/${encodeURIComponent(key)}`, {
        method: 'DELETE',
      }),
    setEnabled: (key: string, enabled: boolean) =>
      request<CatalogEntry>(`/api/${kind}/${encodeURIComponent(key)}/enabled`, {
        method: 'PATCH',
        body: JSON.stringify({ enabled }),
      }),
  }),

  commands: {
    list: () => request<CommandDefinition[]>('/api/commands'),
    upsert: (name: string, body: CommandInput) =>
      request<CommandDefinition>(`/api/commands/${encodeURIComponent(name)}`, json(body)),
    remove: (name: string) =>
      request<{ deleted: boolean }>(`/api/commands/${encodeURIComponent(name)}`, {
        method: 'DELETE',
      }),
  },

  reminders: {
    list: () => request<Reminder[]>('/api/reminders'),
    create: (body: ReminderCreate) =>
      request<Reminder>('/api/reminders', { method: 'POST', body: JSON.stringify(body) }),
    acknowledge: (id: string) =>
      request<Reminder>(`/api/reminders/${id}/acknowledge`, { method: 'POST' }),
    remove: (id: string) => request<{ deleted: boolean }>(`/api/reminders/${id}`, { method: 'DELETE' }),
  },

  history: {
    recent: (limit = 50) => request<HistoryEntry[]>(`/api/history?limit=${limit}`),
    search: (q: string, limit = 50) =>
      request<HistoryEntry[]>(`/api/history/search?q=${encodeURIComponent(q)}&limit=${limit}`),
  },

  memory: {
    notes: {
      list: (q?: string) =>
        request<Note[]>(`/api/memory/notes${q ? `?q=${encodeURIComponent(q)}` : ''}`),
      create: (text: string) =>
        request<Note>('/api/memory/notes', { method: 'POST', body: JSON.stringify({ text }) }),
      update: (id: number, text: string) =>
        request<Note>(`/api/memory/notes/${id}`, json({ text })),
      remove: (id: number) =>
        request<{ deleted: boolean }>(`/api/memory/notes/${id}`, { method: 'DELETE' }),
    },
    conversations: (q?: string, limit = 50) =>
      request<Conversation[]>(
        `/api/memory/conversations?limit=${limit}${q ? `&q=${encodeURIComponent(q)}` : ''}`,
      ),
    preferences: {
      list: () => request<Preference[]>('/api/memory/preferences'),
      set: (key: string, value: string) =>
        request<Preference>(`/api/memory/preferences/${encodeURIComponent(key)}`, json({ value })),
      remove: (key: string) =>
        request<{ deleted: boolean }>(`/api/memory/preferences/${encodeURIComponent(key)}`, {
          method: 'DELETE',
        }),
    },
    facts: {
      list: (category?: string) =>
        request<Fact[]>(`/api/memory/facts${category ? `?category=${encodeURIComponent(category)}` : ''}`),
      set: (key: string, value: string, category = 'general') =>
        request<Fact>(`/api/memory/facts/${encodeURIComponent(key)}`, json({ value, category })),
      remove: (key: string) =>
        request<{ deleted: boolean }>(`/api/memory/facts/${encodeURIComponent(key)}`, {
          method: 'DELETE',
        }),
    },
    diagnostics: () => request<MemoryDiagnostics>('/api/memory/diagnostics'),
  },

  learning: {
    events: (kind?: string) =>
      request<LearningEvent[]>(`/api/learning/events${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`),
    remove: (kind: string, key: string) =>
      request<{ deleted: boolean }>(
        `/api/learning/events/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`,
        { method: 'DELETE' },
      ),
    diagnostics: () => request<LearningDiagnostics>('/api/learning/diagnostics'),
  },

  voices: {
    list: () => request<Voice[]>('/api/voices'),
    select: (path: string) => request<Voice>('/api/voices/selected', json({ path })),
    preview: (path: string) =>
      request<{ ok: boolean; spoken: string }>('/api/voices/preview', {
        method: 'POST',
        body: JSON.stringify({ path }),
      }),
  },
}
