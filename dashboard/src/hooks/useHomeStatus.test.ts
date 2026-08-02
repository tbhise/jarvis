import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { useHomeStatus } from './useHomeStatus'

function jsonResponse(body: unknown) {
  return { ok: true, status: 200, json: async () => body }
}

const HOME = { assistant_name: 'Friday', running: true, state: 'idle', conversation: false }

const originalHiddenDescriptor = Object.getOwnPropertyDescriptor(Document.prototype, 'hidden')

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden })
  document.dispatchEvent(new Event('visibilitychange'))
}

beforeEach(() => {
  vi.restoreAllMocks()
  vi.useFakeTimers({ shouldAdvanceTime: true })
  setHidden(false)
})

afterEach(() => {
  vi.useRealTimers()
  delete document.documentElement.dataset.windowHidden
  // `setHidden` shadows the prototype getter on the `document` instance
  // itself; drop that own property so later test files see jsdom's real
  // (default-visible) `document.hidden` again, not whatever this file left.
  if (originalHiddenDescriptor) {
    delete (document as unknown as Record<string, unknown>).hidden
  }
})

describe('useHomeStatus', () => {
  it('polls immediately and reports the status', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse(HOME))))

    const { result } = renderHook(() => useHomeStatus())

    await waitFor(() => expect(result.current.status).toEqual(HOME))
    expect(result.current.reachable).toBe(true)
  })

  it('marks the API unreachable when the request fails', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('ECONNREFUSED'))))

    const { result } = renderHook(() => useHomeStatus())

    await waitFor(() => expect(result.current.reachable).toBe(false))
  })

  it('stops polling and marks the window hidden while the tab/window is hidden', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(HOME)))
    vi.stubGlobal('fetch', fetchMock)

    renderHook(() => useHomeStatus())
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))

    setHidden(true)
    expect(document.documentElement.dataset.windowHidden).toBe('true')

    await vi.advanceTimersByTimeAsync(5000)
    expect(fetchMock).toHaveBeenCalledTimes(1) // no new calls while hidden
  })

  it('resumes polling when the window becomes visible again', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(HOME)))
    vi.stubGlobal('fetch', fetchMock)
    setHidden(true)

    renderHook(() => useHomeStatus())
    expect(fetchMock).not.toHaveBeenCalled()

    setHidden(false)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    expect(document.documentElement.dataset.windowHidden).toBe('false')
  })
})
