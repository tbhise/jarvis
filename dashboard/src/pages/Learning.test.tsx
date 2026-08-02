import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Learning } from './Learning'

function jsonResponse(body: unknown) {
  return { ok: true, status: 200, json: async () => body }
}

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('Learning page', () => {
  it('lists learned items and the diagnostics summary', async () => {
    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/learning/diagnostics')) {
        return Promise.resolve(
          jsonResponse({
            enabled: true,
            counts: { application: 1, project: 0, folder: 0, website: 0, command: 0 },
            total: 1,
          }),
        )
      }
      if (url.includes('/api/learning/events')) {
        return Promise.resolve(
          jsonResponse([
            { kind: 'application', key: 'notion', value: 'C:/Notion/Notion.exe', created_at: 't' },
          ]),
        )
      }
      return Promise.resolve(jsonResponse([]))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<Learning />)

    expect(await screen.findByText(/notion/)).toBeInTheDocument()
    expect((await screen.findAllByText(/1 learned/)).length).toBeGreaterThan(0)
  })

  it('forgets a learned item', async () => {
    const removed: string[] = []
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/learning/diagnostics')) {
        return Promise.resolve(
          jsonResponse({ enabled: true, counts: {}, total: 1 }),
        )
      }
      if (init?.method === 'DELETE') {
        removed.push(url)
        return Promise.resolve(jsonResponse({ deleted: true }))
      }
      if (url.includes('/api/learning/events')) {
        return Promise.resolve(
          jsonResponse([
            { kind: 'website', key: 'example', value: 'https://example.com', created_at: 't' },
          ]),
        )
      }
      return Promise.resolve(jsonResponse([]))
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<Learning />)
    await userEvent.click(await screen.findByLabelText('Forget example'))

    await waitFor(() =>
      expect(removed.some((url) => url.includes('/api/learning/events/website/example'))).toBe(
        true,
      ),
    )
  })

  it('filters by kind', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse([])))
    vi.stubGlobal('fetch', fetchMock)

    render(<Learning />)
    await userEvent.click(screen.getByRole('button', { name: 'Commands' }))

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/api/learning/events?kind=command'),
        expect.anything(),
      ),
    )
  })
})
