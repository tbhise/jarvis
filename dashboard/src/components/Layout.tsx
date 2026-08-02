import { NavLink, Outlet, useLocation } from 'react-router-dom'
import {
  Home,
  Bot,
  FolderKanban,
  AppWindow,
  Folder,
  Terminal,
  Globe,
  LayoutGrid,
  BellRing,
  History,
  Brain,
  GraduationCap,
  Activity,
  Settings,
  PanelLeftClose,
  PanelLeftOpen,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { Orb, type OrbState } from './Orb'
import { useHomeStatus } from '../hooks/useHomeStatus'

const ORB_STATES: readonly OrbState[] = [
  'idle',
  'listening',
  'thinking',
  'executing',
  'speaking',
  'offline',
]

const NAV = [
  { to: '/', label: 'Home', icon: Home, end: true },
  { to: '/assistant', label: 'Assistant', icon: Bot },
  { to: '/projects', label: 'Projects', icon: FolderKanban },
  { to: '/applications', label: 'Applications', icon: AppWindow },
  { to: '/folders', label: 'Folders', icon: Folder },
  { to: '/commands', label: 'Commands', icon: Terminal },
  { to: '/websites', label: 'Websites', icon: Globe },
  { to: '/workspaces', label: 'Workspaces', icon: LayoutGrid },
  { to: '/reminders', label: 'Reminders', icon: BellRing },
  { to: '/history', label: 'History', icon: History },
  { to: '/memory', label: 'Memory', icon: Brain },
  { to: '/learning', label: 'Learning', icon: GraduationCap },
  { to: '/diagnostics', label: 'Diagnostics', icon: Activity },
  { to: '/settings', label: 'Settings', icon: Settings },
]

const COLLAPSE_KEY = 'friday.sidebar.collapsed'

export function Layout() {
  const { status, reachable } = useHomeStatus()
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem(COLLAPSE_KEY) === '1',
  )
  const location = useLocation()

  useEffect(() => {
    localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0')
  }, [collapsed])

  const online = reachable && status !== null
  const orbState: OrbState =
    !online || !status
      ? 'offline'
      : (ORB_STATES as string[]).includes(status.state)
        ? (status.state as OrbState)
        : 'offline'

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg-base)] text-slate-100">
      {/* Ambient depth. Fixed and pointer-transparent so it never costs a hit test. */}
      <div
        className="pointer-events-none fixed inset-0 opacity-70"
        style={{
          background:
            'radial-gradient(circle at 12% 8%, rgba(99,102,241,0.20), transparent 42%),' +
            'radial-gradient(circle at 88% 88%, rgba(34,211,238,0.13), transparent 46%),' +
            'radial-gradient(circle at 62% 32%, rgba(168,85,247,0.08), transparent 40%)',
        }}
      />

      <motion.aside
        animate={{ width: collapsed ? 76 : 256 }}
        transition={{ type: 'spring', stiffness: 320, damping: 34 }}
        className="glass relative z-10 flex shrink-0 flex-col gap-5 border-r border-white/5 p-4"
      >
        <div className="flex items-center gap-3 px-1">
          <Orb state={orbState} size={collapsed ? 34 : 38} />
          <AnimatePresence initial={false}>
            {!collapsed && (
              <motion.div
                initial={{ opacity: 0, x: -6 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -6 }}
                transition={{ duration: 0.18 }}
                className="min-w-0 overflow-hidden"
              >
                <div className="truncate text-base font-semibold tracking-tight">
                  {status?.assistant_name ?? 'Friday'}
                </div>
                <div className="truncate text-xs text-slate-400 capitalize">{orbState}</div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <nav className="flex flex-1 flex-col gap-0.5 overflow-y-auto overflow-x-hidden pr-1">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              title={collapsed ? label : undefined}
              className={({ isActive }) =>
                `group relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-colors duration-200 ${
                  isActive
                    ? 'bg-cyan-400/10 text-cyan-300'
                    : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
                }`
              }
            >
              {({ isActive }) => (
                <>
                  {/* Shared active pill: slides between items instead of popping. */}
                  {isActive && (
                    <motion.span
                      layoutId="nav-active"
                      transition={{ type: 'spring', stiffness: 380, damping: 32 }}
                      className="absolute inset-y-1 left-0 w-[3px] rounded-full bg-cyan-300 shadow-[0_0_12px_2px_rgba(34,211,238,0.55)]"
                    />
                  )}
                  <Icon
                    size={18}
                    strokeWidth={1.8}
                    className="shrink-0 transition-transform duration-200 group-hover:scale-110"
                  />
                  <AnimatePresence initial={false}>
                    {!collapsed && (
                      <motion.span
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        transition={{ duration: 0.15 }}
                        className="truncate"
                      >
                        {label}
                      </motion.span>
                    )}
                  </AnimatePresence>
                </>
              )}
            </NavLink>
          ))}
        </nav>

        <button
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className="flex items-center gap-3 rounded-xl px-3 py-2 text-sm text-slate-500 transition-colors hover:bg-white/5 hover:text-slate-300"
        >
          {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
          {!collapsed && <span>Collapse</span>}
        </button>

        {!collapsed && (
          <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3 text-xs text-slate-500">
            <Meter label="CPU" value={status?.cpu_percent} />
            <div className="mt-2">
              <Meter label="RAM" value={status?.ram_percent} />
            </div>
          </div>
        )}
      </motion.aside>

      <main className="relative z-10 flex-1 overflow-y-auto p-8">
        {/* Keyed on pathname: every navigation replays the entrance. */}
        <AnimatePresence mode="wait">
          <motion.div
            key={location.pathname}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
          >
            <Outlet />
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  )
}

/** A labelled usage bar - the sidebar's only live readout. */
function Meter({ label, value }: { label: string; value?: number }) {
  const pct = Math.min(100, Math.max(0, value ?? 0))
  const tone = pct > 85 ? 'bg-rose-400' : pct > 65 ? 'bg-amber-400' : 'bg-cyan-400'
  return (
    <div>
      <div className="flex justify-between">
        <span>{label}</span>
        <span className="text-slate-300">{value === undefined ? '—' : `${pct.toFixed(0)}%`}</span>
      </div>
      <div className="mt-1 h-1 overflow-hidden rounded-full bg-white/5">
        <motion.div
          className={`h-full rounded-full ${tone}`}
          animate={{ width: `${pct}%` }}
          transition={{ duration: 0.6, ease: 'easeOut' }}
        />
      </div>
    </div>
  )
}
