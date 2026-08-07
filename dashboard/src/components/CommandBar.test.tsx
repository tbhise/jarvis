import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { CommandBar } from './CommandBar'

function jsonResponse(body: unknown, status = 200) {
  return { ok: status < 400, status, json: async () => body }
}

const TURN = {
  transcript: 'open youtube',
  intent: 'open_website',
  understood: true,
  success: true,
  response: 'YouTube has been opened.',
  detail: '',
  actions: 1,
  duration: 0.4,
}

beforeEach(() => {
  vi.restoreAllMocks()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('CommandBar', () => {
  it('posts the typed command and shows the reply', async () => {
    const sent: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        sent.push({ url, body: JSON.parse(String(init?.body)) })
        return Promise.resolve(jsonResponse(TURN))
      }),
    )

    render(<CommandBar />)
    await userEvent.type(screen.getByLabelText('Type a command'), 'open youtube')
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))

    await waitFor(() =>
      expect(sent).toEqual([
        { url: '/api/assistant/command', body: { text: 'open youtube' } },
      ]),
    )
    expect(await screen.findByText('YouTube has been opened.')).toBeInTheDocument()
  })

  it('clears the input after a command is accepted', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse(TURN))))

    render(<CommandBar />)
    const input = screen.getByLabelText('Type a command')
    await userEvent.type(input, 'open youtube')
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))

    await waitFor(() => expect(input).toHaveValue(''))
  })

  it('keeps what you typed when the assistant is not running', async () => {
    // 503 is the mic-less-and-not-started case; retyping the command would be
    // a needless punishment for a transient failure.
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse({ detail: 'The assistant is not running.' }, 503)),
      ),
    )

    render(<CommandBar />)
    const input = screen.getByLabelText('Type a command')
    await userEvent.type(input, 'open youtube')
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))

    expect(await screen.findByText('The assistant is not running.')).toBeInTheDocument()
    expect(input).toHaveValue('open youtube')
  })

  it('reports a command that ran and failed, without calling it an error', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            ...TURN,
            understood: true,
            success: false,
            response: 'I could not open YouTube.',
            detail: 'Browser exited with code 1',
          }),
        ),
      ),
    )

    render(<CommandBar />)
    await userEvent.type(screen.getByLabelText('Type a command'), 'open youtube')
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))

    expect(await screen.findByText('I could not open YouTube.')).toBeInTheDocument()
    expect(await screen.findByText('Browser exited with code 1')).toBeInTheDocument()
  })

  it('will not send an empty command', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(TURN)))
    vi.stubGlobal('fetch', fetchMock)

    render(<CommandBar />)
    // Whitespace only: the button stays disabled rather than posting junk.
    await userEvent.type(screen.getByLabelText('Type a command'), '   ')

    expect(screen.getByRole('button', { name: /Send/ })).toBeDisabled()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('disables the form while a command is in flight', async () => {
    // A turn can take seconds; a second submit would queue behind the first
    // on the server's turn lock and surprise the user.
    let release: (value: unknown) => void = () => {}
    const pending = new Promise((resolve) => {
      release = resolve
    })
    vi.stubGlobal('fetch', vi.fn(() => pending.then(() => jsonResponse(TURN))))

    render(<CommandBar />)
    const input = screen.getByLabelText('Type a command')
    await userEvent.type(input, 'open youtube')
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))

    expect(await screen.findByRole('button', { name: /Running/ })).toBeDisabled()
    expect(input).toBeDisabled()

    release(null)
    await waitFor(() => expect(input).not.toBeDisabled())
  })
})
