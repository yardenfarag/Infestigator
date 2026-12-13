# Assumptions and data limits

Things this project takes for granted, and limits of its data. Update when one stops being true.

## Data

- All patient data is synthetic. Names, dates of birth and identifiers are made up.
- Medical facts in the content files (symptoms, life cycles, lab values, reference ranges,
  treatments) are drafts until Yarden has verified them. Each one carries a `TODO(verify)` marker.
- LOINC codes are checked against loinc.org before they enter the seed files. Tests that have no
  LOINC code use a local code system.
- The game simplifies medicine. Real lab reports name the organism; ours describe it (see
  `decisions.md`).
- The content under `content/` was drafted by Claude from general knowledge, not from a cited
  source. Sizes, timings, drug choices and lab patterns in it need checking against a reference
  before anyone relies on them.
- Each case has exactly one "right" treatment card. Real treatment depends on the patient, and
  several medicines often work; the note in each case says so where it applies.
- The diagnosis list is a game list, not a classification: it mixes species of very different
  importance and leaves out many human parasites.

## Language models

- The pattern screen on typed questions is a list of known phrasings. It stops the obvious tricks
  cheaply and will miss new ones. The game-master and the output check stand behind it.
- The output check knows the names in the diagnosis catalog. A reply that hints without naming
  ("some kind of worm") passes. The patient agent is never told the diagnosis, which is what
  actually keeps the secret.
- Nothing checks that the patient sticks to the facts. In the evaluation several models added
  small inventions, such as a name for the kitten. The prompt forbids it; no code enforces it.
- Two patients' "voice" descriptions contain a clue (a new kitten, kindergarten children), so
  those patients mention it in almost every answer. Yarden accepted this on 2026-12-13.
- The evaluation is small (85 examples, English only) and was written by Claude, a relative of
  one candidate. It separates models that work from models that do not. Differences of a few
  percent between good models are noise.
- Prices, speeds and model behaviour were measured through OpenRouter on 2026-12-13 and will
  change. Three candidates refuse to switch thinking off; that too may change.
- Token counts and prices are the ones OpenRouter reports. A failed call counts as zero tokens.

## Integration

- HL7v2 messages travel inside RabbitMQ messages. Real hospital systems usually send HL7v2 over
  MLLP, a thin framing protocol on top of TCP. The parsing, validation and mapping are the same.
- Messages use HL7 version 2.5.1 and map to FHIR R4.

## Limits and timeouts

- The typed-question limit is per game session. One client can start many sessions, so what
  finally caps a single client is the per-client limit (180 requests a minute) together with the
  token budget of each session. Measured on 2026-12-13 a typed question costs about a hundredth
  of a cent, so the worst case for one client is a few cents a minute.
- A typed question can take up to six model calls (four routing steps, two patient tries), each
  with its own timeout of `LLM_TIMEOUT_SECONDS`. In the worst case that is longer than the
  gateway's `GAME_SERVICE_TIMEOUT_SECONDS`; the gateway then answers 504 while the game service
  finishes. Measured median for a whole question is 1.4 seconds. One overall deadline per
  question in the game service would close the gap and is not built yet.

## Players

- Sessions are anonymous. There are no accounts and no personal data about players.
- The gateway rate-limits by the client's IP address as seen on the connection. Behind a reverse
  proxy or load balancer every request would appear to come from the proxy, so a deployment would
  need to read the client address from a trusted forwarding header instead.

## Environment

- The GitHub repository is public.
- Development happens on Windows 11 with Docker Desktop and 15.8 GB of RAM, of which Docker gets
  7.7 GB. Measured on 2026-12-11: the eight infrastructure containers use about 2.3 GB. Other
  projects' containers running at the same time share that 7.7 GB.
- The development machine runs Avast Antivirus. Its HTTPS scanning re-signs HTTPS traffic with its
  own certificate, including traffic from containers, which breaks image builds and outgoing HTTPS
  calls from containers. It is turned off on this machine (2026-12-11). If certificate errors come
  back, check that setting first.
