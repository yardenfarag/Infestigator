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

## Environment

- The GitHub repository is public.
- Development happens on Windows 11 with Docker Desktop and 15.8 GB of RAM. The full stack has not
  been measured yet.
