import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Memory } from './Memory'

function jsonResponse(body: unknown) {
  return { ok: true, status: 200, json: async () => body }
}

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('Memory page', () => {
  it('lists notes and the memory diagnostics summary', async () => {
    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/memory/diagnostics')) {
        return Promise.resolve(
          jsonResponse({
            conversation_count: 2,
            note_count: 1,
            memory_count: 0,
            storage_bytes: 20480,
            indexes_ok: true,
          }),
        )
      }
      if (url.includes('/api/memory/notes')) {
        return Promise.resolve(
          jsonResponse([
            { id: 1, text: 'my VPS IP is 1.2.3.4', created_at: 't', updated_at: 't' },
          ]),
        )
      }
      return Promise.resolve(jsonResponse([]))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<Memory />)

    expect(await screen.findByText('my VPS IP is 1.2.3.4')).toBeInTheDocument()
    expect((await screen.findAllByText(/1 notes/)).length).toBeGreaterThan(0)
    expect(await screen.findByText(/20 KB/)).toBeInTheDocument()
  })

  it('creates a note through the form', async () => {
    const created: unknown[] = []
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/memory/diagnostics')) {
        return Promise.resolve(
          jsonResponse({
            conversation_count: 0,
            note_count: 0,
            memory_count: 0,
            storage_bytes: 0,
            indexes_ok: true,
          }),
        )
      }
      if (url.endsWith('/api/memory/notes') && init?.method === 'POST') {
        created.push(JSON.parse(String(init.body)))
        return Promise.resolve(
          jsonResponse({ id: 1, text: 'remember this', created_at: 't', updated_at: 't' }),
        )
      }
      return Promise.resolve(jsonResponse([]))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<Memory />)
    const input = await screen.findByPlaceholderText('my VPS IP is 1.2.3.4')
    await userEvent.type(input, 'remember this')
    await userEvent.click(screen.getByRole('button', { name: /Remember/ }))

    await waitFor(() => expect(created).toEqual([{ text: 'remember this' }]))
  })

  it('switches to the preferences tab', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse([])))
    vi.stubGlobal('fetch', fetchMock)

    render(<Memory />)
    await userEvent.click(screen.getByRole('button', { name: 'Preferences' }))

    expect(await screen.findByText('Set a preference')).toBeInTheDocument()
  })
})
