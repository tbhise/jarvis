import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import App from './App'

beforeEach(() => {
  vi.restoreAllMocks()
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        assistant_name: 'Friday',
        running: false,
        voice_engine: 'pyttsx3',
        speech_engine: 'Google',
        planner: 'Rule Planner',
        cpu_percent: 12,
        ram_percent: 40,
        recent_commands: [],
        upcoming_reminders: [],
        dashboard_visible: true,
      }),
    }),
  )
})

describe('App', () => {
  it('renders the sidebar navigation for every dashboard section', async () => {
    render(<App />)

    for (const label of [
      'Home',
      'Assistant',
      'Projects',
      'Applications',
      'Folders',
      'Commands',
      'Websites',
      'Workspaces',
      'Reminders',
      'History',
      'Memory',
      'Learning',
      'Diagnostics',
      'Settings',
    ]) {
      expect(await screen.findByRole('link', { name: new RegExp(label) })).toBeInTheDocument()
    }
  })

  it('shows the assistant name from /api/home on the landing page', async () => {
    render(<App />)
    expect(await screen.findAllByText('Friday')).not.toHaveLength(0)
  })
})
