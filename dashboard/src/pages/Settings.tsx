import { useEffect, useState } from 'react'
import { Save, Download, Upload } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { SettingsSection } from '../api/types'
import { Card } from '../components/Card'
import { VoiceManager } from '../components/VoiceManager'

export function Settings() {
  const [sections, setSections] = useState<SettingsSection[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [exportDir, setExportDir] = useState('data\\backup')
  const [importDir, setImportDir] = useState('config')
  const [message, setMessage] = useState('')

  useEffect(() => {
    api.settings.list().then((rows) => {
      setSections(rows)
      setDrafts(Object.fromEntries(rows.map((r) => [r.section, JSON.stringify(r.data, null, 2)])))
    })
  }, [])

  const save = async (section: string) => {
    setErrors({ ...errors, [section]: '' })
    try {
      const data = JSON.parse(drafts[section] ?? '{}')
      await api.settings.set(section, data)
      setMessage(`${section} saved`)
      setTimeout(() => setMessage(''), 2000)
    } catch (err) {
      setErrors({
        ...errors,
        [section]: err instanceof ApiError ? err.message : 'Invalid JSON',
      })
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">Settings</h1>
        <p className="mt-1 text-sm text-slate-400">
          Every settings.yaml section, edited directly - no manual file editing.
        </p>
      </div>

      <VoiceManager />

      <Card title="Backup">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Export to folder
            <input
              value={exportDir}
              onChange={(e) => setExportDir(e.target.value)}
              className="input w-56"
            />
          </label>
          <button
            className="btn-secondary"
            onClick={() =>
              api.settings.export(exportDir).then((r) => {
                setMessage(r.message)
                setTimeout(() => setMessage(''), 3000)
              })
            }
          >
            <Download size={14} /> Export
          </button>
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Import from folder
            <input
              value={importDir}
              onChange={(e) => setImportDir(e.target.value)}
              className="input w-56"
            />
          </label>
          <button
            className="btn-secondary"
            onClick={() =>
              api.settings.import(importDir).then((r) => {
                setMessage(r.message)
                setTimeout(() => setMessage(''), 3000)
              })
            }
          >
            <Upload size={14} /> Import
          </button>
        </div>
        {message && <p className="mt-3 text-sm text-emerald-400">{message}</p>}
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {sections.map((s) => (
          <Card
            key={s.section}
            title={s.section}
            actions={
              <button onClick={() => save(s.section)} className="btn-secondary py-1.5 text-xs">
                <Save size={13} /> Save
              </button>
            }
          >
            <textarea
              value={drafts[s.section] ?? ''}
              onChange={(e) => setDrafts({ ...drafts, [s.section]: e.target.value })}
              className="input min-h-40 w-full font-mono text-xs"
              spellCheck={false}
            />
            {errors[s.section] && (
              <p className="mt-2 text-xs text-rose-400">{errors[s.section]}</p>
            )}
          </Card>
        ))}
      </div>
    </div>
  )
}
