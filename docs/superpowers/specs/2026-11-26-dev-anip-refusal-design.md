# `dev.anip/refusal`: design

Date: 2026-11-26. Status: draft for the owner's approval.

## Intent

When an MCP tool refuses a call today, the client gets `isError: true` and free text. A model can read the text; a client cannot act on it. `dev.anip/refusal` adds one structured object to that error result: what kind of refusal it is, what would resolve it, how a client may recover, and who can grant what is missing.

Why now: ANIP is frozen, and its ideas are meant to continue as MCP extensions. This is the first one built. It turns that claim into something that exists, and it is the piece that needs nobody's approval: a third-party extension under the owner's own prefix (`dev.anip`, from `anip.dev`).

What "done" means: a one-minute run anyone can watch. A toy MCP server refuses three different ways; the demo client handles each according to its recovery class (waits and retries; stops and asks a person; stops for good); and the harness confirms that the refused calls changed nothing.

Source material: `anip-protocol/anip` `docs/mcp-extension-mapping.md` (piece 2) and ANIP `SPEC.md` section 4.5.

## Goals

1. A short specification of the extension: negotiation, the object, normative rules for servers and for clients.
2. A reference implementation on the official MCP Python SDK: a server extension, a client extension and a client recovery helper.
3. A runnable demo (toy server and client) that shows the three recovery paths and the client's safety caps.
4. A harness check in `mcp-annotation-check`: a refused call must leave state unchanged.

## Non-goals

- Approval grants (the later `dev.anip/approval-grants` extension). In this version, `request_approval` tells the client who can approve; the client stops and tells a person. No grant is issued or redeemed.
- Delegation tokens, budgets, bindings, quotes: dropped with ANIP's wire protocol (see the mapping paper).
- A TypeScript implementation; publishing to PyPI; changes to ANIP's own runtimes or `anip-mcp`.
- Wrapping or modifying any real server (for example GitHub's).
- Announcing it. Nothing is posted until the Tool Annotations Interest Group engages with the earlier posts.

## Anti-goals (a failure even if it works)

- A client that obeys the object. The object comes from the server and is a claim; a hostile server must not be able to make a client retry forever, wait forever, widen its scopes or pester a person.
- A refusal that hides partial work. If clients retry after refusals, a tool that half-ran would run twice.
- Text and object that disagree. The model reads the text and may retry on its own; if the object says "terminal" and the text says "try again", the client's rules are bypassed through the model.
- A rival to MCP's authorization. Over HTTP, insufficient scope already has a defined answer (the 403 `insufficient_scope` challenge).

## Constraints

- Official MCP Python SDK `mcp` 2.3.x (`mcp>=2.3,<3`), whose extension interface (SEP-2133) is `mcp.server.extension.Extension` (tool-call interceptor) and `mcp.client.extension.ClientExtension`. Protocol revision 2026-07-28. Python 3.12 or later.
- Extension identifier `dev.anip/refusal`. Settings carry `{"revision": "0.1"}` so peers can detect a breaking change.
- MCP extensions are off by default: the server attaches the object only when the client advertises the extension.
- Licence Apache-2.0. No dependency on any ANIP package.
- Same working rules as the harness: never push to `main`, always a pull request; the owner merges.

## Approaches considered

- **A. Object in `_meta` on an ordinary error result (chosen).** The tool returns a normal `CallToolResult` with `isError: true` and text, plus `_meta["dev.anip/refusal"]`. Every client still gets the text; only clients that know the extension read the object. One code path.
- **B. A result type of its own, `resultType: "dev.anip/refusal"`, through the SDK's client claims.** The most SDK-native shape, and the SDK would let the client retry before the application sees the result. Rejected: clients without the extension still need plain text, so two code paths; and retries hidden inside the SDK contradict "a client must not obey the object".
- **C. Object in `structuredContent`.** Rejected: it clashes with any tool that declares an `outputSchema`.

The owner chose A, with four additions that are now rules below: refusing before execution is the main server API; acting on a refusal is opt-in on the client; text and object must agree; the object is attached only when the client advertises the extension.

## The specification

The specification is a Markdown document in the new repository (`spec/refusal.md`), written from this section. Normative words (MUST, SHOULD, MAY) as in RFC 2119.

### Negotiation

- A server that supports the extension lists it in its capabilities: `capabilities.extensions["dev.anip/refusal"] = {"revision": "0.1"}`.
- A client that supports it lists it in the client capabilities it sends: `capabilities.extensions["dev.anip/refusal"] = {"revision": "0.1"}`.
- A server MUST attach the refusal object only to results for a client that listed the extension. For other clients it returns the same error result without the object.
- A peer that sees a different `revision` treats the extension as not supported: a server attaches the object only when the client advertised the same revision, and a client reads objects only from a server that advertised the same revision.

### Validation (my call: strict)

An object is malformed if any of these holds: a required field is missing; `action` or `recoveryClass` is not one of the values below; the pair does not follow the mapping; a field not in the table appears (including ANIP's `retry`); `retryAfter` appears with an action other than `wait_and_retry`, or is negative or not finite; `requiredScopes` appears with an action other than `request_broader_scope`, or is not a list of 1 to 32 strings; `type` is not a short slug (`^[a-z][a-z0-9_]{0,63}$`); `grantableBy` or a scope is longer than 200 characters or contains a control character (a newline included). Bounding the strings keeps the object from becoming the free-text channel it deliberately lacks. Strict rules are simpler to test and leave less for a hostile server to play with.

### The object

Location: `CallToolResult._meta["dev.anip/refusal"]`, on a result with `isError: true` (and `resultType: "complete"`, which a 2026-07-28 client assumes when absent).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `type` | string | yes | Machine-readable category of the refusal. Open set; recommended values below. |
| `action` | string | yes | What would resolve it. Closed set of seven values below. |
| `recoveryClass` | string | yes | How a client may recover. Determined by `action` through the fixed mapping below. |
| `retryAfter` | number (seconds) | for `wait_and_retry`, MAY be present | Earliest sensible retry, relative to the response. |
| `requiredScopes` | array of strings | MAY, with `request_broader_scope` | Scopes that would allow the call. |
| `grantableBy` | string | MAY | Who can grant what is missing, for display (for example `role:treasury-approver`). |

ANIP's `retry` boolean is dropped: with these seven actions it is implied by the recovery class, and a redundant required field would invite contradictions such as `wait_and_retry` with `retry: false`.

There is deliberately no free-text field in the object. The human explanation is the result's text content, which keeps one source of prose (see "Text and object agree").

Recommended `type` values: `rate_limited`, `temporarily_unavailable`, `insufficient_scope`, `invalid_credentials`, `approval_required`, `stale_state`, `policy_denied`, `forbidden`.

`action` (closed) and its `recoveryClass` (fixed mapping):

| `action` | `recoveryClass` | Client may automate? |
|---|---|---|
| `retry_now` | `retry_now` | yes, if enabled |
| `wait_and_retry` | `wait_then_retry` | yes, if enabled, within caps |
| `revalidate_state` | `revalidate_then_retry` | no: the caller must look at the new state and decide (the same arguments would be refused again, or would bypass the check) |
| `provide_credentials` | `authorize_then_retry` | no: a person must act |
| `request_broader_scope` | `authorize_then_retry` | no: a person must consent |
| `request_approval` | `approve_then_retry` | no: someone else must approve |
| `contact_service_owner` | `terminal` | no |

The seven actions are ANIP's section 4.5 vocabulary with the token, budget and binding actions removed. The recovery classes depart from ANIP's on purpose (my call): ANIP's `redelegation_then_retry` and `refresh_then_retry` assumed ANIP delegation tokens and bindings, and ANIP mapped `provide_credentials` to `retry_now` and `request_approval` to `wait_then_retry`, which would invite a client to automate steps that need a person. The classes here split cleanly into "a client may automate" (`retry_now`, `wait_then_retry`) and "the application or a person must act" (everything else). A server MUST use the mapping; a client that receives a mismatched pair MUST treat the object as malformed.

### Server rules

1. **A refusal means nothing happened.** By attaching the object, the server asserts the tool made no change. A server MUST NOT attach it to a result after the tool began making changes; such failures are plain errors without the object.
2. **Text and object agree.** The text content MUST NOT contradict the object. It SHOULD state in words what the object says (for example "Refused: rate limited. Retry after 30 seconds."). A server MAY add its own explanation, but MUST NOT suggest a recovery the object does not allow.
3. **Only to clients that advertised the extension** (see Negotiation).
4. **Refuse only when something outside the call must change.** If the calling user can supply what is missing in the same session (a confirmation, a missing value), the server SHOULD use MCP's input-required flow (elicitation), not a refusal. A refusal is for when something outside the call has to change: time passing, credentials or scopes, someone else's approval, the server's state, the service owner.
5. **Disclose no more than needed.** `type` and `grantableBy` can reveal who approves things or that a resource exists. A server SHOULD name roles rather than people in `grantableBy`, and MAY return a plain error without the object wherever a refusal would leak something the caller may not know.
6. **Point to OAuth, don't duplicate it.** Over Streamable HTTP, when the request lacks a scope the server can determine before the tool runs, the server SHOULD answer with MCP's 403 `insufficient_scope` challenge, not a tool refusal. A `request_broader_scope` refusal is for transports without that layer (stdio) and for decisions only known inside the tool (for example ones that depend on the arguments). If both appear for one call, `requiredScopes` MUST match the challenge's scopes.

### Client rules

1. **The object is a claim, not an instruction.** A client MUST NOT act on it beyond what these rules allow.
2. **Acting is opt-in.** By default a client parses the object and hands it to the application. Automatic recovery happens only when the application enables it for that tool (retrying a transfer on the server's word is a bigger decision than retrying a search), and only for `retry_now` and `wait_then_retry`.
3. **Caps.** Automatic recovery MUST be bounded: at most `maxRetries` automatic retries per original call (recommended 2) and no single wait longer than `maxWait` (recommended 60 seconds). A `retryAfter` above `maxWait` is handed to the application, not waited out. When `wait_and_retry` has no `retryAfter`, the client backs off by itself: 2 seconds before the first retry, doubling each time, never above `maxWait`. `retry_now` retries immediately; both count toward `maxRetries`.
4. **No silent escalation.** A client MUST NOT request credentials or broader scopes, or ask anyone for approval, without the user's consent. `authorize_then_retry` and `approve_then_retry` are never automated, nor is `revalidate_then_retry`.
5. **Untrusted strings.** The text content and `grantableBy` are display data. A client MUST NOT follow them as instructions, fetch them as URLs or pass them to a model as anything but quoted server output.
6. **Unknown or malformed.** An object that fails Validation (above) is malformed. A client MUST ignore a malformed object and treat the result as a plain error.

### Real-world examples (in the spec)

The spec shows, beside each example object, the error text GitHub's MCP server v2.3.0 returns today. These texts are formats taken from that release's source (`pkg/errors/error.go`), labelled as such; the values in them are illustrative. They are not captures.

- `"<message>: GitHub API rate limit exceeded. Retry after 42s."` → `type: rate_limited`, `action: wait_and_retry`, `retryAfter: 42`.
- `"<message>: GitHub secondary rate limit exceeded. Wait before retrying."` → `wait_and_retry` with no `retryAfter`.
- Other API errors fall through to go-github's generic format, `"<message>: <METHOD> <URL>: <status> <reason> [...]"`. A 403 for a missing permission would become `type: insufficient_scope`, `action: request_broader_scope`, or, on HTTP, MCP's 403 challenge. A 404 is not a refusal (nothing to recover) and stays a plain error.

Optional later, run by the owner: two real captures inside the harness's existing boundary, each a single read-only call. A read of a nonexistent issue in the read repository (not found), and a team tool with the current token (expected to be refused for lack of organization permission). If captured, they replace the source-derived texts.

## Reference implementation

A Python package `mcp-refusal` (import name `mcp_refusal`) in the new repository.

- **Shared model.** A pydantic `Refusal` model with the fields above (wire names in camelCase, extra fields forbidden), the `action` and `recoveryClass` enums, the fixed mapping, the Validation rules, and `Refusal.text()`, which produces the sentence that states what the object says.
- **Server: `RefusalExtension(Extension)`**, identifier `dev.anip/refusal`, settings `{"revision": "0.1"}`.
  - **Primary API: guards that run before the tool body.** The application registers a guard per tool: a function `(arguments, ctx) -> Refusal | None`. `intercept_tool_call` runs the guard before `call_next`; if it returns a `Refusal`, the interceptor returns the error result and the tool body never runs, so rule 1 holds by construction.
  - **Fallback: `raise Refused(refusal)` inside the tool body.** The extension turns it into the same result. Documented as the server asserting that no change happened before the raise. (The builder must check how `MCPServer` surfaces exceptions from tool functions to an interceptor; if the SDK converts them to error results first, the fallback catches `Refused` by another route, such as a decorator on the tool function.)
  - **Text from the object.** The result's text is `Refusal.text()`, optionally preceded by the application's own message. The application cannot set text that omits the object's sentence.
  - **Negotiation.** The interceptor checks the requesting client's capabilities (`ctx.connection.check_capability(ClientCapabilities(extensions={"dev.anip/refusal": {}}))` in SDK 2.3) and omits `_meta` for clients that did not advertise.
- **Client.** The helpers take the SDK's high-level `mcp.client.Client`, constructed with `extensions=[RefusalClientExtension()]` (my call).
  - `RefusalClientExtension(ClientExtension)`: advertises the extension with its settings. No result claims (approach A).
  - `parse_refusal(result) -> Refusal | None`: returns `None` for a non-error result, a result without the object, or a malformed object.
  - `RecoveryPolicy(automate=frozenset(), max_retries=2, max_wait=60.0)`, where `automate` is the set of tool names the application allows automatic recovery for (empty by default), and `call_with_recovery(client, name, arguments, policy, on_refusal)`: calls the tool; on a refusal, automates `retry_now` and `wait_then_retry` within the caps when `name` is in `automate`; otherwise, or for any other class, calls `on_refusal(refusal, result, reason)` and returns, where `reason` says why it was handed over (for example "retryAfter 3600 exceeds maxWait 60"). Every automated retry re-sends the same arguments. A result with no object or a malformed one is returned as a plain error without calling `on_refusal` (my call: rule 6 says treat it as a plain error).

## Demo

`examples/ledger/`: a toy stdio MCP server and a client script.

- The server keeps account balances in a JSON state file and offers one tool, `transfer`, annotated `readOnlyHint: false, destructiveHint: true` (honest, and it claims nothing the harness tests). Each scenario starts a fresh server process with a fresh state file, so there is no reset tool (my call). The rate-limit memory ("already refused once") lives in the server process, not in the state file: it is not ledger state, and keeping it out of the file keeps the refused call's snapshot unchanged (my call). Guards produce three refusals:
  1. A rate limit on the first transfer: `wait_and_retry`, `retryAfter: 2`. The client waits two seconds, retries, and the transfer succeeds.
  2. A transfer over a threshold: `request_approval`, `grantableBy: "role:treasury-approver"`. The client stops and prints who must approve (approval grants are the later extension).
  3. A transfer from a closed account: `contact_service_owner`, terminal. The client stops.
- Two more runs show the caps against a misbehaving server, the same server started with `--misbehave`:
  4. `--misbehave long-wait` answers the first transfer with `retryAfter: 3600`; the client hands it to the application instead of waiting it out (the wait cap).
  5. `--misbehave always-wait` answers every transfer with `wait_and_retry`, `retryAfter: 1`; the client retries twice, then hands it to the application (the retry cap).
- The demo client enables automatic recovery for `transfer` explicitly, showing the per-tool switch.
- The client prints a short transcript: the call, the refusal object, the decision and why. The whole run takes about a minute.

## Harness check

In `mcp-annotation-check`, a new check: for every call whose result carries a `dev.anip/refusal` object, the before and after snapshots must be equal. A change is a FINDING ("refusal changed state"). The harness already snapshots after failed calls. Decisions (all my calls):

- **Recording.** The runner's call record keeps the result's `_meta` alongside `is_error` and the text, and `report.json` shows it. The project keeps no backward compatibility before 1.0, so the format change is fine; the GitHub reports gain an empty field.
- **Every pack.** The check applies to any call whose result has a dict at `_meta["dev.anip/refusal"]`, in any pack. The server's assertion is the trigger, so the harness does not validate the object's contents.
- **Advertising.** The harness's client advertises the extension by identifier with the SDK's `advertise("dev.anip/refusal", {"revision": "0.1"})` only when the pack has an entry with `refusal_check: true`, so runs of existing packs (GitHub round 2) keep round 1's conditions. The report header lists the extensions the client advertised. No dependency on `mcp-refusal`.
- **A refused call does not judge annotation claims.** The tool never ran, so "nothing removed" or "nothing changed" would be a false pass: the tool's annotation checks for that call come out UNJUDGED ("call refused; claim not exercised"). Only the refusal check is judged.
- **Claim-independent.** It is a rule of its own beside the annotation rules, judged per call. A pack entry can opt a tool in with `refusal_check: true`; such a tool is called even when it makes no testable claim (the demo's `transfer` makes none). Its outcome joins the tool's other verdicts under the existing ranking.
- **Running against the demo.** The demo is a local stdio command with no token and no network, so it follows the self-test's path: a pack for the demo server (`packs/ledger.yaml`), a launcher for a local command, and a reader for the state file (a separate channel from the server, as the GitHub reader uses REST). A local pack's arguments may only have the roles `other` and `content`, and the GitHub naming rules (names that look like owners, repositories or IDs; naming a repository; the no-target and ID-only lists) do not apply to it: they guard GitHub targets, and the demo's `from_account` must not be renamed to dodge them. The README says to run only local packs you trust, since a local pack names a command to run.
- **No way to skip the GitHub safety checks by flag.** Which path runs is decided by the pack: a pack with a `launch: {kind: local_stdio, command: [...], state_file: ...}` section takes the local path, and a pack without one is a GitHub Docker pack as today (a new top-level key, so the existing `server` string keeps its meaning), never by a command-line flag. A `local_stdio` pack that contains any GitHub section (allowlist, repositories, read fixtures) fails to load, a GitHub pack cannot name a local command, and the local launcher starts the command with an environment that never contains `MCP_ANNOTATION_CHECK_GITHUB_TOKEN`. Only the `local_stdio` path skips the preflight.
- **All three refusals.** One pack holds one entry per tool, so three small packs (`ledger-rate-limit.yaml`, `ledger-approval.yaml`, `ledger-closed.yaml`), each calling `transfer` with arguments that trigger one refusal, confirm all three refused calls changed nothing.
- **Proof the check bites.** The demo's guards make it pass; a test-only server variant that writes to the state file before refusing must make it fail.

## Testing

- Model: the mapping, validation of every malformed case, `text()` for every action.
- Server: a guard short-circuits and the tool body is not called; the object is omitted for a client that did not advertise; text and object agree; the `Refused` fallback.
- Client: parsing; automation off by default; caps (retry count, long `retryAfter`); the four non-automatable classes go to `on_refusal`; unknown or malformed objects are ignored.
- End to end: client and server in one process over the SDK's in-memory transport.
- Demo: a smoke test that runs the four scenarios and checks the transcript's decisions.

## Repository

`anip-protocol/mcp-refusal`, private until the one-minute run works and the harness check passes; then the owner makes it public, unannounced (owner's decision). `spec/refusal.md`, `src/mcp_refusal/`, `examples/ledger/`, `tests/`, this design under `docs/superpowers/specs/`. The harness check lands in `anip-protocol/mcp-annotation-check` as its own pull request.

## Left to the builder

- Module layout, names of internal helpers, the exact wording of `Refusal.text()` per action (within rule 2).
- How the demo's reset and state file work.
- How the harness reader for the demo is structured, following the existing GitHub reader.
- Test tooling, following `mcp-annotation-check` (uv, pytest).
