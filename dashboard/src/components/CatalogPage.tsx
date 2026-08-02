import { useEffect, useState, type FormEvent } from 'react'
import { Plus, Trash2, Power, PowerOff, Search } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { CatalogEntry, CatalogKind } from '../api/types'
import { Card } from './Card'

export interface FieldSpec {
  key: string
  label: string
  placeholder?: string
  required?: boolean
  /** Stored as a JSON array (comma-separated in this simple form UI). */
  list?: boolean
}

interface CatalogPageProps {
  kind: CatalogKind
  title: string
  description: string
  fields: FieldSpec[]
}

const emptyForm = (fields: FieldSpec[]) =>
  Object.fromEntries(fields.map((f) => [f.key, '']))

export function CatalogPage({ kind, title, description, fields }: CatalogPageProps) {
  const [entries, setEntries] = useState<CatalogEntry[]>([])
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [newKey, setNewKey] = useState('')
  const [form, setForm] = useState<Record<string, string>>(emptyForm(fields))
  const [aliases, setAliases] = useState('')

  const client = api.catalog(kind)

  const load = () => {
    setLoading(true)
    client
      .list()
      .then((rows) => setEntries(rows.sort((a, b) => a.key.localeCompare(b.key))))
      .catch(() => setError('Could not load ' + title.toLowerCase()))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    if (!newKey.trim()) return
    try {
      const data = Object.fromEntries(
        Object.entries(form)
          .filter(([, v]) => v !== '')
          .map(([k, v]) => {
            const spec = fields.find((f) => f.key === k)
            return spec?.list
              ? [k, v.split(',').map((s) => s.trim()).filter(Boolean)]
              : [k, v]
          }),
      )
      await client.upsert(newKey.trim(), {
        data,
        aliases: aliases
          .split(',')
          .map((a) => a.trim())
          .filter(Boolean),
        enabled: true,
      })
      setNewKey('')
      setForm(emptyForm(fields))
      setAliases('')
      load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create entry')
    }
  }

  const remove = async (key: string) => {
    await client.remove(key)
    load()
  }

  const toggle = async (entry: CatalogEntry) => {
    await client.setEnabled(entry.key, !entry.enabled)
    load()
  }

  const filtered = entries.filter(
    (e) =>
      e.key.toLowerCase().includes(query.toLowerCase()) ||
      e.aliases.some((a) => a.toLowerCase().includes(query.toLowerCase())),
  )

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">{title}</h1>
        <p className="mt-1 text-sm text-slate-400">{description}</p>
      </div>

      <Card title={`Add ${title.toLowerCase().replace(/s$/, '')}`}>
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          <Field label="key">
            <input
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              placeholder="unique_key"
              className="input"
              required
            />
          </Field>
          {fields.map((f) => (
            <Field key={f.key} label={f.label}>
              <input
                value={form[f.key] ?? ''}
                onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}
                placeholder={f.placeholder}
                required={f.required}
                className="input"
              />
            </Field>
          ))}
          <Field label="aliases (comma separated)">
            <input
              value={aliases}
              onChange={(e) => setAliases(e.target.value)}
              placeholder="alias one, alias two"
              className="input w-56"
            />
          </Field>
          <button type="submit" className="btn-primary">
            <Plus size={15} /> Add
          </button>
        </form>
        {error && <p className="mt-3 text-sm text-rose-400">{error}</p>}
      </Card>

      <Card
        title={`${filtered.length} ${title.toLowerCase()}`}
        actions={
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-2.5 text-slate-500" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search..."
              className="input pl-8 py-1.5 text-xs"
            />
          </div>
        }
      >
        {loading ? (
          <p className="text-sm text-slate-500">Loading…</p>
        ) : filtered.length === 0 ? (
          <p className="text-sm text-slate-500">Nothing here yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="pb-2 pr-4">Key</th>
                  {fields.map((f) => (
                    <th key={f.key} className="pb-2 pr-4">
                      {f.label}
                    </th>
                  ))}
                  <th className="pb-2 pr-4">Aliases</th>
                  <th className="pb-2 pr-4">Status</th>
                  <th className="pb-2" />
                </tr>
              </thead>
              <tbody>
                {filtered.map((entry) => (
                  <tr
                    key={entry.key}
                    className="border-t border-white/5 text-slate-300 hover:bg-white/[0.03]"
                  >
                    <td className="py-2.5 pr-4 font-medium text-slate-100">{entry.key}</td>
                    {fields.map((f) => (
                      <td key={f.key} className="py-2.5 pr-4 text-slate-400">
                        {formatValue(entry.data[f.key])}
                      </td>
                    ))}
                    <td className="py-2.5 pr-4 text-slate-500">
                      {entry.aliases.join(', ') || '—'}
                    </td>
                    <td className="py-2.5 pr-4">
                      <button
                        onClick={() => toggle(entry)}
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${
                          entry.enabled
                            ? 'bg-emerald-400/10 text-emerald-300'
                            : 'bg-slate-500/10 text-slate-400'
                        }`}
                      >
                        {entry.enabled ? <Power size={11} /> : <PowerOff size={11} />}
                        {entry.enabled ? 'Enabled' : 'Disabled'}
                      </button>
                    </td>
                    <td className="py-2.5 text-right">
                      <button
                        onClick={() => remove(entry.key)}
                        className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-400/10 hover:text-rose-400"
                        aria-label={`Delete ${entry.key}`}
                      >
                        <Trash2 size={15} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}

function formatValue(value: unknown): string {
  if (value == null || value === '') return '—'
  if (Array.isArray(value)) return value.join(', ') || '—'
  return String(value)
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-xs text-slate-400">
      {label}
      {children}
    </label>
  )
}
