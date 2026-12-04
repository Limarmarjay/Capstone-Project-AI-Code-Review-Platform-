import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthProvider } from '../AuthContext'
import { ThemeProvider } from '../ThemeContext'
import * as api from '../api'
import type { LlmOptions, Submission } from '../api'
import Dashboard from './Dashboard'

vi.mock('../api')

function options(ollamaUp: boolean): LlmOptions {
  return {
    server_default: 'ollama',
    providers: {
      ollama: { available: ollamaUp, requires_key: false },
      anthropic: { available: true, requires_key: true },
      mock: { available: true, requires_key: false },
    },
  }
}

const result: Submission = {
  _id: 's1',
  submission_type: 'patch',
  filename: 'x.patch',
  content: 'diff',
  status: 'parsed',
  llm_provider: 'ollama',
  llm_fallback_used: true,
  review: {
    submission_id: 's1',
    review_status: 'completed',
    llm_status: 'success',
    overall_score: 90,
    summary: 'Summary.',
    findings: [],
  },
}

function renderDashboard(ollamaUp: boolean) {
  vi.mocked(api.getLlmOptions).mockResolvedValue(options(ollamaUp))
  localStorage.setItem('token', 'test-token')
  localStorage.setItem('user', JSON.stringify({ id: '1', username: 'alice' }))
  return render(
    <ThemeProvider>
      <AuthProvider>
        <Dashboard />
      </AuthProvider>
    </ThemeProvider>,
  )
}

const uploadButton = () => screen.getByRole('button', { name: /Upload Patch File/ })

describe('Dashboard review model picker', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.resetAllMocks()
  })

  it('defaults to Qwen with no key field when this server can reach Ollama', async () => {
    renderDashboard(true)
    const select = await screen.findByLabelText('Review model')
    expect(select).toHaveValue('ollama')
    expect(screen.queryByLabelText('Anthropic API key')).not.toBeInTheDocument()
    expect(uploadButton()).toBeEnabled()
  })

  it('defaults to Claude and blocks uploads until a key is entered when Ollama is unreachable', async () => {
    renderDashboard(false)
    const select = await screen.findByLabelText('Review model')
    expect(select).toHaveValue('anthropic')
    expect(screen.getByText(/not reachable from this server/)).toBeInTheDocument()
    expect(uploadButton()).toBeDisabled()
    expect(screen.getByText('Enter your Anthropic API key to use Claude.')).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-1')
    expect(uploadButton()).toBeEnabled()
  })

  it('sends the chosen model and key with the upload, and shows which model ran', async () => {
    vi.mocked(api.createSubmission).mockResolvedValue(result)
    renderDashboard(false)
    const user = userEvent.setup()

    await user.selectOptions(await screen.findByLabelText('Review model'), 'ollama')
    expect(screen.getByText(/only include static findings/)).toBeInTheDocument()
    await user.click(screen.getByLabelText('Fall back to Claude if Qwen is unreachable'))
    await user.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-1')

    const input = uploadButton().parentElement!.querySelector('input[type="file"]') as HTMLInputElement
    await user.upload(input, new File(['diff'], 'x.patch', { type: 'text/plain' }))

    await waitFor(() =>
      expect(api.createSubmission).toHaveBeenCalledWith('patch', expect.any(File), 'test-token', {
        provider: 'ollama',
        fallbackToClaude: true,
        anthropicApiKey: 'sk-ant-1',
      }),
    )
    expect(await screen.findByText(/Reviewed with Qwen2.5-Coder \(Ollama\)/)).toBeInTheDocument()
    expect(screen.getByText(/Qwen was unreachable, so Claude was used/)).toBeInTheDocument()
  })

  it('falls back to Claude as the default if the options request fails', async () => {
    vi.mocked(api.getLlmOptions).mockRejectedValue(new Error('down'))
    localStorage.setItem('token', 'test-token')
    localStorage.setItem('user', JSON.stringify({ id: '1', username: 'alice' }))
    render(
      <ThemeProvider>
        <AuthProvider>
          <Dashboard />
        </AuthProvider>
      </ThemeProvider>,
    )
    expect(await screen.findByLabelText('Review model')).toHaveValue('anthropic')
  })
})
