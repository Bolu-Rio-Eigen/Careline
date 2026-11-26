# LiveKit SIP setup for CareLine

The inbound trunk is how the phone call reaches the LiveKit project. The dispatch
rule gives each inbound caller a separate room and starts the CareLine worker
for that room. The outbound trunk is used for facility consultations and
callbacks. Each outbound leg has its own room and a specific recipient.

The JSON files in this directory are templates. Make local copies without
`.example` in their names and replace the placeholders with the values for your
test project. The filled-in JSON files are ignored by Git.

## Values to fill in

| Placeholder | What to use |
| --- | --- |
| `PROVIDER_OWNED_E164_NUMBER` | The phone number provisioned with your SIP provider, written in E.164. |
| `SIP_PROVIDER_SIGNALING_ADDRESS` | The provider's SIP signaling hostname, with the scheme left out. |
| `LIVEKIT_OUTBOUND_TRUNK_ID` | The outbound trunk ID you get back from LiveKit. Use it in the outbound test participant config and as `LIVEKIT_SIP_OUTBOUND_TRUNK_ID` for CareLine. |
| `TEST_HANDSET_E164_NUMBER` | A handset you control that can receive the outbound test call. You can also use it as the facility contact override for a controlled rehearsal. |

Supply SIP authentication through your local environment. Keep purchased-number
credentials in your provider configuration.

## Create the trunks and dispatch rule

```bash
lk cloud auth
lk sip inbound create config/livekit/inbound-trunk.json \
  --auth-user "$SIP_AUTH_USERNAME" \
  --auth-pass "$SIP_AUTH_PASSWORD"

lk sip outbound create config/livekit/outbound-trunk.json \
  --auth-user "$SIP_AUTH_USERNAME" \
  --auth-pass "$SIP_AUTH_PASSWORD"

lk sip dispatch create config/livekit/dispatch-rule.json
```

If the inbound provider uses source IP authentication, configure its permitted
sources and the LiveKit SIP endpoint in the provider setup. The inbound username
and password flags are for providers that use those credentials.

The dispatch rule uses the dashboard JSON editor shape. Its top-level fields
are `name`, `rule`, and `roomConfig`. It creates individual rooms with a
`careline-call-` prefix and dispatches the agent named `careline-agent`. Keep
that name in sync with `CARELINE_AGENT_NAME`. The example omits a trunk
restriction, so the rule applies to inbound trunks across the project. In a
shared project, configure the rule for the CareLine trunk explicitly.

## Verify the setup

```bash
lk sip inbound list
lk sip outbound list
lk sip dispatch list
lk sip participant create config/livekit/outbound-test-participant.json
```

The participant command checks whether the outbound trunk can reach the test
handset. For the end-to-end inbound test, start the voice worker and call the
provisioned number. If the test also checks queued texts or callbacks, start
the jobs process separately. [CareLine setup](../../README.md#get-the-project-running)
