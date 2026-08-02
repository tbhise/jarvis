import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { Home } from './Home'

function jsonResponse(body: unknown) {
  return { ok: true, status: 200, json: async () => body }
}

const HOME = {
  assistant_name: 'Friday',
  running: true,
  state: 'listening',
  conversation: false,
  transcript: '',
  partial: '',
  voice_engine: 'piper',
  speech_engine: 'Whisper',
  planner: 'Rule Planner',
  cpu_percent: 8,
  ram_percent: 28,
  recent_commands: [
    {
      time: '2026-08-02T18:45:00Z',
      command: 'open sys',
      success: true,
      intent: 'open_project',
      duration: 1.5,
      detail: '',
    },
    {
      time: '2026-08-02T18:40:00Z',
      command: 'git pull',
      success: false,
      intent: 'git_pull',
      duration: 0.4,
      detail: 'conflict',
    },
  ],
  upcoming_reminders: [
    {
      id: 'r1',
      message: 'drink water',
      interval_seconds: 3600,
      retry_seconds: 900,
      created_at: '2026-08-02T18:00:00Z',
      // 10m30s out: far enough that the seconds elapsed during render still
      // floor to "10m", so the assertion is not racing the countdown.
      due_at: new Date(Date.now() + 630_000).toISOString(),
      awaiting_ack: false,
      fire_count: 0,
      spoken_description: 'drink water every hour',
    },
  ],
  dashboard_visible: true,
}

const DIAGNOSTICS = {
  healthy: false,
  checks: [
    { name: 'Wake word', ok: true, detail: 'friday' },
    { name: 'Ollama', ok: false, detail: 'not reachable' },
    { name: 'Memory', ok: true, detail: '3 note(s)' },
    { name: 'Learning', ok: true, detail: '1 learned' },
  ],
}

function mockApi(home: unknown = HOME, diagnostics: unknown = DIAGNOSTICS) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(
        jsonResponse(url.includes('/api/diagnostics') ? diagnostics : home),
      ),
    ),
  )
}

beforeEach(() => {
  vi.restoreAllMocks()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Home', () => {
  it('greets with the assistant name and reports it online', async () => {
    mockApi()
    render(<Home />)

    expect(await screen.findByText(/Friday is online/)).toBeInTheDocument()
    expect(await screen.findByLabelText('Assistant listening')).toBeInTheDocument()
  })

  it('shows the engines in the status cards', async () => {
    mockApi()
    render(<Home />)

    expect(await screen.findByText('piper')).toBeInTheDocument()
    expect(await screen.findByText('Whisper')).toBeInTheDocument()
    // Also appears as the Planner row of the system status panel.
    expect((await screen.findAllByText('Rule Planner')).length).toBeGreaterThan(0)
  })

  it('renders live CPU and memory as circular gauges', async () => {
    mockApi()
    render(<Home />)

    // The percentages are unique to the gauges; the labels are not ("Memory"
    // is also a system status row).
    expect(await screen.findByText('8%')).toBeInTheDocument()
    expect(await screen.findByText('28%')).toBeInTheDocument()
    expect(await screen.findByText('CPU')).toBeInTheDocument()
    expect(await screen.findByText('load')).toBeInTheDocument()
    expect(await screen.findByText('in use')).toBeInTheDocument()
  })

  it('shows a dash rather than a fake zero when usage is unknown', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('ECONNREFUSED'))))
    render(<Home />)

    expect((await screen.findAllByText('—')).length).toBeGreaterThanOrEqual(2)
  })

  it('renders recent commands as a timeline with durations and outcomes', async () => {
    mockApi()
    render(<Home />)

    const timeline = await screen.findByRole('list')

    // "open sys" also appears in the hero's "last command" line, so scope the
    // lookup to the timeline itself.
    expect(within(timeline).getByText('open sys')).toBeInTheDocument()
    expect(within(timeline).getByText('git pull')).toBeInTheDocument()
    expect(within(timeline).getByText('1.5s')).toBeInTheDocument()
    expect(within(timeline).getByText('400ms')).toBeInTheDocument()
    expect(within(timeline).getByText('failed')).toBeInTheDocument()
  })

  it('counts down to the next reminder', async () => {
    mockApi()
    render(<Home />)

    expect(await screen.findByText('drink water')).toBeInTheDocument()
    expect(await screen.findByText('every 1h')).toBeInTheDocument()
    expect(await screen.findByText('10m')).toBeInTheDocument()
  })

  it('mirrors diagnostics checks in the system status panel', async () => {
    mockApi()
    render(<Home />)

    expect(await screen.findByText('friday')).toBeInTheDocument()
    expect(await screen.findByText('not reachable')).toBeInTheDocument()
    // Rows with no matching check still render, marked as unreported.
    expect((await screen.findAllByText('not reported')).length).toBeGreaterThan(0)
  })

  it('shows the orb offline when the local API cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('ECONNREFUSED'))))
    render(<Home />)

    expect(await screen.findByLabelText('Assistant offline')).toBeInTheDocument()
    expect(await screen.findByText(/Cannot reach the local API/)).toBeInTheDocument()
  })

  it('shows conversation mode as its own orb state while waiting', async () => {
    mockApi({ ...HOME, state: 'idle', conversation: true })
    render(<Home />)
    expect(
      await screen.findByLabelText('Assistant in conversation mode'),
    ).toBeInTheDocument()
    expect(await screen.findByText(/Conversation mode/)).toBeInTheDocument()
  })

  it('lets a more specific state win over conversation mode', async () => {
    // Still in the conversation window, but actively speaking - the orb must
    // show what it is doing, not what it is willing to accept next.
    mockApi({ ...HOME, state: 'speaking', conversation: true })
    render(<Home />)
    expect(await screen.findByLabelText('Assistant speaking')).toBeInTheDocument()
  })

  it('hides the conversation-mode badge when inactive', async () => {
    mockApi()
    render(<Home />)
    await screen.findByText(/Friday is online/)
    expect(screen.queryByText(/Conversation mode/)).not.toBeInTheDocument()
  })

  it('shows the microphone meter while listening but not while speaking', async () => {
    mockApi({ ...HOME, state: 'listening' })
    const { container, unmount } = render(<Home />)
    await screen.findByLabelText('Assistant listening')
    expect(container.querySelectorAll('[style*="translateY(-62%)"]').length).toBeGreaterThan(0)
    unmount()

    mockApi({ ...HOME, state: 'speaking' })
    const speaking = render(<Home />)
    await screen.findByLabelText('Assistant speaking')
    expect(
      speaking.container.querySelectorAll('[style*="translateY(-62%)"]'),
    ).toHaveLength(0)
  })

  it('shows interim text while listening, replaced by the final transcript', async () => {
    // What a streaming recogniser would produce mid-phrase.
    mockApi({ ...HOME, state: 'listening', transcript: '', partial: 'what is lara' })
    const { unmount } = render(<Home />)
    expect(await screen.findByText(/what is lara/)).toBeInTheDocument()
    unmount()

    // Phrase complete: the final supersedes the interim.
    mockApi({
      ...HOME,
      state: 'listening',
      transcript: 'what is laravel',
      partial: '',
    })
    render(<Home />)
    expect(await screen.findByText(/what is laravel/)).toBeInTheDocument()
  })

  it('shows what Friday actually heard, from the API', async () => {
    mockApi({ ...HOME, state: 'listening', transcript: 'what is laravel' })
    render(<Home />)

    // "Listening" is also the status pill, so only the quoted transcript is
    // unique to the panel.
    expect((await screen.findAllByText(/Listening/)).length).toBeGreaterThan(0)
    expect(await screen.findByText(/what is laravel/)).toBeInTheDocument()
  })

  it('switches the transcript panel to a speaker while speaking', async () => {
    mockApi({ ...HOME, state: 'speaking', transcript: 'what is laravel' })
    render(<Home />)

    expect((await screen.findAllByText('Speaking')).length).toBeGreaterThan(0)
    // The mic waveform must not come back just because a transcript exists.
    expect(screen.queryByLabelText('Assistant listening')).not.toBeInTheDocument()
  })

  it('survives a diagnostics payload with no checks array', async () => {
    mockApi(HOME, { healthy: true })
    render(<Home />)

    expect(await screen.findByText(/Friday is online/)).toBeInTheDocument()
  })
})
