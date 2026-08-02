import { useEffect, useState } from 'react'
import { Trash2, GraduationCap } from 'lucide-react'
import { api } from '../api/client'
import type { LearningDiagnostics, LearningEvent } from '../api/types'
import { Card } from '../components/Card'

type Kind = 'all' | 'application' | 'project' | 'folder' | 'website' | 'command'

const KINDS: { id: Kind; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'application', label: 'Applications' },
  { id: 'project', label: 'Projects' },
  { id: 'folder', label: 'Folders' },
  { id: 'website', label: 'Websites' },
  { id: 'command', label: 'Commands' },
]

export function Learning() {
  const [kind, setKind] = useState<Kind>('all')
  const [events, setEvents] = useState<LearningEvent[]>([])
  const [diagnostics, setDiagnostics] = useState<LearningDiagnostics | null>(null)

  const load = () => {
    api.learning.events(kind === 'all' ? undefined : kind).then(setEvents)
    api.learning.diagnostics().then(setDiagnostics)
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind])

  const forget = async (event: LearningEvent) => {
    await api.learning.remove(event.kind, event.key)
    load()
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-100">Learning</h1>
          <p className="mt-1 text-sm text-slate-400">
            Unknown → search → ask → remember. Everything Friday has taught itself, so the
            next "open X" is a normal command instead of a question.
          </p>
        </div>
        {diagnostics && (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <GraduationCap size={13} />
            {diagnostics.total} learned{!diagnostics.enabled && ' · learning disabled'}
          </div>
        )}
      </div>

      <div className="flex gap-1 rounded-xl border border-white/5 bg-white/[0.02] p-1">
        {KINDS.map((k) => (
          <button
            key={k.id}
            onClick={() => setKind(k.id)}
            className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
              kind === k.id ? 'bg-cyan-400/10 text-cyan-300' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            {k.label}
          </button>
        ))}
      </div>

      <Card title={`${events.length} learned item(s)`}>
        <div className="flex flex-col gap-2">
          {events.map((event) => (
            <div
              key={`${event.kind}:${event.key}`}
              className="flex items-center justify-between gap-3 rounded-xl border border-white/5 bg-white/[0.02] p-3 text-sm"
            >
              <span className="text-slate-200">
                <span className="text-xs uppercase tracking-wide text-cyan-300/80">
                  {event.kind}
                </span>{' '}
                <span className="text-slate-500">{event.key}:</span> {event.value}
                <span className="ml-2 text-xs text-slate-600">
                  {new Date(event.created_at).toLocaleString()}
                </span>
              </span>
              <button
                onClick={() => forget(event)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
                aria-label={`Forget ${event.key}`}
              >
                <Trash2 size={15} />
              </button>
            </div>
          ))}
          {events.length === 0 && (
            <p className="text-sm text-slate-500">Nothing learned yet.</p>
          )}
        </div>
      </Card>
    </div>
  )
}
