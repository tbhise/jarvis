import { useEffect, useMemo, useState } from 'react'
import { motion } from 'motion/react'
import {
  Mic,
  AudioLines,
  BrainCircuit,
  MessageSquare,
  Database,
  ChevronRight,
  CheckCircle2,
  XCircle,
  FolderKanban,
  Folder,
  Globe,
  Terminal,
  GitBranch,
  AppWindow,
  Brain,
  Clock,
  Volume2,
  Activity,
  BellRing,
  Cpu,
  ListChecks,
  Keyboard,
  Ear,
} from 'lucide-react'
import { api } from '../api/client'
import { useHomeStatus } from '../hooks/useHomeStatus'
import { useMicLevel } from '../hooks/useMicLevel'
import type {
  DiagnosticsReport,
  HistoryEntry,
  HomeStatus,
  Reminder,
  VoiceEvent,
} from '../api/types'
import { Orb, type OrbState } from '../components/Orb'
import { CommandBar } from '../components/CommandBar'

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
  const [model, setModel] = useState<string | null>(null)
  const [voice, setVoice] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .diagnostics()
      .then((r) => !cancelled && setReport(r))
      .catch(() => undefined)
    // The model name and configured voice are real config, read from the
    // same settings API the Assistant page uses - not invented labels.
    api.settings
      .get('ollama')
      .then((s) => !cancelled && setModel(s.data.model ? String(s.data.model) : null))
      .catch(() => undefined)
    api.settings
      .get('tts')
      .then((s) => !cancelled && setVoice(s.data.voice ? String(s.data.voice) : null))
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

  // No microphone: the assistant is running normally, it just cannot hear.
  // Reported separately from the state so `executing` still reads `executing`.
  const textOnly = status?.voice_input === false

  return (
    <div className="flex flex-col gap-4 pb-1">
      <TopBar conversation={!!status?.conversation} />

      {/* Hero + AI status: the reference's 2.2 : 1 split. */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[2.2fr_1fr]">
        <Hero
          status={status}
          orbState={orbState}
          level={micLevel}
          model={model}
          voice={voice}
          textOnly={textOnly}
        />
        <AiStatus status={status} report={report} model={model} voice={voice} />
      </div>

      {/* Typing reaches the same pipeline the microphone does, so this is
          useful with or without one - and it is the only way in without. */}
      <Panel title="Command" icon={<Keyboard size={13} />} delay={0.05}>
        <CommandBar placeholder={`Tell ${status?.assistant_name ?? 'Friday'} what to do…`} />
      </Panel>

      {/* Only worth the space when the microphone is live and has heard
          something - a text-only setup has nothing to put here. */}
      {!textOnly && !!status?.voice_log?.length && (
        <Panel title="What I Heard" icon={<Ear size={13} />} delay={0.08}>
          <VoiceLog events={status.voice_log} />
        </Panel>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.35fr_1fr]">
        <Panel title="Activity Timeline" icon={<Activity size={13} />} delay={0.1}>
          <Timeline entries={status?.recent_commands ?? []} />
        </Panel>

        <div className="flex flex-col gap-4">
          <Panel title="Current Workspace" icon={<FolderKanban size={13} />} delay={0.15}>
            <CurrentWorkspace report={report} />
          </Panel>

          <Panel title="Upcoming Reminders" icon={<BellRing size={13} />} delay={0.2}>
            <Reminders reminders={status?.upcoming_reminders ?? []} />
          </Panel>
        </div>
      </div>

      <Panel title="System Health" icon={<Cpu size={13} />} delay={0.2}>
        <SystemHealth report={report} status={status} reachable={reachable} />
      </Panel>
    </div>
  )
}

/* --------------------------------------------------------------------------
   Greeting bar
   -------------------------------------------------------------------------- */

function TopBar({ conversation }: { conversation: boolean }) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-1 pt-1">
      <div>
        {/* No name here. The reference greets the *user*, but Friday has no
            notion of who that is - `assistant_name` is the assistant's own
            display name, and printing it after "Good evening" reads as if
            the user were called Friday. The assistant is named in the hero
            ("<name> is / Listening") where it actually means something. */}
        <h1 className="display text-[22px] leading-tight text-white">{greeting(now)}</h1>
        <div className="mt-1 text-[12px] text-slate-500">
          {now.toLocaleDateString([], { weekday: 'long' })} ·{' '}
          {now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
        </div>
      </div>

      {conversation && (
        <motion.div
          initial={{ opacity: 0, scale: 0.96 }}
          animate={{ opacity: 1, scale: 1 }}
          className="panel flex items-center gap-2.5 rounded-2xl px-4 py-2.5 text-[13px] text-slate-200"
        >
          <MessageSquare size={14} className="text-emerald-300" />
          Conversation mode
          <span className="ml-1 h-2 w-2 animate-live rounded-full bg-emerald-400 shadow-[0_0_10px_2px_rgba(52,211,153,0.6)]" />
        </motion.div>
      )}
    </div>
  )
}

/* --------------------------------------------------------------------------
   Hero
   -------------------------------------------------------------------------- */

const STATE_WORD: Record<OrbState, string> = {
  idle: 'Ready',
  listening: 'Listening',
  thinking: 'Thinking',
  executing: 'Working',
  speaking: 'Speaking',
  conversation: 'Listening',
  offline: 'Offline',
}

const STATE_TINT: Record<OrbState, string> = {
  idle: 'from-cyan-200 via-cyan-300 to-blue-400',
  listening: 'from-cyan-200 via-sky-300 to-violet-400',
  thinking: 'from-violet-200 via-violet-300 to-fuchsia-400',
  executing: 'from-indigo-200 via-indigo-300 to-cyan-300',
  speaking: 'from-blue-200 via-sky-300 to-cyan-300',
  conversation: 'from-emerald-200 via-teal-300 to-cyan-300',
  offline: 'from-slate-400 via-slate-500 to-slate-600',
}

function Hero({
  status,
  orbState,
  level,
  model,
  voice,
  textOnly,
}: {
  status: HomeStatus | null
  orbState: OrbState
  level?: number
  model: string | null
  voice: string | null
  textOnly: boolean
}) {
  const caption: Record<OrbState, string> = {
    listening: 'Listening…',
    idle: textOnly
      ? 'Text input only — no microphone'
      : status?.running
        ? 'Standing by'
        : 'The voice loop is not running',
    thinking: 'Thinking…',
    executing: 'Working on it…',
    speaking: 'Speaking',
    conversation: 'Conversation mode — no wake word needed',
    offline: 'Cannot reach the local API',
  }

  // In text-only mode there is never a transcript, but there is a reply.
  const transcript = status?.partial || status?.transcript || ''

  return (
    <motion.section
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
      className="panel relative overflow-hidden rounded-3xl p-6"
    >
      <div className="hud-grid pointer-events-none absolute inset-0 opacity-30" />
      <div className="aurora pointer-events-none absolute inset-0 opacity-50" />

      <div className="relative flex flex-col items-center gap-7 sm:flex-row">
        <Orb state={orbState} size={196} ambient level={level} />

        <div className="min-w-0 flex-1">
          <div className="section-label text-slate-500">
            {status?.assistant_name ?? 'Friday'} is
          </div>

          {/* leading-[1.12] + pb: `bg-clip-text` clips to the glyph box, so
              leading-none would shear the descender off "Listening". */}
          <h2
            className={`display neon mt-1 bg-gradient-to-r bg-clip-text pb-1 text-[52px] leading-[1.12] text-transparent ${STATE_TINT[orbState]}`}
          >
            {STATE_WORD[orbState]}
          </h2>

          {/* Live conversation panel, directly under the state. */}
          <div className="panel-row mt-5 rounded-2xl px-4 py-3.5">
            <div className="flex items-center gap-2.5">
              {orbState === 'speaking' ? (
                <Volume2 size={14} className="shrink-0 text-blue-300" />
              ) : textOnly ? (
                <Keyboard size={14} className="shrink-0 text-slate-500" />
              ) : (
                <Mic
                  size={14}
                  className={
                    orbState === 'listening' ? 'shrink-0 text-cyan-300' : 'shrink-0 text-slate-500'
                  }
                />
              )}
              <span className="label-hud text-[10px] text-slate-400">{caption[orbState]}</span>
              {orbState === 'listening' && <Waveform level={level} />}
            </div>

            <p
              className={`mt-1.5 truncate text-[14px] ${
                status?.partial ? 'italic text-slate-400' : 'text-slate-200'
              }`}
            >
              {transcript ? `“${transcript}”` : <span className="text-slate-600">…</span>}
            </p>

            {/* The other half of the exchange. Shown for spoken turns too -
                until now the dashboard only ever showed the question. */}
            {status?.response && (
              <p className="mt-1 truncate text-[13px] text-cyan-300/85">↳ {status.response}</p>
            )}
          </div>

          {/* Engine chips - each a real configured value. */}
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Chip icon={<AudioLines size={12} />} label="Voice">
              {voice ?? status?.voice_engine ?? '—'}
            </Chip>
            <Chip icon={textOnly ? <Keyboard size={12} /> : <Mic size={12} />} label="STT">
              {textOnly ? 'text only' : (status?.speech_engine ?? '—')}
            </Chip>
            <Chip icon={<BrainCircuit size={12} />} label="AI">
              {model ?? '—'}
            </Chip>
            <Chip icon={<ListChecks size={12} />} label="Planner">
              {status?.planner ?? '—'}
            </Chip>
          </div>
        </div>
      </div>
    </motion.section>
  )
}

function Chip({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode
  label: string
  children: React.ReactNode
}) {
  return (
    <span className="panel-row flex items-center gap-2 rounded-xl px-3 py-1.5 text-[12px]">
      <span className="text-cyan-400/80">{icon}</span>
      <span className="text-slate-500">{label}</span>
      <span className="text-slate-200">{children}</span>
    </span>
  )
}

/** Per-bar weighting, so a live level reads as a waveform rather than a
 *  row of bars all moving together. */
const MIC_BARS = [0.5, 0.9, 0.6, 1, 0.7, 0.85, 0.45, 0.75, 0.55]

function Waveform({ level }: { level?: number }) {
  const live = level !== undefined
  return (
    <span className="ml-auto flex h-4 items-center gap-[3px]" aria-hidden>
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
   AI status panel
   -------------------------------------------------------------------------- */

function AiStatus({
  status,
  report,
  model,
  voice,
}: {
  status: HomeStatus | null
  report: DiagnosticsReport | null
  model: string | null
  voice: string | null
}) {
  const memory = report?.checks?.find((c) => c.name === 'Memory')

  const rows = [
    {
      icon: <AudioLines size={15} />,
      title: 'Voice Engine',
      value: voice ? `${voice} (${status?.voice_engine ?? '—'})` : (status?.voice_engine ?? '—'),
      to: '/assistant',
    },
    {
      icon: <Mic size={15} />,
      title: 'Speech To Text',
      value: status?.speech_engine ?? '—',
      to: '/assistant',
    },
    { icon: <BrainCircuit size={15} />, title: 'AI Model', value: model ?? '—', to: '/settings' },
    {
      icon: <MessageSquare size={15} />,
      title: 'Mode',
      value: status?.conversation ? 'Conversation' : 'Wake word',
      to: '/assistant',
    },
    {
      icon: <Database size={15} />,
      title: 'Memory',
      value: memory ? (memory.ok ? 'Healthy' : 'Problem') : '—',
      tone: memory ? (memory.ok ? 'ok' : 'bad') : undefined,
      to: '/memory',
    },
  ]

  return (
    <motion.section
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, delay: 0.06, ease: [0.22, 1, 0.36, 1] }}
      className="panel rounded-3xl p-5"
    >
      <div className="section-label mb-3.5 flex items-center gap-2">
        <Activity size={12} className="text-cyan-400/80" />
        AI Status
      </div>

      <div className="flex flex-col gap-2">
        {rows.map((row, i) => (
          // A button, not a link: the sidebar already owns the links to these
          // destinations, and two same-named links is ambiguous for anyone
          // navigating by role.
          <motion.button
            key={row.title}
            type="button"
            onClick={() => goTo(row.to)}
            initial={{ opacity: 0, x: 8 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ delay: 0.1 + i * 0.05, duration: 0.3 }}
            className="panel-row group flex w-full items-center gap-3 rounded-2xl px-3.5 py-3 text-left"
          >
            <span className="shrink-0 text-cyan-300/90">{row.icon}</span>
            <span className="flex-1 truncate text-[13px] text-slate-200">{row.title}</span>
            <span
              className={`truncate text-[12px] ${
                row.tone === 'bad'
                  ? 'text-rose-300'
                  : row.tone === 'ok'
                    ? 'text-emerald-300'
                    : 'text-slate-400'
              }`}
            >
              {row.value}
            </span>
            <ChevronRight
              size={14}
              className="shrink-0 text-slate-600 transition-all group-hover:translate-x-0.5 group-hover:text-cyan-300"
            />
          </motion.button>
        ))}
      </div>
    </motion.section>
  )
}

/* --------------------------------------------------------------------------
   Panel shell
   -------------------------------------------------------------------------- */

function Panel({
  title,
  icon,
  delay = 0,
  children,
}: {
  title: string
  icon: React.ReactNode
  delay?: number
  children: React.ReactNode
}) {
  return (
    <motion.section
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, delay, ease: [0.22, 1, 0.36, 1] }}
      className="panel rounded-3xl p-5"
    >
      <div className="section-label mb-3.5 flex items-center gap-2">
        <span className="text-cyan-400/80">{icon}</span>
        {title}
      </div>
      {children}
    </motion.section>
  )
}

/* --------------------------------------------------------------------------
   What I heard - the verdict per utterance
   -------------------------------------------------------------------------- */

/** Why an utterance did or did not become a command.
 *
 *  `ignored` is the one that earns this panel: the words were transcribed
 *  perfectly and then dropped because no wake word was found. Without it that
 *  is indistinguishable from the microphone never having heard anything. */
const VOICE_VERDICTS: Record<string, { label: string; tone: string }> = {
  command: { label: 'ran it', tone: 'text-cyan-300/90' },
  heard: { label: 'heard', tone: 'text-slate-400' },
  ignored: { label: 'ignored — no wake word', tone: 'text-amber-300/90' },
  warning: { label: 'problem', tone: 'text-rose-300/90' },
}

function VoiceLog({ events }: { events: VoiceEvent[] }) {
  // Newest first for reading; the API sends oldest first.
  const ordered = [...events].reverse()
  return (
    <ul className="flex flex-col gap-1.5">
      {ordered.map((event, index) => {
        const verdict = VOICE_VERDICTS[event.kind] ?? {
          label: event.kind,
          tone: 'text-slate-400',
        }
        return (
          <li
            key={`${event.time}-${index}`}
            className="panel-row flex items-baseline gap-3 rounded-xl px-3 py-2"
          >
            <span className="min-w-0 flex-1 truncate text-[13px] text-slate-200">
              “{event.text}”
            </span>
            <span className={`label-hud shrink-0 text-[10px] ${verdict.tone}`}>
              {verdict.label}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

/* --------------------------------------------------------------------------
   Activity timeline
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
    <ol className="relative flex flex-col gap-1">
      {/* The spine. Stops short of the last dot so it does not dangle. */}
      <span className="absolute bottom-6 left-[9px] top-3 w-px bg-gradient-to-b from-cyan-400/30 to-transparent" />

      {entries.map((entry, i) => (
        <motion.li
          key={`${entry.time}-${i}`}
          initial={{ opacity: 0, x: -8 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: i * 0.06, duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
          className="group relative flex items-start gap-3 rounded-2xl py-2 pl-8 pr-2 transition-colors hover:bg-white/[0.03]"
        >
          <span className="absolute left-0 top-2.5">
            {entry.success ? (
              <CheckCircle2
                size={17}
                className="text-emerald-400 drop-shadow-[0_0_6px_rgba(52,211,153,0.5)]"
              />
            ) : (
              <XCircle
                size={17}
                className="text-rose-400 drop-shadow-[0_0_6px_rgba(251,113,133,0.5)]"
              />
            )}
          </span>

          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-[11px] tabular-nums text-slate-500">
                {shortTime(entry.time)}
              </span>
              {(() => {
                const Glyph = intentIcon(entry.intent)
                return (
                  <Glyph
                    size={12}
                    className="shrink-0 text-slate-500 transition-colors group-hover:text-cyan-300"
                  />
                )
              })()}
              <span className="truncate text-[13.5px] text-slate-200">{entry.command}</span>
            </div>

            {!entry.success && entry.detail && (
              <div className="mt-0.5 truncate pl-[52px] text-[11px] text-rose-400/80">
                {entry.detail}
              </div>
            )}
          </div>

          {entry.duration > 0 && (
            <span className="shrink-0 pt-0.5 text-[11px] tabular-nums text-slate-600">
              {formatDuration(entry.duration)}
            </span>
          )}

          <span
            className={`badge shrink-0 ${
              entry.success
                ? 'bg-emerald-400/10 text-emerald-300 ring-1 ring-emerald-400/20'
                : 'bg-rose-400/10 text-rose-300 ring-1 ring-rose-400/20'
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
   Current workspace
   -------------------------------------------------------------------------- */

/**
 * What "start <project> workspace" would bring up right now, read from the
 * live catalogue and settings.
 *
 * The visual reference also shows a git branch and a list of currently
 * running apps. Friday exposes neither over HTTP (branch only exists inside
 * the `git_status` action; process tracking is per-plan, not queryable), so
 * those rows are absent rather than filled with plausible-looking values.
 */
function CurrentWorkspace({ report }: { report: DiagnosticsReport | null }) {
  const [project, setProject] = useState<{
    name: string
    path?: string
    app?: string
    start?: string
  } | null>(null)
  const [editor, setEditor] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([
      api.settings.get('defaults').catch(() => null),
      api.settings.get('workspace').catch(() => null),
      api.catalog('projects').list().catch(() => null),
    ])
      .then(([defaults, workspace, projects]) => {
        if (cancelled) return
        const wsEditor = workspace?.data.editor ? String(workspace.data.editor) : null
        setEditor(wsEditor)

        const key = defaults?.data.project ? String(defaults.data.project) : null
        if (!key || !projects) return
        const entry = projects.find((p) => p.key === key)
        setProject({
          name: entry?.data.display ? String(entry.data.display) : key,
          path: entry?.data.path ? String(entry.data.path) : undefined,
          app: entry?.data.default_app ? String(entry.data.default_app) : undefined,
          start: entry?.data.start ? String(entry.data.start) : undefined,
        })
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  const processes = report?.checks?.find((c) => c.name === 'Background processes')

  if (!project) return <Empty>No default project configured.</Empty>

  return (
    <div className="flex flex-col gap-2">
      <Row icon={<FolderKanban size={14} />} label="Project">
        {project.name}
      </Row>
      {project.path && (
        <Row icon={<Folder size={14} />} label="Path">
          <span className="font-mono text-[11.5px]">{project.path}</span>
        </Row>
      )}
      <Row icon={<AppWindow size={14} />} label="Opens in">
        {project.app ?? editor ?? '—'}
      </Row>
      {project.start && (
        <Row icon={<Terminal size={14} />} label="Start">
          <span className="font-mono text-[11.5px]">{project.start}</span>
        </Row>
      )}
      <Row icon={<Cpu size={14} />} label="Processes">
        {processes?.detail ?? '—'}
      </Row>
    </div>
  )
}

function Row({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="panel-row flex items-center gap-3 rounded-2xl px-3.5 py-2.5">
      <span className="shrink-0 text-cyan-300/80">{icon}</span>
      <span className="shrink-0 text-[12.5px] text-slate-500">{label}</span>
      <span className="ml-auto min-w-0 truncate text-[12.5px] text-slate-200">{children}</span>
    </div>
  )
}

/* --------------------------------------------------------------------------
   Reminders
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
            className="panel-row flex items-center gap-3 rounded-2xl p-3"
          >
            <BellRing
              size={15}
              className={
                waiting ? 'shrink-0 animate-live text-amber-300' : 'shrink-0 text-slate-500'
              }
            />

            <div className="min-w-0 flex-1">
              <div className="truncate text-[13.5px] text-slate-200">{reminder.message}</div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                every {formatDuration(reminder.interval_seconds)}
              </div>
            </div>

            <div className="shrink-0 text-right">
              <div
                className={`text-[13px] font-medium tabular-nums ${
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
   System health
   -------------------------------------------------------------------------- */

type Tone = 'ok' | 'warn' | 'bad' | 'unknown'

/** Panel row -> the diagnostics check whose result it mirrors. */
const SUBSYSTEMS: { label: string; check: string }[] = [
  { label: 'Voice', check: 'Speaker' },
  { label: 'STT', check: 'Speech engine' },
  { label: 'Wake word', check: 'Wake word' },
  { label: 'AI Model', check: 'Ollama' },
  { label: 'Memory', check: 'Memory' },
  { label: 'Learning', check: 'Learning' },
  { label: 'Database', check: 'Database' },
  { label: 'Configuration', check: 'Configuration' },
]

function SystemHealth({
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
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
      {rows.map((row, i) => (
        <motion.div
          key={row.label}
          initial={{ opacity: 0, scale: 0.97 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ delay: i * 0.035, duration: 0.28 }}
          title={row.detail}
          className="panel-row flex items-center gap-2.5 rounded-2xl px-3 py-3"
        >
          <span className={`h-2 w-2 shrink-0 rounded-full ${toneDot(row.tone)}`} />
          <div className="min-w-0">
            <div className="truncate text-[12.5px] text-slate-200">{row.label}</div>
            <div className={`truncate text-[11px] ${toneText(row.tone)}`}>{row.detail}</div>
          </div>
        </motion.div>
      ))}
    </div>
  )
}

function toneDot(tone: Tone) {
  return {
    ok: 'bg-emerald-400 shadow-[0_0_8px_1px_rgba(52,211,153,0.55)]',
    warn: 'bg-amber-400 shadow-[0_0_8px_1px_rgba(250,204,21,0.55)]',
    bad: 'bg-rose-400 shadow-[0_0_8px_1px_rgba(251,113,133,0.55)]',
    unknown: 'bg-slate-600',
  }[tone]
}

function toneText(tone: Tone) {
  return {
    ok: 'text-slate-500',
    warn: 'text-amber-300/80',
    bad: 'text-rose-300/80',
    unknown: 'text-slate-600',
  }[tone]
}

/* --------------------------------------------------------------------------
   Helpers
   -------------------------------------------------------------------------- */

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-slate-500">{children}</p>
}

/** Navigate without a router context. The app mounts under HashRouter (see
 *  App.tsx), so setting the hash is the same navigation the sidebar performs -
 *  and it keeps this page renderable on its own, which is how it is tested. */
function goTo(path: string) {
  window.location.hash = path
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
