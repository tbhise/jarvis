import { useEffect, useState } from 'react'
import { animate, useReducedMotion } from 'motion/react'

/**
 * Tween a number towards `value` so live readouts glide instead of jumping.
 *
 * Only the *presentation* is smoothed - every value passed in is a real
 * measurement, and the tween always lands exactly on it. `undefined` passes
 * straight through so "no data" never renders as an animated zero.
 */
export function useAnimatedNumber(value: number | undefined, duration = 0.6) {
  const reduced = useReducedMotion()
  const [shown, setShown] = useState(value)

  useEffect(() => {
    if (value === undefined) {
      setShown(undefined)
      return
    }
    if (reduced || shown === undefined) {
      setShown(value)
      return
    }
    const controls = animate(shown, value, {
      duration,
      ease: 'easeOut',
      onUpdate: setShown,
    })
    return () => controls.stop()
    // `shown` is the tween's start point, deliberately not a trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, reduced, duration])

  return shown
}
