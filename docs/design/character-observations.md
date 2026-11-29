# Engineering design · Character observations in Step One

**Status** — Proposed for implementation

**Repository baseline** — [Synaptios/stepone at `bbff9c3`](https://github.com/Synaptios/stepone/tree/bbff9c3193a70536edb098a89eabbbf3643714ee)

**Design branch** — `design/character-observations`

## Decision

Add a durable record answering **“What did this character experience or learn in this turn, and how?”** Store an event once with its evidenced audience. Derive each character’s observations from those records. A character who did nothing can still be a witness. A character who did three things may have learned only one detail worth keeping.

| Existing or proposed record | Question it answers | Example |
|---|---|---|
| General memory, every five turns | What happened in this part of the story? | Marianna brought Diego coffee before they went to the gym. |
| Observation, recorded at the turn where someone gains access | What can this character recall firsthand or attribute to a source? | Victoria heard Marianna say, “I brought him coffee.” |
| Thought, private to one NPC and revisable | What does this character make of it? | Victoria thinks Marianna wanted Diego’s attention. |

The first implementation delivers observation capture, storage, projection and its first consumer, the existing thought writer. The following section on narrator integration specifies the additional work needed to prevent leaks in spoken dialogue. Ship and test these as distinct milestones so a passing storage test cannot be mistaken for evidence that the narrator is isolated.

## Example across three turns

| Turn | Established in play | Diego | Marianna | Victoria |
|---|---|---|---|---|
| 18 | Alone in the kitchen, Marianna hands Diego the coffee. He accepts it. | Received the coffee from Marianna. | Handed Diego the coffee. | No observation. |
| 19 | In the gym, Diego silently remembers the coffee and asks Victoria, “Is Dallas here?” Marianna stands next to them. | Remembers the coffee and asked the question. | Can hear the question. | Can hear the question. |
| 20 | Marianna tells Victoria, in Diego’s hearing, “I brought him coffee.” | Heard Marianna disclose it. | Made the disclosure. | Heard **Marianna’s account**. The room, the time and Diego’s reaction remain unknown to her. |

If Victoria sees Diego carry a cup into the gym, record that as a separate visual observation. She may infer he was drinking something. She can ask who brought it or tease him about the cup. A whisper, a glance from the doorway and a seat at the same table can each convey a different part of an exchange.

## Data contract

Extend [`MemoryTurn` and `MemoryState`](../../inner_self_store.py). Keep the existing transcript-derived turn keys. Introduce an observation capture status independent of thought generation and summary completion. A missing field in an old save means **unprocessed**. Successful extraction with zero events means **complete and empty**. Partial extraction retains valid events and records unresolved work.

One stored event represents **one detail every listed recipient had access to**. Split a scene containing a visible gesture and inaudible words into separate events. The GM may retain source evidence for validation. Character-facing views expose only the permitted content, its source when knowable, and its mode of acquisition. Internal IDs, witness lists, pointers to hidden events and raw validation evidence stay in storage.

Illustrative YAML inside the existing turn record. Each short character ID below stands for the canonical ID from the world roster. Reserve a story-local player ID even though Diego has no NPC brain.

```yaml
observation_status: ready
events:
  - id: disclosure_01
    kind: statement
    actor: marianna
    content: "I brought him coffee."
    source:
      message: narrated_scene
      quote: 'Marianna turns to Victoria. “I brought him coffee.”'
    recipients:
      - character: marianna
        via: said
        evidence: 'Marianna turns to Victoria. “I brought him coffee.”'
      - character: victoria
        via: heard
        evidence: 'Marianna turns to Victoria. “I brought him coffee.”'
      - character: player
        via: heard
        evidence: 'Diego hears every word.'
```

Store source locations against the immutable turn version. The example shows a quote for readability. At ingestion, resolve it to an unambiguous source span and retain audience evidence separately when it appears in another clause. The example assumes the narrated scene also contains “Diego hears every word.” Store the verified span for each grant. If a listener could hear the words but could not identify the speaker, store that distinction on their grant. Use a deterministic ID derived from the turn key, event kind and resolved source span. Identify recipient grants by event, character and acquisition mode. Reprocessing the same evidence must be idempotent.

Support **actions and outcomes**, **perceptions**, and **attributed statements or records**. Acquisition modes include acting, seeing, hearing, reading and successfully using a setting-specific ability. Record “Diego tried the lock” separately from “the lock opened” if their audiences differ. Hearing someone assert an outcome establishes the assertion. An overheard voice of unknown identity stays unattributed in that listener’s view, even when the GM knows who spoke. Evidence for an inference belongs in observations. The inference and its uncertainty belong in thoughts.

## Capture after a completed turn

1. **Reuse the discovery request.** Extend [`build_turn_memories()`](../../inner_self.py) to request `characters` and `events` in one structured response. Keep alias resolution and the batched presence check. Run observation extraction even when no new NPC is discovered. The player may have read a note alone. The previous scene can resolve an identity or establish continuing positions. Emit new acquisitions only for the current turn.
2. **Ground both the event and its audience.** The extractor proposes events, source spans, recipients, acquisition modes and the text supporting access. Server code resolves IDs, checks spans, removes duplicates and enforces known boundaries. The participant list narrows candidates. Being present for one part of a scene grants no automatic access to the rest. An absent character can receive a targeted communication when delivery is established. A sent but unread message yields a sending event now and a reading event later.
3. **Use ordinary scene conventions.** “I ask Victoria whether Dallas is here” conveys speech without quotation marks. An ordinary group conversation can be heard by established participants within earshot. Apply changes of room, entrances, exits, whispers, devices and barriers at the point where they occur. Treat private narration, author directions and silent intentions as private. Resolve ambiguous access conservatively for the affected detail and continue processing the rest. Matching a quote proves what the text says. Determining who could hear it also requires evidence about the scene.
4. **Pass each thought writer its own view.** Replace the shared `**scene` in `generate_thoughts()` with the owner’s observations, eligible prior memories and character-appropriate characterization. Preserve exact accessible lines where wording matters. Exclude the raw previous scene, unspoken player action and lore known only to the GM. A private motive can guide the owner. A secret someone else keeps about the owner requires separate provenance. The thought writer remains free to suspect, misinterpret, want and plan.
5. **Save once and retry independently.** Extend the existing locked YAML merge and atomic replacement in [`InnerSelfStore`](../../inner_self_store.py). Merge observation results even when `previous.status == "ready"` for NPC thoughts. Preserve a completed capture on a later summary-only write. Validate a complete batch before marking it ready. A truncated payload or ambiguous recipient cannot promote a partial capture to complete. If extraction fails, keep the delivered turn and prior thoughts. Retry the missing work from the same transcript prefix. A retry that adds valid observations for an NPC must invalidate and recompute any thought update that depended on the incomplete version.

Suggested extraction instruction:

> Record details someone could recall or act on later. For each detail identify the words or action, the people who could perceive it at that point, and what establishes their access. Preserve wording when a promise, threat, name or disclosure depends on it. Split details when their audiences differ. A statement can be mistaken or dishonest. A credible guess belongs to the character making it. Omit routine motions unless they change access, position, possession, a relationship or a live question.

## Narrator integration

Observation capture happens **after** a turn has been written. Protecting Victoria’s very next line also requires controlling the input **before** narration.

| Code path | Required behavior for dialogue isolation |
|---|---|
| [`server.py` · `chat()`, `ranked_context_sources()`](../../server.py) | Identify the speaking character or shared exchange. Project the current player input into audible speech, visible action, addressed communications and private material before forming a recall query. Pass only eligible plot essentials, lore and retry guidance to the writer. For unmarked, ambiguous free text, a trusted interpreter may read the raw input and produce scoped fragments. Account for that call when used. |
| [`narrator_context.py` · `adventure_sources()`, `recall_query()`, `pack_prompt()`](../../narrator_context.py) | Use eligible excerpts from the latest exchange to build the Recall query. Hindsight selects optional context, and packing applies the same eligibility checks to each result. Emit the projected excerpts themselves. The existing `pair_index` path reopens the original transcript. Raw five-turn summaries can guide GM continuity, while character writers get their scoped evidence. |
| [World cards](../../worlds/villains/characters.yaml) | Separate common knowledge, owner knowledge and GM-only facts at the detail level. Marianna’s card currently combines her appearance, diary and knowledge of Regina’s relationship. For legacy mixed cards, use reviewed public fields and owner-appropriate characterization until finer annotations exist. Recognizing Marianna gives Victoria no access to her diary. |
| [`public/chat.js` · View Context](../../public/chat.js) | Keep a single player-facing reply. Make the diagnostic view show the excerpts actually sent for each writing call. Reconstructing a prompt from original message indices would conceal regressions. |

Use one writing call when the turn centers on one character, or when the exchange can be written from shared observations and public characterization. If Marianna draws on a secret and Victoria must respond in the same turn, write Marianna’s beat first. Give Victoria her own context plus what she could see or hear from that beat. The server can join the two passages. Stop after the disclosure if the next decision belongs to Diego. A saved turn with both NPCs updated ordinarily costs five model requests at baseline: one writer, discovery, batched presence and two thought updates. Reusing discovery keeps that count for observation capture. A second writing beat, an optional interpreter, retries and a due five-turn summary each have their own costs.

### Keeping improvisation alive

Give the writer permission to originate ordinary personal history where the campaign leaves it open. Suppose Diego asks Victoria how her parents met. Check whether canon already answers or reserves the question. If it is open, Victoria can say, “At an auction. Dad swears he meant to buy the painting.” Preserve the account and its attribution as an enduring story detail on the active branch, so it survives thought pruning. Record who heard it. A listener learns the story Victoria tells. Its objective truth can remain open. Creating a past conversation solely to grant Victoria access to Marianna’s played kitchen scene would contradict the established audience.

## Existing adventures and failures

- Read version 1 YAML and preserve existing summaries and brains for the adventure and its existing inspection views. Write a versioned extension that distinguishes missing capture from a quiet turn. Keep defaults compatible with the summary recovery call, which constructs a `MemoryTurn` with no NPC updates.
- On resume, use the active transcript prefix to backfill older observations when needed. Process bounded batches and checkpoint by existing turn key. Old summaries and old thoughts may already contain leaked facts. Rebuild evidence-grounded thoughts for actor use from trusted characterization and validated observations. Keep legacy material available to the GM during recovery. Never bulk-grant an old fact to everyone who appeared in that turn.
- Retrying, editing or erasing a turn changes the active prefix. Only observations and claims whose keys belong to that prefix may be projected. Stale Hindsight IDs cannot grant access. Concurrent refresh and summary recovery must preserve both successful results, including a ready-but-empty observation batch.
- A failed recall, missing save or unavailable observation store still allows a response to the audible question and visible action. Limit the context to verifiable current material and suitable public lore. Track capture status, partial batches, rejected grants, recovery attempts and per-operation model usage. These diagnostics belong outside the narrative.

## Acceptance tests and delivery order

| Test | Pass condition |
|---|---|
| Silent witness and limited perception | A silent witness who sees a handoff gains the visual detail. Someone who only sees a flinch gains the flinch. A late arrival gains neither earlier event. |
| Coffee versus book | Run the same gym turn twice, varying only the private kitchen object. Victoria’s projected observations and thought-writer messages are identical. In the narrator milestone her outgoing writing messages and recall query are also identical, with Hindsight online and timed out. Compare actual model inputs, excluding transport IDs. |
| Disclosure and false claims | After an audible disclosure Victoria can attribute the statement to Marianna. If Marianna lies, the kitchen event remains intact. A private message, a whisper out of earshot or an unsent draft produces the expected narrower audience. |
| Free-form input and abilities | A player input mixing a silent recollection, unquoted speech and a visible movement produces distinct views. A successful setting-defined memory transfer grants only the resolved content. A failed attempt grants none. |
| Creativity | An ordinary open family-history question can receive a specific answer in character. It can be recalled later without a second invention. A reserved secret stays reserved. Judge dialogue quality in playtests and test attribution and persistence deterministically. |
| Save lifecycle | Cover version 1, no story ID, player alone, valid empty results, malformed/truncated output, repeated partial repair, concurrent recovery, retry, edit, erase and a new story. Preserve summaries and earlier valid observations. An erased disclosure disappears from Victoria’s view. |
| Cost and UI | On the normal two-NPC path with successful calls, observation capture adds zero requests. Measure discovery output tokens and finalization time on the same replay before and after the change. A failed capture preserves the completed prose. Streaming and ordinary JSON each return one player turn. Context inspection reproduces actual projected inputs. |

**Delivery order.** First implement data types, projection and save compatibility in `inner_self_store.py`. Then extend discovery and scope the thought writer in `inner_self.py`, including partial-retry behavior in `server.py`. Update the existing [full-scene thought-input test](../../tests/test_inner_self.py) to inspect discovery and thought payloads separately. This completes the observation milestone. Follow with current-input routing, lore separation, scoped retrieval and the context viewer. Extend [retrieval tests](../../tests/test_hindsight.py) and [recovery tests](../../tests/test_scene_memory_recovery.py) before enabling dialogue isolation for ongoing adventures.

Run the suite with `uv run python -m unittest discover -s tests`. For the narrative check, play the kitchen, gym, disclosure and family-history turns in order. Read for whether Victoria has something interesting to say before she learns about the coffee, and whether learning about it changes what she can credibly say afterward.
