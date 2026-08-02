import { useEffect, useMemo, useState } from 'react'
import { motion } from 'motion/react'
import {
  Mic,
  AudioLines,
  BrainCircuit,
  Clock,
  BellRing,
  CheckCircle2,
  XCircle,
  Activity,
  FolderKanban,
  Globe,
  Terminal,
  GitBranch,
  AppWindow,
  Brain,
} from 'lucide-react'
import { api } from '../api/client'
import { useHomeStatus } from '../hooks/useHomeStatus'
import { useMicLevel } from '../hooks/useMicLevel'
import type { DiagnosticsReport, HistoryEntry, HomeStatus, Reminder } from '../api/types'
import { Card, StatCard } from '../components/Card'
import { Gauge } from '../components/Gauge'
import { Orb, type OrbState } from '../components/Orb'
import { LiveTranscript } from '../components/LiveTranscript'

const ORB_STATES: readonly OrbState[] = [
  'idle',
  'listening',
  'thinking',
  'executing',
  'speaking',
  'conversation',
  'offline',
]

export function Home() {
  const { status, reachable } = useHomeStatus()
  const [report, setReport] = useState<DiagnosticsReport | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .diagnostics()
      .then((r) => !cancelled && setReport(r))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  // The server is the source of truth (core.models.AssistantState via
  // /api/home); an unrecognised value or an unreachable API both read as
  // "offline" rather than guessing.
  const reportedState: OrbState =
    !reachable || !status
      ? 'offline'
      : (ORB_STATES as string[]).includes(status.state)
        ? (status.state as OrbState)
        : 'offline'

  // Conversation mode is a real, separately reported flag; show it as its own
  // state, but never over a more specific one (speaking beats waiting).
  const orbState: OrbState =
    reportedState === 'idle' && status?.conversation ? 'conversation' : reportedState

  // Only tapped while actually listening - released the moment it ends.
  const { level, supported } = useMicLevel(orbState === 'listening')
  const micLevel = supported ? level : undefined

  return (
    <div className="flex flex-col gap-6">
      <Hero status={status} orbState={orbState} level={micLevel} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1fr_auto]">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <StatCard
            label="Voice engine"
            value={status?.voice_engine ?? '—'}
            icon={<AudioLines size={13} />}
            sub="Speech output"
            delay={40}
          />
          <StatCard
            label="Speech engine"
            value={status?.speech_engine ?? '—'}
            icon={<Mic size={13} />}
            sub="Transcription"
            delay={80}
          />
          <StatCard
            label="Planner"
            value={status?.planner ?? '—'}
            icon={<BrainCircuit size={13} />}
            sub="Command routing"
            delay={120}
          />
        </div>

        {/* Circular readouts, bound to live measurements only. */}
        <Card className="flex items-center justify-center gap-8 px-8" hover delay={160}>
          <Gauge label="CPU" value={status?.cpu_percent} caption="load" />
          <Gauge label="Memory" value={status?.ram_percent} caption="in use" />
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="Recent commands" icon={<Clock size={14} />} delay={200}>
          <Timeline entries={status?.recent_commands ?? []} />
        </Card>

        <Card title="Upcoming reminders" icon={<BellRing size={14} />} delay={240}>
          <Reminders reminders={status?.upcoming_reminders ?? []} />
        </Card>
      </div>

      <Card title="System status" icon={<Activity size={14} />} delay={280}>
        <SystemStatus report={report} status={status} reachable={reachable} />
      </Card>
    </div>
  )
}

/* --------------------------------------------------------------------------
   Hero banner
   -------------------------------------------------------------------------- */

function Hero({
  status,
  orbState,
  level,
}: {
  status: HomeStatus | null
  orbState: OrbState
  level?: number
}) {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  const name = status?.assistant_name ?? 'Friday'
  const last = status?.recent_commands?.[0]

  const caption: Record<OrbState, string> = {
    listening: 'Listening for the wake word',
    idle: status?.running ? 'Standing by' : 'The voice loop is not running',
    thinking: 'Thinking…',
    executing: 'Working on it…',
    speaking: 'Speaking',
    conversation: 'Conversation mode — no wake word needed',
    offline: 'Cannot reach the local API',
  }
  const statusCaption = caption[orbState]

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
      className="glass-raised glow-border sheen relative overflow-hidden rounded-3xl p-8"
    >
      {/* Layered depth, back to front: technical grid, drifting gradient,
          then a state-tinted bloom behind the orb. */}
      <div className="hud-grid pointer-events-none absolute inset-0 opacity-40" />
      <div className="aurora pointer-events-none absolute inset-0" />
      <div
        className="pointer-events-none absolute -right-24 -top-24 h-80 w-80 rounded-full blur-3xl transition-colors duration-700"
        style={{
          background:
            orbState === 'offline'
              ? 'rgba(100,116,139,0.14)'
              : orbState === 'listening'
                ? 'rgba(34,211,238,0.20)'
                : 'rgba(99,102,241,0.16)',
        }}
      />

      <div className="relative flex flex-col items-center gap-6 text-center sm:flex-row sm:items-center sm:text-left">
        <Orb state={orbState} size={124} ambient level={level} />

        <div className="min-w-0 flex-1">
          <div className="label-hud text-[10px] text-slate-500">
            {greeting(now)} · {now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
          </div>

          <h1 className="display mt-2 bg-gradient-to-r from-white via-cyan-100 to-slate-400 bg-clip-text text-[2.75rem] leading-none text-transparent">
            {name} is {orbState === 'offline' ? 'offline' : status?.running ? 'online' : 'idle'}
          </h1>

          <div className="mt-3 flex flex-wrap items-center justify-center gap-3 sm:justify-start">
            <StatusPill state={orbState} label={statusCaption} />
            {/* Microphone level - listening only. Speaking has its own
                visual on the orb; showing bars for it implied Friday was
                still recording. */}
            {orbState === 'listening' && <Waveform level={level} />}
          </div>

          <LiveTranscript
            state={orbState}
            text={status?.transcript ?? ''}
            partial={status?.partial ?? ''}
            level={level}
          />

          {last && (
            <div className="mt-4 flex items-center justify-center gap-2 text-xs text-slate-500 sm:justify-start">
              <span className="text-slate-600">Last command</span>
              <span className="truncate text-slate-300">{last.command}</span>
              <span className={last.success ? 'text-emerald-400' : 'text-rose-400'}>
                {last.success ? 'ok' : 'failed'}
              </span>
            </div>
          )}
        </div>
      </div>
    </motion.div>
  )
}

function StatusPill({ state, label }: { state: OrbState; label: string }) {
  const tone: Record<OrbState, string> = {
    listening: 'bg-cyan-400/10 text-cyan-300 ring-cyan-400/25',
    idle: 'bg-slate-400/10 text-slate-300 ring-slate-400/20',
    thinking: 'bg-violet-400/10 text-violet-300 ring-violet-400/25',
    executing: 'bg-indigo-400/10 text-indigo-300 ring-indigo-400/25',
    speaking: 'bg-blue-400/10 text-blue-300 ring-blue-400/25',
    conversation: 'bg-emerald-400/10 text-emerald-300 ring-emerald-400/25',
    offline: 'bg-rose-400/10 text-rose-300 ring-rose-400/25',
  }

  const dot: Record<OrbState, string> = {
    listening: 'bg-cyan-400',
    idle: 'bg-slate-400',
    thinking: 'bg-violet-400',
    executing: 'bg-indigo-400',
    speaking: 'bg-blue-400',
    conversation: 'bg-emerald-400',
    offline: 'bg-rose-400',
  }

  return (
    <span className={`badge px-3 py-1 ring-1 ${tone[state]}`}>
      <span
        className={`h-1.5 w-1.5 rounded-full ${dot[state]} ${
          state === 'listening' || state === 'conversation' ? 'animate-live' : ''
        }`}
      />
      {label}
    </span>
  )
}

/** Per-bar weighting, so a live level reads as a waveform rather than a
 *  row of bars all moving together. */
const MIC_BARS = [0.5, 0.9, 0.6, 1, 0.7, 0.85, 0.45]

/**
 * The microphone level meter, shown only while listening.
 *
 * With a real `level` each bar tracks the input amplitude; without one (mic
 * access denied) it falls back to the synthetic pulse so the UI still shows
 * that Friday is recording.
 */
function Waveform({ level }: { level?: number }) {
  const live = level !== undefined
  return (
    <span className="flex h-5 items-center gap-[3px]" aria-hidden>
      {MIC_BARS.map((peak, i) => (
        <span
          key={i}
          className="w-[3px] rounded-full bg-cyan-300"
          style={
            live
              ? {
                  // A floor of 12% keeps the meter visible in silence.
                  height: `${Math.min(100, 12 + level * peak * 110)}%`,
                  transition: 'height 90ms linear',
                }
              : {
                  height: `${peak * 100}%`,
                  animation: `wave-bar ${0.5 + (i % 3) * 0.15}s ease-in-out ${i * 0.07}s infinite`,
                }
          }
        />
      ))}
    </span>
  )
}

/* --------------------------------------------------------------------------
   Recent commands, as a timeline
   -------------------------------------------------------------------------- */

/** Intent -> glyph. Prefix match, so `open_project`/`open_folder` and the
 *  learned `learned_*` variants all resolve without an exhaustive table. */
const INTENT_ICONS: [string, typeof Clock][] = [
  ['git', GitBranch],
  ['open_project', FolderKanban],
  ['open_website', Globe],
  ['search_website', Globe],
  ['play_on_website', Globe],
  ['open_application', AppWindow],
  ['close_application', AppWindow],
  ['open_terminal', Terminal],
  ['run_', Terminal],
  ['remember', Brain],
  ['forget', Brain],
  ['list_notes', Brain],
]

function intentIcon(intent: string) {
  const hit = INTENT_ICONS.find(([prefix]) => intent.includes(prefix))
  return hit ? hit[1] : Clock
}

function Timeline({ entries }: { entries: HistoryEntry[] }) {
  if (!entries.length) return <Empty>Nothing run yet.</Empty>

  return (
    <ol className="relative flex flex-col">
      {/* The spine. Stops short of the last dot so it does not dangle. */}
      <span className="absolute bottom-4 left-[7px] top-2 w-px bg-gradient-to-b from-cyan-400/30 to-transparent" />

      {entries.map((entry, i) => (
        <motion.li
          key={`${entry.time}-${i}`}
          initial={{ opacity: 0, x: -6 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: i * 0.05, duration: 0.28 }}
          className="group relative flex items-start gap-3 rounded-lg py-1.5 pl-6 pr-1 transition-colors hover:bg-white/[0.03]"
        >
          <span className="absolute left-0 top-2.5">
            {entry.success ? (
              <CheckCircle2 size={15} className="text-emerald-400" />
            ) : (
              <XCircle size={15} className="text-rose-400" />
            )}
          </span>

          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              {(() => {
                const Glyph = intentIcon(entry.intent)
                return (
                  <Glyph
                    size={12}
                    className="shrink-0 text-slate-500 transition-colors group-hover:text-cyan-300"
                  />
                )
              })()}
              <span className="truncate text-sm text-slate-200">{entry.command}</span>
            </div>
            <div className="mt-0.5 flex items-center gap-2 pl-[18px] text-[11px] text-slate-500">
              <span>{shortTime(entry.time)}</span>
              {entry.duration > 0 && (
                <>
                  <span className="text-slate-700">·</span>
                  <span>{formatDuration(entry.duration)}</span>
                </>
              )}
              {entry.intent && (
                <>
                  <span className="text-slate-700">·</span>
                  <span className="truncate">{entry.intent}</span>
                </>
              )}
            </div>
            {!entry.success && entry.detail && (
              <div className="mt-0.5 truncate pl-[18px] text-[11px] text-rose-400/80">
                {entry.detail}
              </div>
            )}
          </div>

          <span
            className={`badge shrink-0 ${
              entry.success
                ? 'bg-emerald-400/10 text-emerald-300'
                : 'bg-rose-400/10 text-rose-300'
            }`}
          >
            {entry.success ? 'ok' : 'failed'}
          </span>
        </motion.li>
      ))}
    </ol>
  )
}

/* --------------------------------------------------------------------------
   Reminders, with a live countdown
   -------------------------------------------------------------------------- */

function Reminders({ reminders }: { reminders: Reminder[] }) {
  const [, tick] = useState(0)

  // One timer for the whole list rather than one per row.
  useEffect(() => {
    if (!reminders.length) return
    const id = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(id)
  }, [reminders.length])

  if (!reminders.length) return <Empty>No reminders set.</Empty>

  return (
    <div className="flex flex-col gap-2">
      {reminders.map((reminder, i) => {
        const remaining = secondsUntil(reminder.due_at)
        const waiting = reminder.awaiting_ack
        const due = remaining <= 0

        return (
          <motion.div
            key={reminder.id}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: i * 0.05, duration: 0.28 }}
            className="flex items-center gap-3 rounded-xl border border-white/5 bg-white/[0.02] p-3 transition-colors hover:border-white/10"
          >
            <BellRing
              size={15}
              className={
                waiting ? 'shrink-0 animate-live text-amber-300' : 'shrink-0 text-slate-500'
              }
            />

            <div className="min-w-0 flex-1">
              <div className="truncate text-sm text-slate-200">{reminder.message}</div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                every {formatDuration(reminder.interval_seconds)}
              </div>
            </div>

            <div className="shrink-0 text-right">
              <div
                className={`text-sm font-medium ${
                  waiting ? 'text-amber-300' : due ? 'text-cyan-300' : 'text-slate-300'
                }`}
              >
                {waiting ? 'awaiting yes' : due ? 'due now' : formatDuration(remaining)}
              </div>
              <div className="text-[11px] text-slate-600">
                {waiting ? `fired ${reminder.fire_count}x` : 'until next'}
              </div>
            </div>
          </motion.div>
        )
      })}
    </div>
  )
}

/* --------------------------------------------------------------------------
   System status panel
   -------------------------------------------------------------------------- */

type Tone = 'ok' | 'warn' | 'bad' | 'unknown'

/** Panel row -> the diagnostics check whose result it mirrors. */
const SUBSYSTEMS: { label: string; check: string }[] = [
  { label: 'Wake word', check: 'Wake word' },
  { label: 'Speech', check: 'Speech engine' },
  { label: 'Voice', check: 'Speaker' },
  { label: 'Ollama', check: 'Ollama' },
  { label: 'Memory', check: 'Memory' },
  { label: 'Learning', check: 'Learning' },
  { label: 'Database', check: 'Database' },
  { label: 'Configuration', check: 'Configuration' },
]

function SystemStatus({
  report,
  status,
  reachable,
}: {
  report: DiagnosticsReport | null
  status: HomeStatus | null
  reachable: boolean
}) {
  const rows = useMemo(() => {
    const byName = new Map(report?.checks?.map((c) => [c.name, c]) ?? [])
    const mapped = SUBSYSTEMS.map(({ label, check }) => {
      const found = byName.get(check)
      return {
        label,
        tone: (found ? (found.ok ? 'ok' : 'bad') : 'unknown') as Tone,
        detail: found?.detail ?? 'not reported',
      }
    })
    // The planner is a live property of the running assistant, not a check.
    return [
      ...mapped,
      {
        label: 'Planner',
        tone: (reachable ? 'ok' : 'unknown') as Tone,
        detail: status?.planner ?? 'unknown',
      },
    ]
  }, [report, status, reachable])

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-3">
      {rows.map((row, i) => (
        <motion.div
          key={row.label}
          initial={{ opacity: 0, scale: 0.98 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ delay: i * 0.03, duration: 0.25 }}
          title={row.detail}
          className="flex items-center gap-2.5 rounded-xl border border-white/5 bg-white/[0.02] px-3 py-2.5 transition-colors hover:border-white/10"
        >
          <span className={`h-2 w-2 shrink-0 rounded-full ${toneDot(row.tone)}`} />
          <div className="min-w-0">
            <div className="truncate text-xs font-medium text-slate-200">{row.label}</div>
            <div className="truncate text-[11px] text-slate-500">{row.detail}</div>
          </div>
        </motion.div>
      ))}
    </div>
  )
}

function toneDot(tone: Tone) {
  return {
    ok: 'bg-emerald-400 shadow-[0_0_8px_1px_rgba(52,211,153,0.5)]',
    warn: 'bg-amber-400 shadow-[0_0_8px_1px_rgba(251,191,36,0.5)]',
    bad: 'bg-rose-400 shadow-[0_0_8px_1px_rgba(251,113,133,0.5)]',
    unknown: 'bg-slate-600',
  }[tone]
}

/* --------------------------------------------------------------------------
   Helpers
   -------------------------------------------------------------------------- */

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-slate-500">{children}</p>
}

function greeting(now: Date): string {
  const hour = now.getHours()
  if (hour < 12) return 'Good morning'
  if (hour < 18) return 'Good afternoon'
  return 'Good evening'
}

function shortTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function secondsUntil(iso: string): number {
  const due = new Date(iso).getTime()
  if (Number.isNaN(due)) return 0
  return Math.max(0, Math.round((due - Date.now()) / 1000))
}

/** "45s", "12m", "1h 5m" - short enough for a table cell. */
function formatDuration(seconds: number): string {
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `${hours}h ${rest}m` : `${hours}h`
}
