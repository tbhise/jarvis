import { motion } from 'motion/react'
import { useAnimatedNumber } from '../hooks/useAnimatedNumber'

interface GaugeProps {
  /** 0-100. `undefined` renders the track only, not a fake zero. */
  value?: number
  label: string
  size?: number
  /** Shown under the number - "used", "of 16 GB". */
  caption?: string
}

/**
 * A circular HUD readout.
 *
 * Deliberately only ever bound to a real, live measurement (CPU, memory):
 * a ring is a strong visual, and spending one on decoration would make the
 * page look like a monitoring dashboard rather than an assistant. Drawn as
 * two SVG circles - no charting library, no canvas.
 */
export function Gauge({ value, label, size = 92, caption }: GaugeProps) {
  // Smooth the readout so it glides with the ring rather than snapping a
  // whole poll-interval ahead of it. Still the real measurement, just eased.
  const tweened = useAnimatedNumber(value)
  const known = tweened !== undefined && Number.isFinite(tweened)
  const pct = known ? Math.min(100, Math.max(0, tweened)) : 0

  const stroke = 4
  const radius = (size - stroke * 2) / 2
  const circumference = 2 * Math.PI * radius

  // Cyan until it matters, then amber, then rose. No colour without meaning.
  const tone = pct > 85 ? '#fb7185' : pct > 65 ? '#fbbf24' : '#22d3ee'

  return (
    <div className="flex flex-col items-center gap-2">
      <div className="relative" style={{ width: size, height: size }}>
        <svg width={size} height={size} className="-rotate-90">
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke="rgba(255,255,255,0.07)"
            strokeWidth={stroke}
          />
          <motion.circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={tone}
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={circumference}
            initial={false}
            animate={{ strokeDashoffset: circumference * (1 - pct / 100) }}
            transition={{ duration: 0.8, ease: 'easeOut' }}
            style={{ filter: `drop-shadow(0 0 5px ${tone}66)` }}
          />
        </svg>

        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="display text-xl text-slate-100">
            {known ? `${pct.toFixed(0)}%` : '—'}
          </span>
        </div>
      </div>

      <div className="text-center">
        <div className="label-hud text-[10px] text-slate-400">{label}</div>
        {caption && <div className="text-[10px] text-slate-600">{caption}</div>}
      </div>
    </div>
  )
}
