import { useEffect, useState, type FormEvent } from 'react'
import { Plus, Trash2, Check, Clock } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { Reminder } from '../api/types'
import { Card } from '../components/Card'

const PRESETS = [
  { label: 'Hourly', seconds: 3600 },
  { label: 'Daily', seconds: 86400 },
  { label: 'Weekly', seconds: 604800 },
]

export function Reminders() {
  const [reminders, setReminders] = useState<Reminder[]>([])
  const [message, setMessage] = useState('')
  const [seconds, setSeconds] = useState(3600)
  const [customMinutes, setCustomMinutes] = useState('')
  const [error, setError] = useState('')

  const load = () => api.reminders.list().then(setReminders)

  useEffect(() => {
    load()
    const id = setInterval(load, 10000)
    return () => clearInterval(id)
  }, [])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    const interval = customMinutes ? Number(customMinutes) * 60 : seconds
    if (!message.trim() || !interval) {
      setError('A message and an interval are required.')
      return
    }
    try {
      await api.reminders.create({ message: message.trim(), interval_seconds: interval })
      setMessage('')
      setCustomMinutes('')
      load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create reminder')
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">Reminders</h1>
        <p className="mt-1 text-sm text-slate-400">
          Recurring reminders that nag until acknowledged.
        </p>
      </div>

      <Card title="New reminder">
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          <label className="flex flex-1 min-w-48 flex-col gap-1 text-xs text-slate-400">
            Message
            <input
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="drink water"
              className="input"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Interval
            <select
              value={customMinutes ? 'custom' : seconds}
              onChange={(e) => {
                if (e.target.value === 'custom') setCustomMinutes('30')
                else {
                  setCustomMinutes('')
                  setSeconds(Number(e.target.value))
                }
              }}
              className="input"
            >
              {PRESETS.map((p) => (
                <option key={p.seconds} value={p.seconds}>
                  {p.label}
                </option>
              ))}
              <option value="custom">Custom</option>
            </select>
          </label>
          {customMinutes && (
            <label className="flex flex-col gap-1 text-xs text-slate-400">
              Minutes
              <input
                type="number"
                min={1}
                value={customMinutes}
                onChange={(e) => setCustomMinutes(e.target.value)}
                className="input w-24"
              />
            </label>
          )}
          <button type="submit" className="btn-primary">
            <Plus size={15} /> Create
          </button>
        </form>
        {error && <p className="mt-3 text-sm text-rose-400">{error}</p>}
      </Card>

      <Card title={`${reminders.length} active`}>
        <div className="flex flex-col gap-2">
          {reminders.map((r) => (
            <div
              key={r.id}
              className="flex items-center justify-between rounded-xl border border-white/5 bg-white/[0.02] p-3"
            >
              <div>
                <div className="font-medium text-slate-100">{r.message}</div>
                <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                  <Clock size={12} />
                  {r.spoken_description}
                  {r.awaiting_ack && (
                    <span className="ml-1 rounded-full bg-amber-400/15 px-2 py-0.5 text-amber-300">
                      waiting for "yes"
                    </span>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-1">
                {r.awaiting_ack && (
                  <button
                    onClick={() => api.reminders.acknowledge(r.id).then(load)}
                    className="rounded-lg p-1.5 text-emerald-400 hover:bg-emerald-400/10"
                    aria-label="Acknowledge"
                  >
                    <Check size={16} />
                  </button>
                )}
                <button
                  onClick={() => api.reminders.remove(r.id).then(load)}
                  className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
                  aria-label="Delete"
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </div>
          ))}
          {reminders.length === 0 && (
            <p className="text-sm text-slate-500">No reminders set.</p>
          )}
        </div>
      </Card>
    </div>
  )
}
