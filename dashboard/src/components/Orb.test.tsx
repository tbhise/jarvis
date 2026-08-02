import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { Orb } from './Orb'

describe('Orb', () => {
  it('labels itself idle by default', () => {
    render(<Orb />)
    expect(screen.getByLabelText('Assistant idle')).toBeInTheDocument()
  })

  it('labels itself listening when active', () => {
    render(<Orb active />)
    expect(screen.getByLabelText('Assistant listening')).toBeInTheDocument()
  })

  it.each([
    ['idle', 'Assistant idle'],
    ['listening', 'Assistant listening'],
    ['thinking', 'Assistant thinking'],
    ['executing', 'Assistant executing'],
    ['speaking', 'Assistant speaking'],
    ['offline', 'Assistant offline'],
  ] as const)('labels the %s state', (state, label) => {
    render(<Orb state={state} />)
    expect(screen.getByLabelText(label)).toBeInTheDocument()
  })

  it('lets an explicit state override the active shorthand', () => {
    render(<Orb active state="offline" />)
    expect(screen.getByLabelText('Assistant offline')).toBeInTheDocument()
  })

  it('never shows the microphone waveform while speaking or thinking', () => {
    // The bug this guards: the mic bar ring was rendered for speaking too,
    // so Friday looked like it was recording while it was talking.
    for (const state of ['speaking', 'thinking', 'executing', 'idle'] as const) {
      const { container } = render(<Orb state={state} ambient level={0.9} />)
      expect(container.querySelectorAll('[style*="translateY(-62%)"]')).toHaveLength(0)
    }
  })

  it('scales the listening bars with the live microphone level', () => {
    const { container: quiet } = render(<Orb state="listening" ambient level={0} />)
    const { container: loud } = render(<Orb state="listening" ambient level={1} />)

    const scaleOf = (root: HTMLElement) =>
      Array.from(root.querySelectorAll<HTMLElement>('[style*="scaleY"]')).map((el) =>
        Number(el.style.transform.replace(/[^0-9.]/g, '')),
      )

    const quietScales = scaleOf(quiet)
    const loudScales = scaleOf(loud)

    expect(quietScales.length).toBeGreaterThan(0)
    expect(Math.max(...quietScales)).toBeCloseTo(1, 5) // silence = resting
    expect(Math.max(...loudScales)).toBeGreaterThan(1) // voice grows the bars
  })

  it('falls back to a synthetic pulse when no live level is available', () => {
    const { container } = render(<Orb state="listening" ambient />)
    const bars = container.querySelectorAll('[style*="wave-bar"]')
    expect(bars.length).toBeGreaterThan(0)
  })

  it('shows the listening waveform ring only while listening, and only when ambient', () => {
    const { container: idle } = render(<Orb state="idle" ambient />)
    expect(idle.querySelectorAll('[style*="translateY(-62%)"]')).toHaveLength(0)

    const { container: listening } = render(<Orb state="listening" ambient />)
    expect(listening.querySelectorAll('[style*="translateY(-62%)"]').length).toBeGreaterThan(0)

    const { container: nonAmbient } = render(<Orb state="listening" />)
    expect(nonAmbient.querySelectorAll('[style*="translateY(-62%)"]')).toHaveLength(0)
  })
})
