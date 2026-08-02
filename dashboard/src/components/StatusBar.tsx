import { useEffect, useRef, useState } from 'react'
import { AudioLines, Gauge, Mic, Settings2, Volume2, Zap } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'

/** How often the API round-trip is timed. Rare enough to be free; the value
 *  is a real measurement, not a synthetic "response speed" rating. */
const PING_MS = 10_000

/**
 * The floating bottom status bar.
 *
 * Every value here is read from the live config or measured directly.
 * Fields in the visual reference that Friday has no source for (process
 * uptime, a "response speed" grade) are omitted rather than invented.
 */
export function StatusBar() {
  const navigate = useNavigate()
  const [wakeWord, setWakeWord] = useState<string | null>(null)
  const [sensitivity, setSensitivity] = useState<number | null>(null)
  const [volume, setVolume] = useState<number | null>(null)
  const [latency, setLatency] = useState<number | null>(null)

  useEffect(() => {
    let cancelled = false

    api.assistant
      .get()
      .then(({ data }) => {
        if (cancelled) return
        // `wake_words` may be omitted entirely, in which case the display
        // name is the wake word (see utils/config.py).
        const words = data.wake_words
        const first = Array.isArray(words) && words.length ? String(words[0]) : null
        setWakeWord(first ?? (data.display_name ? String(data.display_name) : null))
      })
      .catch(() => undefined)

    api.settings
      .get('speech')
      .then((s) => !cancelled && setSensitivity(Number(s.data.energy_threshold ?? NaN)))
      .catch(() => undefined)

    api.settings
      .get('tts')
      .then((s) => !cancelled && setVolume(Number(s.data.volume ?? NaN)))
      .catch(() => undefined)

    return () => {
      cancelled = true
    }
  }, [])

  // Latency: the actual round-trip to the local API, measured here.
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => {
    let cancelled = false
    const ping = () => {
      if (document.hidden) return
      const started = performance.now()
      api
        .home()
        .then(() => !cancelled && setLatency(Math.round(performance.now() - started)))
        .catch(() => !cancelled && setLatency(null))
    }
    ping()
    timer.current = setInterval(ping, PING_MS)
    return () => {
      cancelled = true
      if (timer.current) clearInterval(timer.current)
    }
  }, [])

  return (
    <div className="panel flex items-center gap-6 rounded-2xl px-5 py-2.5 text-[11px] text-slate-400">
      <Item icon={<AudioLines size={13} />} label="Wake Word">
        <span className="text-slate-200 capitalize">{wakeWord ?? '—'}</span>
      </Item>

      <Item icon={<Mic size={13} />} label="Listening Threshold">
        <span className="text-slate-200">
          {sensitivity !== null && Number.isFinite(sensitivity) ? sensitivity.toFixed(0) : '—'}
        </span>
      </Item>

      <Item icon={<Zap size={13} />} label="Latency">
        <span className="text-slate-200">{latency === null ? '—' : `${latency} ms`}</span>
      </Item>

      <Item icon={<Volume2 size={13} />} label="Volume">
        <span className="text-slate-200">
          {volume !== null && Number.isFinite(volume) ? `${Math.round(volume * 100)}%` : '—'}
        </span>
      </Item>

      {/* Buttons rather than links: the sidebar already links to both, and a
          second link with the same accessible name makes the destination
          ambiguous when navigating by role. */}
      <div className="ml-auto flex items-center gap-3">
        <button
          type="button"
          onClick={() => navigate('/diagnostics')}
          aria-label="Open diagnostics"
          className="rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-white/5 hover:text-cyan-300"
        >
          <Gauge size={15} />
        </button>
        <button
          type="button"
          onClick={() => navigate('/settings')}
          aria-label="Open settings"
          className="rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-white/5 hover:text-cyan-300"
        >
          <Settings2 size={15} />
        </button>
      </div>
    </div>
  )
}

function Item({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-center gap-2 whitespace-nowrap">
      <span className="text-cyan-400/70">{icon}</span>
      <span className="hidden sm:inline">{label}:</span>
      {children}
    </div>
  )
}
