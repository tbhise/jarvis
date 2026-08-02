import { useEffect, useState, type FormEvent } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { CommandDefinition } from '../api/types'
import { Card } from '../components/Card'

export function Commands() {
  const [commands, setCommands] = useState<CommandDefinition[]>([])
  const [name, setName] = useState('')
  const [patterns, setPatterns] = useState('')
  const [description, setDescription] = useState('')
  const [error, setError] = useState('')

  const load = () => api.commands.list().then((rows) => setCommands(rows))

  useEffect(() => {
    load()
  }, [])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    const patternList = patterns
      .split('\n')
      .map((p) => p.trim())
      .filter(Boolean)
    if (!name.trim() || patternList.length === 0) {
      setError('A name and at least one pattern are required.')
      return
    }
    try {
      await api.commands.upsert(name.trim(), {
        patterns: patternList,
        description,
        defaults: {},
        type: null,
        enabled: true,
      })
      setName('')
      setPatterns('')
      setDescription('')
      load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create command')
    }
  }

  const remove = async (n: string) => {
    await api.commands.remove(n)
    load()
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">Commands</h1>
        <p className="mt-1 text-sm text-slate-400">
          Custom voice commands - every phrasing routes through the same parser as the
          built-ins.
        </p>
      </div>

      <Card title="Add a command">
        <form onSubmit={create} className="flex flex-col gap-3">
          <div className="flex gap-3">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="lock_screen"
              className="input flex-1"
            />
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Lock the screen"
              className="input flex-1"
            />
          </div>
          <textarea
            value={patterns}
            onChange={(e) => setPatterns(e.target.value)}
            placeholder={'One phrasing per line:\nlock the screen\nlock my computer'}
            className="input min-h-24 font-mono text-xs"
          />
          <button type="submit" className="btn-primary self-start">
            <Plus size={15} /> Add command
          </button>
          {error && <p className="text-sm text-rose-400">{error}</p>}
        </form>
      </Card>

      <Card title={`${commands.length} commands`}>
        <div className="flex flex-col gap-2">
          {commands.map((c) => (
            <div
              key={c.name}
              className="flex items-start justify-between rounded-xl border border-white/5 bg-white/[0.02] p-3"
            >
              <div>
                <div className="font-medium text-slate-100">{c.name}</div>
                {c.description && (
                  <div className="text-xs text-slate-500">{c.description}</div>
                )}
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {c.patterns.map((p) => (
                    <span
                      key={p}
                      className="rounded-md bg-white/5 px-2 py-0.5 font-mono text-xs text-slate-400"
                    >
                      {p}
                    </span>
                  ))}
                </div>
              </div>
              <button
                onClick={() => remove(c.name)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
                aria-label={`Delete ${c.name}`}
              >
                <Trash2 size={15} />
              </button>
            </div>
          ))}
          {commands.length === 0 && (
            <p className="text-sm text-slate-500">No commands configured.</p>
          )}
        </div>
      </Card>
    </div>
  )
}
