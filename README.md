# Provenance Guard

Provenance Guard is a Flask backend that helps creative-sharing platforms attach
careful provenance context to submitted content. It combines independent
detection signals, reports uncertainty instead of forcing a binary verdict,
creates a reader-facing transparency label, preserves an audit trail, and gives
creators a way to appeal.

The system supports original text submissions and a stretch image-provenance mode
based on an image description plus structured metadata. Image mode does not claim
to inspect raw pixels.

## Features

- `POST /submit` for text and image-provenance analysis
- Three-signal weighted ensemble
- Conservative confidence scoring with an explicit uncertainty range
- Three exact reader-facing transparency labels
- Transactional creator appeals
- Structured SQLite audit history through `GET /log`
- Per-IP submission rate limiting
- Ensemble-detection stretch feature
- Multi-modal image-description and metadata stretch feature
- Server-issued Verified Human credential stretch feature
- Database-derived analytics API and HTML dashboard stretch feature
- 46 automated tests covering routes, persistence, scoring, credentials,
  analytics, labels, and limits

## Architecture Overview

A submission enters through `POST /submit`, where Flask rate-limits and validates
the request and creates a UUID. The same analyzable text is sent independently to
the Groq classifier and stylometric analyzer, while structured source metadata is
sent to the provenance analyzer. The confidence scorer applies content-specific
weights, the label generator maps the result to cautious reader-facing text, and
SQLite stores both current submission state and an immutable classification
event before Flask returns JSON.

An appeal enters through `POST /appeal`. SQLite finds the original decision,
changes the current status to `under_review`, and appends an appeal event
containing the creator's reasoning and a snapshot of the original result. The
original classification is never erased or silently replaced.

A creator can complete a separate two-step verification flow to receive a
server-stored Verified Human credential. When that creator references the
credential during submission, Flask verifies ownership and expiration before
showing a badge and passing trusted evidence to the provenance signal. Analytics
are aggregated from saved submissions and appeals through `GET /analytics` and
rendered as a readable page at `GET /dashboard`.

```mermaid
flowchart LR
    A["POST /submit"] -->|"content + creator_id"| B["Rate limit and validation"]
    B -->|"text or image description"| C["Groq signal"]
    B -->|"same analyzable text"| D["Stylometric signal"]
    B -->|"structured metadata"| E["Provenance signal"]
    C -->|"AI-likelihood score"| F["Weighted confidence scorer"]
    D -->|"score + metrics"| F
    E -->|"score + evidence flags"| F
    F -->|"combined score + attribution"| G["Transparency label"]
    G -->|"full decision"| H["SQLite submission + audit event"]
    H -->|"content_id + result + label"| I["JSON response"]
```

```mermaid
flowchart LR
    A["POST /appeal"] -->|"content_id + reasoning"| B["Validate and find submission"]
    B -->|"original decision"| C["Update status to under_review"]
    C -->|"decision snapshot + reasoning"| D["Append appeal audit event"]
    D -->|"status + review notice"| E["JSON response"]
```

```mermaid
flowchart LR
    A["Verification challenge"] -->|"answer + process attestation"| B["Issue creator-bound credential"]
    B -->|"human_credential_id"| C["Server validates owner + expiry"]
    C -->|"trusted provenance + badge"| D["Submission response"]
    E["SQLite records"] -->|"aggregate"| F["JSON analytics + HTML dashboard"]
```

The detailed implementation contract and design history are in
[`planning.md`](planning.md).

## Detection Signals

### 1. Groq LLM classification

The first signal asks `llama-3.3-70b-versatile` to evaluate semantic and
stylistic patterns such as phrasing, transitions, organization, repetition,
tone, and personal specificity. It returns an AI-likelihood score from `0` to
`1`, a concise rationale, and specific indicators.

This signal was chosen because an LLM can evaluate relationships across a whole
passage that individual formulas cannot capture. AI-generated prose often uses
predictable transitions, balanced phrasing, polished organization, and a
consistent tone.

It cannot establish actual authorship. Formal human writing, non-native English,
genre conventions, or heavily edited work may look AI-like. Conversely,
human-edited AI output can contain anecdotes, irregularities, and mistakes that
look human. The model may also reproduce language and style biases from its
training.

### 2. Stylometric analysis

The second signal measures explicit structural properties in pure Python:

- Sentence-length coefficient of variation
- Moving-average type-token ratio (local vocabulary diversity)
- Expressive punctuation events per sentence

These metrics become sentence-uniformity, lexical-uniformity, and
punctuation-regularity subscores, weighted `0.50`, `0.30`, and `0.20`. Short
samples receive a low reliability value that pulls their result toward neutral
`0.5`.

This signal was chosen because it is independent of the LLM: it uses numerical
structure rather than semantic judgment. Unedited AI prose often has more regular
rhythm and mechanical choices than spontaneous human writing.

It handles poetry, captions, and very short text poorly. Academic or
professionally edited human prose can be highly uniform, while deliberately
casual AI output can be irregular. Vocabulary diversity also changes with passage
length and topic.

### 3. Provenance metadata

The stretch signal examines origin evidence rather than writing style. It checks
fields such as a named generator, known generator software, server-validated
Verified Human credentials, and capture-device information.

- Explicit AI-generator evidence returns `0.98`.
- A server-validated Verified Human credential returns `0.02`.
- Camera metadata is weak human-leaning evidence at `0.40`.
- Missing, ordinary, or inconclusive metadata remains neutral at `0.50`.
- Conflicting AI and human claims return neutral with a conflict flag.

This is often the strongest signal when positive evidence exists, especially for
visual art. However, metadata can be stripped, forged, or copied. The application
strips any client-supplied credential block and injects verified evidence only
after a credential database lookup confirms active status, expiration, and
creator ownership. The local challenge and attestation are still not equivalent
to identity proof or a cryptographically signed industry credential. Missing
metadata is never treated as proof of human authorship.

These three signals are genuinely distinct: semantic interpretation, measurable
structure, and origin evidence.

## Confidence Scoring

`confidence` is an AI-likelihood estimate:

- `0.0` means strongly human-like evidence.
- `0.5` means mixed, missing, or balanced evidence.
- `1.0` means strongly AI-like evidence.

It is a heuristic score, not a statistically calibrated probability and not proof
of authorship. A score of `0.60` means the evidence leans AI but remains too weak
for the system's most consequential label.

### Weights

The required two-text-signal baseline was first verified with `0.60 × Groq +
0.40 × stylometric`. The final stretch ensemble uses:

| Content type | Groq | Stylometric | Provenance |
| --- | ---: | ---: | ---: |
| Text | 0.50 | 0.35 | 0.15 |
| Image description + metadata | 0.15 | 0.05 | 0.80 |

Text mode emphasizes semantic and structural evidence. Image mode gives metadata
most of the weight because the writing style of a description cannot prove how an
artwork was created. Missing metadata contributes neutral `0.5`, pulling the
result toward uncertainty.

The weighted score is clamped to `0–1`, converted to a canonical two-decimal value
using decimal half-up rounding, and then mapped to:

| Canonical score | Attribution | Meaning |
| --- | --- | --- |
| `0.00–0.25` | `likely_human` | Strong human-leaning evidence |
| `0.26–0.79` | `uncertain` | Mixed, weak, or incomplete evidence |
| `0.80–1.00` | `likely_ai` | Strong AI-leaning evidence |

The uncertainty band is deliberately wide. On a writing platform, falsely
accusing a human creator is more harmful than failing to flag some AI-generated
content.

### Validation results

Five fixed passages were tested with live Groq output and the standalone
stylometric signal:

| Case | Groq | Stylometric | Two-signal baseline | Final ensemble | Final attribution |
| --- | ---: | ---: | ---: | ---: | --- |
| Clearly AI-like | 0.700 | 0.597 | 0.66 | 0.63 | `uncertain` |
| Clearly human-like | 0.200 | 0.225 | 0.21 | 0.25 | `likely_human` |
| Formal human borderline | 0.400 | 0.541 | 0.46 | 0.46 | `uncertain` |
| Edited AI borderline | 0.300 | 0.535 | 0.39 | 0.41 | `uncertain` |
| Mixed midrange | 0.200 | 0.568 | 0.35 | 0.37 | `uncertain` |

The required two-signal pipeline separates the clearly AI-like and clearly
human-like samples by `0.45`; the final ensemble separates them by `0.38` while
pulling unsupported metadata cases toward uncertainty. The formal and edited
borderline cases remain uncertain instead of receiving definitive labels.

### Two contrasting real submissions

**High-confidence case — image provenance, score `0.89`:**

```json
{
  "content_type": "image",
  "description": "A digital painting of a futuristic city in heavy rain.",
  "metadata": {
    "generator": "Midjourney v7",
    "software": "Midjourney"
  }
}
```

The live result used Groq `0.50`, stylometric `0.5646`, and provenance `0.98`.
With image weights, the final score was `0.89`, producing `likely_ai`.

**Lower-confidence case — short personal text, score `0.51`:**

> "I finally tried that ramen place downtown and honestly it was disappointing."

The live result used Groq `0.50`, stylometric `0.54`, and neutral provenance
`0.50`. The final score was `0.51`, producing `uncertain`. This comparison shows
that the system does not return a constant score and that strong provenance
evidence changes the result meaningfully.

For production, I would calibrate weights and thresholds against a larger,
human-reviewed dataset covering different genres, languages, passage lengths,
models, and editing levels. I would also monitor calibration drift whenever the
Groq model or generator ecosystem changes.

## Transparency Labels

The label is selected from the canonical score and never states authorship as a
fact. These are the exact templates implemented in `labels.py`:

| Variant | Exact displayed text |
| --- | --- |
| High-confidence AI | "AI involvement likely — Automated analysis found strong patterns associated with AI-generated content (AI-likelihood estimate: {ai_percent}%). This is an estimate, not proof, and the creator may appeal." |
| High-confidence human | "Human authorship likely — Automated analysis found strong patterns associated with human-created content (human-likelihood estimate: {human_percent}%). This is an estimate, not proof." |
| Uncertain | "Origin uncertain — Automated analysis could not reliably determine whether this content was created by a human or AI (AI-likelihood estimate: {ai_percent}%). Treat this result as inconclusive." |

Concrete rendered examples verified character-for-character by automated tests:

> "AI involvement likely — Automated analysis found strong patterns associated
> with AI-generated content (AI-likelihood estimate: 84%). This is an estimate,
> not proof, and the creator may appeal."

> "Human authorship likely — Automated analysis found strong patterns associated
> with human-created content (human-likelihood estimate: 88%). This is an
> estimate, not proof."

> "Origin uncertain — Automated analysis could not reliably determine whether
> this content was created by a human or AI (AI-likelihood estimate: 60%). Treat
> this result as inconclusive."

An appeal creates a separate `under_review` notice. It does not create a fourth
attribution label or erase the original one.

## Appeals Workflow

`POST /appeal` requires `content_id` and `creator_reasoning`. In this course
project, possession of the unguessable content UUID acts as a simplified creator
capability. A production platform would authenticate the user and compare that
identity with the saved `creator_id`.

In one SQLite transaction, the endpoint:

1. Validates the content ID and 10–2,000 character reasoning.
2. Finds the original submission.
3. Rejects unknown IDs with `404`.
4. Rejects an existing appeal with `409`.
5. Copies the original decision into an appeal event.
6. Changes current status to `under_review`.
7. Appends the reasoning and appeal timestamp.
8. Returns a confirmation and platform-visible review notice.

The live manual test changed content
`38664e2c-9217-4604-9280-f58917cec200` to `under_review` and preserved:

> "I wrote this myself from a personal experience."

Automated reclassification and reviewer resolution are outside the assignment
scope.

## Rate Limiting

`POST /submit` is limited to **10 requests per minute and 100 requests per day per
client IP**.

Ten per minute supports normal testing and several quick revisions while blocking
a rapid scripted flood. One hundred per day is generous for an individual creator
but limits sustained Groq free-tier abuse. Limiting occurs before detection, so
rejected requests do not consume model quota.

Flask-Limiter uses `memory://` locally, as required by Flask-Limiter 3 and newer.
The counter resets when the server restarts. A multi-process production
deployment would need shared persistent storage such as Redis.

Captured output from 12 rapid submissions:

```text
200
200
200
200
200
200
200
200
200
200
429
429
```

`200` means the request succeeded. `429` means the client exceeded the submission
limit.

## Audit Log

SQLite contains a current-state `submissions` table and an append-only
`audit_events` table. Classification events include the timestamp, content ID,
content type, attribution, combined confidence, exact label, all individual
signals, metrics or rationales, applied weights, and status. Appeal events include
the creator's reasoning and a snapshot of the original decision.

`GET /log` returns newest events first. This condensed sample comes from the final
manual run:

```json
{
  "entries": [
    {
      "event_type": "appeal",
      "content_id": "38664e2c-9217-4604-9280-f58917cec200",
      "timestamp": "2026-06-28T17:49:19.699Z",
      "status": "under_review",
      "appeal_reasoning": "I wrote this myself from a personal experience.",
      "original_decision": {
        "attribution": "uncertain",
        "confidence": 0.51,
        "status": "classified"
      }
    },
    {
      "event_type": "classification",
      "content_id": "f9b26369-6afe-47fd-87d8-1f9e9e4854bb",
      "timestamp": "2026-06-28T17:48:31.046Z",
      "content_type": "image",
      "attribution": "likely_ai",
      "confidence": 0.89,
      "signals": {
        "llm_score": 0.5,
        "stylometric_score": 0.5646,
        "provenance_score": 0.98
      },
      "status": "classified"
    },
    {
      "event_type": "classification",
      "content_id": "38664e2c-9217-4604-9280-f58917cec200",
      "timestamp": "2026-06-28T17:47:44.582Z",
      "content_type": "text",
      "attribution": "uncertain",
      "confidence": 0.51,
      "signals": {
        "llm_score": 0.5,
        "stylometric_score": 0.54,
        "provenance_score": 0.5
      },
      "status": "classified"
    }
  ]
}
```

The live endpoint returns more detail than this condensed README sample. In a real
system, `/log` would require administrative authorization.

## API Reference

### `POST /submit`

Minimal text body:

```json
{
  "text": "Text to analyze",
  "creator_id": "creator-123"
}
```

Image-provenance body:

```json
{
  "content_type": "image",
  "description": "A digital painting of a city in heavy rain.",
  "creator_id": "artist-123",
  "metadata": {
    "generator": "Midjourney v7",
    "software": "Midjourney"
  }
}
```

Successful responses include `content_id`, `content_type`, `analysis_scope`,
`attribution`, `confidence`, `confidence_stage`, `label`, all three signal scores,
`status`, and either a validated `provenance_certificate` object or `null`.

To use an issued credential, add `"human_credential_id": "credential-uuid"` at
the top level of either submission body. A credential from another creator is
rejected with `403`; an unknown or expired credential is rejected with `400`.

### `POST /verification/challenge`

Starts the additional human-verification step:

```json
{
  "creator_id": "creator-123"
}
```

The `201` response contains a random challenge ID, readable prompt, and
expiration timestamp. Challenges expire after ten minutes and are single-use.

### `POST /verification/complete`

Completes the challenge and process attestation:

```json
{
  "creator_id": "creator-123",
  "challenge_id": "challenge-uuid",
  "challenge_answer": "answer requested by the prompt",
  "process_description": "I drafted, revised, and retained my original source material.",
  "human_attestation": true
}
```

After verifying the answer, creator ownership, expiration, one-time use, process
description, and attestation, the server returns a 30-day credential containing
`credential_id`, `status`, `verification_method`, `issued_at`, `expires_at`, and
the badge text `Verified Human`.

### `POST /appeal`

```json
{
  "content_id": "existing-content-uuid",
  "creator_reasoning": "I created this myself and can provide supporting drafts."
}
```

### `GET /log`

Returns recent structured events. `?limit=50` is the default; valid limits are
`1–100`.

### `GET /analytics`

Returns database-derived detection counts and percentages, content-type counts,
average confidence, unique appeal count/rate, and Verified Human credential usage
count/rate. An empty database returns explicit zero values.

### `GET /dashboard`

Returns a standalone HTML view of the same analytics with summary cards and
detection/content-type tables. Open `http://127.0.0.1:5000/dashboard` while the
server is running.

### Status codes

| Code | Meaning |
| ---: | --- |
| `200` | Request succeeded |
| `201` | Verification challenge or credential created |
| `400` | Invalid JSON or field value |
| `403` | Challenge or credential belongs to another creator |
| `404` | Content, challenge, or credential was not found |
| `409` | Appeal is duplicated or challenge was already used |
| `429` | Submission rate limit exceeded |
| `503` | Groq detection service is unavailable |

## Setup and Running

### Requirements

- Python 3.12 or compatible Python 3
- A Groq API key

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### macOS, Linux, or WSL

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Create a local `.env` file:

```text
GROQ_API_KEY=your_key_here
```

`.env`, virtual environments, SQLite databases, and Python cache files are
excluded through `.gitignore`.

Start Flask:

```bash
python app.py
```

The server listens at `http://127.0.0.1:5000`.

Run all tests:

```bash
python -m unittest discover -s tests -v
```

Expected result:

```text
Ran 46 tests
OK
```

The automated tests inject deterministic fake detectors for route and rate-limit
checks, so they do not consume Groq quota. The calibration and manual submission
commands use the real API.

## Stretch Features

### Ensemble detection

Every final submission runs three independent signals. The audit log records each
score and the content-specific weights, making the combination inspectable rather
than hiding it behind a single verdict.

### Multi-modal support

`content_type: "image"` accepts an image description and structured provenance
metadata. Description-based signals receive only 20 percent of image-mode weight;
metadata receives 80 percent. The API returns
`analysis_scope: "image_description_and_metadata"` so clients cannot imply that
raw pixels were inspected.

### Provenance certificate

The Verified Human certificate uses a server-managed two-step flow:

1. `POST /verification/challenge` creates a creator-bound challenge that expires
   after ten minutes.
2. `POST /verification/complete` checks the answer, ownership, expiry, one-time
   use, a process description, and an explicit human attestation.
3. The server stores and returns a random credential ID valid for 30 days.
4. `POST /submit` accepts that ID as `human_credential_id`, verifies that it is
   active and belongs to the same `creator_id`, then returns a
   `provenance_certificate` object with the visible `Verified Human` badge.

The required transparency label remains unchanged and the badge appears beside
it as separate provenance evidence. This matters because verifying that a person
completed a step does not prove that every artifact from that person is entirely
human-made. Client-supplied credential metadata is stripped before analysis;
only a successful server lookup can produce the `0.02` provenance score.

### Analytics dashboard

`GET /analytics` calculates live metrics from SQLite:

- Detection counts and percentages across all three attribution categories
- Content-type counts
- Unique appealed submissions and appeal rate
- Average confidence as an additional detection metric
- Verified Human credential usage count and rate

`GET /dashboard` displays the same values in summary cards and tables at
`http://127.0.0.1:5000/dashboard`. Both routes call the same aggregation helper,
so the HTML cannot drift from the JSON calculation. Empty databases produce
zero-valued metrics rather than errors.

![Provenance Guard analytics dashboard showing detection patterns, appeal rate, average confidence, credential usage, and content types](docs/images/analytics-dashboard.png)

## Known Limitations

1. **Formal human prose can look AI-like.** Academic writing often has consistent
   sentence structure, restrained punctuation, and polished transitions. Both the
   Groq and stylometric signals may lean AI even when the author is human.
2. **Poetry and very short passages are unstable.** A repetitive poem or caption
   may have too few conventional sentences for reliable variance and vocabulary
   metrics. Reliability shrinkage helps, but most such results should remain
   uncertain.
3. **Human-edited AI output can look human.** Added anecdotes, contractions,
   typos, and irregular rhythm can lower both text-signal scores. The system cannot
   recover an editing history that was never supplied.
4. **Image metadata can disappear or be forged.** Screenshots and social-media
   exports often strip generator fields, while camera or credential fields can be
   copied. Missing metadata therefore stays neutral.
5. **Image mode is not pixel detection.** It examines a description and metadata.
   A mismatch between the description and artwork can mislead the text signals.
6. **The local human-verification step is not identity proof.** The server checks
   a short-lived challenge, process attestation, ownership, and expiration, and
   it rejects forged client metadata. A determined automated client could still
   complete the simple challenge or make a false attestation. Production should
   add authenticated accounts, stronger liveness or human review, revocation,
   and cryptographically signed portable credentials.
7. **Local infrastructure is single-instance.** In-memory rate limits and SQLite
   are appropriate for this project but not a horizontally scaled production
   service.

No current AI-content detector is proof of provenance. The system's uncertainty
band, cautious labels, auditability, and appeal path are therefore core features,
not afterthoughts.

## Spec Reflection

The spec helped most by fixing score direction, weights, thresholds, labels, and
appeal state transitions before implementation. Because `planning.md` defined
both the formulas and boundary behavior, generated code could be checked against
specific contracts rather than accepted because it merely looked reasonable.
This caught threshold-rounding concerns and kept the three components consistent.

Implementation diverged from the original stylometric plan. The first MATTR
mapping treated higher vocabulary diversity as more AI-like and caused formal
human prose to score above the clearly AI-like calibration sample. I tested both
directions, changed the formula to map lower local diversity toward AI, and
revised its anchors based on all five test passages. I documented the divergence
instead of silently changing the implementation.

The implementation also grew from the required two-signal baseline to the planned
three-signal ensemble. The baseline remains tested separately, making it possible
to show that the stretch feature was added only after the required pipeline
worked.

## AI Usage

**Instance 1**

- *What I gave the AI:* I gave Claude my draft `planning.md` and asked it to
  stress-test the design for weak points, internal inconsistencies, edge cases,
  and places where the proposed detection or workflow might fail.
- *What it produced:* Claude identified concerns involving MATTR direction,
  threshold rounding, metadata weighting, prompt size, midrange testing, appeal
  messaging, the audit schema, and concrete rendered label examples.
- *What I changed or overrode:* I added explicit decimal quantization, boundary
  tests, more conservative camera weighting, smaller implementation prompts,
  midrange tests, a review notice, a complete audit contract, and resolved label
  examples. I did not immediately accept its MATTR formula; I required both
  directions to be tested during M4.

**Instance 2**

- *What I gave the AI:* I gave Codex all three signal specifications, confidence
  formulas, thresholds, architecture, five calibration passages, and the ensemble
  and multi-modal stretch scopes.
- *What it produced:* Codex produced the stylometric analyzer, centralized scoring
  functions, provenance analyzer, image-mode handling, calibration script, audit
  details, and formula and boundary tests.
- *What I changed or overrode:* Calibration showed that the first MATTR mapping
  behaved poorly. I adopted the opposite direction with empirically revised
  anchors rather than using Claude's anchors unchanged. I retained the
  conservative `0.80` AI threshold even though the clearly AI-like paragraph
  scored `0.63`, because lowering it to force one expected label would weaken the
  false-positive policy.

**Instance 3**

- *What I gave the AI:* I gave Codex the exact label templates, appeal transaction
  requirements, rate-limit policy, audit contract, and M5 verification checklist.
- *What it produced:* Codex produced the label generator, transactional appeal
  operation, `/appeal`, Flask-Limiter integration, production tests, and README
  evidence.
- *What I changed or overrode:* I kept review status separate from the three
  attribution labels. I used deterministic local detectors for the 12-request
  rate-limit test instead of spending ten Groq requests to test infrastructure,
  then used real Groq-backed submissions for final audit evidence. I required the
  README to use actual saved scores, timestamps, IDs, and appeal behavior.

**Instance 4**

- *What I gave the AI:* I gave Codex the four stretch-feature definitions, the
  existing three-signal/image architecture, the rule that `planning.md` must be
  updated before implementation, and the requirement that completed features be
  explained in the README.
- *What it produced:* Codex expanded the plan, implemented a two-step
  server-managed Verified Human credential lifecycle, added credential ownership
  and expiration checks, created database-derived JSON analytics and an HTML
  dashboard, and added end-to-end tests.
- *What I changed or overrode:* I rejected the weaker design where clients could
  claim `"verified": true` in metadata. The final route strips client credential
  blocks and accepts human evidence only after a server-side credential lookup.
  I also kept the badge separate from the attribution label because a verified
  person can still submit AI-assisted work, and documented that the course
  challenge is not strong identity proof.

## Project Structure

| Path | Purpose |
| --- | --- |
| `app.py` | Flask routes, validation, rate limiting, and orchestration |
| `detector.py` | Groq signal and structured-response validation |
| `stylometry.py` | Pure-Python structural signal |
| `provenance.py` | Structured metadata signal |
| `credentials.py` | Verification challenge and Verified Human credential logic |
| `dashboard.py` | Standalone HTML analytics dashboard |
| `scoring.py` | Weights, canonical rounding, and thresholds |
| `labels.py` | Exact transparency-label generation |
| `database.py` | SQLite submissions, appeals, credentials, audit, and analytics |
| `calibration_cases.py` | Fixed text calibration samples |
| `calibrate.py` | Offline or live calibration runner |
| `tests/` | 46 automated tests |
| `planning.md` | Architecture, implementation contract, and design history |
