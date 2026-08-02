import { useEffect, useRef, useState } from 'react'

/**
 * Live microphone amplitude, 0..1, for the listening visualisation.
 *
 * Only open while `enabled` - the stream is released the moment listening
 * ends, so the browser's recording indicator matches what Friday is actually
 * doing and nothing keeps the device open in the background.
 *
 * This is a *visual* tap only. Whisper does its own capture on the Python
 * side; Windows shares the microphone between the two, and nothing here
 * feeds transcription. If the browser denies access (or has no Web Audio at
 * all, as in jsdom) this reports `supported: false` and the caller falls
 * back to a synthetic animation rather than showing nothing.
 */
export function useMicLevel(enabled: boolean) {
  const [level, setLevel] = useState(0)
  const [supported, setSupported] = useState(true)
  const frame = useRef<number | null>(null)

  useEffect(() => {
    if (!enabled) {
      setLevel(0)
      return
    }

    let cancelled = false
    let stream: MediaStream | null = null
    let context: AudioContext | null = null

    const stop = () => {
      cancelled = true
      if (frame.current !== null) {
        cancelAnimationFrame(frame.current)
        frame.current = null
      }
      stream?.getTracks().forEach((track) => track.stop())
      context?.close().catch(() => undefined)
      stream = null
      context = null
    }

    const AudioCtx =
      typeof window !== 'undefined'
        ? (window.AudioContext ?? (window as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext)
        : undefined

    if (!navigator?.mediaDevices?.getUserMedia || !AudioCtx) {
      setSupported(false)
      return
    }

    navigator.mediaDevices
      .getUserMedia({ audio: true })
      .then((granted) => {
        if (cancelled) {
          granted.getTracks().forEach((track) => track.stop())
          return
        }
        stream = granted
        context = new AudioCtx()
        const analyser = context.createAnalyser()
        // Small window: we want a responsive level, not a spectrum.
        analyser.fftSize = 256
        analyser.smoothingTimeConstant = 0.6
        context.createMediaStreamSource(granted).connect(analyser)

        const samples = new Uint8Array(analyser.frequencyBinCount)

        const tick = () => {
          if (cancelled) return
          analyser.getByteTimeDomainData(samples)

          // RMS around the 128 midpoint of unsigned 8-bit PCM.
          let sum = 0
          for (let i = 0; i < samples.length; i++) {
            const deviation = (samples[i] - 128) / 128
            sum += deviation * deviation
          }
          const rms = Math.sqrt(sum / samples.length)

          // Speech RMS sits well below 1.0; scale into a usable range and
          // clamp, so a normal voice fills the bars without clipping.
          setLevel(Math.min(1, rms * 3.2))
          frame.current = requestAnimationFrame(tick)
        }
        tick()
      })
      .catch(() => {
        if (!cancelled) setSupported(false)
      })

    return stop
  }, [enabled])

  return { level, supported }
}
