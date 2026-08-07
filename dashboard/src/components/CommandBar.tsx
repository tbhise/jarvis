// Type a command instead of speaking it. Runs the exact same pipeline the
// microphone feeds - POST /api/assistant/command is a thin wrapper over
// Assistant.handle_command - so anything Friday can be told, it can be typed.
//
// The only way to drive the assistant on a machine with no microphone, where
// the voice loop falls back to text-only (desktop/app.py::_run_assistant).

import { useState, type FormEvent } from 'react'
import { CornerDownLeft, Loader2, Send } from 'lucide-react'
import { motion, AnimatePresence } from 'motion/react'
import { api, ApiError } from '../api/client'
import type { TurnResult } from '../api/types'

export function CommandBar({ placeholder = 'open youtube' }: { placeholder?: string }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [turn, setTurn] = useState<TurnResult | null>(null)
  const [error, setError] = useState('')

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const command = text.trim()
    if (!command || busy) return

    setBusy(true)
    setError('')
    setTurn(null)
    try {
      const result = await api.assistant.command(command)
      setTurn(result)
      // Cleared only on success: a command that failed to send is usually one
      // worth editing and retrying, not retyping.
      setText('')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not reach the assistant.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <form onSubmit={submit} className="flex gap-2.5">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={placeholder}
          aria-label="Type a command"
          disabled={busy}
          className="input flex-1 disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={busy || !text.trim()}
          className="btn-primary disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />}
          {busy ? 'Running' : 'Send'}
        </button>
      </form>

      {/* role=status so the reply is announced - a typed command gives no
          audible confirmation the way a spoken one does. */}
      <div role="status" aria-live="polite">
        <AnimatePresence mode="wait">
          {error && (
            <motion.p
              key="error"
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              className="text-sm text-rose-300"
            >
              {error}
            </motion.p>
          )}

          {turn && !error && (
            <motion.div
              key={`${turn.transcript}-${turn.response}`}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              className="panel-row flex items-start gap-2.5 rounded-2xl px-3.5 py-2.5"
            >
              <CornerDownLeft
                size={14}
                className={`mt-0.5 shrink-0 ${
                  turn.success ? 'text-cyan-400/80' : 'text-amber-400/80'
                }`}
              />
              <div className="min-w-0 flex-1">
                <p className="text-sm text-slate-200">{turn.response || '(no reply)'}</p>
                {/* The reason it failed, when the reply itself does not say. */}
                {turn.detail && turn.detail !== turn.response && (
                  <p className="mt-1 text-xs text-rose-300/90">{turn.detail}</p>
                )}
                <p className="mt-1 text-[11px] text-slate-500">
                  {turn.intent}
                  {turn.actions > 0 && ` · ${turn.actions} action${turn.actions === 1 ? '' : 's'}`}
                  {turn.duration > 0 && ` · ${turn.duration.toFixed(1)}s`}
                </p>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  )
}
