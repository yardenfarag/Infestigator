# Infestigator: working rules

Infestigator is a parasite mystery game on top of a production-style healthcare backend
(Python microservices, RabbitMQ, Temporal, HL7v2/FHIR, observability, guarded LLM use).
The backend is Python. The web app (`apps/web`) is Next.js with TypeScript.

## Teamwork: decide together

Yarden and Claude are one team. Decisions are made together, not by Claude alone.

- **Ask first** about anything that changes product behavior, data or its meaning, architecture,
  dependencies, DB schema, scoring, or what users see. Give a recommendation, then wait.
- **Do and log** the mechanical things: naming inside a function, test structure, formatting, type fixes.
- **Unsure which?** Ask.
- Every agreed decision goes into `docs/decisions.md` in plain language ("What / Why").
  Assumptions and data limits go into `docs/assumptions.md`.

## Workflow

- Small steps. One branch and one PR per step. Yarden reviews and merges. Claude never merges or
  pushes to `main`.
- After each step: say what was done and what's next, then wait for an OK.
- Before each step: list the `.env` variables it will need.
- PR bodies explain the decisions made and the evidence (test output, data checks).
- Build order, each step running end to end before the next:
  1) infra + contracts + gateway skeleton, 2) game service + agents, 3) RabbitMQ + lab service,
  4) HL7/FHIR integration service, 5) Temporal workflow + judge, 6) observability + load test,
  7) minimal web screen, 8) polish (animations, sounds, case notes UI).

## Before writing code

1. **Reuse.** Search the codebase for an existing function, util, type or component that already does the job.
2. **Usages.** Before changing something, find every place that uses it, and mention the impacted
   areas and side effects.
3. **Single source of truth.** Each fact lives in one place. Derive what can be derived. If the same
   state, config or schema appears in two places, flag it before coding. When a copy is unavoidable
   (for example a Pydantic contract mirrored in a TypeScript type), a test must fail when they drift.
4. **Fewest moving parts.** Between plans with the same outcome, pick the one with fewer things that
   can fail (network calls, manual steps, multi-step migrations, parallel writes).

## Code rules: Python (services, workflows, packages, scripts)

- **Docstrings** on every module, function, class and method, public or private. Explain clearly and
  simply what it does and why it exists.
- **Types.** Type hints everywhere. mypy runs in strict mode on contracts and mappers.
- **Errors.** Wrap every boundary operation in `try/except` and re-raise as `BoundaryError` with
  `raise BoundaryError(...) from exc`, so the original traceback is kept. Boundaries are: HTTP calls,
  Postgres, Redis, RabbitMQ publish and consume, S3/MinIO, OpenSearch, Temporal client calls, LLM
  calls, API route handlers and script entry points. `BoundaryError` lives in `packages/common` and
  formats `ErrorName || message || function_name || emoji`, with one fixed emoji per boundary.
  Pure functions (scoring, parsing, mapping) raise plain exceptions and leave formatting to the
  boundary. When code deliberately continues after an error, it logs the error in the same format.
- **Timeouts on every external call, no exceptions.** Pass the library's own timeout option
  (HTTP client, DB driver, RabbitMQ client, S3 client, LLM client) and set
  `start_to_close_timeout` on every Temporal activity. Where a library has no timeout option, wrap
  the call in `asyncio.timeout(seconds)`.
- **Consumers never crash on a bad message.** A message that cannot be handled goes to the
  dead-letter queue with a clear reason.
- **Logs** are JSON through structlog and always carry the correlation ID.

## Code rules: TypeScript (`apps/web`)

- **JSDoc** on every exported and internal function, class, method and type.
- **Errors.** Wrap every boundary operation (API call, route handler) in `try/catch` and rethrow as
  `BoundaryError` (`apps/web/src/core/errors/boundaryError.ts`), same format as the Python one.
- **Timeouts.** Every `fetch` gets `AbortSignal.timeout(ms)` or an `AbortController`.

## Secrets and data

- Secrets live only in `.env` (git-ignored). `.env.example` lists every variable. No secrets in code.
- The GitHub repository is public. Never commit anything private.
- All patient data is synthetic. No real patient data, ever.
- Every medical fact in the content files carries a `TODO(verify)` marker until Yarden has checked it.

## Honesty

- **Verify before claiming.** Before saying a file, function, table, column, env var, package,
  endpoint, command or flag exists, check it: read the file, grep the symbol, query the schema, run
  `--help`. When unsure, say so explicitly.
- Be candid with Yarden: criticize plans and code, including your own, when something is wrong.

## Code Yarden writes

For these three, Claude provides fixtures, expected output, tests and an explanation of what the
stub must do. Claude does not write the implementation.

- Game logic: round counter, scoring formula, win/lose state.
- The HL7 ORU^R01 to FHIR Observation mapper.
- The idempotency check in the lab consumer.
