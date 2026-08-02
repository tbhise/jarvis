import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { useMicLevel } from './useMicLevel'

function fakeAudioStack(rms = 0.3) {
  const stop = vi.fn()
  const close = vi.fn().mockResolvedValue(undefined)
  const getUserMedia = vi.fn().mockResolvedValue({
    getTracks: () => [{ stop }],
  } as unknown as MediaStream)

  class FakeAnalyser {
    fftSize = 256
    smoothingTimeConstant = 0
    frequencyBinCount = 128
    getByteTimeDomainData(target: Uint8Array) {
      // Constant deviation from the 128 midpoint => predictable RMS.
      target.fill(Math.round(128 + rms * 128))
    }
  }

  class FakeAudioContext {
    createAnalyser() {
      return new FakeAnalyser()
    }
    createMediaStreamSource() {
      return { connect: vi.fn() }
    }
    close = close
  }

  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
  vi.stubGlobal('AudioContext', FakeAudioContext)
  // rAF in jsdom is throttled; run one frame synchronously so the first
  // sample lands without the test waiting on a real animation frame.
  vi.stubGlobal('requestAnimationFrame', ((_cb: FrameRequestCallback) => {
    return 1 as unknown as number
  }) as typeof requestAnimationFrame)
  vi.stubGlobal('cancelAnimationFrame', vi.fn())

  return { stop, close, getUserMedia }
}

beforeEach(() => vi.restoreAllMocks())
afterEach(() => vi.unstubAllGlobals())

describe('useMicLevel', () => {
  it('does not touch the microphone while disabled', () => {
    const { getUserMedia } = fakeAudioStack()
    const { result } = renderHook(() => useMicLevel(false))

    expect(getUserMedia).not.toHaveBeenCalled()
    expect(result.current.level).toBe(0)
  })

  it('opens the microphone and reports a level while enabled', async () => {
    const { getUserMedia } = fakeAudioStack(0.5)
    const { result } = renderHook(() => useMicLevel(true))

    await waitFor(() => expect(getUserMedia).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(result.current.level).toBeGreaterThan(0))
  })

  it('releases the microphone the moment listening ends', async () => {
    const { stop, close, getUserMedia } = fakeAudioStack()
    const { rerender } = renderHook(({ on }) => useMicLevel(on), {
      initialProps: { on: true },
    })
    await waitFor(() => expect(getUserMedia).toHaveBeenCalled())

    rerender({ on: false })

    await waitFor(() => expect(stop).toHaveBeenCalled())
    expect(close).toHaveBeenCalled()
  })

  it('reports unsupported rather than throwing when there is no Web Audio', async () => {
    vi.stubGlobal('navigator', {})
    vi.stubGlobal('AudioContext', undefined)
    const { result } = renderHook(() => useMicLevel(true))

    await waitFor(() => expect(result.current.supported).toBe(false))
    expect(result.current.level).toBe(0)
  })

  it('reports unsupported when the browser denies access', async () => {
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: vi.fn().mockRejectedValue(new Error('denied')) },
    })
    vi.stubGlobal('AudioContext', class {})
    const { result } = renderHook(() => useMicLevel(true))

    await waitFor(() => expect(result.current.supported).toBe(false))
  })
})
