/**
 * The ambient scene behind every page: depth lighting, a drifting HUD grid,
 * a slow aurora wash and a few floating motes.
 *
 * Deliberately CSS-only and `pointer-events-none`. This runs for as long as
 * the app is open, so every layer animates transform/opacity/background-
 * position only - nothing here touches the main thread per frame, and the
 * whole scene freezes when the window is hidden (see the
 * `[data-window-hidden]` rule in index.css).
 */

/** Fixed offsets, so the motes look scattered without re-randomising on
 *  every render (which would make them jump). */
const MOTES = [
  { left: '8%', top: '78%', size: 2, delay: '0s', duration: '19s', dx: '18px', opacity: 0.5 },
  { left: '22%', top: '92%', size: 3, delay: '3.5s', duration: '24s', dx: '-14px', opacity: 0.35 },
  { left: '37%', top: '85%', size: 2, delay: '7s', duration: '21s', dx: '10px', opacity: 0.45 },
  { left: '54%', top: '95%', size: 2, delay: '1.5s', duration: '27s', dx: '-20px', opacity: 0.3 },
  { left: '68%', top: '80%', size: 3, delay: '9s', duration: '23s', dx: '14px', opacity: 0.4 },
  { left: '81%', top: '90%', size: 2, delay: '5s', duration: '26s', dx: '-9px', opacity: 0.45 },
  { left: '93%', top: '84%', size: 2, delay: '12s', duration: '20s', dx: '12px', opacity: 0.3 },
]

export function Background() {
  return (
    <div className="pointer-events-none fixed inset-0 overflow-hidden" aria-hidden>
      {/* 1. Depth lighting - three coloured pools, corner-weighted. */}
      <div
        className="absolute inset-0"
        style={{
          background:
            'radial-gradient(circle at 14% 6%, rgb(122 92 255 / 0.20), transparent 45%),' +
            'radial-gradient(circle at 86% 90%, rgb(51 214 255 / 0.14), transparent 48%),' +
            'radial-gradient(circle at 66% 26%, rgb(225 76 255 / 0.09), transparent 42%)',
        }}
      />

      {/* 2. The technical grid, drifting diagonally. Masked so it fades out
             towards the edges instead of ending on a hard line. */}
      <div
        className="hud-grid-drift absolute -inset-24 opacity-60"
        style={{
          maskImage: 'radial-gradient(ellipse at 50% 40%, black 35%, transparent 78%)',
          WebkitMaskImage: 'radial-gradient(ellipse at 50% 40%, black 35%, transparent 78%)',
        }}
      />

      {/* 3. Aurora wash, very slow. */}
      <div className="aurora absolute inset-0 opacity-45" />

      {/* 4. Motes. */}
      {MOTES.map((m, i) => (
        <span
          key={i}
          className="absolute rounded-full bg-cyan-200"
          style={{
            left: m.left,
            top: m.top,
            width: m.size,
            height: m.size,
            ['--mote-dx' as string]: m.dx,
            ['--mote-opacity' as string]: m.opacity,
            animation: `mote-rise ${m.duration} linear ${m.delay} infinite`,
            filter: 'blur(0.4px)',
          }}
        />
      ))}

      {/* 5. A vignette, so panels sit in light rather than on a flat field. */}
      <div
        className="absolute inset-0"
        style={{
          background:
            'radial-gradient(ellipse at 50% 45%, transparent 45%, rgb(3 6 14 / 0.55) 100%)',
        }}
      />
    </div>
  )
}
