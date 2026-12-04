# AI Code Review Platform

## 1. Project Description

The AI Code Review Platform is a code review assistant for **Python** code
changes. A user creates an account or signs in to an existing one, then
submits a diff, a patch file or a GitHub pull request. The platform returns
a review that combines **static and security analysis** with an **LLM
review**. Each finding has a severity level, a suggested fix and an inline
location, and the review also includes an overall health score and
suggestions for improvement. The results appear on the platform's dashboard,
where the user can also download a report of the review.

## 2. Installing and Running the Project

You can use the platform in two ways:

- **[Option A: Use the hosted web application](#option-a-use-the-hosted-web-application).**
  No installation is needed in this case.
- **[Option B: Run the project locally](#option-b-run-the-project-locally).**
  This sets up the backend, frontend and database on your own machine.

### Option A: Use the hosted web application

The platform is hosted at **<https://capstone-project-ai-code-review-pla.vercel.app/>**.

1. Open the link in a web browser.
2. **Create an account** on the sign-up page, or **sign in** if you already
   have one.
3. **Choose a review model.** To use Claude, select **Claude (your API key)**
   in the **Review model** menu and paste your Anthropic API key. The key is
   sent only with your reviews and is never saved. See
   [step 3 of Option B](#3-set-up-the-llm-client) for how to get a key.
4. On the dashboard, choose how to submit your code changes:
   - **Upload Patch:** upload a `.patch` file.
   - **Upload Git Diff:** upload a `.diff` file.
   - **Connect GitHub:** review a pull request from one of your
     repositories. Copy and paste a GitHub personal access token that can
     access the repository containing the code changes you want reviewed.
5. Wait for the review to finish. The findings, severity levels, suggested
   fixes and health score appear on the dashboard, where you can also
   download a report.

Note: Only changes to Python (`.py`) files can be reviewed. A submission is
rejected if it touches any other file type, or if it is larger than the size
limits: a diff over **5 MB**, more than **500 files**, or more than **5,000
changed lines** in total.

### Option B: Run the project locally

#### 1. Clone the repository and install the Python dependencies

```bash
git clone <repo-url>
cd Capstone-Project-AI-Code-Review-Platform-
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r backend/requirements-dev.txt  # runtime + test dependencies
```

#### 2. Set up the MongoDB database

The backend stores user accounts, submissions and reviews in MongoDB, so you
need to set up your own MongoDB database before running the project. Choose
one of these two options:

- **Install MongoDB on your computer.** Follow the
  [official installation guide](https://www.mongodb.com/docs/manual/administration/install-community/)
  for your operating system. On macOS with Homebrew:
  ```bash
  brew tap mongodb/brew
  brew install mongodb-community
  brew services start mongodb-community
  ```
  Your connection string is `mongodb://localhost:27017`.
- **Or use a free cloud database (MongoDB Atlas).**
  1. Create a free cluster at [mongodb.com/atlas](https://www.mongodb.com/atlas).
  2. Under **Database Access**, add a database user with a password.
  3. Under **Network Access**, allow your IP address.
  4. Click **Connect → Drivers** and copy the connection string. It looks
     like `mongodb+srv://<user>:<password>@<cluster>.mongodb.net/`.

The database (`Capstone_Proj_Database` by default) and its collections are
created automatically the first time the app saves data.

#### 3. Set up the LLM client

You need an LLM to explain the issues found in your code and generate
suggested fixes. You choose the model for each review in the **Review model**
menu on the dashboard. There are two suggested options:

- **Claude: paste your API key on the dashboard.** If you want to use Claude,
  you don't need to set anything up here. Select **Claude (your API key)** in
  the **Review model** menu and paste your Anthropic API key into the field
  that appears.
- **A local open-weight LLM: set up Ollama yourself.** If you want to use an
  open-weight model on your own computer, you need to install and run
  [Ollama](https://ollama.com/download) yourself. Then download a model and
  start Ollama:
  ```bash
  ollama pull <model-name>:<size>            # e.g. ollama pull qwen2.5-coder:7b
  ollama serve                               # http://localhost:11434
  ```
  Then, in [llm_review/client.py](llm_review/client.py#L249), update the
  model in `OllamaLLMClient` from `qwen2.5-coder:7b` to your open-weight
  model of choice.
  On the dashboard, select the Ollama option in the **Review model** menu.

#### 4. Create the `.env` file

First, create a file named `.env` in the project's root folder:

```bash
touch .env
```

Then open `.env` and add the following values:

- `JWT_SECRET`. Generate one with:
  ```bash
  python -c "import secrets; print(secrets.token_hex(32))"
  ```
  Copy the output into the `.env` file.
- `ENCRYPTION_KEY`, which the backend needs to start. Generate one with:
  ```bash
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```
  Copy the output into the `.env` file.
- `MONGO_URI`, the connection string from step 2.
- `LLM_CLIENT`, set to `ollama` if you set up Ollama in step 3. This is the
  default LLM client the backend uses when a review doesn't specify one. You
  don't need an Anthropic key here, because Claude users paste theirs on
  the dashboard.

To review GitHub pull requests, each user needs to paste a **GitHub personal
access token** that can access the repository they want reviewed.

#### 5. Start the backend (Flask API)

In a terminal, with the virtual environment from step 1 still active and
MongoDB running, run:
## Choosing the model per review

The Dashboard has a **Review model** picker, sent with each review:

| Choice | Needs | Notes |
|---|---|---|
| Qwen2.5-Coder (Ollama) | Ollama reachable from the backend | Default when `GET /api/submission/llm-options` reports it available |
| Claude | The user's own Anthropic API key | Pasted in the Dashboard, sent with that review only, never stored or logged. The server's `ANTHROPIC_API_KEY` is never used for a user-picked review |
| Mock | Nothing | Offline demo output |

With Qwen selected, **Fall back to Claude if Qwen is unreachable** wraps it in
`FallbackLLMClient`: if Ollama can't be reached (or the model isn't pulled),
that review is answered by Claude with the user's key, and the result says so
(`llm_fallback_used`). Requests without `llm_provider` behave exactly as before
(`$LLM_CLIENT`).

The backend reaches Ollama at `$OLLAMA_HOST` (default `http://localhost:11434`).
Only point it at a private network the backend is already on. See below for
why port 11434 must never be exposed publicly.

### Qwen on the deployed site (Vercel)

Vercel can't reach Ollama on the Mac, so the backend instead calls the
authenticated `llm_review/api.py` (below) through a public HTTPS tunnel to
**port 5100 only**:

1. On the Mac: `ollama serve`, then `python -m llm_review.api` (leave
   `LLM_API_HOST=127.0.0.1`; the tunnel connects locally).
2. Expose port 5100: `tailscale funnel 5100` (or `ngrok http 5100`). Note the
   `https://…` URL.
3. In Vercel's environment variables: `REMOTE_LLM_API_URL=<that URL>`,
   `REMOTE_LLM_API_KEY=<the Mac's LLM_API_KEY>`, `REMOTE_LLM_TIMEOUT_SECONDS=45`,
   `LLM_REVIEW_BUDGET_SECONDS=45`. Redeploy.

The backend then asks `GET /api/llm/health` whether Qwen is ready, and the
Dashboard offers Qwen only while the Mac is awake with both processes
running. When it isn't, users pick Claude, or use "Fall back to Claude".
Limits come from the API: 20,000 characters per file prompt and 10 calls a
minute (one call per file). Large diffs are better reviewed with Claude.

## External access to the local model

`llm_review/api.py` is a **standalone Flask app**, separate from
`backend/app` entirely, exposing the locally-running Ollama model
(`qwen2.5-coder:7b` by default) to other projects as a plain prompt-in,
text-out API. It does not run the review pipeline or send any review
prompt -- it's a thin passthrough for free-text generation. (The
code-review backend's `RemoteLLMClient` also uses it, sending
`"format": "review_findings"` to get findings JSON; callers that omit
`format` get plain text as before. `GET /api/llm/health` reports whether the
model is ready.)

```bash
python backend/run.py     # http://127.0.0.1:5002/api
```

#### 6. Start the frontend (React + Vite)

In a second terminal:

```bash
cd frontend
npm install
npm run dev               # http://localhost:5173
```

Open http://localhost:5173, create an account, and submit your changes as
described earlier in Option A.

#### 7. Run the tests (unit and integration)

The project includes two kinds of automated tests that check that the code
works correctly:

- **Unit tests** check one small piece of code on its own, such as a single
  function. Most tests are unit tests:
  - [repo_diff_pipeline/tests/](repo_diff_pipeline/tests/): diff parsing,
    input validation, secret scanning and the command-line tool.
  - [llm_review/tests/](llm_review/tests/): prompt building, severity rules,
    fallback behavior and the LLM clients.
  - [Static_checks_and_sec_rules/tests/](Static_checks_and_sec_rules/tests/):
    the Bandit scanner and the analysis input.
  - [backend/tests/](backend/tests/): login tokens, encryption and the
    individual API routes.
  - The `*.test.ts` and `*.test.tsx` files in [frontend/src/](frontend/src/):
    the dashboard's components and API calls.
- **Integration tests** check that the pieces work together from start to
  finish:
  - [backend/tests/test_integration_flow.py](backend/tests/test_integration_flow.py)
    sends a diff through the whole system: API routes, login check, diff
    parsing, Bandit, the LLM review and saving to MongoDB. Only the LLM and
    GitHub are simulated.
  - [eval/tests/test_fixtures_integration.py](eval/tests/test_fixtures_integration.py)
    runs every evaluation case through the full review pipeline: redaction,
    LLM review, combining findings, severity and score.

**Before running the tests,** make sure MongoDB is running (see step 2). The
backend tests use a real database, but they store their data in a separate
test database (`Capstone_Proj_Database_test`) and clear it after each test,
so your real data is never touched. You don't need Ollama or an API key,
because the tests use a simulated (mock) LLM.

With the virtual environment from step 1 active, run:

```bash
python -m pytest                             # all Python tests (unit + integration)
python -m pytest backend/tests               # backend tests only
cd frontend && npm test                      # frontend tests (Vitest)
```

Each command prints a summary at the end showing how many tests passed and
how many failed. If a test fails, the output shows which test failed and why.

### Connecting GitHub with a personal access token

This works the same on the hosted application and on a local run. The
platform uses your **GitHub personal access token** to connect to your
repository and retrieve the code changes to review.

1. **Sign in** to the platform (the hosted link, or http://localhost:5173
   when running locally).
2. **Open the "Connect GitHub" tab** on the dashboard.
3. **Paste your token** into the **GitHub Personal Access Token** field and
   click **Connect GitHub**. The backend checks the token with GitHub, then
   encrypts it and saves it to your account. If GitHub rejects it, you see
   *"That token could not be verified with GitHub."*
4. **Pick a repository** from the **Repository** list, which shows the
   repositories your token can access.
5. **Pick a pull request** from the **Pull Request** list.
6. **Click "Submit for Review".** The platform fetches the PR's changes and
   runs the review. The results appear on the dashboard.

To switch accounts or replace an expired token, click **Use a different
token** and repeat step 3. Your token stays saved, so you only need to
connect once.

## 3. Required Software, Libraries, and Dependencies

### Software

| Software | Version | Purpose |
|---|---|---|
| Python | 3.11 or later | Backend, analysis pipeline, LLM review |
| Node.js and npm | Node 20 or later recommended | Frontend build and dev server |
| MongoDB | Local install or Atlas | Users, submissions and review results |
| Ollama with any open-weight model | Latest | Running a local LLM on your own computer |
| Git | Any | Cloning, and repository diffs in `repo_diff_pipeline` |

### Python libraries ([backend/requirements.txt](backend/requirements.txt), mirrored in [pyproject.toml](pyproject.toml))

| Library | Purpose |
|---|---|
| Flask 3.1, flask-cors | REST API |
| pymongo | MongoDB access |
| PyJWT | Authentication tokens |
| cryptography | Encrypting stored GitHub tokens (Fernet) |
| requests | GitHub REST API calls |
| unidiff | Parsing unified diffs |
| bandit | Static security analysis of Python code |
| ruff | Linting of Python code (code quality and style issues). Ruff is only used by the command-line pipeline |
| re (regular expressions, built into Python) | Detecting and redacting secrets, and the custom security rules that scan the changed lines |
| anthropic | Anthropic LLM client |
| python-dotenv | Loading `.env` |
| pytest, pytest-cov | Tests ([backend/requirements-dev.txt](backend/requirements-dev.txt)) |

### Frontend libraries ([frontend/package.json](frontend/package.json))

- **Runtime:** React 19, React DOM and React Router 7.
- **Tooling:** Vite, TypeScript, Vitest, Testing Library and jsdom.

### External services (optional)

- **Anthropic API key**, needed to use Claude. Each user pastes their own key
  on the dashboard.
- **GitHub personal access token**, needed to connect your repositories and
  review pull requests. See [Connecting GitHub with a personal access token](#connecting-github-with-a-personal-access-token)
  for how to connect it.

## 4. Implementation Details

### Architecture

| Component | Folder | Role |
|---|---|---|
| Frontend | [frontend/](frontend/) | React SPA with login and signup, a protected dashboard, code and PR submission, results view and a light/dark theme |
| Backend API | [backend/app/](backend/app/) | Flask app: `/api/auth`, `/api/submission`, `/api/github`, `/api/health` and generic collection routes. Stores data in MongoDB |
| Diff ingestion and pipeline | [repo_diff_pipeline/](repo_diff_pipeline/) | Ingests PRs, patches and git diffs, validates them, parses diffs, scans for secrets and builds reports. See [repo_diff_pipeline/README.md](repo_diff_pipeline/README.md) |
| Static analysis | [Static_checks_and_sec_rules/](Static_checks_and_sec_rules/) | Runs the Bandit scanner and secret redaction, and builds the analysis input for the LLM stage |
| LLM review | [llm_review/](llm_review/) | Prompts the LLM, merges its findings with static findings, assigns severity and computes the score. See [LLM_README.md](LLM_README.md) |
| Evaluation | [eval/](eval/) | Held-out test cases and baseline scores for comparing LLM clients. See [eval/README.md](eval/README.md) |
| Serverless entry point | [api/index.py](api/index.py) | Exposes the Flask app on Vercel |

### How a review is produced

1. **Ingestion.** The diff comes from an uploaded `.diff`/`.patch` file or a
   GitHub PR. For a PR, the backend uses the GitHub personal access token the
   user entered on the dashboard, which is encrypted with Fernet.
2. **Validation.** Before analysis starts, the submission is checked, and it
   is rejected with an error message if:
   - it changes any file that isn't a Python (`.py`) file;
   - the diff is larger than **5 MB**;
   - it changes more than **500 files**;
   - it changes more than **5,000 lines** in total, or more than
     **20,000 lines** in a single file;
   - it is empty, binary, or not a valid diff.
3. **Secret redaction.** Secrets are redacted before any code reaches an
   LLM. If redaction is not confirmed, the LLM step is skipped entirely.
4. **Static analysis.** Bandit and regex security rules produce findings.
5. **LLM review.** The model explains issues, finds additional problems and
   suggests fixes, returned as strict JSON.
6. **Combine and score.** Static and LLM findings are merged and labeled
   `static`, `llm` or `combined`. Each finding gets a severity: Critical,
   High, Medium or Low. A finding moves up one level when both sources
   report it. The review gets a health score from 0 to 100 and a summary.
7. **Persistence and display.** Results are saved to MongoDB and shown on
   the dashboard.
