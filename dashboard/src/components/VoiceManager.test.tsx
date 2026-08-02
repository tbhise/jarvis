import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { VoiceManager } from './VoiceManager'

function jsonResponse(body: unknown, ok = true, status = 200) {
  return { ok, status, json: async () => body }
}

const VOICES = [
  {
    path: 'C:/voices/en_US-amy-medium.onnx',
    name: 'en_US-amy-medium',
    display: 'Amy (English, US) - medium',
    usable: true,
    selected: true,
  },
  {
    path: 'C:/voices/en_GB-alan-low.onnx',
    name: 'en_GB-alan-low',
    display: 'Alan (English, GB) - low',
    usable: false,
    selected: false,
  },
]

beforeEach(() => vi.restoreAllMocks())
afterEach(() => vi.unstubAllGlobals())

describe('VoiceManager', () => {
  it('lists installed voices by friendly name', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse(VOICES))))
    render(<VoiceManager />)

    expect(await screen.findByText(/Amy \(English, US\) - medium/)).toBeInTheDocument()
  })

  it('marks a voice missing its .onnx.json as unselectable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse(VOICES))))
    render(<VoiceManager />)

    const option = await screen.findByText(/Alan \(English, GB\) - low — missing \.onnx\.json/)
    expect(option).toBeDisabled()
  })

  it('explains how to install voices when none are found', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse([]))))
    render(<VoiceManager />)

    expect(await screen.findByText(/No Piper voices found/)).toBeInTheDocument()
  })

  it('previews the selected voice', async () => {
    const calls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        if (init?.method === 'POST') {
          calls.push(String(init.body))
          return Promise.resolve(jsonResponse({ ok: true, spoken: 'hi' }))
        }
        return Promise.resolve(jsonResponse(VOICES))
      }),
    )
    render(<VoiceManager />)

    await userEvent.click(await screen.findByRole('button', { name: /Preview/ }))

    await waitFor(() => expect(calls[0]).toContain('en_US-amy-medium.onnx'))
    expect(await screen.findByText('Preview played')).toBeInTheDocument()
  })

  it('applies a voice selection', async () => {
    const puts: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        if (init?.method === 'PUT') {
          puts.push(String(init.body))
          return Promise.resolve(jsonResponse(VOICES[0]))
        }
        return Promise.resolve(jsonResponse(VOICES))
      }),
    )
    render(<VoiceManager />)

    await userEvent.click(await screen.findByRole('button', { name: /Use this voice/ }))

    await waitFor(() => expect(puts[0]).toContain('en_US-amy-medium.onnx'))
  })

  it('surfaces a failed preview instead of failing silently', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) =>
        Promise.resolve(
          init?.method === 'POST'
            ? jsonResponse({ detail: 'Piper executable not found' }, false, 400)
            : jsonResponse(VOICES),
        ),
      ),
    )
    render(<VoiceManager />)

    await userEvent.click(await screen.findByRole('button', { name: /Preview/ }))

    expect(await screen.findByText('Piper executable not found')).toBeInTheDocument()
  })
})
