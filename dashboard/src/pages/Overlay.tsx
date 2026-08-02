import { useCallback, useEffect, useRef, useState } from 'react'
import { CheckCircle2, X, XCircle } from 'lucide-react'
import { useHomeStatus } from '../hooks/useHomeStatus'
import { useMicLevel } from '../hooks/useMicLevel'
import { Orb, type OrbState } from '../components/Orb'

/** How long a finished turn's result stays on screen.
 *
 * Deliberately longer than `_OVERLAY_LINGER_SECONDS` in `desktop/app.py`,
 * which owns the actual show/hide: the window closing is what ends the
 * result, so the badge never blanks back to "standing by" in a window
 * that is still on screen. */
const RESULT_HOLD_MS = 6000

/** States that mean a real command is in flight. `listening` is excluded
 * deliberately: it also covers passively waiting for the wake word. */
const ACTIVE_STATES = new Set(['thinking', 'executing', 'speaking'])

const CAPTIONS: Record<string, string> = {
  listening: 'Listening…',
  thinking: 'Thinking…',
  executing: 'Working on it…',
  speaking: 'Speaking',
  conversation: 'Conversation mode',
}

/**
 * The floating voice overlay: the contents of a small always-on-top window
 * (see `desktop/window.py::create_overlay_window`).
 *
 * Visibility is NOT this component's job - `desktop/app.py::_start_state_sync`
 * shows and hides the native window, because a WebView2 window that is merely
 * transparent/opacity-0 still paints a rectangle over the desktop. This just
 * renders whatever should be inside it while it is up.
 */
/** The host bridge pywebview injects (`OverlayBridge` in desktop/app.py).
 *  Absent when the page is opened in a plain browser. */
declare global {
  interface Window {
    pywebview?: { api?: { dismiss?: () => void } }
  }
}

export function Overlay() {
  const { status, reachable } = useHomeStatus()

  // Dismissal is the host's call, not the page's: the window has to be
  // hidden at the OS level (a transparent WebView2 window still paints),
  // and the host also has to know not to re-show it for this turn.
  const dismiss = useCallback(() => {
    window.pywebview?.api?.dismiss?.()
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') dismiss()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dismiss])

  // Its own document (a separate pywebview window), so this cannot affect
  // the dashboard window - only this one, where index.css's app-wide dark
  // background would otherwise fight the window's own background colour.
  useEffect(() => {
    document.documentElement.style.background = 'transparent'
    document.body.style.background = 'transparent'
  }, [])

  const live = reachable && status ? status.state : 'idle'
  const orbState: OrbState = ACTIVE_STATES.has(live)
    ? (live as OrbState)
    : status?.conversation
      ? 'conversation'
      : live === 'listening'
        ? 'listening'
        : 'idle'

  // Show the result of the turn that just finished, once the assistant has
  // gone quiet again.
  //
  // The first status response only *seeds* what has already been seen -
  // history that predates the overlay opening is not a result to announce.
  // Everything after that is a genuinely new turn.
  const last = status?.recent_commands?.[0]
  const [resultUntil, setResultUntil] = useState(0)
  const lastSeen = useRef<string | undefined>(undefined)
  const seeded = useRef(false)
  useEffect(() => {
    if (!status) return
    const time = status.recent_commands?.[0]?.time
    if (!seeded.current) {
      seeded.current = true
      lastSeen.current = time
      return
    }
    if (time && time !== lastSeen.current) {
      lastSeen.current = time
      setResultUntil(Date.now() + RESULT_HOLD_MS)
    }
  }, [status])

  const idle = !ACTIVE_STATES.has(live) && live !== 'listening'
  const showResult = idle && !!last && Date.now() < resultUntil

  const { level } = useMicLevel(orbState === 'listening')

  return (
    // h/w-full (not h-screen): the window is sized to the overlay already,
    // so the panel should fill it edge to edge rather than sit in a corner
    // of a larger viewport.
    <div
      // Clicking anywhere dismisses; the button is the discoverable version
      // of the same thing, and Escape is handled above.
      onClick={dismiss}
      title="Dismiss (Esc)"
      className="group relative flex h-full min-h-full w-full cursor-pointer items-center gap-4 overflow-hidden bg-(--bg-base) px-5"
    >
      <button
        type="button"
        aria-label="Dismiss"
        onClick={(e) => {
          e.stopPropagation()
          dismiss()
        }}
        className="absolute right-2 top-2 rounded-md p-1 text-slate-600 opacity-0 transition-opacity hover:bg-white/5 hover:text-slate-200 group-hover:opacity-100"
      >
        <X size={13} />
      </button>

      {showResult ? (
        <Result success={last!.success} message={last!.detail || last!.command} />
      ) : (
        <>
          <Orb state={orbState} size={52} ambient level={level} />
          <div className="min-w-0 flex-1">
            <div className="label-hud text-[10px] text-slate-400">
              {CAPTIONS[orbState] ?? 'Standing by'}
            </div>
            <p className="mt-1 truncate text-sm text-slate-200">
              {status?.partial || status?.transcript ? (
                `“${status.partial || status.transcript}”`
              ) : (
                <span className="text-slate-600">…</span>
              )}
            </p>
          </div>
        </>
      )}
    </div>
  )
}

function Result({ success, message }: { success: boolean; message: string }) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      {success ? (
        <CheckCircle2 size={22} className="shrink-0 text-emerald-400" />
      ) : (
        <XCircle size={22} className="shrink-0 text-rose-400" />
      )}
      <span className="truncate text-sm text-slate-100">{message}</span>
    </div>
  )
}
