import { useEffect, useState } from 'react'
import { CheckCircle2, XCircle, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import type { DiagnosticsReport } from '../api/types'
import { Card } from '../components/Card'

export function Diagnostics() {
  const [report, setReport] = useState<DiagnosticsReport | null>(null)
  const [loading, setLoading] = useState(true)

  const load = () => {
    setLoading(true)
    api.diagnostics().then((r) => {
      setReport(r)
      setLoading(false)
    })
  }

  useEffect(load, [])

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-100">Diagnostics</h1>
          <p className="mt-1 text-sm text-slate-400">
            Microphone, speaker, database, configuration and the reminder engine.
          </p>
        </div>
        <button onClick={load} className="btn-secondary">
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> Re-run
        </button>
      </div>

      {report && (
        <Card
          className={report.healthy ? '' : 'ring-1 ring-rose-500/30'}
          title={report.healthy ? 'All systems check out' : 'Problems found'}
        >
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {report.checks.map((c) => (
              <div
                key={c.name}
                className="flex items-start gap-2 rounded-xl border border-white/5 bg-white/[0.02] p-3"
              >
                {c.ok ? (
                  <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-400" />
                ) : (
                  <XCircle size={16} className="mt-0.5 shrink-0 text-rose-400" />
                )}
                <div>
                  <div className="text-sm font-medium text-slate-100">{c.name}</div>
                  <div className="text-xs text-slate-500">{c.detail}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  )
}
