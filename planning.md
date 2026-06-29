# Provenance Guard Planning

## Architecture

### Architecture summary

The submission flow validates and rate-limits a request, runs three independent
signals, combines their scores, creates a reader-facing label, and saves the full
decision before returning JSON. The appeal flow finds the saved decision, changes
its status to `under_review`, appends an audit event without deleting the original
result, and returns confirmation to the creator. SQLite provides both current
submission state and an append-only history for these two flows. The stretch
architecture also stores short-lived verification challenges and 30-day human
credentials, while analytics aggregate saved records into JSON and HTML views.

### Submission narrative

When a client sends content and a creator ID to `POST /submit`, the rate limiter
first checks whether the client is within the allowed request volume. The
submission endpoint then validates the JSON according to its `content_type`,
rejects missing or empty fields, and assigns a unique content ID. Text submissions
contain the original text. Image submissions contain a description of the visual
work plus structured provenance metadata; this stretch scope does not upload or
analyze raw image pixels.

A pipeline coordinator sends the analyzable text to a Groq LLM classifier and a
pure-Python stylometric analyzer. A third, independent provenance analyzer
examines structured metadata for evidence of an AI generator, signed human
provenance, or an ambiguous origin. All three detectors return an AI-likelihood
score between 0 and 1. For image submissions, description-based signals receive
low weights because the authorship of a description cannot prove the origin of
the artwork itself.

The confidence scorer combines the three signal scores into one AI-likelihood
score using content-type-specific documented weights.
The attribution mapper interprets that score conservatively as `likely_human`,
`uncertain`, or `likely_ai`, and the label generator converts the result into plain
language for a reader. Before responding, the system stores the content ID,
creator ID, content type, timestamp, individual signal results, combined score,
attribution, label, and `classified` status in SQLite. The endpoint then returns
the content ID, attribution, score, label text, and status as JSON.

SQLite will hold both the current submission state and an append-only audit-event
history. This makes an appeal status update straightforward while preserving the
original classification decision.

### Submission flow

```mermaid
flowchart LR
    A["Client"] -->|"POST /submit: content + content_type + creator_id"| B["Rate limiter and validation"]
    B -->|"validated text or image description + content_id"| C["Groq LLM signal"]
    B -->|"same analyzable text + content_id"| D["Stylometric signal"]
    B -->|"structured source metadata + content_id"| I["Provenance metadata signal"]
    C -->|"llm_ai_score"| E["Confidence scorer"]
    D -->|"stylometric_ai_score + raw metrics"| E
    I -->|"provenance_ai_score + evidence flags"| E
    E -->|"3 scores + content-type weights + combined AI-likelihood score"| F["Attribution and label generator"]
    F -->|"signal details + score + attribution + label text"| G["SQLite submission and audit log"]
    G -->|"saved decision + content_id"| H["JSON response"]
```

### Appeal flow

```mermaid
flowchart LR
    A["Creator"] -->|"POST /appeal: content_id + creator_reasoning"| B["Appeal validation"]
    B -->|"validated content_id + reasoning"| C["SQLite submission lookup"]
    C -->|"original decision + appeal data"| D["Status update to under_review"]
    D -->|"original decision + reasoning + new status"| E["Append appeal audit event"]
    E -->|"content_id + under_review status + review notice"| F["Confirmation response"]
```

### Verification and analytics flows

```mermaid
flowchart LR
    A["POST /verification/challenge"] -->|"creator_id"| B["Store 10-minute challenge"]
    B -->|"challenge_id + prompt + expiry"| C["Creator"]
    C -->|"answer + process description + attestation"| D["POST /verification/complete"]
    D -->|"ownership + answer + expiry + one-time-use checks"| E["Issue 30-day credential"]
    E -->|"human_credential_id on POST /submit"| F["Server credential lookup"]
    F -->|"trusted evidence + Verified Human badge"| G["Submission pipeline"]
```

```mermaid
flowchart LR
    A["SQLite submissions + appeal events"] -->|"aggregate saved records"| B["Analytics helper"]
    B -->|"counts + rates + average confidence"| C["GET /analytics JSON"]
    B -->|"same metrics"| D["GET /dashboard HTML"]
```

## Detection Signals

### Signal 1: Groq LLM classification

- **Property measured:** Holistic semantic and stylistic patterns, including
  phrasing, organization, transitions, repetition, tone, and contextual
  coherence.
- **Why it may differ:** General-purpose AI writing often has unusually polished
  structure, predictable transitions, balanced phrasing, and consistent tone.
  Human writing more often contains personal specificity, abrupt choices,
  idiosyncrasies, and unevenness.
- **Output:** A structured AI-likelihood score from 0 to 1, with a short rationale
  retained for debugging and auditing.
- **Blind spots:** The model cannot establish actual authorship. Formal human
  writing, non-native English, heavily edited work, genre conventions, and short
  passages may look AI-like. Prompted or human-edited AI text may look human.
  The model may also carry style and language biases from its training.

The Groq call will use `llama-3.3-70b-versatile` with temperature `0` and request
this JSON shape:

```json
{
  "ai_likelihood": 0.0,
  "rationale": "One concise explanation",
  "indicators": ["specific observed pattern"]
}
```

The implementation will parse `ai_likelihood` as a number and clamp it to the
inclusive range `0` to `1`. Invalid JSON or a missing score triggers one new model
request with a stricter JSON-only reminder; if that response still fails, the
endpoint returns a service error rather than inventing a score.

### Signal 2: Pure-Python stylometric analysis

- **Property measured:** Statistical structure using sentence-length variation,
  vocabulary diversity, and punctuation density or variety.
- **Why it may differ:** Unedited general-purpose AI prose often combines regular
  sentence structure and restrained punctuation with locally repeated vocabulary
  patterns. Human prose commonly uses more irregular rhythm and lexical choices.
  This tendency is genre-dependent and must be checked empirically rather than
  assumed universal.
- **Output:** The raw metrics plus one normalized AI-likelihood score from 0 to 1.
- **Blind spots:** Metrics are unstable on short text and poetry. Academic,
  technical, or professionally edited human prose can be highly uniform, while
  deliberately casual or edited AI prose can be irregular. Vocabulary diversity
  is also affected by passage length and subject matter.

The analyzer will use Unicode letter-based word tokens and split sentences at
`.`, `!`, and `?`. It will compute three normalized subscores:

1. **Sentence uniformity:** Calculate the coefficient of variation `CV =
   population_standard_deviation / mean` for sentence lengths in words. Map it to
   `clamp((0.60 - CV) / 0.50, 0, 1)`, so very uniform sentences lean AI and highly
   varied sentences lean human.
2. **Lexical uniformity:** Calculate moving-average type-token ratio using a
   window of 25 words, or the whole sample when it is shorter. Map lower local
   diversity toward AI with `clamp((0.95 - MATTR) / 0.08, 0, 1)`.
3. **Punctuation regularity:** Count expressive punctuation events such as `!`,
   `?`, ellipses, em dashes, and repeated punctuation per sentence. Map the rate
   to `1 - clamp(expressive_events / sentence_count, 0, 1)`, so consistently
   restrained punctuation leans AI.

The raw stylometric score is:

```text
(0.50 × sentence_uniformity)
+ (0.30 × lexical_uniformity)
+ (0.20 × punctuation_regularity)
```

Short samples should not produce extreme scores. Reliability is
`min(1, word_count / 60, sentence_count / 3)`, and the final signal is pulled
toward neutral with:

```text
stylometric_ai_score = 0.5 + reliability × (raw_score - 0.5)
```

The function returns the final score and all raw metrics so a surprising result
can be explained and audited.

The M4 calibration compared both MATTR directions on the five planned text
samples. The earlier high-diversity mapping scored formal human prose `0.729`,
above clearly AI-like prose at `0.653`. The adopted lower-diversity mapping with
revised anchors scored clearly AI-like prose `0.597`, casual human prose `0.225`,
and the three borderline or mixed samples from `0.535` to `0.568`, producing more
useful separation without forcing the ambiguous samples to an extreme.

### Signal 3: Provenance metadata analysis

- **Property measured:** Explicit source evidence in structured metadata, such as
  a named generative model or service, generator workflow fields, signed content
  credentials, capture-device information, and editing-tool history.
- **Why it may differ:** AI tools often identify themselves in exported metadata
  or workflow records. Human-created content may instead carry a verifiable
  capture or authoring history. Unlike the first two signals, this signal examines
  evidence about how the content was produced rather than how it looks or reads.
- **Output:** An AI-likelihood score from 0 to 1 plus evidence flags. Explicit,
  credible AI-generator evidence scores near `1`; verified human provenance
  scores near `0`; missing, ordinary, conflicting, or inconclusive metadata
  returns a neutral `0.5`. Missing metadata is never treated as proof of human
  authorship.
- **Blind spots:** Metadata can be removed, altered, or forged. Many exports and
  social platforms strip metadata, conventional editing software may contain AI
  features, and old or obscure generators may not identify themselves. This
  signal is strong when positive provenance evidence exists but weak when it does
  not.

The metadata analyzer will apply these rules in order:

1. Conflicting explicit AI and verified-human evidence returns `0.5` with a
   `conflicting_metadata` flag.
2. A non-empty `generator` field, a known generator name in `software`, or a
   verified credential claiming `ai_generated` returns `0.98`.
3. A verified credential claiming `human_created` returns `0.02`.
4. Capture-device metadata without an AI indicator returns `0.40`; it is only
   weak human-leaning evidence because camera metadata can be copied.
5. Conventional editing software, missing metadata, or anything inconclusive
   returns `0.5`.

Known generator indicators will initially include `midjourney`, `dall-e`,
`stable diffusion`, `firefly`, `flux`, `comfyui`, and `automatic1111`, compared
case-insensitively. The application will remove client-supplied credential
metadata and inject a `verified` claim only after its credential store confirms
active status, expiration, and creator ownership. The course verification
challenge is not cryptographic identity proof; the response and README will state
that limitation. The signal returns:

```json
{
  "ai_likelihood": 0.5,
  "evidence_level": "strong | weak | none | conflicting",
  "indicators": []
}
```

The signals are distinct because the LLM evaluates meaning and style
holistically, the stylometric analyzer uses explicit numerical structure, and the
provenance analyzer examines origin evidence. Agreement is useful evidence, but
none of the signals alone proves authorship.

## Planned Stretch Features

### Ensemble detection

Every submission runs through all three signals. Scores use a weighted average,
with weights chosen according to what each signal can genuinely say about the
submitted content:

| Content type | Groq LLM | Stylometric | Provenance metadata |
| --- | ---: | ---: | ---: |
| Text | 0.50 | 0.35 | 0.15 |
| Image description + metadata | 0.15 | 0.05 | 0.80 |

For text, the semantic and structural signals carry most of the evidence. For an
image submission, metadata carries most of the weight because description style
is not reliable evidence about how the pictured artwork was made. An absent or
inconclusive metadata signal contributes the neutral score `0.5`, pulling the
result toward `uncertain` rather than toward either attribution. These chosen
weights are the implementation contract. If testing later justifies changing
them, the reason and before/after results must be recorded in this document.

### Multi-modal support

The second supported content type will be `image`. To keep the stretch feature
small and auditable, the endpoint will accept an image description and structured
source metadata rather than a binary image upload. The response will clearly call
the result a metadata-based provenance assessment, not direct visual AI
detection. This follows the assignment's image-description or structured-metadata
scope while avoiding the unsupported claim that text about an artwork can prove
who made the pixels.

### Provenance certificate

The system will issue a server-managed **Verified Human** credential through an
additional two-step verification flow rather than trusting a client-supplied
`"verified": true` metadata flag:

1. `POST /verification/challenge` accepts a `creator_id` and returns a
   short-lived challenge ID, a plain-language challenge prompt, and its
   expiration time.
2. `POST /verification/complete` accepts the same creator ID, challenge ID,
   challenge answer, a 20–1,000 character description of the creator's process,
   and an explicit `human_attestation: true`.
3. The server checks ownership, expiration, one-time use, the challenge answer,
   process-description length, and attestation before issuing a random
   credential ID valid for 30 days.
4. A later `POST /submit` may include `human_credential_id`. The server—not the
   client—looks up the credential, confirms that it is active, unexpired, and
   owned by `creator_id`, and only then supplies verified-human evidence to the
   provenance signal.

The submission response will preserve the required attribution label and add a
separate `provenance_certificate` object containing the credential ID, status,
issue and expiration times, and the display badge text `Verified Human`. This
keeps evidence of creator verification separate from the automated
content-origin estimate: a verified person can still use AI, so the badge must
not silently overwrite the classification. Invalid, expired, reused, or
different-owner credentials will be rejected rather than treated as human proof.

This local verification demonstrates credential lifecycle, ownership, display,
and auditability; it is not identity proof or a guarantee that every submitted
artifact was made without AI. A production system would use authenticated
accounts, stronger liveness or reviewer checks, revocation, and cryptographically
signed portable credentials.

### Analytics dashboard

The system will add `GET /analytics` for structured metrics and `GET /dashboard`
for a simple human-readable view. Both are computed from saved submissions and
appeal records, never from invented demo values. The dashboard will show:

- **Detection patterns:** counts and percentages for `likely_ai`, `uncertain`,
  and `likely_human`, plus content-type counts.
- **Appeal rate:** unique appealed submissions divided by total submissions,
  with both numerator and denominator displayed. With no submissions, the rate
  is `0.0` rather than undefined.
- **Additional metric:** average confidence, accompanied by the count and rate
  of submissions carrying a server-validated Verified Human credential.

The JSON contract will include `generated_at`, `total_submissions`,
`attribution_counts`, `attribution_percentages`, `content_type_counts`,
`average_confidence`, `appealed_submissions`, `appeal_rate`,
`verified_human_submissions`, and `verified_human_rate`. The HTML dashboard will
render the same values in summary cards and tables. For this course project the
view is unauthenticated for grading visibility; production analytics would
require authorization and privacy controls.

## Confidence Scoring and Uncertainty

### Score meaning

Every signal and the final `confidence` field use the same direction:

- `0.0` means the available evidence strongly resembles human-created content.
- `0.5` means the evidence is neutral, missing, or balanced.
- `1.0` means the available evidence strongly resembles AI-generated content.

The number is a heuristic AI-likelihood estimate, not a statistically calibrated
probability and not proof of authorship. In particular, `0.60` means the combined
signals lean somewhat toward AI but remain too inconclusive for an AI label. It
does **not** mean the system has proven a 60 percent probability that AI created
the work.

### Combination formula

After each signal is clamped to `0` through `1`, the scorer uses the documented
content-type weights:

```text
text_score =
    (0.50 × llm_ai_score)
  + (0.35 × stylometric_ai_score)
  + (0.15 × provenance_ai_score)

image_score =
    (0.15 × description_llm_ai_score)
  + (0.05 × description_stylometric_ai_score)
  + (0.80 × provenance_ai_score)
```

The weighted result is clamped to `0` through `1`. The implementation then creates
the canonical two-decimal score with
`Decimal(str(raw_score)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)`.
Attribution mapping, storage, the API response, and label generation all use that
same canonical score, preventing a displayed `0.25` from receiving the label for
an unseen `0.2500001`. Neutral metadata contributes `0.5`, which reduces
unjustified certainty without treating missing metadata as human evidence.
Short-text reliability is handled inside the stylometric signal before
combination.

### Attribution thresholds

The mapper uses an intentionally wide uncertainty range because a false
AI accusation is more harmful on a creative platform than failing to identify
some AI-generated work:

| Final AI-likelihood score | Attribution | Reader interpretation |
| --- | --- | --- |
| `0.00`–`0.25` | `likely_human` | Strong human-leaning evidence |
| `0.26`–`0.79` | `uncertain` | Mixed, weak, or incomplete evidence |
| `0.80`–`1.00` | `likely_ai` | Strong AI-leaning evidence |

In code, canonical scores `<= 0.25` map to `likely_human`, canonical scores
`>= 0.80` map to `likely_ai`, and every other score maps to `uncertain`. Boundary
tests will cover raw values `0.25`, `0.2500001`, `0.255`, `0.26`, `0.795`, and
`0.80` so quantization behavior is intentional rather than dependent on Python's
default binary-float rounding.

### Validation plan

Before accepting the weights as meaningful, the implementation will record each
individual signal and final score for at least the four required text cases:
clearly AI-like prose, casual human prose, formal human prose, and lightly edited
AI prose. The expected result is that the first reaches or approaches
`likely_ai`, the casual human sample reaches or approaches `likely_human`, and
both borderline cases remain nearer the uncertainty band.

Testing will add this deliberately mixed fifth case, intended to land between
`0.55` and `0.70`:

> "Remote work presents meaningful benefits, including flexibility and reduced
> commuting time. Still, by Thursday the apartment feels way too quiet, and I
> kind of miss the office coffee machine."

Regardless of natural-input variability, direct mapper tests will prove that a
canonical score of `0.51` produces the uncertain label while `0.95` produces the
high-confidence AI label. This directly verifies that midrange and extreme scores
have meaningfully different user-facing outcomes.

The stretch path will add at least three image-metadata cases: explicit known
generator metadata should score `likely_ai`, a server-validated Verified Human
credential should score `likely_human`, and missing metadata should remain
`uncertain`. A fourth image case with capture-device metadata but no verified
credential should also remain `uncertain`, confirming that the `0.40` metadata
score cannot establish human authorship by itself. If a result violates those
expectations, the individual outputs will be inspected before any threshold or
weight is changed. Any tuning will be documented rather than silently chosen to
make one example pass.

## False-Positive Scenario

A human author may submit formal or highly edited prose that the detectors find
AI-like. The combined score is an AI-likelihood estimate, not a claim of certainty.
To reflect that asymmetry, the system will require stronger evidence to return
`likely_ai` than it requires to avoid that result. The threshold design is:

- `0.00` through `0.25`: `likely_human`
- above `0.25` but below `0.80`: `uncertain`
- `0.80` through `1.00`: `likely_ai`

For example, a combined score of `0.76` remains `uncertain`, even though it leans
toward AI, because a false accusation is more harmful than missing some AI text.
All labels will describe an automated estimate rather than state authorship as a
fact. An AI-leaning label will also make clear that the creator can appeal.

If a human work does cross the `0.80` threshold, the creator can send its content
ID and reasoning to `POST /appeal`. The system finds the original decision,
changes the submission status from `classified` to `under_review`, and appends an
appeal event containing the reasoning and a snapshot of the original result. It
does not erase or silently replace the decision. The response confirms the review
status, allowing the platform to show readers that the automated result is being
contested. A real deployment would authenticate the creator; this course project
will treat possession of the content ID as the simplified appeal mechanism.

## Transparency Label Design

The label generator has exactly three attribution variants. `{ai_percent}` is the
final AI-likelihood score multiplied by 100 and rounded to the nearest whole
percent. `{human_percent}` is `(1 - final_score) × 100`, also rounded to the
nearest whole percent. The wording and punctuation below are the canonical
templates that the implementation and README must reproduce.

### High-confidence AI

> "AI involvement likely — Automated analysis found strong patterns associated
> with AI-generated content (AI-likelihood estimate: {ai_percent}%). This is an
> estimate, not proof, and the creator may appeal."

### High-confidence human

> "Human authorship likely — Automated analysis found strong patterns associated
> with human-created content (human-likelihood estimate: {human_percent}%). This
> is an estimate, not proof."

### Uncertain

> "Origin uncertain — Automated analysis could not reliably determine whether
> this content was created by a human or AI (AI-likelihood estimate:
> {ai_percent}%). Treat this result as inconclusive."

### Concrete rendered examples for the README

At a final score of `0.84`, the exact rendered AI label is:

> "AI involvement likely — Automated analysis found strong patterns associated
> with AI-generated content (AI-likelihood estimate: 84%). This is an estimate,
> not proof, and the creator may appeal."

At a final score of `0.12`, the exact rendered human label is:

> "Human authorship likely — Automated analysis found strong patterns associated
> with human-created content (human-likelihood estimate: 88%). This is an
> estimate, not proof."

At a final score of `0.60`, the exact rendered uncertain label is:

> "Origin uncertain — Automated analysis could not reliably determine whether
> this content was created by a human or AI (AI-likelihood estimate: 60%). Treat
> this result as inconclusive."

The README will include both the canonical templates and these fully resolved
strings so the grader can see the verbatim displayed wording without interpreting
template variables.

The label uses cautious terms such as “likely,” “estimate,” and “inconclusive.”
It never states that the system detected authorship as a fact. For image
submissions, the response also includes `analysis_scope:
"image_description_and_metadata"` so the platform does not imply that raw pixels
were inspected. An appeal changes the separate status to `under_review`; it does
not create a fourth attribution label or erase the original label.

## API Surface

### `POST /submit`

Accepts a text submission:

```json
{
  "content_type": "text",
  "text": "The text to analyze",
  "metadata": {},
  "creator_id": "creator-123"
}
```

`content_type` defaults to `text` so the required minimal request containing only
`text` and `creator_id` continues to work. It also accepts an image provenance
submission:

```json
{
  "content_type": "image",
  "description": "A digital painting of a city in heavy rain",
  "metadata": {
    "software": "example application",
    "generator": null,
    "capture_device": null,
    "edit_history": [],
    "credential": {
      "claim": "human_created | ai_generated | unknown",
      "verified": false
    }
  },
  "creator_id": "creator-123"
}
```

For text mode, `text` and `creator_id` are required and `metadata` defaults to an
empty object. For image mode, `description`, `creator_id`, and a metadata object
are required. IDs must be trimmed strings of 1–100 characters; text is limited to
10,000 characters; image descriptions to 2,000 characters; and serialized
metadata to 10,000 characters. Unknown metadata keys are ignored rather than
treated as evidence.

Returns on success:

```json
{
  "content_id": "generated-uuid",
  "content_type": "text | image",
  "analysis_scope": "full_text | image_description_and_metadata",
  "attribution": "likely_ai | likely_human | uncertain",
  "confidence": 0.84,
  "label": "Plain-language transparency label",
  "status": "classified",
  "signals": {
    "llm_score": 0.88,
    "stylometric_score": 0.78,
    "provenance_score": 0.5
  }
}
```

`confidence` is specifically an AI-likelihood score: values near 1 indicate
stronger AI-like evidence, values near 0 indicate stronger human-like evidence,
and values in the middle communicate uncertainty. Invalid input returns `400`,
rate-limit violations return `429`, and a detector failure will return a service
error rather than silently bypass required signals.

All errors use:

```json
{
  "error": {
    "code": "machine_readable_code",
    "message": "Plain-language explanation"
  }
}
```

### `POST /appeal`

Accepts:

```json
{
  "content_id": "existing-uuid",
  "creator_reasoning": "Why the creator believes the result is incorrect"
}
```

Returns on success:

```json
{
  "content_id": "existing-uuid",
  "status": "under_review",
  "message": "Appeal received. The original automated attribution remains recorded and is now under review.",
  "review_notice": "This automated attribution is under review following a creator appeal."
}
```

Missing fields return `400`; an unknown content ID returns `404`; and an already
appealed submission returns a conflict response instead of creating duplicate
appeals. `review_notice` is a separate platform-visible status message, not a
fourth attribution label. Because no `GET /content/<content_id>` endpoint is
planned, the current status is visible through the appeal response and subsequent
`GET /log` output; the saved original label remains unchanged.

### `GET /log`

Accepts no request body. It returns recent structured audit events for grading and
local inspection:

```json
{
  "entries": [
    {
      "event_type": "classification",
      "content_id": "generated-uuid",
      "creator_id": "creator-123",
      "timestamp": "ISO-8601 timestamp",
      "content_type": "text",
      "analysis_scope": "full_text",
      "attribution": "uncertain",
      "confidence": 0.6,
      "signals": {
        "llm": {
          "score": 0.67,
          "rationale": "Concise model rationale",
          "indicators": ["observed pattern"]
        },
        "stylometric": {
          "score": 0.57,
          "metrics": {
            "sentence_cv": 0.31,
            "mattr": 0.78,
            "expressive_punctuation_rate": 0.25
          }
        },
        "provenance": {
          "score": 0.5,
          "evidence_level": "none",
          "indicators": []
        }
      },
      "weights": {
        "llm": 0.5,
        "stylometric": 0.35,
        "provenance": 0.15
      },
      "label": "Resolved transparency label text",
      "status": "classified"
    },
    {
      "event_type": "appeal",
      "content_id": "generated-uuid",
      "creator_id": "creator-123",
      "timestamp": "later ISO-8601 timestamp",
      "status": "under_review",
      "appeal_reasoning": "The creator's exact submitted reasoning",
      "original_decision": {
        "attribution": "uncertain",
        "confidence": 0.6,
        "status": "classified"
      }
    }
  ]
}
```

This full shape is the contract supplied during M3 so the initial audit helper
does not accidentally omit fields needed later. Early M3 entries may use
placeholders for signals not implemented yet, but M4 replaces them with all three
real results. In a real deployment this endpoint would require administrative
authorization.

### `POST /verification/challenge`

Accepts:

```json
{
  "creator_id": "creator-123"
}
```

Returns a random `challenge_id`, a prompt, and an `expires_at` timestamp. The
challenge is creator-bound, expires after ten minutes, and can be completed only
once.

### `POST /verification/complete`

Accepts:

```json
{
  "creator_id": "creator-123",
  "challenge_id": "generated-uuid",
  "challenge_answer": "the requested answer",
  "process_description": "I drafted the work, revised it, and retained my source material.",
  "human_attestation": true
}
```

On success it returns a server-issued credential:

```json
{
  "credential_id": "generated-uuid",
  "creator_id": "creator-123",
  "status": "active",
  "badge": "Verified Human",
  "verification_method": "interactive_challenge_and_process_attestation",
  "issued_at": "ISO-8601 timestamp",
  "expires_at": "ISO-8601 timestamp"
}
```

Malformed input uses `400`, an incorrect or expired challenge uses `400`, and a
challenge belonging to another creator uses `403`. Completing an already-used
challenge returns `409`.

### `GET /analytics`

Returns database-derived detection counts and percentages, content-type counts,
average confidence, unique appeal count and rate, and Verified Human credential
usage count and rate. Empty databases return zero-valued metrics.

### `GET /dashboard`

Returns an HTML view of the same analytics, including summary cards and
detection/content-type tables. It does not make a second copy of the metrics;
both views use the same database aggregation helper.

## Appeals Workflow

### Eligibility and input

Only the original creator should appeal a result. Authentication is outside this
course project's scope, so the demonstration treats knowledge of the unguessable
content UUID as the creator's capability. A production system would authenticate
the user and compare that identity with the saved `creator_id`.

The creator submits `content_id` and `creator_reasoning` to `POST /appeal`.
Reasoning must be a non-empty string between 10 and 2,000 characters after
trimming. The creator may appeal any attribution category, not only `likely_ai`.

### State transition and logging

The endpoint performs the following steps in one SQLite transaction:

1. Validate the request and find the original submission.
2. Return `404` if the content ID does not exist.
3. Return `409` if its status is already `under_review`.
4. Copy the original attribution, final score, all signal results, label, and
   classification timestamp into the new appeal audit event.
5. Add the creator's exact reasoning and the appeal timestamp to that event.
6. Change the submission status from `classified` to `under_review`.
7. Commit both changes and return confirmation.

The appeal does not trigger automatic reclassification, change the score, or
delete the classification event. Its response includes the separate
platform-visible notice, “This automated attribution is under review following a
creator appeal.” The original attribution label remains available for audit, but
the platform should present the review notice alongside it while status is
`under_review`.

### Human review view

A reviewer opening the under-review queue would see the content ID, creator ID,
content type, original text or image description, submitted metadata, original
attribution and label, combined and individual scores, signal rationales or
metrics, classification time, appeal time, and creator reasoning. The required
course implementation exposes the structured appeal through `GET /log`; an
authenticated reviewer UI and final `approved` or `denied` resolution are outside
scope.

## Anticipated Edge Cases

1. **A repetitive poem with short lines:** Sentence segmentation, vocabulary
   diversity, and repetition may resemble uniform AI output even when the poem is
   human. Few conventional sentences lower stylometric reliability and pull that
   signal toward `0.5`; the wide uncertainty band prevents a weak pattern from
   becoming an accusation.
2. **Formal academic or non-native-English prose:** Consistent grammar, cautious
   transitions, and low punctuation variation may cause both text detectors to
   lean AI. The conservative `0.80` AI threshold and appeal path mitigate, but do
   not eliminate, this false-positive risk.
3. **Very short text, such as a title or two-line caption:** There is too little
   evidence for stable stylometrics or a reliable LLM judgment. The reliability
   adjustment pulls the structural score toward neutral; the overall result
   should usually be `uncertain`.
4. **Human-edited AI output:** Added anecdotes, typos, contractions, and varied
   rhythm can fool both text signals into leaning human. With no provenance
   metadata, the system may produce a false negative because it cannot recover
   hidden editing history.
5. **A screenshot or social-media export of AI artwork:** The platform may strip
   all generator metadata. The provenance signal returns `0.5`, and the image
   result remains uncertain because this project does not inspect pixels.
6. **Forged or conflicting image metadata:** A creator may remove an AI generator
   field or add camera information. Explicitly conflicting evidence returns
   neutral with a flag, but convincing forged metadata may still fool the system.
7. **Artwork exported from software that offers optional generative features:**
   A Photoshop or similar software name alone does not prove AI use. Conventional
   editor names therefore return neutral unless a more specific generator or
   credential field is present.
8. **Description/content mismatch:** An image description may itself be
   AI-written even when the artwork is human, or vice versa. Description signals
   receive only 20 percent of image-mode weight in total and the response clearly
   identifies the limited analysis scope.

## Storage and Audit Log

SQLite will use a `submissions` table for current state and an `audit_events`
table for immutable history.

The `submissions` record contains:

- `content_id` UUID primary key
- `creator_id`
- `content_type`
- original text or image description
- structured metadata JSON
- `analysis_scope`
- all individual signal outputs and supporting metrics/evidence as JSON
- combined confidence, attribution, and exact label
- current status and classification timestamp

Each `audit_events` record contains an event UUID, content ID, event type
(`classification` or `appeal`), ISO-8601 UTC timestamp, resulting status, and a
structured JSON snapshot. Classification events include all three signal results,
weights, combined score, attribution, and label. Appeal events include the
original decision snapshot plus the creator reasoning. Audit records are appended
and never overwritten; updating the current submission status does not alter the
original classification event.

`GET /log` returns newest events first and defaults to the most recent 50, with a
maximum of 100. Raw content may be omitted from the public demonstration response
while IDs, scores, decisions, and appeal evidence remain visible for grading.

## Rate Limiting Plan

`POST /submit` will use the remote IP address as its local-development key and the
documented limits `10 per minute;100 per day`. Ten per minute supports normal
testing and a writer submitting several drafts, while blocking a rapid automated
flood. One hundred per day is generous for an individual creator but limits
sustained free-tier API abuse. Flask-Limiter will use `memory://` locally; a real
multi-process deployment would require shared persistent rate-limit storage.

Rate limiting applies before external model work so rejected requests do not
consume Groq quota. A violation returns HTTP `429`. Input-validation errors use
`400`, unknown content IDs use `404`, duplicate appeals use `409`, and unavailable
detectors use `503`, all with a consistent JSON error body.

## AI Tool Plan

### M3: Submission endpoint and first signal

- **Context supplied:** `Architecture`, `API Surface`, `Signal 1: Groq LLM
  classification`, and the classification portions of `Storage and Audit Log`.
- **Requests:** Use three small prompts rather than one large generation:
  1. Generate only the Flask skeleton, input validation, and a hardcoded
     `POST /submit` response matching the API contract.
  2. After the route works, generate SQLite initialization, the classification
     audit helper, and `GET /log` using the full documented event shape.
  3. After persistence works, generate the standalone Groq function with strict
     JSON parsing and one controlled retry, then integrate it into `/submit`.
- **Review and verification:** Check each phase before requesting the next. First
  verify validation, status codes, UUID generation, and the hardcoded response.
  Next submit multiple requests and verify structured events through `GET /log`.
  Finally call the Groq function directly with several AI-like and human-like
  inputs, confirm scores stay within `0`–`1`, deliberately test malformed model
  output, and only then connect the function to the endpoint.

### M4: Additional signals and confidence scoring

- **Context supplied:** all three `Detection Signals`, `Confidence Scoring and
  Uncertainty`, `Planned Stretch Features`, and the submission architecture
  diagram.
- **Request:** First generate the standalone stylometric function and the required
  two-signal scoring path using `0.60 × LLM + 0.40 × stylometric`. After that
  baseline passes independently, generate the provenance-metadata function,
  replace the temporary formula with the final content-type-specific three-signal
  weighting, and add image-description request handling for the two planned
  stretch features.
- **Review and verification:** Manually compare each formula, boundary, and weight
  with this spec. Run the four required text cases plus the deliberately mixed
  fifth case and inspect every raw metric, individual score, and combined result
  rather than only the label. The planned MATTR comparison was completed before
  integration and the better-separating inverted direction was documented in the
  detection-signal section. Then test explicit
  AI-generator, server-validated human, capture-device, missing, and conflicting
  image metadata. Confirm audit events contain all three scores and that image
  responses declare their limited analysis scope.

### M5: Production layer

- **Context supplied:** `Transparency Label Design`, `Appeals Workflow`, `Rate
  Limiting Plan`, `Storage and Audit Log`, the API contracts, and both architecture
  diagrams.
- **Request:** Generate the exact label-mapping function, transactional
  `POST /appeal` endpoint, Flask-Limiter configuration, and final structured audit
  behavior without changing the established score semantics or endpoint fields.
- **Review and verification:** Unit-test raw values `0.25`, `0.2500001`, `0.255`,
  `0.26`, `0.795`, and `0.80` through canonical quantization and label mapping;
  compare returned label text character-for-character with the three templates.
  Directly confirm `0.51` is uncertain and `0.95` is likely AI. Submit an appeal,
  verify the platform review notice, and confirm the status changes to
  `under_review` while both the original classification and appeal remain in
  `GET /log`. Send 12 rapid submissions and confirm requests beyond the per-minute
  limit return `429`, then preserve representative evidence for the README.

## M4 Calibration Results

The five fixed text samples were run through the live Groq signal and the
standalone stylometric signal. The two-signal baseline uses the required
`0.60/0.40` weighting. The final text ensemble adds neutral missing metadata at
the documented `0.50/0.35/0.15` weights.

| Case | Groq | Stylometric | Two-signal baseline | Final ensemble | Final attribution |
| --- | ---: | ---: | ---: | ---: | --- |
| Clearly AI-like | 0.700 | 0.597 | 0.66 | 0.63 | `uncertain` |
| Clearly human-like | 0.200 | 0.225 | 0.21 | 0.25 | `likely_human` |
| Formal human borderline | 0.400 | 0.541 | 0.46 | 0.46 | `uncertain` |
| Edited AI borderline | 0.300 | 0.535 | 0.39 | 0.41 | `uncertain` |
| Mixed midrange | 0.200 | 0.568 | 0.35 | 0.37 | `uncertain` |

The required two-signal pipeline separates the clear samples by `0.45`; the final
three-signal text ensemble separates them by `0.38` while pulling unsupported
metadata cases toward uncertainty. The clearly AI-like sample remains uncertain
at `0.63` rather than crossing the conservative `0.80` threshold. This is
intentional: one templated paragraph is not strong enough evidence for the
system's most consequential label. The three ambiguous samples also remain in the
uncertain range, as intended.

Automated image-mode checks cover explicit generator metadata (`0.88`,
`likely_ai`), a server-validated human credential (`0.12`, `likely_human`), and
missing metadata (`0.50`, `uncertain`). These confirm that all three categories
are reachable while absent provenance never counts as human proof.