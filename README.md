# CareLine Nigeria

CareLine is a phone service for maternal and child health coordination. A caller speaks to the agent over a regular phone call, explains what is happening, and gives their current area and a nearby landmark if they know one. CareLine uses that information to look for a suitable facility, check whether the chosen facility can receive the caller, and send the facility's details by SMS if the caller agrees. It can also call the person back and continue the episode from where the previous call stopped.

The main idea is to keep the phone conversation natural while making the rules that control what happens next explicit in the backend. The voice model handles the conversation. The application services decide which actions are available, what permissions they need, and which records should be written. A facility appearing in the directory means it was eligible to be offered for the requested capability. Its consultation response is a separate record that tells us whether staff said they could receive the caller.

The project has two Python entry points. The voice worker joins LiveKit SIP rooms and runs the conversation. The jobs process delivers queued SMS messages, places eligible callbacks, and runs outbox retention. They use the same database. Redis can wake the jobs process between polls.

## How the project started

I built CareLine for a hackathon, and I'm now revamping it to see how I can make the call flow and the backend better. The project is still very much in development, and there's a lot to tweak and fix. The current workflow uses dummy data to show how the agent can handle a call, find a facility, and follow up.

One idea I’m still exploring is how a voice agent could support an electronic health record (EHR) workflow. For example, functions connected to a specific EHR could let the agent look up the right patient record after confirming the caller's identity, read information relevant to the call, book an appointment, or record the outcome so staff can pick up where the agent stopped. CareLine demonstrates the idea with dummy data. Connecting it to a real EHR would require more work for that system, including deciding what each function can read or write and when staff need to step in.

## How a call works

### 1. Start the call and create the episode

The LiveKit SIP dispatch rule creates an individual room and dispatches the agent whose name matches `CARELINE_AGENT_NAME`. The worker waits for the SIP participant, reads the call ID and incoming number, and checks the job metadata. Empty metadata means a new inbound call. A callback request ID tells the worker to load the earlier episode.

On an inbound call, CareLine creates an episode with the SIP call ID and an HMAC-SHA-256 lookup key derived from the incoming number. That lets it look up a saved profile without storing the raw number as the episode's lookup key. The active call state still needs the number for tasks such as sending the facility details to the current handset or saving the number with permission.

If the lookup finds a named profile, the agent asks whether it is speaking to that person. A shared phone can belong to a household, so a number match alone is insufficient to attach the saved profile to this episode. The person on the phone confirms their identity before the agent uses the saved profile. [Session setup](src/careline/agent/session.py)

### 2. Record permissions, care need, and location

Permissions are stored by purpose. The backend keeps the latest answer for each purpose in the episode and writes an audit event when it records a decision.

| Purpose | What it authorizes |
| --- | --- |
| `current_session` | Help during the current call. The voice tool accepts a clear request for care after the opening as agreement for this purpose. |
| `profile_persistence` | Keep the current SIP number and an optional name on a caller profile for future use. |
| `handoff_disclosure` | Tell the chosen facility the permitted details after staff confirm they can receive the caller. |
| `future_communications` | Send the selected facility's details to the caller by SMS. |

CareLine records the caller's own description and a supported care capability separately. It also saves the spoken area and optional landmark. The backend reevaluates the episode after these updates. The next action can ask for a missing care need or location, request a destination choice, request the disclosure decision, or start the facility consultation. Candidate offers are rebuilt when the caller changes their care need or location. [Episode service](src/careline/application/episodes.py) · [Coordination readiness](src/careline/application/coordination_readiness.py)

### 3. Assess the conversation as it develops

GPT-Live handles the audio conversation. `CARELINE_BACKEND_MODEL` configures the Responses model used for tool work. The worker turns off parallel tool calls so a tool can see the episode update made by the preceding one. Silero supports speech detection for interruptions.

Each caller message schedules a separate Decisions model assessment against the conversation so far. A lock sequences the assessments for a call. The model returns urgency and uncertainty probabilities, and the application applies and stores the decision. Once an episode is marked urgent, later assessments keep it urgent. When urgency or uncertainty crosses its threshold, the worker adds the corresponding context to the voice session. If an assessment fails, the last saved result stays in place. The thresholds are provisional and the test suite verifies application behavior. Clinical use requires clinical validation of the prompts, thresholds, and directory. [Triage task](src/careline/agent/triage.py) · [Urgency rule](src/careline/domain/triage.py)

### 4. Find a facility and confirm the caller's choice

The registry supplies the capabilities and referral eligibility for each facility. Routing filters the registry first, then ranks eligible candidates using the caller's location. The static provider looks up spoken areas from the local data file and estimates travel from straight-line distance. The Google provider resolves the area and landmark through Places and estimates driving time and distance through Routes. Google data is used for location and travel estimates. The runtime registry remains the source for which facilities CareLine may offer.

The agent presents up to three ranked candidates at first. It can only save a choice from the offers it has made on that call. If a consultation fails, the caller can choose another facility. When the agent asks for a new offer, routing excludes facilities already offered on the call or chosen earlier in the episode. [Routing service](src/careline/application/routing.py) · [Registry data](data/README.md)

### 5. Call the facility and record the outcome

With facility calling enabled, CareLine starts a separate SIP call in a different LiveKit room. The original caller stays in their room while the facility agent asks staff if they can receive the caller. The opening uses the care category. The facility agent can share the caller-specific notes after a positive response and a recorded disclosure grant.

The consultation result and any disclosure are recorded separately. A recorded handoff includes the referral and a transfer packet containing the details that were actually shared. If staff decline or cannot be reached, the workflow can offer another facility. When facility calling is disabled for development, the result is `not_contacted` and the workflow can complete without a referral. [Facility call](src/careline/agent/facility_call.py) · [Coordination service](src/careline/application/coordination.py)

### 6. Send the details or resume by phone

When the caller agrees to receive the details, the voice tool queues a message with the selected facility's name, address, and landmark when available. The outbox returns a message ID and status. The jobs process claims the row with a time-limited lease and sends it through the configured provider. A failed attempt becomes eligible again after a bounded backoff. A message that uses up its configured attempts is marked `dead_letter`. The agent checks for `delivered` before reporting that the SMS was sent. Here, delivery means the provider accepted the HTTP request. [SMS request](src/careline/application/facility_details.py) · [Outbox delivery](src/careline/application/outbox_delivery.py)

A callback request waits until the active call ends. A dropped call can also create a recovery callback when the episode still needs coordination, the caller has a confirmed profile with a saved number, current-call permission is in place, and no eligible callback is already coming. On a retryable failure or unanswered call, the jobs process waits the configured time before another dial. A callback opens a fresh room with the request ID in the agent's dispatch metadata. CareLine asks for the intended person before disclosing the prior episode summary. [Callbacks](src/careline/application/callbacks.py) · [LiveKit dialer](src/careline/infrastructure/callback_dialer.py)

## Get the project running

Run the commands from the repository root. Python 3.11 or later is supported. Use `uv` to install the locked dependencies and run the Python commands.

### 1. Install and run the offline checks

```bash
uv sync --locked
uv run pytest
```

The default test run excludes the `external` marker. The tests create their own SQLite databases and use fakes at the phone and provider boundaries. They do not need the developer's `.env` or a live SIP trunk.

### 2. Configure the local database and voice worker

Copy `.env.example` to `.env` if you are setting up a fresh checkout. SQLite is the default. In your local copy, remove the `FACILITY_CONTACT_PHONE_OVERRIDE` setting if you do not need an override. This setting is optional and its phone-number validation rejects an explicit blank value. If you enable facility calling during a rehearsal, set it to a Nigerian E.164 handset you control. The bundled registry contains demo capabilities and no facility dial numbers.

Set the LiveKit connection and OpenAI credentials for the voice run, and set a stable `CALLER_LOOKUP_HMAC_SECRET` so the same saved number can be found on later calls. Use the same database URL and caller-lookup secret across the processes in the same environment. For a local rehearsal with no real SMS or callbacks, set `OUTBOX_DELIVERY_ENABLED=false` and keep `TELEPHONY_CALLBACK_ENABLED=false`.

```bash
uv run alembic upgrade head
uv run python -m careline.agent.worker download-files
uv run python -m careline.agent.worker dev
```

`download-files` prepares the Silero model files. The worker runs until stopped and waits for jobs from LiveKit. Set up the SIP trunks and inbound dispatch rule using the [LiveKit configuration guide](config/livekit/README.md). Its example rule dispatches `careline-agent`, so update the name there if you use a different `CARELINE_AGENT_NAME`.

### 3. Start the jobs process in a separate terminal

```bash
uv run python -m careline.jobs
```

The jobs process initializes or checks storage, then starts the schedulers enabled in settings. The voice worker can still queue SMS and record callback requests while delivery or dispatch is disabled. If `REDIS_URL` is configured, a committed outbox insert signals the jobs process. Polling still determines when scheduled work becomes eligible and gives the process a way to pick up work when a wake-up is missed.

## Configuration by responsibility

| Area | Settings and what they control |
| --- | --- |
| LiveKit and SIP | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, and `CARELINE_AGENT_NAME` connect and identify the worker. `LIVEKIT_SIP_OUTBOUND_TRUNK_ID` and `LIVEKIT_SIP_OUTBOUND_NUMBER` configure the outbound SIP leg. |
| Model choices | `OPENAI_API_KEY`, `CARELINE_VOICE_MODEL`, `CARELINE_VOICE`, `CARELINE_BACKEND_MODEL`, `CARELINE_TRIAGE_MODEL`, and `CARELINE_MAX_TOOL_STEPS` control the live voice, tool turns, and independent assessment. |
| Storage and identity | `DATABASE_URL` selects the async database driver. `AUTO_CREATE_SCHEMA` controls the local table creation path. `CALLER_LOOKUP_HMAC_SECRET` is the key for stable caller-number lookup. Changing it changes the derived lookup keys. |
| Directory and travel | `FACILITY_REGISTRY_PATH` loads the operator's directory. `ROUTING_PROVIDER` selects static or Google routing. `SPOKEN_PLACES_PATH` supplies the static lookup. Google routing needs `GOOGLE_MAPS_API_KEY` with Places API (New) and Routes API access. |
| Facility consultation | `FACILITY_CALLING_ENABLED` enables the separate live consultation. `FACILITY_CONTACT_PHONE_OVERRIDE` is for controlled rehearsals and is disallowed in production. |
| SMS delivery | `SMS_PROVIDER` selects Sendchamp or Termii. Use the matching provider's URL, access key, sender and route or channel. The `OUTBOX_*` settings control polling, lease duration, batch size, concurrency and backoff. `SMS_MAX_ATTEMPTS` bounds attempts per new message. |
| Callbacks | `TELEPHONY_CALLBACK_ENABLED` starts callback dispatch. `CALLBACK_DISPATCH_*` controls dispatch polling and batch size, and `CALLBACK_MAX_DIALS` and `CALLBACK_RETRY_MINUTES` bound retries. |
| Retention | `RETENTION_*` controls how often and how many completed outbox rows are purged, and how old those rows have to be. |

[Settings definitions](src/careline/config.py) · [Environment template](.env.example)

For a PostgreSQL deployment, install the driver with `uv sync --locked --extra postgres`, use a `postgresql+asyncpg://...` URL, and apply Alembic migrations before starting both processes with `AUTO_CREATE_SCHEMA=false`. With `ENVIRONMENT=production`, settings validation requires a real LiveKit configuration, a caller-lookup secret, OpenAI and SMS credentials, Google routing, and enabled facility calling, callbacks, and SMS delivery. Use a reviewed facility registry and the live provider settings for the intended deployment.

## How the state is stored

| Record | Why it exists |
| --- | --- |
| Episode snapshot | Holds the current caller context, care need, location, and coordination progress. The repository checks its revision before an update to catch stale writes. |
| Triage and permissions | Assessments have their own history. Permission rows store the latest decision for each purpose. |
| Profiles and number lookup | The profile holds contact details saved with permission. A separate lookup associates the hashed number with the profile. |
| Destinations, referrals, and transfer packets | Keep the chosen facility, the recorded handoff, and the exact text shared with the facility distinguishable in storage. |
| Episode events | Keep a sequenced audit timeline. Repository methods commit related state changes and their events together where they are part of one operation. |
| Outbox and maintenance leases | Persist delivery state, attempts, and schedules. Delivery claims and maintenance leases coordinate ownership between processes. |
| Callback requests and command keys | Track requests, state, dial count, and room. Idempotency keys associate a repeated request with the callback already created. |

The retention job deletes delivered and dead letter outbox rows whose last update is older than the configured cutoff. That policy is scoped to finished SMS outbox records. [Database models](src/careline/infrastructure/models.py) · [Repository](src/careline/infrastructure/repository.py) · [Migrations](migrations/README)

## Development checks

```bash
uv run ruff format --check src tests migrations
uv run ruff check src tests migrations
uv run mypy src/careline tests migrations
uv run pytest
```

To run the opt-in Decisions API cases, export `OPENAI_API_KEY` in the shell and run `uv run pytest -m external tests/test_triage_live.py`. Those tests call the external provider with synthetic call snippets. They exercise the provider contract and the application's classification rule on those inputs.
