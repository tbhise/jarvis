import { describe, expect, it, vi, beforeEach } from 'vitest'
import { api, ApiError } from './client'

function mockFetch(body: unknown, ok = true, status = 200) {
  return vi.fn().mockResolvedValue({
    ok,
    status,
    statusText: 'error',
    json: async () => body,
  })
}

beforeEach(() => {
  vi.restoreAllMocks()
})

describe('api client', () => {
  it('GETs the right path for a catalog kind', async () => {
    const fetchMock = mockFetch([{ key: 'vscode', data: {}, aliases: [], enabled: true }])
    vi.stubGlobal('fetch', fetchMock)

    const rows = await api.catalog('applications').list()

    expect(fetchMock).toHaveBeenCalledWith('/api/applications', expect.any(Object))
    expect(rows[0].key).toBe('vscode')
  })

  it('PUTs upsert to the keyed URL with a JSON body', async () => {
    const fetchMock = mockFetch({ key: 'notepad', data: {}, aliases: [], enabled: true })
    vi.stubGlobal('fetch', fetchMock)

    await api.catalog('applications').upsert('notepad', {
      data: { exe: 'notepad.exe' },
      aliases: [],
      enabled: true,
    })

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/applications/notepad')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({
      data: { exe: 'notepad.exe' },
      aliases: [],
      enabled: true,
    })
  })

  it('encodes special characters in keys', async () => {
    const fetchMock = mockFetch({ key: 'a b', data: {}, aliases: [], enabled: true })
    vi.stubGlobal('fetch', fetchMock)

    await api.catalog('folders').get('a b')

    expect(fetchMock).toHaveBeenCalledWith('/api/folders/a%20b', expect.any(Object))
  })

  it('creates reminders with the message and interval', async () => {
    const fetchMock = mockFetch({ id: 'x', message: 'drink water' })
    vi.stubGlobal('fetch', fetchMock)

    await api.reminders.create({ message: 'drink water', interval_seconds: 3600 })

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/reminders')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ message: 'drink water', interval_seconds: 3600 })
  })

  it('throws ApiError with the server detail message on failure', async () => {
    const fetchMock = mockFetch({ detail: 'folder is not valid' }, false, 400)
    vi.stubGlobal('fetch', fetchMock)

    await expect(api.catalog('folders').upsert('bad', { data: {}, aliases: [], enabled: true })).rejects.toMatchObject(
      { message: 'folder is not valid', status: 400 } satisfies Partial<ApiError>,
    )
  })

  it('searches history with the query string encoded', async () => {
    const fetchMock = mockFetch([])
    vi.stubGlobal('fetch', fetchMock)

    await api.history.search('git status')

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/history/search?q=git%20status&limit=50',
      expect.any(Object),
    )
  })
})
