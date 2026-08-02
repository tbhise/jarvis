import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { HomeStatus } from '../api/types'

/** Snappy enough that state changes (listening -> thinking -> executing ->
 * speaking) read as real-time while a turn is actually in flight. */
const ACTIVE_POLL_MS = 700

/** Nothing is happening - back off rather than spend CPU in the WebView on
 * frames and requests that will report the same thing every time. */
const IDLE_POLL_MS = 3000

/** States worth polling quickly: a turn is in progress and about to change. */
const ACTIVE_STATES = new Set(['listening', 'thinking', 'executing', 'speaking'])

/**
 * Live assistant status, polled from the one existing endpoint
 * (`/api/home`) both the sidebar Orb and the Home page need.
 *
 * Pauses entirely while the window is not visible - a hidden pywebview
 * window (minimised to tray) has no reason to keep polling or animating.
 * Standard Page Visibility API, supported by the Edge WebView2 backend
 * pywebview uses on Windows same as any browser tab.
 */
export function useHomeStatus() {
  const [status, setStatus] = useState<HomeStatus | null>(null)
  const [reachable, setReachable] = useState(true)
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)

  useEffect(() => {
    let cancelled = false
    // Tracked in a ref, not state: changing the cadence must not re-render.
    let currentInterval = 0

    const poll = () => {
      if (document.hidden) return
      api
        .home()
        .then((s) => {
          if (cancelled) return
          setStatus(s)
          setReachable(true)
          retime(ACTIVE_STATES.has(s.state) ? ACTIVE_POLL_MS : IDLE_POLL_MS)
        })
        .catch(() => {
          if (cancelled) return
          setReachable(false)
          retime(IDLE_POLL_MS)
        })
    }

    /** Switch cadence only when it actually changed - re-arming the timer on
     * every tick would reset the phase and drift. */
    const retime = (ms: number) => {
      if (ms === currentInterval || cancelled || document.hidden) return
      currentInterval = ms
      if (timer.current !== null) clearInterval(timer.current)
      timer.current = setInterval(poll, ms)
    }

    const start = () => {
      currentInterval = ACTIVE_POLL_MS
      timer.current = setInterval(poll, ACTIVE_POLL_MS)
      poll()
    }
    const stop = () => {
      if (timer.current !== null) {
        clearInterval(timer.current)
        timer.current = null
      }
      currentInterval = 0
    }

    const onVisibilityChange = () => {
      document.documentElement.dataset.windowHidden = String(document.hidden)
      if (document.hidden) {
        stop()
      } else if (timer.current === null) {
        start()
      }
    }

    document.documentElement.dataset.windowHidden = String(document.hidden)
    if (!document.hidden) start()
    document.addEventListener('visibilitychange', onVisibilityChange)

    return () => {
      cancelled = true
      stop()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [])

  return { status, reachable }
}
