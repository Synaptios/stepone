# Engineering design document · Resolving secret player actions

**Repository** — `Synaptios/stepone`

**Implementation branch** — `feature/character-observations`

**Reviewed baseline** — `c4c1efa38d069e9cda5e66463e38054984ea3551`

**Status** — Ready for implementation. The code and tests at this baseline precede the proposed change.

## Prompt for the implementation agent

Copy the block below into the agent with the repository attached. The rest of this document defines the contracts and acceptance tests.

```text
Implement docs/design/secret-player-actions-edd.md in Synaptios/stepone on feature/character-observations. Read the repository-root AGENTS.md first. Confirm the checked-out branch and inspect changes since c4c1efa before editing. Preserve other contributors' work. Keep all implementation commits on the feature branch.

Start with a failing /api/chat test. Use a small synthetic fixed-deal fixture with Diego, Marianna, and Dallas. Compare a public action to the same action plus a concealed mind read and a goal of winning undetected. Capture the actual model requests, returned player message, and state after save and reload. The known bug makes the two writer inputs identical while the endpoint succeeds.

Implement one authoritative resolution path that accounts for the entire player input before character visibility is applied. Resolve ordered attempts, goals, constraints, detection, and effects under campaign rules. Deliver perceptible outcomes to the player. Give each NPC only their own evidence. Keep the current scene and audible dialogue available even if Hindsight returns nothing. Reuse the existing turn hashing, observation grants, visibility readers, save revision checks and JSON/streaming entry points.

Complete the implementation and acceptance matrix below, including failure, retry, edit, erase, and resume. Fix silent replacement of required work at its source. Do not add a fallback narrator, substitute “continue,” send raw history to NPCs, or special-case card games. Keep the director, prose editing, model tuning, and unrelated refactors outside this change.

Run the focused regressions and the full suite. Report the commit, files changed, tests run, any unverified behavior, and a compact trace of the fixed-deal and rejected-turn cases. Use mocked model and recall services for deterministic tests. Keep personal save archives out of version control.
```

## The bug and the desired behavior

At the reviewed baseline, a mixed action reached the writer as only “I nod as I let the game start and the cards get served.” Removing the concealed psionics and the goal of winning produced the same complete writer request. A purely private action produced an instruction to continue. An existing privacy test manually inserts a GM-resolved assistant message and verifies that a future NPC cannot read it. It never asks the real endpoint to produce the private result. The earlier review ran all 96 then-existing tests successfully. [Prior review and reproductions](secret-player-actions-plan.md) · [Existing privacy test](../../tests/test_character_narration.py#L199)

**Success means Diego can change a hand of cards through an action nobody saw.** The GM can establish or retrieve the actual deal, adjudicate which minds Diego can read, reveal accessible cards to him, and use that knowledge in play. A successful read can still lose. If Dallas detects a moment of pressure and cannot identify its source, that sensation is all Dallas receives. If calling a bet would commit Diego to a new personal stake, stop at that decision. Apply the same contract to a hidden object, a private message, or an action taken alone.

## Turn contract

These are data responsibilities. Extend existing representations where they fit. One Python type or model request per row is unnecessary.

| Data | Producer and required content | Consumer |
|---|---|---|
| Original submission | Request handler retains exact text, story, active parent, request identity and editing/retry intent. | Trusted GM and recoverable player draft. |
| Interpreted input | Account for source spans in order. Distinguish an attempted act, spoken words, private thought, desired outcome and constraint. Preserve exact utterances and addressees. Record clauses deferred at a meaningful player decision. | Resolution. A private thought by itself produces no worldly action. |
| Resolved events | Record actor, actual outcome, causal dependencies, and state changes. Identify what already existed and what campaign rules allowed this turn to establish. A goal such as “win” supplies intent, never an automatic award. | Authoritative state and perspective projection. |
| Acquired evidence | For each recipient record the perceptible content and how they obtained it. Preserve the actor separately from the observer. Preserve apparent identity where the true actor is unknown. | Diego’s view, individual NPCs and subsequent memories. |
| Ordered narration beats | Render each beat with a defined viewpoint, permitted recipients, and the validated result it portrays. Join player-perceptible beats in original order as one assistant turn. | Player transcript, audience-specific recent scene, post-turn processing. |

The following fixed-deal example shows **who gets which part of one result**. It defines a test fixture, not campaign lore or poker rules.

| Stage | GM state | Diego may perceive | Dallas may perceive |
|---|---|---|---|
| Deal | Dallas holds the blank. Marianna holds a pair. Both hands are fixed for the attempt. | His own hand and the visible deal. | His own cards and the visible deal. |
| Concealed read succeeds on Dallas and fails on Marianna | Record the two outcomes and their detection results separately. | The actual cards successfully read from Dallas. Give only established feedback about the unsuccessful read. | If undetected, nothing new. |
| Diego uses that information within the authorized stake | Resolve the legal play and any payout once. | His play and the visible outcome. | Diego’s play and the visible outcome. Dallas may form his own suspicion from what he observed. |

For a concrete test fixture, the following is the GM’s internal result for one beat. Field names are illustrative. The NPC writer must never receive this entire record.

```yaml
actor: player
attempt: read_dallas_hand
outcome: success
state_change:
  learner: player
  learned_hand: [blank, nine_of_clubs, king_of_spades]
evidence:
  player: "You can make out all three cards in Dallas's hand."
  dallas: []
  marianna: []
```

The player-facing writer receives the learned card identities as well as the perceptible cue. The next beat’s resolver can use those identities when deciding what the player’s authorized bet accomplishes. If Dallas already knows his own cards, his own view retains them independently of Diego’s attempt. An empty evidence list means this beat gave that participant no *new* evidence.

**Privacy test rule.** Compare NPC requests with their observable inputs held constant. Changing a hidden attempt alone must leave an unaffected NPC’s inputs identical. If the attempt legitimately changes a public bet, payout or visible tell, the NPC must see the changed effect. Its hidden cause still requires evidence. Inspect retrieval queries, actual model messages and the next turn’s thought inputs.

## Implementation sequence

### 1. Exercise the normal entry point

Extend the existing HTTP and mocked-provider fixtures. Start with the fixed deal. Let `/api/chat` create the result, save it through the normal adventure path, reload it and take the next turn. Assert both what survives and what stays private. Keep the manually constructed legacy case to test backwards compatibility. [Character narration tests](../../tests/test_character_narration.py) · [Recall tests](../../tests/test_hindsight.py)

### 2. Resolve the whole turn before projection

At `chat()`, read the unmodified player contribution, active branch state, character abilities, relevant rules and established scene. Give the authoritative resolver that input. Its output must account for each operative clause in order. Use the existing rules for determinate outcomes. Use a trusted GM model when adjudication or natural-language interpretation requires it. Validate its structured result before accepting any effects or prose. Public turns may use one writing call when the same call can safely fulfill the contract. Treat unclassified spans as unresolved input. A regex matching the first visible gesture cannot certify that the whole turn is public.

Give the resolver authority to originate ordinary facts the campaign leaves open. Bind the deal before evaluating the attempted read. Carry that deal and any effective result forward. Preserve a genuine failed attempt as an in-world result. A missing required save, unreadable authoritative state or invalid model response is an operational failure. Ask for player clarification only when plausible readings imply materially different commitments. [Turn handler](../../server.py#L1356) · [Current projection](../../narrative_scope.py#L461)

### 3. Derive each perspective and its live scene

Feed each writer its permitted resolved evidence, appropriate character voice, current location, relevant participants, accessible recent dialogue and the outstanding question or decision. Sensitive spans never enter another actor’s recall query by accident. Keep attributed player dialogue verbatim. For an ordinary mixed turn, the private GM/player beat and one shared public beat can produce one reply. Separate NPC writing calls are warranted when different private evidence affects their decisions. For an action taken alone, an empty NPC audience is expected.

The immediate exchange is required input. Given Dallas’s prior “I have a question for you” and Diego’s “Shoot,” retain both for the characters who heard them, including on a cold index. Use Hindsight only for eligible optional history. A whisper, mind-to-mind message or unanswered contact gets an audience appropriate to actual delivery. The player-facing campaign viewpoint remains in force throughout. [Context packing](../../narrator_context.py#L243) · [Scoped recall](../../server.py#L547)

### 4. Connect resolution to persistence, edits and memory

Extend `gm_public` compatibility with a versioned representation for ordered, audience-specific beats. The old shape can represent a private prefix followed by one public suffix. New turns must also handle private → shared → private and named-recipient disclosure. Preserve legacy readers and transcript hashes for saves lacking new fields. Include new visibility-affecting content in the branch identity. Derive public and NPC transcript views from validated beats. Preserve the actor when projecting an observation: “Marianna saw Diego place the money” cannot become “I paid.” Keep undiscovered GM facts out of ordinary UI prose and character memory.

Persist durable state changes, player-acquired knowledge and the assistant result against the same parent and accepted turn. Optional five-turn summaries, NPC thoughts and Hindsight indexing can recover later. They cannot originate the missing adjudication. On legacy resume, recover only established results with evidence. A past player declaration alone proves an attempt.

Keep existing persistence ownership: school saves use the revision-checked server save, and the browser manages the DC transcript. Stage a resolution until its owning path accepts the corresponding turn. For school saves, make the resolution reference and messages part of the same revision-checked update. For browser-managed history, persist the message and its resolution reference together and project effects only along the active accepted prefix. Reuse durable server-side storage for private results that must survive reload. A staged record alone grants no knowledge and applies no payout. Identify retries by story, parent and submission identity. A repeated transport request reuses its validated staged or committed outcome. An intentional edit or narrative retry replaces the branch from its parent. Already-established hands still belong to that parent when applicable.

Validate an edited passage’s visibility before accepting it. Changing a public suffix must never silently erase the public portion. On a required error, preserve the original draft and prior turn. JSON and streaming must agree on what completed. Buffer required dependent beats until they validate, and emit no successful `done` for a failed turn. Keep debug inspection sufficient to verify each actual writer input. [Visibility readers](../../turn_visibility.py) · [Turn hashes](../../inner_self_store.py#L88) · [School save](../../world_saves.py) · [Browser save](../../public/chat.js#L1439)

### 5. Remove the demonstrated substitutions

| Existing case | Required behavior |
|---|---|
| Empty NPC projection or unrecognized clause becomes “continue” | A valid quiet action gets its GM/player outcome. An unresolved required clause is surfaced. An explicit player request to continue remains usable. |
| Requested school save returns 404/503, then play continues statelessly | Return the applicable error for the requested save. Preserve intentional stateless operation where the caller actually selected it. |
| Retry guidance outside a style allowlist becomes empty | Deliver substantive guidance to the trusted GM. Derive any NPC-safe consequence from the revised resolution. Report actionable errors for invalid guidance. |
| Invalid relay output or required receiver failure yields success with only the first passage | A valid deliberate silence is playable. Invalid required output fails the turn and preserves the draft. Apply this to both JSON and streaming. |
| An unavailable memory store looks like a genuinely empty world | Determine whether the missing data is authoritative for this turn. Fail explicitly when required. Keep the documented behavior for optional post-turn thoughts and optional historical recall. |

## Acceptance matrix

| Test through the normal path | What must be true |
|---|---|
| Secret attempt versus public-only control, fixed deal | The GM receives different commands. Diego’s knowledge differs. Resolved play can use his knowledge. NPC packets differ only to the extent that their evidence differs. |
| Blocked, partial and detected reads | Verify per-target result, uncertainty, cost if applicable and each recipient’s evidence. No automatic win or automatic exposure. |
| Silent act with no NPC; private thought with no act | A completed act can persist after reload. Merely thinking about doing it does not execute it. |
| Direct private message plus public question | Only the actual recipient learns the message. Both eligible recipients receive the audible question and the relevant preceding line. |
| Later consequences outside the card game | Start a recording while nobody notices. Later playback can reveal only what it actually captured. Erasing the originating turn removes that recording from the active branch. |
| Stale revision, duplicate request, lost response, retry, edit, erase | No double payout or duplicate delivery. Conflicts surface. Reload restores the accepted state. Trying another branch cannot resurrect knowledge from the discarded one. |
| Missing save, invalid GM result, invalid cue, failed required second writer | Inspect HTTP/stream completion, preserved draft, transcript, durable effects and absence of updates to the accepted branch. Verify legitimate silence separately. |
| Hindsight cold, empty, available or timed out; optional thought failure | The same immediate question and authorized words still reach the writer. Required state comes from the accepted turn. Optional degradation stays observable. |
| Legacy public/private save and new interleaved passage | Correct player narrative, NPC recall, source attribution and visible edit behavior after reload. No legacy secret is granted by default. |

Keep a small synthetic fixture in the repository. If a personal playtest export is available locally, it is a supplementary replay. The suite must run without it. Run focused tests first, then `uv run --frozen python -m unittest discover -s tests`. Report actual results for JSON, streaming and persistence, and identify any manual browser validation performed. The definitive demonstration is a concealed action that affects later play, with a trace showing exactly what the player and each affected NPC received.

## Repository AGENTS.md

The following is the complete root instruction file at the reviewed baseline. It is included so the document can travel with the implementation prompt. In the checkout, read the [current root file](../../AGENTS.md).

```markdown
# Agent instructions

Implement each requested behavior through one authoritative path. Add a fallback, substitution, or degraded mode only when the user requests it or an existing product requirement defines its behavior.

When required input is missing or cannot be interpreted, surface the failure where it occurs. Preserve the original input and leave the turn uncommitted so the player can retry it. Never replace a player action with “continue,” silently drop a clause, or invent state to keep generation running. An explicit player choice to wait or continue is a valid action.

Account for each declared action in game resolution. Apply character visibility when deciding what each participant can perceive or learn. A private action may change the world even when no NPC witnesses it.

Fix the path that lost the information. Regression tests must check what reaches the consumer and what state is committed. For a private action, verify its effect for the player and its visibility to each relevant NPC. A successful HTTP response or nonempty narration alone does not establish correctness.
```
