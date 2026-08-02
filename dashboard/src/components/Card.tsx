import type { ReactNode } from 'react'

export function Card({
  children,
  className = '',
  title,
  actions,
  icon,
  delay,
  hover = false,
}: {
  children: ReactNode
  className?: string
  title?: string
  actions?: ReactNode
  /** Optional glyph beside the title. */
  icon?: ReactNode
  /** Stagger the entrance, in ms. Drives the existing fade-up keyframes. */
  delay?: number
  /** Lift and brighten on hover - for cards that read as live status. */
  hover?: boolean
}) {
  return (
    <div
      className={`glass glow-border sheen rounded-2xl p-5 animate-fade-up ${
        hover
          ? 'transition-all duration-300 hover:-translate-y-0.5 hover:border-cyan-400/25 hover:shadow-[0_0_32px_-8px_rgba(34,211,238,0.35)]'
          : ''
      } ${className}`}
      style={delay ? { animationDelay: `${delay}ms` } : undefined}
    >
      {(title || actions) && (
        <div className="mb-4 flex items-center justify-between">
          {title && (
            <h2 className="label-hud flex items-center gap-2 text-[11px] text-slate-300">
              {icon && <span className="text-cyan-400/80">{icon}</span>}
              {title}
            </h2>
          )}
          {actions}
        </div>
      )}
      {children}
    </div>
  )
}

export function StatCard({
  label,
  value,
  sub,
  icon,
  tone = 'default',
  live = false,
  delay,
}: {
  label: string
  value: ReactNode
  sub?: string
  icon?: ReactNode
  /** Colours the value and the accent dot. */
  tone?: 'default' | 'ok' | 'warn' | 'bad'
  /** Show a softly blinking "this is live data" dot. */
  live?: boolean
  delay?: number
}) {
  const valueTone = {
    default: 'text-slate-100',
    ok: 'text-emerald-300',
    warn: 'text-amber-300',
    bad: 'text-rose-300',
  }[tone]

  const dotTone = {
    default: 'bg-cyan-400',
    ok: 'bg-emerald-400',
    warn: 'bg-amber-400',
    bad: 'bg-rose-400',
  }[tone]

  return (
    <Card className="flex flex-col gap-1.5" hover delay={delay}>
      <span className="label-hud flex items-center gap-2 text-[10px] text-slate-400">
        {icon && <span className="text-slate-500">{icon}</span>}
        {label}
        {live && (
          <span className={`ml-auto h-1.5 w-1.5 rounded-full animate-live ${dotTone}`} />
        )}
      </span>
      <span className={`display text-2xl leading-tight ${valueTone}`}>{value}</span>
      {sub && <span className="text-xs text-slate-500">{sub}</span>}
    </Card>
  )
}
