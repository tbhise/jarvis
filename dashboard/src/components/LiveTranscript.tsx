import { AnimatePresence, motion } from 'motion/react'
import { Mic, Volume2 } from 'lucide-react'
import type { OrbState } from './Orb'

/**
 * What Friday is hearing, and what it heard.
 *
 * `partial` is interim text from a streaming recogniser, shown live and
 * replaced by `text` (the final transcript) the moment the phrase completes.
 * No backend shipped today emits partials - every recogniser here decodes a
 * complete phrase - so `partial` is normally empty and this shows the final
 * only. Nothing is ever invented to fill the gap: an intermediate typing
 * effect over data that does not exist would be a fake animation.
 */
export function LiveTranscript({
  state,
  text,
  partial = '',
  level,
}: {
  state: OrbState
  text: string
  /** Interim text from a streaming recogniser; superseded by `text`. */
  partial?: string
  /** Live mic amplitude 0..1 - drives the "is it hearing me" dots. */
  level?: number
}) {
  const listening = state === 'listening'
  const speaking = state === 'speaking'
  // While listening, interim text wins - it is newer than the last final.
  const shown = listening && partial ? partial : text
  const isPartial = shown !== '' && shown === partial && shown !== text
  if (!listening && !speaking && !shown) return null

  const caption = listening ? 'Listening…' : speaking ? 'Speaking' : 'Last heard'

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="mt-4 min-h-[3.25rem] rounded-2xl border border-white/5 bg-white/[0.03] px-4 py-3"
    >
      <div className="flex items-center gap-2">
        {speaking ? (
          <Volume2 size={13} className="shrink-0 text-blue-300" />
        ) : (
          <Mic
            size={13}
            className={listening ? 'shrink-0 text-cyan-300' : 'shrink-0 text-slate-500'}
          />
        )}
        <span className="label-hud text-[10px] text-slate-400">{caption}</span>
        {listening && <LevelDots level={level} />}
      </div>

      <AnimatePresence mode="wait">
        <motion.p
          key={shown || caption}
          initial={{ opacity: 0, y: 4 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.2 }}
          className={`mt-1 truncate text-sm ${
            isPartial ? 'text-slate-400 italic' : 'text-slate-200'
          }`}
        >
          {shown ? `“${shown}”` : <span className="text-slate-600">…</span>}
        </motion.p>
      </AnimatePresence>
    </motion.div>
  )
}

/** Three dots whose opacity tracks the real input level. */
function LevelDots({ level }: { level?: number }) {
  if (level === undefined) return null
  return (
    <span className="ml-auto flex items-center gap-1" aria-hidden>
      {[0.15, 0.35, 0.6].map((gate, i) => (
        <span
          key={i}
          className="h-1.5 w-1.5 rounded-full bg-cyan-300"
          style={{
            opacity: level >= gate ? 1 : 0.18,
            transition: 'opacity 90ms linear',
          }}
        />
      ))}
    </span>
  )
}
