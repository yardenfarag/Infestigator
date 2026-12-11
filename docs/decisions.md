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

### The browser polls for updates
- **What:** In phase 1 the web app polls the session endpoint every second.
- **Why:** Server-sent events would need an extra Redis hop between game and gateway.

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

### Code rules per language
- **What:** The working rules in `CLAUDE.md` have a Python version for the backend and a TypeScript
  version for the web app.
- **Why:** The original rules came from a TypeScript project.

## Open

- **HL7 library:** hl7apy or python-hl7. Decide at step 4 after trying both on our fixtures.
- **Memory:** whether to split docker-compose into profiles. Decide after measuring in step 1.
