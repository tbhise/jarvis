import { useEffect, useState } from 'react'
import { Search, CheckCircle2, XCircle } from 'lucide-react'
import { api } from '../api/client'
import type { HistoryEntry } from '../api/types'
import { Card } from '../components/Card'

export function History() {
  const [entries, setEntries] = useState<HistoryEntry[]>([])
  const [query, setQuery] = useState('')

  useEffect(() => {
    const run = query.trim() ? api.history.search(query.trim()) : api.history.recent(100)
    run.then(setEntries)
  }, [query])

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-100">History</h1>
          <p className="mt-1 text-sm text-slate-400">Every command Friday has executed.</p>
        </div>
        <div className="relative">
          <Search size={14} className="absolute left-2.5 top-2.5 text-slate-500" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search commands..."
            className="input w-64 pl-8"
          />
        </div>
      </div>

      <Card>
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="text-xs uppercase tracking-wide text-slate-500">
              <th className="pb-2 pr-4">Time</th>
              <th className="pb-2 pr-4">Command</th>
              <th className="pb-2 pr-4">Intent</th>
              <th className="pb-2 pr-4">Duration</th>
              <th className="pb-2">Status</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((e, i) => (
              <tr
                key={`${e.time}-${i}`}
                className="border-t border-white/5 text-slate-300 hover:bg-white/[0.03]"
              >
                <td className="py-2.5 pr-4 whitespace-nowrap text-slate-500">
                  {new Date(e.time).toLocaleString()}
                </td>
                <td className="py-2.5 pr-4 text-slate-100">{e.command}</td>
                <td className="py-2.5 pr-4 text-slate-500">{e.intent || '—'}</td>
                <td className="py-2.5 pr-4 text-slate-500">{e.duration.toFixed(2)}s</td>
                <td className="py-2.5">
                  {e.success ? (
                    <span className="inline-flex items-center gap-1 text-emerald-400">
                      <CheckCircle2 size={14} /> ok
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-rose-400">
                      <XCircle size={14} /> {e.detail || 'failed'}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {entries.length === 0 && (
          <p className="py-6 text-center text-sm text-slate-500">No commands yet.</p>
        )}
      </Card>
    </div>
  )
}
