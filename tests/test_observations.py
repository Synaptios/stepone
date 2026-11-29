import asyncio
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

import yaml

from inner_self_store import Brain, InnerSelfStore, MemoryTurn, ScopedThought, turn_keys
from observations import (
    Identity, ObservationCapture, observation_basis, project_observations, read_capture, source_text, validate_capture,
    write_capture,
)
from server import memory_report


def exchange(action, reply):
    return [{"role": "user", "content": action}, {"role": "assistant", "content": reply}]


def capture_for(messages, recipients, *, truncated=False):
    scene = {
        "previous_scene": messages[-3]["content"] if len(messages) > 2 else "",
        "player_action": messages[-2]["content"],
        "narrated_scene": messages[-1]["content"],
    }
    event = {
        "kind": "statement",
        "actor": "marianna",
        "content": "I brought him coffee.",
        "source": {"message": "narrated_scene", "quote": "“I brought him coffee.”"},
        "recipients": recipients,
    }
    known = {"marianna", "victoria", "player", "dallas"}
    return validate_capture(
        turn_keys(messages)[-1], scene, [event], lambda name: name if name in known else None,
        truncated=truncated,
    )


def grant(character, via, evidence, source=None):
    return {
        "character": character, "via": via,
        "evidence": {"message": "narrated_scene", "quote": evidence},
        "perceived_source": source,
    }


DISCLOSURE = "Marianna tells Victoria, “I brought him coffee.” Diego hears every word."
MARIANNA = grant("marianna", "said", "Marianna tells Victoria, “I brought him coffee.”")
VICTORIA = grant("victoria", "heard", "Marianna tells Victoria, “I brought him coffee.”", "Marianna")
PLAYER = grant("player", "heard", "Diego hears every word.")


class EvidenceTests(unittest.TestCase):
    def test_compact_capture_uses_exact_detail_and_identifies_the_player(self):
        action = "I ask Marianna for coffee in the kitchen."
        messages = exchange(action, "Marianna hands you a cup.")
        scene = {"player_action": action, "narrated_scene": messages[-1]["content"]}
        event = {
            "kind": "statement", "actor": "player",
            "source": {"message": "player_action", "quote": action},
            "recipients": [{"character": "marianna", "via": "heard", "evidence": "source", "perceived_source": "player"}],
        }
        capture = validate_capture(turn_keys(messages)[-1], scene, [event], lambda name: name)
        self.assertEqual(capture.status, "ready")
        view, = project_observations(capture.events, "marianna")
        self.assertEqual((view.content, view.source), (action, "player"))

    def test_current_source_and_each_audience_span_are_distinct_from_public_projection(self):
        messages = exchange("I wait.", DISCLOSURE)
        capture = capture_for(messages, [VICTORIA, MARIANNA, PLAYER, PLAYER])
        self.assertEqual(capture.status, "ready")
        self.assertEqual(len(capture.events), 1)
        event = capture.events[0]
        self.assertEqual(len(event.grants), 3)
        self.assertEqual(source_text({"narrated_scene": DISCLOSURE}, event.source), "“I brought him coffee.”")
        player_evidence = next(grant.evidence[0] for grant in event.grants if grant.character_id == "player")
        self.assertEqual(source_text({"narrated_scene": DISCLOSURE}, player_evidence), "Diego hears every word.")
        self.assertEqual([asdict(view) for view in project_observations(capture.events, "victoria")], [{
            "kind": "statement", "via": "heard", "content": "I brought him coffee.", "source": "Marianna",
        }])
        self.assertIsNone(project_observations(capture.events, "player")[0].source)
        self.assertFalse(project_observations(capture.events, "dallas"))
        reordered = capture_for(messages, [MARIANNA, VICTORIA, PLAYER])
        persisted = write_capture(capture)
        self.assertEqual(write_capture(reordered), persisted)
        self.assertEqual(read_capture(turn_keys(messages)[-1], persisted), capture)
        persisted["events"][0]["grants"][0]["id"] = "another-grant"
        with self.assertRaises(ValueError):
            read_capture(turn_keys(messages)[-1], persisted)

    def test_ambiguous_source_and_ungrounded_attribution_fail_conservatively(self):
        ambiguous = exchange("I wait.", DISCLOSURE + " A voice repeats, “I brought him coffee.”")
        capture = capture_for(ambiguous, [MARIANNA])
        self.assertEqual(capture.status, "partial")
        self.assertFalse(capture.events)

        messages = exchange("I wait.", DISCLOSURE)
        ungrounded = grant("player", "heard", "Diego hears every word.", "Marianna")
        invalid_actor_mode = grant("victoria", "said", "Victoria")
        capture = capture_for(messages, [MARIANNA, ungrounded, invalid_actor_mode])
        self.assertEqual(capture.status, "partial")
        self.assertEqual(capture.rejected_grants, 2)
        self.assertIsNone(project_observations(capture.events, "player")[0].source)
        self.assertFalse(project_observations(capture.events, "victoria"))

    def test_previous_scene_can_support_access_but_cannot_be_the_whole_grant(self):
        messages = [
            *exchange("I wait.", "Victoria takes the neighboring seat."), *exchange("I wait.", DISCLOSURE),
        ]
        old_span = {"message": "previous_scene", "quote": "Victoria takes the neighboring seat."}
        grant_with_old_only = {**VICTORIA, "evidence": [old_span]}
        invalid = capture_for(messages, [grant_with_old_only])
        self.assertEqual(invalid.status, "partial")
        self.assertFalse(invalid.events)
        grant_with_current_and_old = {**VICTORIA, "evidence": [old_span, VICTORIA["evidence"]]}
        valid = capture_for(messages, [grant_with_current_and_old], truncated=True)
        self.assertEqual(valid.status, "partial")
        self.assertEqual(len(valid.events[0].grants[0].evidence), 2)

    def test_inaccessible_change_cannot_change_a_character_projection_or_its_basis(self):
        scene = exchange("I wait.", DISCLOSURE)
        coffee = [*exchange("I wait.", "I put coffee away in private."), *scene]
        book = [*exchange("I wait.", "I put a book away in private."), *scene]
        coffee_event = capture_for(coffee, [VICTORIA]).events[0]
        book_event = capture_for(book, [VICTORIA]).events[0]
        self.assertNotEqual(coffee_event.id, book_event.id)
        coffee_view = project_observations((coffee_event,), "victoria")
        book_view = project_observations((book_event,), "victoria")
        self.assertEqual(coffee_view, book_view)
        self.assertEqual(observation_basis(coffee_view), observation_basis(book_view))

    def test_present_but_unrelated_evidence_cannot_anchor_unsupported_model_text(self):
        scene = {"player_action": "I wait.", "narrated_scene": DISCLOSURE, "previous_scene": "Dallas hid a book."}
        result = validate_capture(
            "a" * 64, scene, [{
                "kind": "statement", "actor": "marianna", "content": "Dallas hid a book.",
                "source": {"message": "narrated_scene", "quote": "“I brought him coffee.”"},
                "recipients": [VICTORIA],
            }], lambda name: name,
        )
        self.assertEqual(result.status, "partial")
        self.assertFalse(result.events)


class ObservationStoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = InnerSelfStore(self.directory)
        self.story = str(uuid4())

    async def test_version_one_preserves_legacy_brain_and_summary_during_observation_migration(self):
        messages = exchange("I wait.", "The door stays closed.") * 5
        key = turn_keys(messages)[-1]
        filename = self.directory / f"{self.story}.yaml"
        filename.write_text(yaml.safe_dump({
            "version": 1, "turns": {key: {
                "present": ["marianna"], "status": "ready", "scene_summary": "The hall stayed quiet.",
                "updates": {"marianna": {"name": "Marianna", "thoughts": {"unease": "I should leave."}}},
            }},
        }), encoding="utf-8")

        legacy = await self.store.load(self.story, messages)
        self.assertEqual(set(legacy.observation_statuses.values()), {"unprocessed"})
        self.assertIsNone(legacy.turn_observations)
        self.assertFalse(legacy.scoped_brains)
        quiet = ObservationCapture("ready")
        state = await self.store.save_turn(self.story, messages, MemoryTurn((), {}, observations=quiet))
        self.assertEqual(state.brains, legacy.brains)
        self.assertEqual(state.scene_memories, legacy.scene_memories)
        self.assertEqual(state.turn_observations, quiet)
        self.assertEqual(yaml.safe_load(filename.read_text(encoding="utf-8"))["version"], 2)
        self.assertEqual(await self.store.load(self.story, messages), state)

    async def test_concurrent_summary_and_observation_writes_preserve_a_ready_empty_batch(self):
        messages = exchange("I wait.", "The door stays closed.") * 5
        for first in ("observations", "summary"):
            with self.subTest(first=first):
                story = str(uuid4())
                operations = {
                    "observations": MemoryTurn((), {}, observations=ObservationCapture("ready")),
                    "summary": MemoryTurn((), {}, "unavailable", scene_summary="The hall stayed quiet."),
                }
                first_written = asyncio.Event()

                async def write(name):
                    if name != first:
                        await first_written.wait()
                    await self.store.save_turn(story, messages, operations[name])
                    if name == first:
                        first_written.set()

                await asyncio.gather(*(write(name) for name in operations))
                await self.store.save_turn(story, messages, MemoryTurn(
                    (), {}, "unavailable", observations=ObservationCapture("unavailable"),
                ))
                state = await self.store.load(story, messages)
                self.assertEqual(state.turn_observations, ObservationCapture("ready"))
                self.assertEqual(state.scene_memories[0].summary, "The hall stayed quiet.")

    async def test_partial_repair_invalidates_dependencies_and_a_late_stale_write_cannot_clobber_rebuild(self):
        disclosure = exchange("I wait.", DISCLOSURE)
        second = [*disclosure, *exchange("I wait again.", "Victoria leaves with Marianna.")]
        truncated = capture_for(disclosure, [MARIANNA], truncated=True)
        empty_victoria_basis = observation_basis(())
        old = ScopedThought(Brain("Victoria", {"guess": "I want to know what happened."}), empty_victoria_basis)
        marianna = ScopedThought(
            Brain("Marianna", {"plan": "I will offer another cup."}),
            observation_basis(project_observations(truncated.events, "marianna")),
        )
        await self.store.save_turn(self.story, disclosure, MemoryTurn(
            ("marianna", "victoria"), {"victoria": old.brain}, observations=truncated,
            scoped_updates={"marianna": marianna, "victoria": old},
            identities={"marianna": Identity("Marianna")}, presence_checked=("marianna", "dallas"),
        ))
        later = ScopedThought(
            Brain("Victoria", {"plan": "I will ask later."}),
            observation_basis((), prior_thoughts=old.brain.thoughts),
        )
        await self.store.save_turn(self.story, second, MemoryTurn(
            ("victoria",), {"victoria": later.brain}, observations=ObservationCapture("ready"),
            scoped_updates={"victoria": later},
        ))

        repair = capture_for(disclosure, [VICTORIA])
        merged = await self.store.save_turn(self.story, disclosure, MemoryTurn((), {}, observations=repair))
        self.assertEqual(merged.turn_observations.status, "ready")
        self.assertEqual(merged.turn_presence_checked, ("marianna", "dallas"))
        self.assertEqual(merged.turn_identities, {"marianna": Identity("Marianna")})
        state = await self.store.load(self.story, second)
        self.assertEqual(state.stale_scoped_turns, frozenset(turn_keys(second)))
        self.assertEqual(state.scoped_brains, {"marianna": marianna.brain})
        self.assertEqual(len(state.observations), 1)
        self.assertEqual(len(state.observations[0].grants), 2)

        new = ScopedThought(
            Brain("Victoria", {"recall": "I heard Marianna describe the coffee."}),
            observation_basis(project_observations(merged.observations, "victoria")),
        )
        await self.store.save_turn(self.story, disclosure, MemoryTurn(("victoria",), {}, scoped_updates={"victoria": new}))
        await self.store.save_turn(self.story, disclosure, MemoryTurn(("victoria",), {}, scoped_updates={"victoria": old}))
        state = await self.store.load(self.story, second)
        self.assertEqual(state.scoped_brains["victoria"], new.brain)
        self.assertEqual(state.stale_scoped_turns, frozenset(turn_keys(second)[1:]))
        victoria = next(item for item in memory_report(state)["characters"] if item["id"] == "victoria")
        self.assertEqual(yaml.safe_load(victoria["yaml"]), new.brain.thoughts)

    async def test_edited_branch_and_invalid_source_span_never_project(self):
        messages = exchange("I wait.", DISCLOSURE)
        capture = capture_for(messages, [VICTORIA])
        await self.store.save_turn(self.story, messages, MemoryTurn((), {}, observations=capture))
        changed = exchange("I wait.", "Marianna leaves without speaking.")
        self.assertFalse((await self.store.load(self.story, changed)).observations)
        self.assertFalse((await self.store.load(str(uuid4()), messages)).observations)
        self.assertFalse((await self.store.load(self.story, [])).observations)
        event = capture.events[0]
        invalid = replace(event, source=replace(event.source, end=len(DISCLOSURE) + 1))
        with self.assertRaises(ValueError):
            await self.store.save_turn(self.story, messages, MemoryTurn((), {}, observations=replace(capture, events=(invalid,))))

    async def test_missing_thought_or_presence_remains_pending_after_capture_is_ready(self):
        messages = exchange("I wait.", "Victoria sits by the door.")
        basis = observation_basis(())
        current = MemoryTurn(
            ("victoria",), {}, "partial", observations=ObservationCapture("ready"),
            identities={"victoria": Identity("Victoria"), "dallas": Identity("Dallas")},
            presence_checked=("victoria",),
        )
        key = turn_keys(messages)[0]
        state = await self.store.save_turn(self.story, messages, current)
        self.assertEqual(state.stale_scoped_turns, {key})
        state = await self.store.save_turn(self.story, messages, replace(
            current, scoped_updates={"victoria": ScopedThought(Brain("Victoria", {}), basis)},
        ))
        self.assertEqual(state.stale_scoped_turns, {key})
        state = await self.store.save_turn(self.story, messages, replace(
            current, status="ready", presence_checked=("victoria", "dallas"),
        ))
        self.assertFalse(state.stale_scoped_turns)

    async def test_invalid_stored_content_is_quarantined_and_can_be_repaired(self):
        messages = exchange("I wait.", DISCLOSURE)
        key = turn_keys(messages)[0]
        capture = capture_for(messages, [VICTORIA])
        await self.store.save_turn(self.story, messages, MemoryTurn((), {}, observations=capture))
        filename = self.directory / f"{self.story}.yaml"
        document = yaml.safe_load(filename.read_text(encoding="utf-8"))
        document["turns"][key]["observations"]["events"][0]["content"] = "Unrelated private detail."
        filename.write_text(yaml.safe_dump(document), encoding="utf-8")
        state = await self.store.load(self.story, messages)
        self.assertEqual(state.turn_observations, ObservationCapture("unavailable"))
        self.assertFalse(project_observations(state.observations, "victoria"))
        state = await self.store.save_turn(self.story, messages, MemoryTurn((), {}, observations=capture))
        self.assertEqual(state.turn_observations, capture)


if __name__ == "__main__":
    unittest.main()
