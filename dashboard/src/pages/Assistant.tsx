import { useEffect, useState } from 'react'
import { Save, RefreshCw, CheckCircle2, XCircle } from 'lucide-react'
import { api } from '../api/client'
import type { DiagnosticsCheck } from '../api/types'
import { Card } from '../components/Card'

type Identity = {
  display_name?: string
  wake_words?: string[]
  greeting?: string
  farewell?: string
  acknowledgement?: string
  unknown_response?: string
  speak_acknowledgement?: boolean
  exit_phrases?: string[]
}

export function Assistant() {
  const [identity, setIdentity] = useState<Identity>({})
  const [speechEngine, setSpeechEngine] = useState('speech_recognition')
  const [ttsEngine, setTtsEngine] = useState('pyttsx3')
  const [wakeEngine, setWakeEngine] = useState('text')
  const [whisperModel, setWhisperModel] = useState('base.en')
  const [piperModel, setPiperModel] = useState('')
  const [startWithWindows, setStartWithWindows] = useState(false)
  const [startMinimized, setStartMinimized] = useState(true)
  const [ollamaEnabled, setOllamaEnabled] = useState(true)
  const [ollamaHost, setOllamaHost] = useState('http://localhost:11434')
  const [ollamaModel, setOllamaModel] = useState('qwen3:4b')
  const [ollamaStatus, setOllamaStatus] = useState<DiagnosticsCheck | null>(null)
  const [ollamaChecking, setOllamaChecking] = useState(false)
  const [saved, setSaved] = useState('')

  const refreshOllamaStatus = () => {
    setOllamaChecking(true)
    api
      .diagnostics()
      .then((r) => setOllamaStatus(r.checks.find((c) => c.name === 'Ollama') ?? null))
      .finally(() => setOllamaChecking(false))
  }

  useEffect(() => {
    api.assistant.get().then((r) => setIdentity(r.data as Identity))
    api.settings.get('speech').then((r) => {
      setSpeechEngine(String(r.data.engine ?? 'speech_recognition'))
      const whisper = (r.data.whisper as Record<string, unknown>) ?? {}
      setWhisperModel(String(whisper.model_size ?? 'base.en'))
    })
    api.settings.get('tts').then((r) => {
      setTtsEngine(String(r.data.engine ?? 'pyttsx3'))
      const piper = (r.data.piper as Record<string, unknown>) ?? {}
      setPiperModel(String(piper.model ?? ''))
    })
    api.settings.get('wake_word').then((r) => setWakeEngine(String(r.data.engine ?? 'text')))
    api.settings.get('ollama').then((r) => {
      setOllamaEnabled(r.data.enabled !== false)
      setOllamaHost(String(r.data.host ?? 'http://localhost:11434'))
      setOllamaModel(String(r.data.model ?? 'qwen3:4b'))
    })
    api.settings.get('windows').then((r) => {
      setStartWithWindows(Boolean(r.data.start_with_windows))
      setStartMinimized(r.data.start_minimized !== false)
    })
    refreshOllamaStatus()
  }, [])

  const flash = (msg: string) => {
    setSaved(msg)
    setTimeout(() => setSaved(''), 2000)
  }

  const saveIdentity = async () => {
    await api.assistant.set({
      ...identity,
      wake_words: splitList(identity.wake_words),
      exit_phrases: splitList(identity.exit_phrases),
    })
    flash('Identity saved')
  }

  const saveEngines = async () => {
    const speech = (await api.settings.get('speech')).data
    await api.settings.set('speech', {
      ...speech,
      engine: speechEngine,
      whisper: { ...((speech.whisper as Record<string, unknown>) ?? {}), model_size: whisperModel },
    })
    const tts = (await api.settings.get('tts')).data
    await api.settings.set('tts', {
      ...tts,
      engine: ttsEngine,
      piper: { ...((tts.piper as Record<string, unknown>) ?? {}), model: piperModel || null },
    })
    const wakeWord = (await api.settings.get('wake_word')).data
    await api.settings.set('wake_word', { ...wakeWord, engine: wakeEngine })
    await api.settings.set('windows', {
      start_with_windows: startWithWindows,
      start_minimized: startMinimized,
    })
    flash('Engines & startup saved')
  }

  const saveOllama = async () => {
    const ollama = (await api.settings.get('ollama')).data
    await api.settings.set('ollama', {
      ...ollama,
      enabled: ollamaEnabled,
      host: ollamaHost,
      model: ollamaModel,
    })
    flash('Ollama settings saved')
    refreshOllamaStatus()
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">Assistant</h1>
        <p className="mt-1 text-sm text-slate-400">
          Name, wake words, what it says, and how it starts.
        </p>
      </div>

      <Card title="Identity" actions={<SaveButton onClick={saveIdentity} />}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Text label="Display name" value={identity.display_name} onChange={(v) => setIdentity({ ...identity, display_name: v })} />
          <Text
            label="Wake words (comma separated)"
            value={identity.wake_words?.join(', ')}
            onChange={(v) => setIdentity({ ...identity, wake_words: [v] })}
          />
          <Text label="Startup greeting" value={identity.greeting} onChange={(v) => setIdentity({ ...identity, greeting: v })} />
          <Text label="Shutdown message" value={identity.farewell} onChange={(v) => setIdentity({ ...identity, farewell: v })} />
          <Text label="Wake acknowledgement" value={identity.acknowledgement} onChange={(v) => setIdentity({ ...identity, acknowledgement: v })} />
          <Text label="Unknown command response" value={identity.unknown_response} onChange={(v) => setIdentity({ ...identity, unknown_response: v })} />
          <Text
            label="Exit phrases (comma separated)"
            value={identity.exit_phrases?.join(', ')}
            onChange={(v) => setIdentity({ ...identity, exit_phrases: [v] })}
          />
          <label className="flex items-center gap-2 self-end text-sm text-slate-300">
            <input
              type="checkbox"
              checked={identity.speak_acknowledgement ?? true}
              onChange={(e) => setIdentity({ ...identity, speak_acknowledgement: e.target.checked })}
            />
            Speak acknowledgement on wake word
          </label>
        </div>
      </Card>

      <Card title="Wake word, speech & voice engines" actions={<SaveButton onClick={saveEngines} />}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Wake word engine
            <select value={wakeEngine} onChange={(e) => setWakeEngine(e.target.value)} className="input">
              <option value="text">text (fuzzy match on transcript)</option>
              <option value="always_on">always_on (push-to-talk)</option>
              <option value="openwakeword">openwakeword (offline, audio-gated)</option>
            </select>
          </label>
          <div />
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Speech engine
            <select value={speechEngine} onChange={(e) => setSpeechEngine(e.target.value)} className="input">
              <option value="speech_recognition">speech_recognition (needs internet)</option>
              <option value="whisper">whisper (offline)</option>
              <option value="console">console</option>
            </select>
          </label>
          {speechEngine === 'whisper' && (
            <Text label="Whisper model" value={whisperModel} onChange={setWhisperModel} />
          )}
          <label className="flex flex-col gap-1 text-xs text-slate-400">
            Voice (TTS) engine
            <select value={ttsEngine} onChange={(e) => setTtsEngine(e.target.value)} className="input">
              <option value="pyttsx3">pyttsx3 (offline)</option>
              <option value="piper">piper (offline, neural)</option>
              <option value="console">console</option>
            </select>
          </label>
          {ttsEngine === 'piper' && (
            <Text label="Piper voice model (.onnx path)" value={piperModel} onChange={setPiperModel} />
          )}
          <label className="flex items-center gap-2 text-sm text-slate-300">
            <input type="checkbox" checked={startWithWindows} onChange={(e) => setStartWithWindows(e.target.checked)} />
            Start with Windows
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-300">
            <input type="checkbox" checked={startMinimized} onChange={(e) => setStartMinimized(e.target.checked)} />
            Start minimised (no console window)
          </label>
        </div>
      </Card>

      <Card
        title="AI planner (Ollama)"
        actions={
          <div className="flex items-center gap-2">
            <button
              onClick={refreshOllamaStatus}
              className="btn-secondary py-1.5 text-xs"
              disabled={ollamaChecking}
            >
              <RefreshCw size={13} className={ollamaChecking ? 'animate-spin' : ''} /> Check
            </button>
            <SaveButton onClick={saveOllama} />
          </div>
        }
      >
        <p className="mb-4 text-xs text-slate-400">
          Fallback planner for requests the rule-based parser does not recognise. Known
          commands never reach it.
        </p>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-sm text-slate-300">
            <input
              type="checkbox"
              checked={ollamaEnabled}
              onChange={(e) => setOllamaEnabled(e.target.checked)}
            />
            Enabled
          </label>
          <div className="flex items-center gap-2 text-sm">
            {ollamaStatus ? (
              ollamaStatus.ok ? (
                <span className="inline-flex items-center gap-1.5 text-emerald-400">
                  <CheckCircle2 size={14} /> {ollamaStatus.detail}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 text-rose-400">
                  <XCircle size={14} /> {ollamaStatus.detail}
                </span>
              )
            ) : (
              <span className="text-slate-500">Checking…</span>
            )}
          </div>
          <Text label="Host" value={ollamaHost} onChange={setOllamaHost} />
          <Text label="Model" value={ollamaModel} onChange={setOllamaModel} />
        </div>
      </Card>

      {saved && (
        <div className="fixed bottom-6 right-6 rounded-xl bg-emerald-400/15 px-4 py-2 text-sm text-emerald-300 animate-fade-up">
          {saved}
        </div>
      )}
    </div>
  )
}

function splitList(value: string[] | undefined): string[] {
  if (!value) return []
  return value
    .flatMap((v) => v.split(','))
    .map((v) => v.trim())
    .filter(Boolean)
}

function Text({
  label,
  value,
  onChange,
}: {
  label: string
  value?: string
  onChange: (v: string) => void
}) {
  return (
    <label className="flex flex-col gap-1 text-xs text-slate-400">
      {label}
      <input value={value ?? ''} onChange={(e) => onChange(e.target.value)} className="input" />
    </label>
  )
}

function SaveButton({ onClick }: { onClick: () => void }) {
  return (
    <button onClick={onClick} className="btn-primary">
      <Save size={14} /> Save
    </button>
  )
}
