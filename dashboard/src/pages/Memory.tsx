import { useEffect, useState, type FormEvent } from 'react'
import { Plus, Trash2, Search, Pencil, Check, X, Database } from 'lucide-react'
import { api } from '../api/client'
import type { Conversation, Fact, MemoryDiagnostics, Note, Preference } from '../api/types'
import { Card } from '../components/Card'

type Tab = 'notes' | 'conversations' | 'preferences' | 'facts'

const TABS: { id: Tab; label: string }[] = [
  { id: 'notes', label: 'Notes' },
  { id: 'conversations', label: 'Conversations' },
  { id: 'preferences', label: 'Preferences' },
  { id: 'facts', label: 'Facts' },
]

export function Memory() {
  const [tab, setTab] = useState<Tab>('notes')
  const [query, setQuery] = useState('')
  const [diagnostics, setDiagnostics] = useState<MemoryDiagnostics | null>(null)

  useEffect(() => {
    api.memory.diagnostics().then(setDiagnostics)
  }, [tab])

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-100">Memory</h1>
          <p className="mt-1 text-sm text-slate-400">
            Everything Friday remembers - local only, never sent anywhere except as a
            short summary to the offline Ollama planner.
          </p>
        </div>
        {diagnostics && (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <Database size={13} />
            {diagnostics.conversation_count} conversations · {diagnostics.note_count} notes ·{' '}
            {diagnostics.memory_count} facts · {Math.round(diagnostics.storage_bytes / 1024)} KB
          </div>
        )}
      </div>

      <div className="flex items-center justify-between gap-4">
        <div className="flex gap-1 rounded-xl border border-white/5 bg-white/[0.02] p-1">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => {
                setTab(t.id)
                setQuery('')
              }}
              className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                tab === t.id
                  ? 'bg-cyan-400/10 text-cyan-300'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        {(tab === 'notes' || tab === 'conversations') && (
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-2.5 text-slate-500" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search..."
              className="input w-56 pl-8"
            />
          </div>
        )}
      </div>

      {tab === 'notes' && <NotesTab query={query} />}
      {tab === 'conversations' && <ConversationsTab query={query} />}
      {tab === 'preferences' && <PreferencesTab />}
      {tab === 'facts' && <FactsTab />}
    </div>
  )
}

function NotesTab({ query }: { query: string }) {
  const [notes, setNotes] = useState<Note[]>([])
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<number | null>(null)
  const [editText, setEditText] = useState('')

  const load = () => api.memory.notes.list(query || undefined).then(setNotes)

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    await api.memory.notes.create(text.trim())
    setText('')
    load()
  }

  const startEdit = (note: Note) => {
    setEditing(note.id)
    setEditText(note.text)
  }

  const saveEdit = async (id: number) => {
    await api.memory.notes.update(id, editText)
    setEditing(null)
    load()
  }

  return (
    <div className="flex flex-col gap-6">
      <Card title="Remember something">
        <form onSubmit={create} className="flex gap-3">
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="my VPS IP is 1.2.3.4"
            className="input flex-1"
          />
          <button type="submit" className="btn-primary">
            <Plus size={15} /> Remember
          </button>
        </form>
      </Card>

      <Card title={`${notes.length} notes`}>
        <div className="flex flex-col gap-2">
          {notes.map((note) => (
            <div
              key={note.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-white/5 bg-white/[0.02] p-3"
            >
              {editing === note.id ? (
                <input
                  value={editText}
                  onChange={(e) => setEditText(e.target.value)}
                  className="input flex-1"
                  autoFocus
                />
              ) : (
                <span className="text-sm text-slate-200">{note.text}</span>
              )}
              <div className="flex shrink-0 items-center gap-1">
                {editing === note.id ? (
                  <>
                    <button
                      onClick={() => saveEdit(note.id)}
                      className="rounded-lg p-1.5 text-emerald-400 hover:bg-emerald-400/10"
                    >
                      <Check size={15} />
                    </button>
                    <button
                      onClick={() => setEditing(null)}
                      className="rounded-lg p-1.5 text-slate-500 hover:bg-white/5"
                    >
                      <X size={15} />
                    </button>
                  </>
                ) : (
                  <button
                    onClick={() => startEdit(note)}
                    className="rounded-lg p-1.5 text-slate-500 hover:bg-white/5 hover:text-slate-200"
                  >
                    <Pencil size={14} />
                  </button>
                )}
                <button
                  onClick={() => api.memory.notes.remove(note.id).then(load)}
                  className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </div>
          ))}
          {notes.length === 0 && <p className="text-sm text-slate-500">Nothing remembered yet.</p>}
        </div>
      </Card>
    </div>
  )
}

function ConversationsTab({ query }: { query: string }) {
  const [conversations, setConversations] = useState<Conversation[]>([])

  useEffect(() => {
    api.memory.conversations(query || undefined, 100).then(setConversations)
  }, [query])

  return (
    <Card title={`${conversations.length} conversations`}>
      <div className="flex flex-col gap-2">
        {conversations.map((c, i) => (
          <div key={i} className="rounded-xl border border-white/5 bg-white/[0.02] p-3 text-sm">
            <div className="text-slate-500">{new Date(c.time).toLocaleString()}</div>
            <div className="mt-1 text-slate-200">"{c.transcript}"</div>
            {c.response && <div className="mt-0.5 text-cyan-300/80">→ {c.response}</div>}
          </div>
        ))}
        {conversations.length === 0 && (
          <p className="text-sm text-slate-500">No conversations recorded yet.</p>
        )}
      </div>
    </Card>
  )
}

function PreferencesTab() {
  const [preferences, setPreferences] = useState<Preference[]>([])
  const [key, setKey] = useState('')
  const [value, setValue] = useState('')

  const load = () => api.memory.preferences.list().then(setPreferences)
  useEffect(() => {
    load()
  }, [])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    if (!key.trim()) return
    await api.memory.preferences.set(key.trim(), value)
    setKey('')
    setValue('')
    load()
  }

  return (
    <div className="flex flex-col gap-6">
      <Card title="Set a preference">
        <form onSubmit={create} className="flex gap-3">
          <input
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="dashboard_theme"
            className="input flex-1"
          />
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="dark"
            className="input flex-1"
          />
          <button type="submit" className="btn-primary">
            <Plus size={15} /> Save
          </button>
        </form>
      </Card>
      <Card title={`${preferences.length} preferences`}>
        <div className="flex flex-col gap-2">
          {preferences.map((p) => (
            <div
              key={p.key}
              className="flex items-center justify-between rounded-xl border border-white/5 bg-white/[0.02] p-3 text-sm"
            >
              <span className="text-slate-200">
                <span className="text-slate-500">{p.key}:</span> {p.value}
              </span>
              <button
                onClick={() => api.memory.preferences.remove(p.key).then(load)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
              >
                <Trash2 size={15} />
              </button>
            </div>
          ))}
          {preferences.length === 0 && (
            <p className="text-sm text-slate-500">No preferences set.</p>
          )}
        </div>
      </Card>
    </div>
  )
}

function FactsTab() {
  const [facts, setFacts] = useState<Fact[]>([])
  const [key, setKey] = useState('')
  const [value, setValue] = useState('')
  const [category, setCategory] = useState('general')

  const load = () => api.memory.facts.list().then(setFacts)
  useEffect(() => {
    load()
  }, [])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    if (!key.trim()) return
    await api.memory.facts.set(key.trim(), value, category || 'general')
    setKey('')
    setValue('')
    load()
  }

  return (
    <div className="flex flex-col gap-6">
      <Card title="Remember a fact">
        <form onSubmit={create} className="flex flex-wrap gap-3">
          <input
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="preferred_editor"
            className="input flex-1"
          />
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="VS Code"
            className="input flex-1"
          />
          <input
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            placeholder="category"
            className="input w-36"
          />
          <button type="submit" className="btn-primary">
            <Plus size={15} /> Save
          </button>
        </form>
      </Card>
      <Card title={`${facts.length} facts`}>
        <div className="flex flex-col gap-2">
          {facts.map((f) => (
            <div
              key={f.key}
              className="flex items-center justify-between rounded-xl border border-white/5 bg-white/[0.02] p-3 text-sm"
            >
              <span className="text-slate-200">
                <span className="text-slate-500">{f.key}:</span> {f.value}{' '}
                <span className="text-xs text-slate-600">({f.category})</span>
              </span>
              <button
                onClick={() => api.memory.facts.remove(f.key).then(load)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
              >
                <Trash2 size={15} />
              </button>
            </div>
          ))}
          {facts.length === 0 && <p className="text-sm text-slate-500">No facts remembered.</p>}
        </div>
      </Card>
    </div>
  )
}
