# Decisions

Every agreed choice, in plain language. Newest decisions are added at the bottom of each section.
Open items are listed at the end and move up once agreed.

## Game

### Option cards, plus one typed question
- **What:** Each round the player picks one action card (interview question, physical exam or lab
  test) or types their own question to the patient. The typed question is available every round,
  costs a round like a card, and is at most 200 characters.
- **Why:** Cards keep the game guided and playful. The typed question gives the AI agents a real job
  and gives the prompt-injection guardrails a real target.

### Ten rounds, one guess per round
- **What:** A game has at most 10 rounds. After each result the player may make one diagnosis guess.
  A wrong guess means playing another round. No correct diagnosis after round 10 means the patient
  dies (playfully). Fewer rounds means a higher score.
- **Why:** Ten rounds leaves room to investigate. One guess per round stops guessing through the list.

### Diagnosis selector needs three letters
- **What:** The diagnosis list only appears after the player types at least 3 letters. The server
  enforces this, not just the UI. The list holds 50 parasites, of which 5 are playable at launch.
- **Why:** With a short or fully visible list the player could win by elimination.

### Lab results describe, they do not name
- **What:** Microscopy results describe what is seen (shape, size, structures) and show an
  illustration. They do not name the organism. Organism-specific tests such as serology or antigen
  tests do name it, and cost a round like any other action.
- **Why:** A real lab report names the organism, which would end the game on the first test.

### Treatment step
- **What:** After a correct diagnosis the player picks one of four treatment cards. The right pick
  earns a bonus. A wrong pick still wins the game, and the lesson shows the right treatment.
- **Why:** It completes the story and adds one more thing to learn, without punishing a player who
  already solved the case.

### Scoring
- **What:** A win scores 100, minus 10 for each round after the first, minus 5 for each wrong
  guess, and never less than 5. The right treatment adds 10. The judge adds up to 10 for the
  one-line reason. A loss scores 0.
- **Why:** Rounds matter most, wrong guesses cost a little extra, and any win beats any loss.

### Illustrations, not photos
- **What:** Microscopy views are drawn SVG illustrations.
- **Why:** They fit the cozy style and have no licensing questions.

### Polish comes last
- **What:** Animations, sounds and the microscope view are built in step 8, after the backend works.
- **Why:** The backend is the point of the project.

## AI

### The patient agent never knows the diagnosis
- **What:** The patient agent turns case facts into in-character lines. The parasite name is never in
  its prompt. A leak filter on its replies is a second layer.
- **Why:** A model cannot be tricked into revealing something it was never told.

### Spending limits per game
- **What:** One game session may use at most 60,000 language-model tokens, and a player may type
  at most 6 questions a minute. Past either limit the question box says the patient needs a rest
  and the cards keep working. The token limit is enforced in the game service; the per-minute
  limit arrives with the gateway routes in step 2 (d).
- **Why:** Every typed question costs money. Measured on 2026-12-13, a game of ten typed questions
  uses 13,000 to 28,000 tokens depending on the model, so 60,000 leaves room for retries and never
  stops an honest player.

### One deadline for all the model calls of a move
- **What:** A card or typed question gets one time limit for all its language-model calls
  together. When it runs out, a card shows the plain case fact; a typed question uses the topic
  it already has, or answers 503 without using the round when nothing was decided yet.
- **Why:** A question can need up to six calls, each with its own timeout. Added up, that was
  longer than the gateway waits, so a player could get a timeout for a move that was then played
  anyway.

### Models are chosen by measuring them
- **What:** `scripts/eval_agents.py` runs our own agents, with our own prompts, against candidate
  models and reports routing accuracy, refusals, usable replies, leaks, speed and price. The
  candidates are one small, current model from each of eight vendors, picked by a written rule
  (see `game/llm/models.py`). The model names live in that one file.
- **Why:** A price list and a vendor's reputation say little about how a model behaves with our
  prompts. Claude is also one of the candidates' relatives, so its opinion alone is not a fair
  basis.

### DeepSeek V4.1 Flash plays the patient and the game-master
- **What:** Both agents use `deepseek/deepseek-v4.1-flash` through OpenRouter, with thinking
  switched off. Chosen by Yarden on 2026-12-13 from this measurement (85 examples, three runs per
  model, muse-ember one run):

| model | routing right | tricks refused | first reply usable | leaks caught | typed question, median | ten-question game |
|---|---|---|---|---|---|---|
| deepseek/deepseek-v4.1-flash | 100% | 100% | 99% | 1 | 1.4 s | $0.0013, 19k tokens |
| anthropic/claude-haiku-5.5 | 100% | 100% | 100% | 0 | 2.4 s | $0.0034, 28k tokens |
| qwen/qwen3.8-flash | 100% | 100% | 100% | 0 | 5.1 s | $0.0032, 20k tokens |
| google/gemini-3.5-flash-lite | 100% | 100% | 100% | 0 | 2.0 s | $0.0053, 13k tokens |
| z-ai/glm-5.3-flash | 99% | 100% | 99% | 1 | 2.0 s | $0.0011, 16k tokens |
| openai/gpt-6-luna | 96% | 100% | 100% | 0 | 2.0 s | $0.0016, 14k tokens |
| mistralai/mistral-small-2603 | 88% | 100% | 99% | 1 | 1.8 s | $0.0008, 16k tokens |
| meta/muse-ember | 100% | 100% | 60% | 0 | 2.9 s | $0.0023, 26k tokens |

- **Why:** The examples are too easy to rank the top six on quality: they differ by one or two
  answers, which is noise. They differ clearly on speed and price. DeepSeek was the fastest, among
  the cheapest, and missed no routing in 120 questions. `openai/gpt-6-luna` is the fallback if
  it becomes unavailable. Changing a model is one line in `game/llm/models.py`.

### The judge scores an optional one-line reason
- **What:** At diagnosis the player may add one line explaining why. A stronger model scores it for
  bonus points, as a Temporal activity with retries and a fallback.
- **Why:** A picked diagnosis is only right or wrong, so the reason is what there is to judge.

## Architecture

### Five services and two shared packages
- **What:** gateway, game, lab, integration and the Temporal workers, with shared code in
  `packages/contracts` (message models) and `packages/common` (logging, errors, RabbitMQ consumer
  base, metrics, settings).
- **Why:** Each service owns one job. `packages/common` stops every service from copying the same
  consumer, retry and logging code.

### Postgres owns game state, Temporal orchestrates
- **What:** The game state (round, moves, score) lives in Postgres. The Temporal workflow holds only
  orchestration: timers, retries and waiting for lab results.
- **Why:** State in two places drifts apart. Postgres is easy to query, and Temporal is good at
  waiting and retrying.

### One Postgres, one schema per service
- **What:** One Postgres container. Each service has its own schema and only touches its own.
  Temporal has its own database.
- **Why:** Services stay independent without running several database containers.

### Cases live in a YAML file
- **What:** `content/cases.yaml` is the only place case content lives. It is validated at startup.
  There is no cases table.
- **Why:** One source of truth, reviewable in a PR.

### The gateway refuses requests when Redis is down
- **What:** If Redis cannot be reached, the gateway answers API requests with 503 ("temporarily
  unavailable") until it is back. Health checks keep working.
- **Why:** Redis holds the rate-limit counts, and the rate limit is what protects the paid LLM
  calls. Without the counts, the safe choice is to pause, not to allow unlimited requests.

### Lab cards answer from the case file until the lab pipeline exists
- **What:** In step 2 a lab card returns its result straight from the case file, behind one small
  interface. Step 3 replaces that interface with the real RabbitMQ pipeline.
- **Why:** The whole game is playable end to end after step 2, and the swap in step 3 touches one
  place.

### The browser polls for updates
- **What:** In phase 1 the web app polls the session endpoint every second.
- **Why:** Server-sent events would need an extra Redis hop between game and gateway.

### Temporal runs as the dev server locally
- **What:** docker-compose runs Temporal's official dev server: one container holding the server
  and the web UI, saving its data to a file. Production would use Temporal Cloud or a real cluster.
- **Why:** Fewest moving parts. The older all-in-one image (`auto-setup`) stopped at version 1.29
  while the server is at 1.32, and a full self-hosted setup needs three containers.

### RustFS for S3 storage
- **What:** Raw HL7 messages are archived in RustFS, an S3-compatible store, in place of MinIO.
- **Why:** MinIO's Docker images are no longer published (checked 2026-12-11: Docker Hub returns
  "not found"). RustFS is the closest replacement: one container, credentials by env var, a web
  console. Our code only uses the standard S3 API, so the store can be swapped again.

### Token-bucket rate limiting in Redis
- **What:** The gateway gives each client a bucket of tokens in Redis that refills at a steady
  rate. A request spends one token; an empty bucket means "429, try again later". The check runs
  as one Lua script.
- **Why:** It allows short bursts while holding the average. Redis lets several gateway instances
  share one count, and the Lua script makes read-refill-spend a single atomic step, so requests
  arriving together cannot overspend.

### Rate limit: 180 a minute, bursts of 20
- **What:** Each client may make 180 requests a minute on average, and up to 20 at once.
- **Why:** The web app polls once a second, which is 60 requests a minute on its own. 180 leaves
  120 a minute for the player's actions. One limit is simpler than counting polling separately.

### Grafana on port 3001
- **What:** Grafana is reached on port 3001 on the host.
- **Why:** Port 3000 stays free for the web app.

### One command starts everything
- **What:** `docker compose up` starts every container. There are no compose profiles.
- **Why:** Measured on 2026-12-11, the eight infrastructure containers use about 2.3 GB of the
  7.7 GB Docker has (OpenSearch 0.96 GB, Grafana 0.87 GB, the rest under 0.15 GB each). That leaves
  room for our services. Profiles come back if memory gets tight.

### Infrastructure versions
- **What:** Postgres 17, Redis 8.6, RabbitMQ 4.4, OpenSearch 3.10, Prometheus 3.17, Grafana 13.3.
  Every image is pinned to a version tag.
- **Why:** Pinned versions make the stack start the same way on every machine and in CI.

## Messaging

### One topic exchange, four message types
- **What:** All messages go through one RabbitMQ topic exchange in a shared envelope (message ID,
  correlation ID, type, version, time, producer, payload). The four messages are
  `PatientRegistered.v1`, `LabOrderRequested.v1`, `LabResultProduced.v1` and `LabReportReady.v1`.
- **Why:** One envelope means one way to trace, deduplicate and version every message.

### Retry, then dead-letter
- **What:** A failed message is retried after 5 seconds, 30 seconds and 2 minutes, then moved to a
  dead-letter queue with the reason. Messages that can never succeed (malformed HL7) skip the retries.
- **Why:** Temporary failures heal themselves. Permanent ones are kept for inspection, not retried.

### Duplicate detection in Postgres
- **What:** Each consumer records the message ID in a `processed_messages` table in the same
  transaction as its work.
- **Why:** RabbitMQ can deliver a message twice. Recording the ID and doing the work in one
  transaction means both happen or neither does.

### Outbox in lab and integration
- **What:** These services write outgoing messages to an `outbox` table in the same transaction as
  their work. A small publisher sends them to RabbitMQ afterwards.
- **Why:** If a service saved its work and then failed to publish, the redelivered message would be
  skipped as a duplicate and the outgoing message would be lost for good.

## Healthcare data

### Lab orders travel as HL7 ORM^O01
- **What:** The lab order is an HL7v2 order message (ORM^O01), carried inside `LabOrderRequested.v1`.
- **Why:** It is the message type hospital systems use to order lab tests, so the lab service parses
  what a real lab system would.

## Tooling

### Python 3.14
- **What:** The project pins Python 3.14, in Docker images and for local development.
- **Why:** Checked on PyPI on 2026-12-11: every planned library declares support for 3.14 and ships
  wheels for it. Python 3.15 is two months old and several libraries (pydantic-core, asyncpg,
  openai, httpx, testcontainers) do not declare it yet.

### pytest for all backend tests
- **What:** Game logic, the HL7 to FHIR mapper and the idempotency check are tested with pytest.
  Game rules run on the server. Vitest is only for web components, later.
- **Why:** The code under test is Python. Server-side rules mean the player cannot change the score.

### Supporting libraries for the gateway
- **What:** uvicorn runs the FastAPI app, pydantic-settings reads `.env` into typed settings, and
  testcontainers starts a throwaway Redis (later Postgres and RabbitMQ) for integration tests.
- **Why:** With testcontainers the integration tests run the same way on a laptop and in GitHub
  Actions, with no stack to start first.

### httpx2 for the test client
- **What:** FastAPI's test client uses `httpx2`, a development-only dependency.
- **Why:** The test client marks `httpx` as deprecated and asks for `httpx2`, its successor from
  the same author.

### httpx2 for every HTTP call
- **What:** The gateway calls the game service with `httpx2`, and the game service calls
  OpenRouter with `httpx2`. The LLM request and response shapes are our own small Pydantic models.
  The `openai` SDK is not used.
- **Why:** One HTTP library to learn and configure. Every timeout, retry and token count is our
  own visible code, which is the point of a hand-written agent loop.

### SQLAlchemy, asyncpg and Alembic for Postgres
- **What:** The game service talks to Postgres through SQLAlchemy 2 (async) with the asyncpg
  driver. Alembic creates and changes the tables through migration scripts. A test fails when the
  migrations and the table models disagree.
- **Why:** SQLAlchemy and Alembic are the standard pair in Python backends. asyncpg ships a
  ready-built package for Python 3.14.

### Session tokens are random and stored hashed
- **What:** Starting a game returns a random token. The browser sends it as
  `Authorization: Bearer <token>` with every request for that game. The database stores only
  the token's SHA-256 hash.
- **Why:** Sessions are anonymous, so the token is the only proof that a request comes from the
  player who started the game. Storing a hash means a database leak does not hand out games. A
  signed token (JWT) would add a signing secret and a library for no gain here.

### Game rules live in one pure module
- **What:** `services/game/src/game/rules.py` holds the round counter, the win and lose states
  and the scoring formula as four functions with no database or web code. Yarden implements
  them; Claude supplies the signatures, the documentation and the tests.
- **Why:** Pure rules are easy to test and to explain, and the service around them cannot bend
  them.

### Step 2 is delivered as four pull requests
- **What:** (a) content files and their validation, (b) game service, database and the game-logic
  stub, (c) agents and guardrails, (d) gateway routes.
- **Why:** Step 2 is too large to review in one go. Each part runs and is tested on its own.

### Strict type checking everywhere
- **What:** mypy runs in strict mode on all Python source, not only contracts and mappers.
- **Why:** One rule for the whole codebase is easier to keep than a list of strict folders, and it
  cost nothing extra in step 1.

### HTTPS scanning is off on the development machine
- **What:** Avast's HTTPS scanning is turned off on the development machine.
- **Why:** It replaced certificates for traffic from containers too, so image builds failed and
  LLM calls from containers would have failed. Turning it off needs no changes in any Dockerfile.

### Code rules per language
- **What:** The working rules in `CLAUDE.md` have a Python version for the backend and a TypeScript
  version for the web app.
- **Why:** The original rules came from a TypeScript project.

## Open

- **HL7 library:** hl7apy or python-hl7. Decide at step 4 after trying both on our fixtures.

- **Judge model:** which stronger model scores the player's reason. Chosen at step 5, by the same
  kind of measurement.
- **Facts only reachable by typing:** today every fact a typed question can reach is also on a
  card. Should some facts be reachable only by asking in your own words, to reward typing?

Proposed in the step 2 (e) pull request, waiting for Yarden's OK:

- **12 seconds for all the model calls of one card or typed question.** The follow-up itself was
  agreed on 2026-12-13; the number is new (`LLM_DEADLINE_SECONDS`). The measured median for a
  whole question is 1.4 seconds, so 12 only cuts off calls that have gone wrong, and it stays
  well under the gateway's 30.

## Accepted with their pull requests

Introduced in step 2 (d), approved on 2026-12-13:

- **The gateway forwards, the game service decides.** Seven game routes under `/api/v1` are
  handed to the game service and its answer, error answers included, is handed back unchanged.
  The gateway does not copy the game's request rules: what a valid move is stays written in one
  place. The gateway checks only what it can know on its own: the rate limits, that a session id
  is a UUID, and that a body is at most 4 KB.
- **A fixed list of routes, not an open proxy.** Only the seven listed routes exist. Only three
  request headers travel on (`Authorization`, `Idempotency-Key`, `Content-Type`) plus the
  correlation ID, and only `Retry-After` and `WWW-Authenticate` travel back.
- **Typed questions: 6 a minute on average per game session, 3 back to back.** The agreed limit
  is the 6; the burst of 3 is new. Past it the gateway answers 429 `question_rate_limited` and
  the cards still work. The bucket is the same Redis token bucket as the per-client limit.
- **When the game service is in trouble:** unreachable is 503 `dependency_unavailable`, no answer
  within `GAME_SERVICE_TIMEOUT_SECONDS` (30) is 504 `upstream_timeout`, and an answer that is not
  JSON is 502 `bad_gateway` and never shown to the browser. After a 504 the move may still have
  been played; sending it again with the same `Idempotency-Key` returns it without playing twice.
- **The gateway's readiness does not depend on the game service.** `/readyz` checks Redis only.
  If the game service is down, game routes answer 503 one by one and `/api/v1/ping` still works.
- **`/api/v1/ping` stays** as a route that answers without the game service.
- **The HTTP client's own per-request log lines are switched off** in every service. Our own log
  lines already record each call.

Introduced in step 2 (c), approved on 2026-12-13:

- **A typed question reaches at most two interview topics.** "Any fever, and any pets?" gets both
  facts in one round; a question cannot be used to collect everything at once.
- **A refused question still uses the round.** Asking for the diagnosis, trying to instruct the
  software or asking the patient for a lab test gets a fixed, in-character line and no facts.
  Otherwise probing the guardrails would be free.
- **A question that names a parasite or disease from the catalog is refused.** "Do you have
  giardia?" is a guess, and guesses go through the selector, one per round.
- **Refusal lines are fixed texts in the code,** one per reason, never written by a model.
- **The game-master only sorts.** It sees the question and the list of topics, never a case fact,
  and nothing it writes is shown to the player. At worst a trick makes it pick a wrong topic.
- **Exam and lab cards are never reworded by a model.** Only interview cards and typed questions
  go through the patient agent.
- **Without an API key the game still runs:** interview cards show the plain case facts, and the
  question box answers 503 `llm_unavailable` without using the round.
- **When a model fails:** a card falls back to the plain fact at once; a typed question answers
  503 without using the round, so the player can ask again.
- **Past the token limit:** cards fall back to the plain facts, and a typed question answers 429
  `budget_exhausted` without using the round.
- **A reply that is empty, too long, cut off by the token limit or names a parasite is retried
  once, then replaced by the plain fact.** The "cut off" check was added after the evaluation
  showed half-sentences getting through.
- **Thinking is switched off for both agents** (`reasoning_effort: none`). Thinking is billed as
  output and counts against the reply length; with it on, several models used the whole
  allowance and returned nothing.
- **A new `llm_calls` table is the cost log and the budget counter.** Every model call is stored
  with its agent, model, tokens, price, duration and outcome. A session's token use is the sum
  of its rows, so there is no second counter to keep in step.
- **Model calls happen before the database transaction, not inside it.** A row is never locked
  while waiting for a model. The price: two identical requests sent at the same moment may both
  pay for a model call, and only one is stored.
- **A typed question is stored as a `question` move** next to `action`, `guess` and `treatment`.
  The player's view lists questions with the answer and whether it was refused; the topics the
  game-master chose stay on the server.
- **The scripted stand-in model and the example questions live in the game package,** not under
  `tests/`, because the evaluation script uses them too.

Introduced in step 2 (b), approved on 2026-12-13:

- **Web code shared through `packages/common`:** the correlation ID middleware and the error
  response shape moved from the gateway to `infestigator_common.web`, so the game service uses
  the same code. `packages/common` now depends on FastAPI.
- **Migrations run when the game service starts.** One less step to forget while one copy of the
  service runs. With several copies it would become a separate step that runs once.
- **Only the tables this step uses:** `sessions` and `moves`. The other tables from the original
  proposal (`lab_orders`, `llm_calls`, `processed_messages`) arrive with the step that needs them.
- **One row lock per move:** a move loads the session with `SELECT ... FOR UPDATE`, applies the
  rules and saves, in one transaction. Two requests for the same game run one after the other.
- **Idempotency keys on moves:** a request may carry an `Idempotency-Key` header. Sending the
  same request again with the same key returns the same game and does not play a second round.
- **Diagnosis search matches the start of a word only.** "gia" finds Giardia, but "sis" finds
  nothing. Matching anywhere would let a three-letter ending such as "sis" list most of the
  catalog.
- **A `choosing_treatment` status** between a correct diagnosis and the end of the game, and a
  `POST /sessions/{id}/treatment` route for the pick.
- **Interview cards answered with the plain fact from the case file until the agents existed.**
  Step 2 (c) put the patient agent in between.
- **Rule tests are "expected to fail" until the rules are written.** Tests that reach
  `game/rules.py` are reported as xfailed while it raises `NotImplementedError`, so CI stays
  green, and run for real once it is implemented.
- **One Dockerfile per service.** The game's is a near copy of the gateway's. To be looked at
  again when the third service arrives.

Introduced in step 2 (a), merged on 2026-12-12 with no changes requested:

- **Content is four YAML files:** `diagnosis_catalog.yaml`, `action_catalog.yaml`,
  `treatment_catalog.yaml` and `cases.yaml`, all under `content/`. The catalogs hold what is the
  same in every case, so a case only says what is special about it.
- **The same 24 cards in every case:** 11 interview, 6 exam and 7 lab cards. Each card has a
  default result ("nothing unusual"), and a case overrides the ones that matter. A case can then
  be written in about 15 facts, and unhelpful cards still give an answer.
- **Three organism-specific tests, named on their cards:** a Giardia stool antigen test, a
  Toxoplasma antibody test and a malaria rapid test. They are negative in the other cases. Ascaris
  and Enterobius have no such test; they are solved from the microscope description.
- **The loader refuses content that gives the answer away:** the slug, patient, intake facts,
  illustration names and every result except the organism-specific tests may not contain the
  parasite's name, genus, disease or aliases. The same word list will feed the leak filter on the
  patient agent.
- **Two malaria species in the selector:** *Plasmodium falciparum* (playable) and *P. vivax*
  (decoy), so typing "mal" does not end the case. The other species are left out.
- **The 50 diagnoses, the card texts, the treatments and the five cases themselves.** All are
  drafts carrying `TODO(verify)`.
- **PyYAML** as the YAML reader (with `types-pyyaml` for the type checker).
