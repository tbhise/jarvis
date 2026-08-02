/** What the assistant is doing right now - mirrors core.models.AssistantState. */
export type OrbState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'executing'
  | 'speaking'
  | 'conversation'
  | 'offline'

interface OrbProps {
  /** Back-compatible shorthand: `true` = listening, `false` = idle. */
  active?: boolean
  size?: number
  /** Explicit state. Takes precedence over `active` when given. */
  state?: OrbState
  /** Drifting particles + travelling rings. Off for small inline orbs. */
  ambient?: boolean
  /**
   * Live microphone amplitude, 0..1 - drives the listening waveform only.
   * Omit (or pass `undefined`) to fall back to a synthetic pulse when the
   * real level is unavailable. Never used by any other state.
   */
  level?: number
}

interface StateStyle {
  label: string
  /** Rim gradient - the rotating conic ring. */
  rim: string
  /** Outer bloom colour. */
  glow: string
  core: string
  spin?: string
  breathe?: string
  rings?: boolean
}

const STATES: Record<OrbState, StateStyle> = {
  idle: {
    label: 'Assistant idle',
    rim: 'conic-gradient(from 0deg, #22d3ee, #6366f1, #a855f7, #22d3ee)',
    glow: 'rgba(34, 211, 238, 0.45)',
    core: 'bg-cyan-300/80',
    spin: 'orb-spin 14s linear infinite',
    breathe: 'orb-breathe 4.5s ease-in-out infinite',
  },
  listening: {
    label: 'Assistant listening',
    rim: 'conic-gradient(from 0deg, #22d3ee, #6366f1, #a855f7, #22d3ee)',
    glow: 'rgba(34, 211, 238, 0.75)',
    core: 'bg-cyan-300',
    spin: 'orb-spin 6s linear infinite',
    breathe: 'orb-pulse 2s ease-in-out infinite',
    rings: true,
  },
  thinking: {
    label: 'Assistant thinking',
    rim: 'conic-gradient(from 0deg, #a855f7, #6366f1, #22d3ee, #a855f7)',
    glow: 'rgba(168, 85, 247, 0.7)',
    core: 'bg-violet-300',
    spin: 'orb-spin 1.6s linear infinite',
    breathe: 'orb-breathe 1.6s ease-in-out infinite',
  },
  executing: {
    label: 'Assistant executing',
    rim: 'conic-gradient(from 0deg, #6366f1, #22d3ee, #6366f1)',
    glow: 'rgba(99, 102, 241, 0.7)',
    core: 'bg-indigo-300',
    spin: 'orb-spin 2.2s linear infinite',
    breathe: 'orb-breathe 1s ease-in-out infinite',
  },
  speaking: {
    label: 'Assistant speaking',
    rim: 'conic-gradient(from 0deg, #60a5fa, #22d3ee, #a855f7, #60a5fa)',
    glow: 'rgba(96, 165, 250, 0.75)',
    core: 'bg-blue-300',
    spin: 'orb-spin 8s linear infinite',
  },
  conversation: {
    label: 'Assistant in conversation mode',
    rim: 'conic-gradient(from 0deg, #34d399, #22d3ee, #34d399)',
    glow: 'rgba(52, 211, 153, 0.6)',
    core: 'bg-emerald-300',
    spin: 'orb-spin 10s linear infinite',
    breathe: 'orb-breathe 3s ease-in-out infinite',
    rings: true,
  },
  offline: {
    label: 'Assistant offline',
    rim: 'conic-gradient(from 0deg, #475569, #334155, #1e293b, #475569)',
    glow: 'rgba(100, 116, 139, 0.3)',
    core: 'bg-slate-600',
  },
}

/** Fixed offsets, so particles look scattered without re-randomising each render. */
const PARTICLES = [
  { dx: '14px', dy: '-26px', delay: '0s', left: '22%', top: '68%' },
  { dx: '-18px', dy: '-20px', delay: '1.1s', left: '70%', top: '72%' },
  { dx: '10px', dy: '-30px', delay: '2.3s', left: '48%', top: '78%' },
  { dx: '-12px', dy: '-24px', delay: '3.1s', left: '32%', top: '62%' },
]

/** How many bars make up the listening ring, evenly spaced around the orb. */
const LISTENING_BAR_COUNT = 20

/** Per-bar weighting, so a live level reads as a waveform rather than a
 *  ring that inflates and deflates uniformly. */
const BAR_WEIGHTS = Array.from(
  { length: LISTENING_BAR_COUNT },
  (_, i) => 0.55 + 0.45 * Math.abs(Math.sin(i * 1.7)),
)

/** The waveform drawn across the orb's core while listening. Weighted so the
 *  middle bars run tallest, which is how a voice trace actually looks. */
const CORE_BAR_COUNT = 13
const CORE_BARS: number[] = Array.from({ length: CORE_BAR_COUNT }, (_, i) => {
  const half = (CORE_BAR_COUNT - 1) / 2
  const centre = 1 - Math.abs(i - half) / half
  return 0.35 + 0.65 * centre * (0.7 + 0.3 * Math.abs(Math.sin(i * 2.3)))
})

/**
 * The AI presence indicator.
 *
 * Animated entirely in CSS (transform/opacity/filter only) rather than with
 * Framer Motion: this runs continuously for as long as the tray app is up,
 * so it belongs on the compositor and off the main thread. Framer Motion
 * drives the one-shot entrance and page transitions instead.
 *
 * The listening and speaking visuals are deliberately separate: only
 * listening shows a microphone waveform, and it is driven by `level` (the
 * real input amplitude) rather than by playback or a timer.
 */
export function Orb({
  active = false,
  size = 40,
  state,
  ambient = false,
  level,
}: OrbProps) {
  const current: OrbState = state ?? (active ? 'listening' : 'idle')
  const style = STATES[current]
  const isSpeaking = current === 'speaking'
  const isListening = current === 'listening'
  const hasLiveLevel = isListening && level !== undefined

  return (
    <div
      className="relative shrink-0"
      style={{ width: size, height: size }}
      aria-label={style.label}
      role="img"
    >
      {/* Travelling rings - the "I am hearing you" cue. */}
      {style.rings &&
        ambient &&
        [0, 1].map((i) => (
          <div
            key={i}
            className="absolute inset-0 rounded-full border border-cyan-300/40"
            style={{ animation: `orb-ring 2.8s ease-out ${i * 1.4}s infinite` }}
          />
        ))}

      {/* Listening waveform: a ring of bars around the orb, Google Voice
          Search style. Driven by the live microphone amplitude when we have
          it, so it responds to the actual voice and goes flat the instant
          recording stops; only when the browser denies mic access does it
          fall back to a synthetic pulse. Never rendered in any other state. */}
      {isListening &&
        ambient &&
        BAR_WEIGHTS.map((weight, i) => {
          const angle = (360 / LISTENING_BAR_COUNT) * i
          // 1.0 = resting height; louder input grows the bar outward.
          const scale = hasLiveLevel ? 1 + (level as number) * weight * 5 : undefined
          return (
            <div
              key={i}
              className="absolute left-1/2 top-1/2 h-[3px] w-[3px]"
              style={{ transform: `rotate(${angle}deg) translateY(-62%)` }}
            >
              <div
                className="h-full w-full rounded-full bg-cyan-300/80"
                style={
                  hasLiveLevel
                    ? {
                        transform: `scaleY(${scale})`,
                        // Short, so the ring tracks speech instead of lagging
                        // behind it - but not zero, which would look jittery.
                        transition: 'transform 90ms linear',
                      }
                    : {
                        animation: `wave-bar ${0.6 + (i % 4) * 0.1}s ease-in-out ${i * 0.045}s infinite`,
                      }
                }
              />
            </div>
          )
        })}

      {/* Wide outer aura - only on the large hero orb, where there is room
          for it to read as light rather than as a fuzzy edge. */}
      {ambient && current !== 'offline' && (
        <div
          className="absolute -inset-[18%] rounded-full blur-2xl"
          style={{
            background: style.glow,
            animation: 'aura-swell 5.5s ease-in-out infinite',
            opacity: 0.5,
          }}
        />
      )}

      {/* Outer bloom. */}
      <div
        className="absolute inset-0 rounded-full blur-xl"
        style={{
          background: style.glow,
          animation: style.breathe,
        }}
      />

      {/* Rotating rim. */}
      <div
        className="absolute inset-[4%] rounded-full"
        style={{ background: style.rim, animation: style.spin }}
      />

      {/* Cut-out that turns the rim into a ring. */}
      <div className="absolute inset-[11%] rounded-full bg-[var(--bg-base)]" />

      {/* Speaking: outward rings from the core plus a fast-pulsing centre.
          Deliberately NOT a bar waveform - that visual belongs to the
          microphone, and reusing it here made Friday look like it was
          listening while it was actually talking. */}
      {isSpeaking &&
        [0, 1, 2].map((i) => (
          <div
            key={i}
            className="absolute inset-[24%] rounded-full border border-blue-200/50"
            style={{ animation: `orb-ring 1.8s ease-out ${i * 0.6}s infinite` }}
          />
        ))}

      {/* Inner core - the one element every state shares. */}
      <div
        className={`absolute inset-[26%] rounded-full ${style.core}`}
        style={{
          animation: isSpeaking ? 'orb-pulse 0.7s ease-in-out infinite' : style.breathe,
        }}
      />

      {/* Listening, large orb only: a linear waveform across the core, the
          way a voice assistant shows it is hearing you. Same live amplitude
          as the outer ring - two readouts of one real signal, never a
          decorative animation pretending to be audio. */}
      {/* No `overflow-hidden` here: an overflow-clipping, radius-clipping box
          among these blurred sibling layers made WebView2 drop the orb's
          composited layers entirely (rim, bloom and core all vanished). The
          bars are sized to stay inside the core anyway, so the clip was only
          ever belt-and-braces. */}
      {isListening && ambient && (
        <div className="absolute inset-0 flex items-center justify-center gap-[2.5px]">
          {CORE_BARS.map((weight, i) => (
            <span
              key={i}
              className="w-[2.5px] rounded-full bg-slate-900/70"
              style={
                hasLiveLevel
                  ? {
                      height: `${Math.min(46, 5 + (level as number) * weight * 90)}%`,
                      transition: 'height 90ms linear',
                    }
                  : {
                      height: `${8 + weight * 22}%`,
                      animation: `wave-bar ${0.55 + (i % 5) * 0.11}s ease-in-out ${i * 0.05}s infinite`,
                    }
              }
            />
          ))}
        </div>
      )}

      {/* Soft particles. */}
      {ambient &&
        current !== 'offline' &&
        PARTICLES.map((p, i) => (
          <div
            key={i}
            className="absolute h-[3%] w-[3%] rounded-full bg-cyan-200/70"
            style={{
              left: p.left,
              top: p.top,
              // Consumed by the particle-drift keyframes.
              ['--dx' as string]: p.dx,
              ['--dy' as string]: p.dy,
              animation: `particle-drift 4.5s ease-out ${p.delay} infinite`,
            }}
          />
        ))}
    </div>
  )
}
