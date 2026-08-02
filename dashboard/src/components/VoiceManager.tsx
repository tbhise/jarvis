import { useEffect, useState } from 'react'
import { Volume2, RefreshCw } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { Voice } from '../api/types'
import { Card } from './Card'

/**
 * Piper voice picker. Selecting writes `tts.piper.model` through the normal
 * settings path, so the running configuration reloads exactly as it does for
 * any other settings change - there is no separate "apply".
 */
export function VoiceManager() {
  const [voices, setVoices] = useState<Voice[] | null>(null)
  const [selected, setSelected] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = () =>
    api.voices
      .list()
      .then((rows) => {
        setVoices(rows)
        setSelected(rows.find((v) => v.selected)?.path ?? rows[0]?.path ?? '')
        setError('')
      })
      .catch((err) => {
        setVoices([])
        setError(err instanceof ApiError ? err.message : 'Could not list voices')
      })

  useEffect(() => {
    load()
  }, [])

  const announce = (text: string) => {
    setMessage(text)
    setTimeout(() => setMessage(''), 2500)
  }

  const run = async (action: Promise<unknown>, ok: string) => {
    setBusy(true)
    setError('')
    try {
      await action
      announce(ok)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const current = voices?.find((v) => v.path === selected)

  return (
    <Card
      title="Voice"
      icon={<Volume2 size={14} />}
      actions={
        <button onClick={load} className="btn-secondary" disabled={busy}>
          <RefreshCw size={14} /> Rescan
        </button>
      }
    >
      {voices === null ? (
        <p className="text-sm text-slate-500">Looking for installed voices…</p>
      ) : voices.length === 0 ? (
        <p className="text-sm text-slate-500">
          No Piper voices found. Download a <code>.onnx</code> voice (and its{' '}
          <code>.onnx.json</code>) into <code>voices/</code>, then Rescan — Friday keeps
          speaking through the built-in Windows voice until then.
        </p>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <select
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
              className="input min-w-64 flex-1"
              aria-label="Piper voice"
            >
              {voices.map((voice) => (
                <option key={voice.path} value={voice.path} disabled={!voice.usable}>
                  {voice.display}
                  {voice.usable ? '' : ' — missing .onnx.json'}
                  {voice.selected ? '  ✓' : ''}
                </option>
              ))}
            </select>

            <button
              className="btn-secondary"
              disabled={busy || !selected || !current?.usable}
              onClick={() => run(api.voices.preview(selected), 'Preview played')}
            >
              <Volume2 size={14} /> Preview
            </button>

            <button
              className="btn-primary"
              disabled={busy || !selected || !current?.usable}
              onClick={() =>
                run(
                  api.voices.select(selected).then(load),
                  'Voice applied — Friday speaks with it from the next reply',
                )
              }
            >
              Use this voice
            </button>
          </div>

          {current && (
            <p className="text-xs text-slate-500">
              <span className="text-slate-600">Model:</span> {current.path}
            </p>
          )}
        </div>
      )}

      {message && <p className="mt-3 text-xs text-emerald-400">{message}</p>}
      {error && <p className="mt-3 text-xs text-rose-400">{error}</p>}
    </Card>
  )
}
