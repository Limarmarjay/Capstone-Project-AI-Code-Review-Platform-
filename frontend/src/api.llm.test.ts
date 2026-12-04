import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSubmission, getLlmOptions, submitPullRequest } from './api'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

async function sentBody(call: () => Promise<unknown>) {
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ _id: 's1' }, 201))
  await call()
  return JSON.parse(fetchMock.mock.calls[0][1]?.body as string)
}

const file = () => new File(['diff'], 'x.patch', { type: 'text/plain' })

describe('review model choice in API requests', () => {
  afterEach(() => vi.restoreAllMocks())

  it('sends no model fields when no choice is given (server default)', async () => {
    const body = await sentBody(() => createSubmission('patch', file(), 't'))
    expect(body).not.toHaveProperty('llm_provider')
    expect(body).not.toHaveProperty('anthropic_api_key')
  })

  it('sends the provider and the trimmed key for Claude', async () => {
    const body = await sentBody(() =>
      createSubmission('patch', file(), 't', { provider: 'anthropic', anthropicApiKey: '  sk-ant-1 ' }),
    )
    expect(body).toMatchObject({ llm_provider: 'anthropic', anthropic_api_key: 'sk-ant-1' })
    expect(body).not.toHaveProperty('llm_fallback')
  })

  it('never sends a key for Qwen without fallback, or for mock', async () => {
    const qwen = await sentBody(() =>
      createSubmission('patch', file(), 't', { provider: 'ollama', anthropicApiKey: 'sk-ant-1' }),
    )
    expect(qwen).toEqual(expect.objectContaining({ llm_provider: 'ollama' }))
    expect(qwen).not.toHaveProperty('anthropic_api_key')
    vi.restoreAllMocks()

    const mock = await sentBody(() =>
      createSubmission('patch', file(), 't', { provider: 'mock', anthropicApiKey: 'sk-ant-1' }),
    )
    expect(mock).not.toHaveProperty('anthropic_api_key')
  })

  it('sends fallback + key for Qwen with Claude fallback', async () => {
    const body = await sentBody(() =>
      createSubmission('patch', file(), 't', {
        provider: 'ollama',
        fallbackToClaude: true,
        anthropicApiKey: 'sk-ant-1',
      }),
    )
    expect(body).toMatchObject({ llm_provider: 'ollama', llm_fallback: true, anthropic_api_key: 'sk-ant-1' })
  })

  it('includes the choice on pull request submissions', async () => {
    const pull = { id: 1, number: 7, title: 't', html_url: 'https://github.com/o/r/pull/7' }
    const body = await sentBody(() => submitPullRequest('t', pull, { provider: 'mock' }))
    expect(body).toMatchObject({ submission_type: 'pull_request', pr_url: pull.html_url, llm_provider: 'mock' })
  })

  it('getLlmOptions calls the options endpoint with auth', async () => {
    const options = { server_default: 'ollama', providers: {} }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(options))
    await expect(getLlmOptions('jwt')).resolves.toEqual(options)
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/submission\/llm-options$/)
    expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ Authorization: 'Bearer jwt' })
  })
})
