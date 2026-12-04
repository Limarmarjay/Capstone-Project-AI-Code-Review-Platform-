# Automated AI Code Review Platform Using Static Analysis Tooling and LLM Capabilities

> This document explains what the project is and why it exists. For setup and
> run instructions, see the [README](README.md).

## Meet the Team
1. Aaliyah Umoru
2. Moses Uzodinma
3. Ademola Kolawole
4. Jalen Davis

## Problem Statement
Code review is a core part of software engineering, and it is usually built
into version control platforms such as GitHub and Azure DevOps. Done by hand,
it is slow, and it depends on a few experienced reviewers. AI-generated code
makes this harder: it often contains subtle code smells, bugs and security
vulnerabilities.

This platform automates the first pass of code review. It combines static
analysis with an LLM review, so experienced reviewers can work faster and
developers still get feedback when no human reviewer is available. The goal
is to lower the risk of a change breaking production.

## Target Users
| User | How they use the platform |
|---|---|
| Software developers and code authors | Check their own changes before asking for a human review |
| Code reviewers | Get a prioritized list of issues to start from |
| Junior developers | Learn from the explanations and suggested fixes |
| Security engineers | Find vulnerabilities in changed code |
| Those working with AI generated code | Catch errors that could have been contained in the code |

## Scope
**In scope:** Reviewing changes to **Python** (`.py`) files, submitted as a
diff or patch file or as a GitHub pull request.

**Out of scope:**
- Other languages. A diff that touches any non-`.py` file is rejected.
- Automatically applying fixes or committing changes.
- Running or executing the submitted code.

## Architecture
```
 ┌──────────────────┐   ┌───────────────────┐   ┌──────────────────┐   ┌──────────────────┐
 │ #1 Ingestion &   │ → │ #2 Static Analysis│ → │ #3 LLM Review    │ → │ #4 UI & Reporting│
 │ Diff Parsing     │   │ & Security Checks │   │ & Severity       │   │                  │
 └──────────────────┘   └───────────────────┘   └──────────────────┘   └──────────────────┘
  repo_diff_pipeline/    Static_checks_and_      llm_review/            frontend/ + backend/
                         sec_rules/
```

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript, Vite, React Router |
| Backend API | Python 3.11+, Flask, JWT authentication |
| Database | MongoDB |
| Static analysis | Bandit, Ruff, custom regex security rules |
| LLM | Any open-weight model via Ollama (local), or Claude through the Anthropic API using the user's own API key |
| Integrations | GitHub REST API, authenticated with a GitHub personal access token |
| Deployment | Vercel (static frontend and serverless Flask function) |

## Main Features (In Priority Order)
1. **Diff, patch and PR ingestion.** Accept code changes as an uploaded
   `.diff`/`.patch` file or as a GitHub pull request. To review a pull
   request, the user enters a **GitHub personal access token** on the
   dashboard. The platform checks the token with GitHub, lists the user's
   repositories and open pull requests, and collects the changes of the
   selected PR through the GitHub API. The command-line pipeline also accepts
   a Git repository URL or path with base and head references.
2. **Git repository handling.** Clone or fetch a repository into a temporary
   directory, check out the relevant commit or branch, and extract the
   changed files.
3. **Diff parsing.** Convert a raw diff into structured data (files, hunks
   and line numbers) for the later stages.
4. **Input validation and sanitization.** Reject empty, binary, malformed,
   oversized or non-Python submissions before analysis starts.
5. **Secret detection and redaction.** Find credentials in added lines and
   redact them before any code reaches static tools or an LLM.
6. **Static analysis and security checks.** Run Bandit, Ruff and security
   rules against the changed code.
7. **LLM review.** Have an LLM explain issues, find additional problems and
   suggest fixes. If the LLM fails, return the static-analysis results
   instead of failing the review.
8. **Combined findings and severity.** Merge static and LLM findings,
   classify each as Critical, High, Medium or Low, and compute a health score
   from 0 to 100.
9. **Reporting dashboard.** Show the summary, inline comments and findings,
   save each review to the user's history, and let the user download a
   report of the review.
10. **Accounts and GitHub connection.** Sign up and log in, and connect
    GitHub by entering a personal access token. The token is encrypted
    before it is stored and is used only to read repositories and pull
    requests.

## Functional Requirements (Completed)
| # | Requirement |
|---|---|
| FR1 | Accept a `.diff`/`.patch` upload and parse it into changed files with line-level detail |
| FR2 | Connect to GitHub with a user-supplied personal access token, list the user's repositories and pull requests, and retrieve the changed `.py` files of a selected PR |
| FR3 | Reject submissions over the size limits (5 MB of raw diff, 500 files, 5,000 changed lines) with a clear error |
| FR4 | Reject malformed, binary or non-diff input with a descriptive validation error |
| FR5 | Reject any diff that touches a non-Python file |
| FR6 | Output parsed diff data as structured JSON (file paths, hunks, line numbers) for the analysis and LLM stages |
| FR7 | Detect and redact secrets, and skip the LLM if redaction is not confirmed |
| FR8 | Produce combined findings with severity, suggested fixes, a summary and a score |
| FR9 | Save reviews per user and show them on the dashboard |
| FR10 | Let the user download a report of each review (`.txt` file) |
| FR11 | Let the user choose the review model for each review, and paste their own Anthropic API key to use Claude. The key is sent only with that review and is never stored |

## Non-Functional Requirements (Completed)
| # | Requirement | How it is addressed |
|---|---|---|
| NFR1 | **Performance:** diff parsing finishes within 5 seconds for up to 5,000 changed lines | The 5,000-line limit is enforced. *Timing benchmark to be confirmed.* |
| NFR2 | **Security:** submitted code is never executed | Code is only parsed and statically analyzed. Analysis tools run in a separate process with a 20-second timeout and a 512 MB memory cap, and repositories are cloned into temporary directories. |
| NFR3 | **Privacy:** secrets never reach an external model | Redaction runs before any LLM call, and the LLM step is skipped if redaction is not confirmed. |
| NFR4 | **Reliability:** an LLM failure never fails a review | The review falls back to static analysis on a timeout or invalid response. A time budget limits how long one review can spend on LLM calls. |
| NFR5 | **Concurrency:** handle at least 20 concurrent submissions without data loss | *Goal; load testing not yet done.* |

## Design Decisions
- **Graceful fallback.** A failed LLM call doesn't fail the review.
  `llm_status` reports `success`, `timeout`, `invalid_response` or `skipped`,
  and static findings are always returned.
- **Security.** Passwords are stored as hashes, user sessions use JWT
  authentication, and GitHub tokens are encrypted at rest. Secrets are
  redacted before an LLM sees any code, and `.env` is gitignored.

## Milestones
| # | Milestone |
|---|---|
| 1 | Input interface (file upload, GitHub PR selection using a personal access token, and a field where the user can paste their LLM API key) |
| 2 | Unified diff parser (file, hunk and line-level extraction) |
| 3 | GitHub PR fetching and Git clone/fetch with personal access token support for repositories |
| 4 | Validation and sanitization (size limits, format checks, Python-only scope) |
| 5 | JSON hand-off contracts between stages ([llm_review/schemas/](llm_review/schemas/)) |
| 6 | Static analysis, security rules and secret redaction |
| 7 | LLM review, severity assignment and scoring |
| 8 | Dashboard, user authentication and GitHub connection |
| 9 | Evaluation set and model baselines |
| 10 | Vercel deployment |
| 11 | Load testing (NFR5) and parsing benchmark (NFR1) |

## Known Limitations
The current project has several limitations due to its MVP scope:

1. **Python only.** The review system currently focuses only on Python code.
   A pull request or uploaded diff that contains files in any other
   programming language is rejected.
2. **Static review only.** The system performs static review and never
   executes submitted programs. Issues that can only be identified at
   runtime may therefore go undetected.
3. **LLM accuracy.** LLM-generated findings may not always be completely
   accurate. For this reason, the platform is intended to support, not
   replace, human code review.
4. **Limited context.** The quality of the analysis may depend on how much
   surrounding code is included in the submitted diff.
5. **GitHub authentication.** GitHub connectivity currently relies on
   user-provided personal access tokens. Although stored tokens are
   encrypted, a production-grade deployment could benefit from a more
   comprehensive approach to authentication and authorization.
6. **Size limits.** Large submissions are rejected: diffs over 5 MB, more
   than 500 files, or more than 5,000 changed lines in total.
7. **Local models on the hosted application.** The hosted web application
   can't reach an Ollama model running on a user's own computer. Users can
   choose Claude there, or run the project locally to use Ollama.
8. **Excluded tests.** Some older tests in `llm_review/tests/` are excluded
   from the test run (in [pytest.ini](pytest.ini) and
   [pyproject.toml](pyproject.toml)) because their imports point to modules
   that were renamed or removed.
