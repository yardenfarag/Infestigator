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

## Integration

- HL7v2 messages travel inside RabbitMQ messages. Real hospital systems usually send HL7v2 over
  MLLP, a thin framing protocol on top of TCP. The parsing, validation and mapping are the same.
- Messages use HL7 version 2.5.1 and map to FHIR R4.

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
- The development machine runs Avast Antivirus with HTTPS scanning, which re-signs HTTPS traffic
  with its own certificate. Tools on Windows can be told to trust it (`UV_SYSTEM_CERTS=1` for uv).
  Containers cannot, so on this machine HTTPS calls from inside containers fail until that is
  resolved. GitHub Actions is not affected.
