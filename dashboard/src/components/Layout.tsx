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
import { Background } from './Background'
import { StatusBar } from './StatusBar'
import { useHomeStatus } from '../hooks/useHomeStatus'

const ORB_STATES: readonly OrbState[] = [
  'idle',
  'listening',
  'thinking',
  'executing',
  'speaking',
  'offline',
]

/** Primary destinations, then the knowledge/diagnostic group below the rule -
 *  the same split the reference draws. */
const NAV = [
  { to: '/', label: 'Home', icon: Home, end: true },
  { to: '/assistant', label: 'Assistant', icon: Bot },
  { to: '/projects', label: 'Projects', icon: FolderKanban },
  { to: '/applications', label: 'Applications', icon: AppWindow },
  { to: '/folders', label: 'Folders', icon: Folder },
  { to: '/websites', label: 'Websites', icon: Globe },
  { to: '/commands', label: 'Commands', icon: Terminal },
  { to: '/workspaces', label: 'Workspaces', icon: LayoutGrid },
  { to: '/reminders', label: 'Reminders', icon: BellRing },
  { divider: true as const },
  { to: '/memory', label: 'Memory', icon: Brain },
  { to: '/learning', label: 'Learning', icon: GraduationCap },
  { to: '/history', label: 'History', icon: History },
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
    <div className="relative flex h-screen w-screen overflow-hidden bg-(--bg-base) text-slate-100">
      <Background />

      {/* The sidebar floats: inset from the window edges with its own
          rounded glass shell, rather than being a full-height wall. */}
      <motion.aside
        animate={{ width: collapsed ? 90 : 240 }}
        transition={{ type: 'spring', stiffness: 320, damping: 34 }}
        className="panel relative z-10 m-3 mr-0 flex shrink-0 flex-col gap-4 rounded-3xl p-3"
      >
        <div className={`flex items-center gap-3 px-2 pt-2 ${collapsed ? 'justify-center' : ''}`}>
          <Orb state={orbState} size={collapsed ? 34 : 40} />
          <AnimatePresence initial={false}>
            {!collapsed && (
              <motion.div
                initial={{ opacity: 0, x: -6 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -6 }}
                transition={{ duration: 0.18 }}
                className="min-w-0 overflow-hidden"
              >
                <div className="truncate text-[17px] font-medium tracking-tight text-white">
                  {status?.assistant_name ?? 'Friday'}
                </div>
                <div className="truncate text-[11px] text-slate-500">Your AI Assistant</div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <nav className="flex flex-1 flex-col gap-1 overflow-y-auto overflow-x-hidden pr-0.5">
          {NAV.map((item, i) =>
            'divider' in item ? (
              <div key={`d${i}`} className="mx-2 my-2 h-px bg-white/[0.06]" />
            ) : (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  `group relative flex items-center gap-3.5 rounded-2xl px-3 py-3 text-[13.5px] transition-colors duration-200 ${
                    collapsed ? 'justify-center' : ''
                  } ${
                    isActive
                      ? 'text-cyan-300'
                      : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-100'
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    {/* One shared pill that slides between items. */}
                    {isActive && (
                      <motion.span
                        layoutId="nav-active"
                        transition={{ type: 'spring', stiffness: 380, damping: 32 }}
                        className="absolute inset-0 rounded-2xl border border-cyan-400/25 bg-cyan-400/10 shadow-[0_0_28px_-6px_rgba(51,214,255,0.55)]"
                      />
                    )}
                    <item.icon
                      size={18}
                      strokeWidth={1.7}
                      className={`relative shrink-0 transition-all duration-200 group-hover:scale-110 ${
                        isActive ? 'drop-shadow-[0_0_8px_rgba(51,214,255,0.8)]' : ''
                      }`}
                    />
                    <AnimatePresence initial={false}>
                      {!collapsed && (
                        <motion.span
                          initial={{ opacity: 0 }}
                          animate={{ opacity: 1 }}
                          exit={{ opacity: 0 }}
                          transition={{ duration: 0.15 }}
                          className="relative truncate"
                        >
                          {item.label}
                        </motion.span>
                      )}
                    </AnimatePresence>
                  </>
                )}
              </NavLink>
            ),
          )}
        </nav>

        {!collapsed && (
          <div className="rounded-2xl border border-white/[0.06] bg-white/[0.02] p-3.5">
            <div className="section-label mb-2.5 text-[10px]">System Quick View</div>
            <Meter label="CPU" value={status?.cpu_percent} />
            <div className="mt-2.5">
              <Meter label="RAM" value={status?.ram_percent} />
            </div>
          </div>
        )}

        <button
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className={`flex items-center gap-3 rounded-2xl px-3 py-2 text-[13px] text-slate-500 transition-colors hover:bg-white/5 hover:text-slate-300 ${
            collapsed ? 'justify-center' : ''
          }`}
        >
          {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          {!collapsed && <span>Collapse</span>}
        </button>
      </motion.aside>

      <div className="relative z-10 flex min-w-0 flex-1 flex-col">
        <main className="flex-1 overflow-y-auto px-6 pb-3 pt-3">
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

        <div className="shrink-0 px-6 pb-3">
          <StatusBar />
        </div>
      </div>
    </div>
  )
}

/** A labelled usage bar - the sidebar's only live readout. */
function Meter({ label, value }: { label: string; value?: number }) {
  const pct = Math.min(100, Math.max(0, value ?? 0))
  const tone = pct > 85 ? 'bg-rose-400' : pct > 65 ? 'bg-amber-400' : 'bg-cyan-400'
  return (
    <div>
      <div className="flex justify-between text-[11px] text-slate-500">
        <span>{label}</span>
        <span className="text-slate-300">{value === undefined ? '—' : `${pct.toFixed(0)}%`}</span>
      </div>
      <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-white/[0.06]">
        <motion.div
          className={`h-full rounded-full ${tone}`}
          animate={{ width: `${pct}%` }}
          transition={{ duration: 0.6, ease: 'easeOut' }}
        />
      </div>
    </div>
  )
}
