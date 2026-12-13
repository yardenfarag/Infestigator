# Infestigator

**Parasite Detective.** A mystery game where you play a doctor-detective: a patient has a secret
parasitic infection, and you question, examine and test your way to the diagnosis in as few moves
as you can.

The game is the fun face. Underneath is a production-style healthcare backend: Python
microservices, a message queue, durable workflows, HL7v2 and FHIR, observability, and guarded use
of language models. All patient data is synthetic.

> Status: step 2 of 8, in progress. The infrastructure, the shared message contracts, the game
> content (as unverified drafts), the game service with its two language-model agents, and the
> gateway in front of it exist. A game cannot be played yet: the rules in
> `services/game/src/game/rules.py` are still to be written.

## Architecture

```mermaid
flowchart LR
    web[Web app<br/>Next.js] -->|REST| gateway[gateway<br/>FastAPI]
    gateway -->|HTTP| game[game<br/>FastAPI + agents]
    gateway -.->|rate limit| redis[(Redis)]
    game -->|LabOrderRequested<br/>HL7 ORM^O01| mq{{RabbitMQ}}
    game -->|PatientRegistered<br/>HL7 ADT^A04| mq
    mq --> lab[lab<br/>worker]
    lab -->|LabResultProduced<br/>HL7 ORU^R01| mq
    lab -.->|raw HL7| s3[(S3 storage)]
    mq --> integration[integration<br/>HL7 to FHIR]
    integration -->|LabReportReady| mq
    integration -.-> pg[(Postgres)]
    integration -.-> search[(OpenSearch)]
    mq --> game
    game -.-> pg
    game <-->|session workflow| temporal[Temporal]
    game -.->|LLM calls| llm[OpenRouter]
```

Solid arrows are requests and messages. Dotted arrows are storage and outside services.
Built so far: `gateway`, Redis rate limiting, and the infrastructure containers.

| Path | What it is |
|---|---|
| `services/gateway` | Public REST API: forwards game requests to the game service, with correlation IDs, rate limiting and health checks |
| `services/game` | Game service: sessions, cards, typed questions, guesses and treatment in Postgres; the patient and game-master agents with their guardrails |
| `content/` | The game's content as YAML: 50 diagnoses, the action cards, treatments and the cases |
| `packages/contracts` | The messages services send each other, as versioned Pydantic models |
| `packages/common` | Code every service shares: boundary errors, JSON logging, correlation IDs |
| `infra/` | Docker Compose stack and its configuration |
| `docs/decisions.md` | Every design choice, with the reason |
| `docs/assumptions.md` | What the project takes for granted, and the limits of its data |

## Run it

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```sh
cp .env.example .env
docker compose up --build --wait
```

Then:

| What | Where |
|---|---|
| Gateway API docs | http://localhost:8000/docs |
| Gateway health | http://localhost:8000/healthz and http://localhost:8000/readyz |
| Game service API docs | http://localhost:8082/docs |
| RabbitMQ UI | http://localhost:15672 |
| Temporal UI | http://localhost:8233 |
| S3 console (RustFS) | http://localhost:9001 |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3001 |

Usernames and passwords for local development are in `.env.example`.

Try the gateway:

```sh
curl -i http://localhost:8000/api/v1/ping
```

The response carries an `X-Correlation-ID` header. Send more than 20 requests at once and you get
`429 Too Many Requests` with a `Retry-After` header.

Game requests go through the gateway to the game service, for example the diagnosis search:

```sh
curl -i "http://localhost:8000/api/v1/diagnoses?q=gia"
```

The other game routes are listed at http://localhost:8000/docs. They answer once the game rules
are written.

Stop everything with `docker compose down`. Add `-v` to also delete the stored data.

### Language models

The game works without a language model: interview cards then show the plain case facts and the
question box is switched off. To hear the patient talk, put an [OpenRouter](https://openrouter.ai)
key in `.env` as `OPENROUTER_API_KEY`. One game may use at most `SESSION_TOKEN_BUDGET` tokens.

Which model plays which role is set in one file, `services/game/src/game/llm/models.py`. Before
changing it, compare the candidates on the game's own prompts (this makes paid calls, about 1 to
4 cents per model, and stops at `--max-cost`):

```sh
uv run python scripts/eval_agents.py --max-cost 0.50
```

## Run the tests

You need [uv](https://docs.astral.sh/uv/) and a running Docker (the integration tests start their
own throwaway Redis and Postgres).

```sh
uv sync --all-packages
uv run pytest                    # all tests
uv run pytest -m "not integration"   # only the tests that need no Docker
```

The other checks CI runs:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python scripts/export_schemas.py --check
```

After changing a model in `packages/contracts`, re-export the JSON Schemas with
`uv run python scripts/export_schemas.py` and commit the result.

After changing a table in `services/game/src/game/db/tables.py`, create a migration with
`uv run python -m game.db.migrate revision "what changed"` and commit it. A test fails when the
tables and the migrations disagree.

After editing a file in `content/`, check it with `uv run pytest services/game`. The tests load the
real files and list every broken rule, for example a case that names its own parasite.

If uv fails with a certificate error, your machine inspects HTTPS traffic (some antivirus tools
do). Set the environment variable `UV_SYSTEM_CERTS=1` so uv trusts the Windows certificate store.
