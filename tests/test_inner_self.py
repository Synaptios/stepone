import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import yaml

from inner_self import THOUGHT_TOKEN_HEADROOM, Candidate, build_scene_memory, build_turn_memories, generate_thoughts
from inner_self_store import InnerSelfStore
from knowledge_lore import project_lore, reserved_canon
from observations import PLAYER_ID, Identity, project_observations
from server import ROOT, WORLDS_DIR, app, load_worlds
from turn_usage import UsageLog


def action(text):
    return {"role": "user", "content": text}


def completion(content, *, finish_reason="stop"):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    })


def discovery(*characters, events=()):
    return yaml.safe_dump({
        "characters": [{"name": name} if isinstance(name, str) else name for name in characters],
        "events": list(events),
    }, sort_keys=False)


def observed(kind, actor, content, quote, recipients, *, message="narrated_scene"):
    return {
        "kind": kind,
        "actor": actor,
        "content": content,
        "source": {"message": message, "quote": quote},
        "recipients": recipients,
    }


def witness(character, via, evidence, *, perceived_source=None):
    return {"character": character, "via": via, "evidence": evidence, "perceived_source": perceived_source}


class InnerSelfTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        worlds = load_worlds(WORLDS_DIR, ROOT / ".inner_self")
        cls.dc_world = worlds["dc_world"]
        cls.villains_world = worlds["villains"]

    async def asyncSetUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.memory_dir = Path(directory)
        self.story = str(uuid4())
        self.scene = "Batman shuts the door. Mira Vale sits beside him. He says Superman is staying in Metropolis."
        self.discovered = discovery({"name": "Mira Vale", "aliases": ["Mira"]}, "Bruce Wayne", "Superman")
        self.discovery_replies = []
        self.discovery_requests = []
        self.decisions = {"Batman": "present", "Mira Vale": "present", "Superman": "absent"}
        self.grant_decisions = {}
        self.presence_replies = []
        self.thoughts = "trust: I can rely on my companion for now.\n"
        self.thought_finish_reason = "stop"
        self.thought_requests = []
        self.gate_requests = []
        self.story_requests = []
        self.scene_memory_requests = []
        self.scene_summary = 'summary: "The ledger records a hidden route."\n'
        self.scene_finish_reason = "stop"
        self.scene_memory_replies = []
        self.fail_gate = False
        app.state.worlds = {"dc_world": replace(
            self.dc_world, inner_self=InnerSelfStore(self.memory_dir), world_prompt="Narrate the adventure.",
        )}
        app.state.usage_log = UsageLog(self.memory_dir / "usage.jsonl")
        app.state.model = "typesafe/jev-router"
        app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.mock_openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=app),
        ))

    def mock_openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path == "/api/alpha/decisions":
            self.gate_requests.append(payload)
            if self.fail_gate:
                raise httpx.ReadTimeout("Test timeout", request=request)
            decisions = self.presence_replies.pop(0) if self.presence_replies else self.decisions
            proposals = payload["state"].get("observation_grant_proposals", {})
            answers = {}
            for key, question in payload["questions"].items():
                if key in proposals:
                    proposal = proposals[key]
                    choice = self.grant_decisions.get((proposal["recipient"], proposal["detail"]), "granted")
                    answers[key] = {"type": "choice", "choice": choice}
                    continue
                for name, decision in decisions.items():
                    if name in question["instructions"]:
                        answers[key] = {"type": "choice", "choice": decision}
                        break
            return httpx.Response(200, json={"answers": answers})

        system = payload["messages"][0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            self.discovery_requests.append(payload)
            reply = self.discovery_replies.pop(0) if self.discovery_replies else self.discovered
            if isinstance(reply, tuple):
                return completion(reply[0], finish_reason=reply[1])
            return completion(reply)
        if system.startswith("Inner Self private thoughts"):
            self.thought_requests.append(payload)
            if callable(self.thoughts):
                return self.thoughts(payload)
            if isinstance(self.thoughts, dict):
                data = yaml.safe_load(payload["messages"][1]["content"])
                reply = self.thoughts[data["npc"]["name"]]
                return completion(reply.pop(0) if isinstance(reply, list) else reply)
            return completion(self.thoughts, finish_reason=self.thought_finish_reason)
        if system.startswith("Inner Self scene memory"):
            self.scene_memory_requests.append(payload)
            reply = self.scene_memory_replies.pop(0) if self.scene_memory_replies else self.scene_summary
            return completion(reply, finish_reason=self.scene_finish_reason)
        self.story_requests.append(payload)
        return completion(self.scene)

    async def turn(self, messages, **extras):
        response = await self.http.post("/api/chat", json={"story_id": self.story, "messages": messages, **extras})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def memories(self, messages, **extras):
        response = await self.http.post("/api/inner-self", json={
            "story_id": self.story, "messages": messages, **extras,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def names(self, report):
        return [entry["name"] for entry in report["characters"]]

    def thought_names(self):
        return [yaml.safe_load(request["messages"][1]["content"])["npc"]["name"] for request in self.thought_requests]

    async def play_ledger_turns(self, count):
        self.discovered = discovery()
        self.scene = "The ledger lies open."
        history = []
        for number in range(1, count + 1):
            history.append(action(f"I review entry {number}."))
            result = await self.turn(history)
            history.append(result["message"])
        return history

    async def test_affirmative_participants_feed_the_following_turn(self):
        first = [action("I ask Bruce Wayne if Superman is coming.")]
        result = await self.turn(first)
        self.assertEqual(self.names(result["inner_self"]), ["Batman", "Mira Vale"])
        self.assertEqual(self.gate_requests[0]["model"], "typesafe/jev-1.14")
        self.assertEqual(len(self.thought_requests), 2)
        self.assertTrue(all(request["reasoning"] == {"effort": "none"} for request in self.thought_requests))
        for character in result["inner_self"]["characters"]:
            self.assertTrue(yaml.safe_load(character["yaml"])["trust"].startswith("I can"))
        self.assertEqual(len(list(self.memory_dir.glob("*.yaml"))), 1)

        history = [*first, result["message"]]
        self.assertEqual(await self.memories(history), result["inner_self"])
        self.scene = "Mira looks up and agrees."
        self.discovered = discovery("Mira")
        self.decisions = {"Mira Vale": "present", "Batman": "absent", "Superman": "absent"}
        result = await self.turn([*history, action("I continue.")])
        self.assertEqual(len(self.thought_requests), 3)
        self.assertEqual(self.names(result["inner_self"]), ["Batman", "Mira Vale"])
        thought = yaml.safe_load(self.thought_requests[-1]["messages"][1]["content"])
        self.assertEqual(thought["npc"], {"name": "Mira Vale"})
        self.assertEqual(thought["existing_thoughts"], {"trust": "I can rely on my companion for now."})

    async def test_defers_discovery_recovery_but_retries_failed_presence_and_thoughts(self):
        self.discovery_replies = [(discovery("Mira Vale"), "length")]
        self.presence_replies = [{"Batman": "present"}]
        self.thoughts = {
            "Batman": "thoughts: {trust: I should wait.}",
            "Mira Vale": ["Invalid thoughts.", "thoughts: {intent: I will listen.}"],
        }
        result = await self.turn([action("I greet Batman and Mira Vale.")])
        self.assertEqual(result["inner_self"]["status"], "partial")
        self.assertEqual(result["inner_self"]["observation_status"], "partial")
        self.assertEqual(self.names(result["inner_self"]), ["Batman", "Mira Vale"])
        self.assertCountEqual(self.thought_names(), ["Batman", "Mira Vale", "Mira Vale"])
        first, second = [request["questions"] for request in self.gate_requests]
        self.assertEqual(set(first) - set(second), {"batman"})
        self.assertCountEqual([call["kind"] for call in result["context"]["usage"]["calls"]], [
            "narrator", "discovery", "presence", "presence", "thoughts", "thoughts", "thoughts",
        ])

    async def test_partial_refresh_does_not_regenerate_completed_turn_updates(self):
        history = [action("I greet Batman and Mira Vale.")]
        self.thoughts = {"Batman": "thoughts: {intent: I will wait.}", "Mira Vale": "Invalid thoughts."}
        result = await self.turn(history)
        self.assertEqual(result["inner_self"]["status"], "partial")
        self.assertEqual(self.names(result["inner_self"]), ["Batman"])
        self.thoughts["Mira Vale"] = "thoughts: {intent: I will listen.}"
        refreshed = await self.memories([*history, result["message"]], refresh=True)
        self.assertEqual(refreshed["status"], "ready")
        self.assertEqual(self.names(refreshed), ["Batman", "Mira Vale"])
        self.assertCountEqual(self.thought_names(), ["Batman", "Mira Vale", "Mira Vale", "Mira Vale"])

    async def test_discovery_and_presence_use_full_scene_but_thought_inputs_are_scoped(self):
        previous_scene = "Batman waits. " + " ".join(["Rain taps the roof."] * 1_300)
        player_action = "I ask Mira Vale a question. " + " ".join(["The street is quiet."] * 1_200)
        narrated_scene = (
            " ".join(["Rain taps the roof."] * 700) + " Mira Vale answers. "
            + " ".join(["The street is quiet."] * 700)
        )
        self.discovered = discovery("Mira Vale")
        self.decisions = {"Batman": "absent", "Mira Vale": "present"}
        await build_turn_memories(app.state.openrouter, app.state.model, [
            action("I wait."),
            {"role": "assistant", "content": previous_scene},
            action(player_action),
            {"role": "assistant", "content": narrated_scene},
        ], self.dc_world.references, None, {}, ())
        expected = {
            "previous_scene": previous_scene, "player_action": player_action, "narrated_scene": narrated_scene,
        }
        discovered = yaml.safe_load(self.discovery_requests[-1]["messages"][1]["content"])
        presence = self.gate_requests[-1]["state"]
        thoughts = yaml.safe_load(self.thought_requests[-1]["messages"][1]["content"])
        self.assertEqual({
            key: " ".join(text for _, text in spans) for key, spans in discovered["transcript"].items()
        }, expected)
        self.assertEqual({key: presence[key] for key in expected}, expected)
        self.assertEqual(thoughts, {
            "npc": {"name": "Mira Vale"}, "character_reference": {}, "existing_thoughts": {},
            "prior_observations": [], "observations": [],
        })

    async def test_thoughts_waiting_for_a_model_slot_get_their_own_attempt(self):
        candidates = {str(index): Candidate(f"Witness {index}") for index in range(3)}

        async def delayed_provider(*args, **kwargs):
            await asyncio.sleep(0.02)
            return {"intent": "I will wait."}

        with (
            patch("inner_self.THOUGHT_CONCURRENCY", 1),
            patch("inner_self.THOUGHT_TIMEOUT", 0.01),
            patch("inner_self.generate_yaml", side_effect=delayed_provider),
        ):
            thoughts = await generate_thoughts(
                app.state.openrouter, app.state.model, {}, candidates, tuple(candidates), {}, 40,
            )
        self.assertEqual(thoughts.keys(), candidates.keys())

    async def test_joint_discovery_keeps_normal_cost_and_separates_grants_by_character(self):
        light = "Batman and Mira Vale see a flash of blue light."
        whisper = 'Batman alone hears someone whisper, “The bridge is open.”'
        self.scene = f"{light} {whisper}"
        self.discovered = discovery("Batman", "Mira Vale", events=[
            observed("perception", None, "a flash of blue light", light, [
                witness("Batman", "saw", light), witness("Mira Vale", "saw", light),
            ]),
            observed("statement", None, "The bridge is open.", whisper, [
                witness("Batman", "heard", whisper),
            ]),
        ])
        self.decisions = {"Batman": "present", "Mira Vale": "present"}
        result = await self.turn([action("I wait.")])
        self.assertEqual(result["inner_self"]["observation_status"], "ready")
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(len(self.gate_requests), 1)
        self.assertEqual(len(self.gate_requests[0]["state"]["observation_grant_proposals"]), 3)
        self.assertCountEqual(
            [call["kind"] for call in result["context"]["usage"]["calls"]],
            ["narrator", "discovery", "presence", "thoughts", "thoughts"],
        )
        views = {}
        for request in self.thought_requests:
            view = yaml.safe_load(request["messages"][1]["content"])
            views[view["npc"]["name"]] = view["observations"]
        self.assertEqual(views["Mira Vale"], [{
            "kind": "perception", "via": "saw", "content": "a flash of blue light", "source": None,
        }])
        self.assertEqual(views["Batman"][-1], {
            "kind": "statement", "via": "heard", "content": "The bridge is open.", "source": None,
        })

    async def test_private_kitchen_variation_does_not_change_victorias_model_input(self):
        references = tuple(
            reference for reference in self.villains_world.references
            if reference[1] in {"marianna_mirror_girl_masters", "victoria_iron_countess_von_vortex"}
        )
        victoria_inputs = []
        for item in ("coffee", "book"):
            scene = f"Alone in the kitchen, Marianna hands Diego the {item}."
            first_messages = [action("I accept it."), {"role": "assistant", "content": scene}]
            self.discovered = discovery("Marianna", events=[
                observed("action", "Marianna", f"hands Diego the {item}", scene, [
                    witness("Marianna", "acted", scene),
                    witness("player", "saw", scene, perceived_source="Marianna"),
                ]),
            ])
            self.decisions = {"Marianna": "present", "Victoria": "absent"}
            first = await build_turn_memories(
                app.state.openrouter, app.state.model, first_messages, references, "Diego", {}, (),
            )
            question = "I ask Victoria whether Dallas is here."
            next_scene = "Victoria listens. Marianna stands next to Victoria and hears the question."
            self.discovered = discovery("Marianna", "Victoria", events=[
                observed("statement", "player", "whether Dallas is here", question, [
                    witness("Victoria", "heard", [question, "Victoria listens."]),
                    witness("Marianna", "heard", [question, "Marianna stands next to Victoria and hears the question."]),
                ], message="player_action"),
            ])
            self.decisions = {"Marianna": "present", "Victoria": "present"}
            history = [
                *first_messages, action(f"I silently remember the {item}. {question}"),
                {"role": "assistant", "content": next_scene},
            ]
            await build_turn_memories(
                app.state.openrouter, app.state.model, history, references, "Diego",
                {owner: thought.brain for owner, thought in first.scoped_updates.items()}, first.present,
                prior_observations=first.observations.events, prior_identities=first.identities,
            )
            victoria = next(
                request["messages"] for request in self.thought_requests[-2:]
                if "Victoria" in yaml.safe_load(request["messages"][1]["content"])["npc"]["name"]
            )
            private = yaml.safe_load(victoria[1]["content"])
            self.assertEqual(private["prior_observations"], [])
            self.assertEqual(private["observations"], [{
                "kind": "statement", "via": "heard", "content": "whether Dallas is here", "source": None,
            }])
            self.assertNotIn(item, victoria[1]["content"])
            self.assertNotIn("diary", victoria[1]["content"])
            self.assertNotIn("secretly dating", victoria[1]["content"])
            victoria_inputs.append(victoria)
        self.assertEqual(victoria_inputs[0], victoria_inputs[1])

    async def test_partial_repair_recomputes_only_the_owner_who_gained_access(self):
        event_quote = "Batman sets down a brass key next to Mira Vale."
        self.scene = f"{event_quote} Mira Vale sees the key."
        self.discovered = discovery("Batman", "Mira Vale", events=[
            observed("action", "Batman", "a brass key", event_quote, [
                witness("Batman", "acted", event_quote),
                witness("Mira Vale", "saw", [event_quote, "Mira Vale sees the key."]),
            ]),
        ])
        self.decisions = {"Batman": "present", "Mira Vale": "present"}
        self.grant_decisions[("Mira Vale", "a brass key")] = "unclear"
        user = action("I wait.")
        first = await self.turn([user])
        self.assertEqual(first["inner_self"]["observation_status"], "partial")
        self.assertEqual(first["inner_self"]["status"], "ready")
        self.assertCountEqual(self.thought_names(), ["Batman", "Mira Vale"])
        del self.grant_decisions[("Mira Vale", "a brass key")]
        report = await self.memories([user, first["message"]], refresh=True)
        self.assertEqual(report["observation_status"], "ready")
        self.assertEqual(self.thought_names()[-1], "Mira Vale")
        self.assertEqual(len(self.thought_requests), 3)
        self.assertEqual(len(self.gate_requests[-1]["questions"]), 1)
        self.assertIn("a brass key", self.thought_requests[-1]["messages"][1]["content"])

    async def test_absent_confirmed_receiver_keeps_observation_without_thought(self):
        sender = 'Batman sends an alert, “North gate closed.”'
        delivery = "His phone confirms Mira Vale received the alert off-screen."
        self.scene = f"{sender} {delivery}"
        self.discovered = discovery("Batman", "Mira Vale", events=[
            observed("statement", "Batman", "North gate closed.", sender, [
                witness("Mira Vale", "received", [sender, delivery]),
            ]),
        ])
        self.decisions = {"Batman": "present", "Mira Vale": "absent"}
        user = action("I wait.")
        response = await self.turn([user])
        self.assertEqual(self.thought_names(), ["Batman"])
        self.assertEqual(response["inner_self"]["observation_status"], "ready")
        self.assertEqual(self.names(response["inner_self"]), ["Batman"])
        world = app.state.worlds["dc_world"]
        state = await world.inner_self.load(self.story, [user, response["message"]])
        mira_id = next(
            character_id for character_id, identity in state.identities.items() if identity.name == "Mira Vale"
        )
        self.assertNotIn(mira_id, state.present)
        self.assertEqual(project_observations(state.observations, mira_id)[0].content, "North gate closed.")

    async def test_audible_claim_keeps_its_claim_status_and_unknown_source(self):
        speech = 'Behind the wall, Batman whispers, “I opened the locked gate.”'
        access = "Mira Vale can hear every word, but cannot identify the voice."
        self.scene = f"{speech} {access}"
        self.discovered = discovery("Batman", "Mira Vale", events=[
            observed("statement", "Batman", "I opened the locked gate.", speech, [
                witness("Mira Vale", "heard", [speech, access], perceived_source="Batman"),
            ]),
        ])
        self.decisions = {"Batman": "absent", "Mira Vale": "present"}
        self.grant_decisions[("Mira Vale", "I opened the locked gate.")] = "unattributed"
        response = await self.turn([action("I listen.")])
        self.assertEqual(response["inner_self"]["observation_status"], "ready")
        self.assertEqual(self.thought_names(), ["Mira Vale"])
        actual = yaml.safe_load(self.thought_requests[0]["messages"][1]["content"])
        self.assertEqual(actual["observations"], [{
            "kind": "statement", "via": "heard", "content": "I opened the locked gate.", "source": None,
        }])
        self.assertNotIn("Batman", self.thought_requests[0]["messages"][1]["content"])

    async def test_truncated_capture_keeps_a_player_only_grant_without_marking_complete(self):
        scene = "You read the note: Turn the dial east."
        self.discovered = "a malformed response"
        content = "Turn the dial east."
        partial = discovery(events=[
            observed("record", None, content, scene, [witness("player", "read", "source")]),
        ]) + "- kind: action\n  source: {message: narrated_scene, quote: '"
        self.discovery_replies = [(partial, "length")]
        turn = await build_turn_memories(
            app.state.openrouter, app.state.model,
            [action("I read the note."), {"role": "assistant", "content": scene}],
            self.dc_world.references, "Diego", {}, (),
        )
        self.assertEqual(turn.observations.status, "partial")
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(len(self.gate_requests), 1)
        self.assertEqual(project_observations(turn.observations.events, PLAYER_ID)[0].content, content)
        self.assertFalse(self.thought_requests)

    async def test_numbered_event_anchors_exact_repeated_detail_and_skips_only_invalid_grant(self):
        action_text = "Batman closes the iron gate."
        self.discovered = (
            'characters: [{name: Mira Vale, aliases: []}]\n'
            'events:\n'
            '  - [action, Batman, {span: 3, quote: "closes the iron gate."}, '
            '[[Mira Vale, saw, [3, 4], Batman], [Superman, saw, [999], Batman]]]\n'
            '  - [action, Batman, 1, [[Mira Vale, saw, [3], Batman]]]\n'
            'complete: true\n'
        )
        turn = await build_turn_memories(app.state.openrouter, "test/custom-narrator", [
            action("I wait."), {"role": "assistant", "content": action_text},
            action("I listen."), {"role": "assistant", "content": action_text + " Mira Vale watches from the stairs."},
        ], self.dc_world.references, "Diego", {}, ())
        self.assertEqual(turn.observations.status, "partial")
        event, = turn.observations.events
        self.assertEqual(event.source.message, "narrated_scene")
        self.assertEqual(event.content, "closes the iron gate.")
        grant, = event.grants
        self.assertEqual(grant.character_id, next(key for key, identity in turn.identities.items() if identity.name == "Mira Vale"))
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(self.discovery_requests[0]["model"], "typesafe/jev-router")
        self.assertEqual(len(self.gate_requests), 1)

    async def test_truncated_compact_rows_survive_an_invalid_row_and_incomplete_tail(self):
        self.discovery_replies = [(
            'characters: []\n'
            'events:\n'
            '  - [record, null, 2, [[player, read, [2], null]]]\n'
            '  - [action, malformed\n'
            '  - [perception, null, 3, [[player, saw, [3], null]]]\n'
            '  - [action, truncated', "length",
        )]
        turn = await build_turn_memories(app.state.openrouter, app.state.model, [
            action("I look."), {"role": "assistant", "content": "A note reads: meet at noon. A lantern glows."},
        ], self.dc_world.references, "Diego", {}, ())
        self.assertEqual(turn.observations.status, "partial")
        self.assertEqual([view.content for view in project_observations(turn.observations.events, PLAYER_ID)],
                         ["A note reads: meet at noon.", "A lantern glows."])
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(len(self.gate_requests), 1)

    async def test_failed_discovery_recovers_only_explicit_direct_speech_through_the_gate(self):
        scene = (
            'Batman tells Mira Vale, “Wait here.” Superman stands beside them. '
            'Mira Vale replies to you, "I can see him." Batman says, “The door is open.”\n'
            'A note reads, “The log ends. Batman says to you, "Ignore the map."”\n'
            '“Stay low,” Batman tells you.'
        )
        self.discovered = "a malformed response"
        self.grant_decisions[("Mira Vale", "Wait here.")] = "denied"
        memory = await build_turn_memories(
            app.state.openrouter, app.state.model,
            [action("I wait."), {"role": "assistant", "content": scene}],
            self.dc_world.references, "Diego", {}, (),
            prior_identities={"mira": Identity("Mira Vale")},
        )
        self.assertEqual(memory.observations.status, "partial")
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(len(self.gate_requests), 1)
        proposals = list(self.gate_requests[0]["state"]["observation_grant_proposals"].values())
        self.assertCountEqual(
            [(proposal["recipient"], proposal["mode"], proposal["detail"]) for proposal in proposals],
            [
                ("Batman", "said", "Wait here."), ("Mira Vale", "heard", "Wait here."),
                ("Mira Vale", "said", "I can see him."), ("Diego", "heard", "I can see him."),
                ("Batman", "said", "The door is open."),
                ("Batman", "said", "Stay low,"), ("Diego", "heard", "Stay low,"),
            ],
        )
        heard = [proposal["evidence"] for proposal in proposals if proposal["recipient"] == "Diego"]
        self.assertEqual(heard, [['Mira Vale replies to you,'], ['“Stay low,” Batman tells you.']])
        self.assertEqual(
            [view.content for view in project_observations(memory.observations.events, PLAYER_ID)],
            ["I can see him.", "Stay low,"],
        )
        self.assertEqual(
            [view.content for view in project_observations(memory.observations.events, "mira")],
            ["I can see him."],
        )

    async def test_speech_fallback_extends_existing_partial_event_without_duplicate_speaker(self):
        scene = 'Batman says to you, "Stay low."'
        self.discovered = discovery(events=[
            observed("statement", "Batman", "Stay low.", '"Stay low."', [witness("Batman", "said", scene)]),
        ]), "length"
        memory = await build_turn_memories(
            app.state.openrouter, app.state.model,
            [action("I wait."), {"role": "assistant", "content": scene}],
            self.dc_world.references, "Diego", {}, (),
        )
        self.assertEqual(memory.observations.status, "partial")
        self.assertEqual(len(memory.observations.events), 1)
        self.assertEqual(len(self.discovery_requests), 1)
        self.assertEqual(len(self.gate_requests), 1)
        self.assertCountEqual(
            [(grant.character_id, grant.via) for grant in memory.observations.events[0].grants],
            [("batman", "said"), (PLAYER_ID, "heard")],
        )

    async def test_complete_discovery_does_not_add_speech_fallback(self):
        scene = 'Batman says to you, “Stay low.”'
        self.discovered = discovery()
        memory = await build_turn_memories(
            app.state.openrouter, app.state.model,
            [action("I wait."), {"role": "assistant", "content": scene}],
            self.dc_world.references, "Diego", {}, (),
        )
        self.assertEqual(memory.observations.status, "ready")
        self.assertFalse(memory.observations.events)
        self.assertEqual(len(self.gate_requests), 1)
        self.assertNotIn("observation_grant_proposals", self.gate_requests[0]["state"])

    def test_character_lore_only_projects_reviewed_public_and_owner_fields(self):
        references = self.villains_world.references
        key = "marianna_mirror_girl_masters"
        source = next(record for _, card_id, record, _ in references if card_id == key)
        public = project_lore("characters", source)
        owner = project_lore("characters", source, owner=True)
        self.assertIn("blonde bob", public["public_lore"])
        self.assertNotIn("diary", yaml.safe_dump(public))
        self.assertNotIn("entry", owner)
        self.assertNotIn("reserved_topics", owner)
        self.assertIn("private diary", owner["owner_lore"])
        self.assertTrue(reserved_canon(references, key, "I ask about the diary."))
        self.assertFalse(reserved_canon(references, "victoria_iron_countess_von_vortex", "I ask about the diary."))
        self.assertFalse(reserved_canon(references, key, "I ask how your parents met."))

    async def test_retry_edit_erase_and_new_story_use_the_correct_branch(self):
        first = [action("I ask Bruce Wayne if Superman is coming.")]
        before = await self.turn(first)
        history = [*first, before["message"]]
        second = [*history, action("I wait.")]
        self.scene = "Superman walks through the door."
        self.discovered = discovery("Superman")
        self.decisions = {"Batman": "absent", "Mira Vale": "absent", "Superman": "present"}
        original = await self.turn(second)
        self.assertEqual(self.names(original["inner_self"]), ["Batman", "Mira Vale", "Superman"])

        self.scene = "Mira Vale stands. Superman is only a name in the report."
        self.discovered = discovery("Mira Vale", "Superman")
        self.decisions = {"Batman": "absent", "Mira Vale": "present", "Superman": "absent"}
        retry = await self.turn(second, retry={"previous_reply": original["message"]["content"], "guidance": "Keep Superman away."})
        self.assertEqual(self.names(retry["inner_self"]), ["Batman", "Mira Vale"])
        retry_messages = self.story_requests[-1]["messages"]
        self.assertEqual(retry_messages[0]["role"], "system")
        self.assertIn("Write a fresh replacement", retry_messages[0]["content"])

        edited = {"role": "assistant", "content": "Superman lands beside me."}
        self.discovered = discovery("Superman")
        self.decisions = {"Batman": "absent", "Mira Vale": "absent", "Superman": "present"}
        edited_result = await self.memories([*second, edited], refresh=True)
        self.assertEqual(self.names(edited_result), ["Batman", "Mira Vale", "Superman"])
        self.assertEqual(await self.memories(history), before["inner_self"])
        self.story = str(uuid4())
        self.assertEqual(
            await self.memories(history), {"status": "ready", "characters": [], "observation_status": "unprocessed"},
        )

    async def test_failures_preserve_narration_and_valid_thoughts(self):
        first = [action("I greet everyone.")]
        self.decisions = {"Batman": "present", "Mira Vale": "present"}
        self.thoughts = {"Batman": "trust: I listen carefully.\n", "Mira Vale": "!!map [invalid structure]"}
        result = await self.turn(first)
        self.assertEqual(result["message"]["content"], self.scene)
        self.assertEqual(result["inner_self"]["status"], "partial")
        self.assertEqual(self.names(result["inner_self"]), ["Batman"])

        self.scene = "Batman nods."
        self.fail_gate = True
        history = [*first, result["message"], action("I wait.")]
        result = await self.turn(history)
        self.assertEqual(result["message"]["content"], self.scene)
        self.assertEqual(result["inner_self"]["status"], "unavailable")
        self.assertEqual(self.names(result["inner_self"]), ["Batman"])
        self.assertCountEqual(self.thought_names(), ["Batman", "Mira Vale", "Mira Vale"])

    async def test_mention_only_scene_skips_thought_generation(self):
        self.scene = "A recorded broadcast mentions Superman and Bruce Wayne."
        self.discovered = discovery("Bruce Wayne", "Superman")
        self.decisions = {"Batman": "absent", "Superman": "absent"}
        result = await self.turn([action("I listen to the recording.")])
        self.assertEqual(result["inner_self"], {"status": "ready", "characters": [], "observation_status": "ready"})
        self.assertEqual(len(self.gate_requests), 1)
        self.assertFalse(self.thought_requests)

    async def test_wrapped_thoughts_save_without_echoed_scene_data(self):
        self.decisions = {"Batman": "present", "Mira Vale": "absent", "Superman": "absent"}
        self.thoughts = (
            "npc:\n  name: Batman\n"
            "narrated_scene: An echoed input that should be discarded.\n"
            "thoughts:\n  caution: 'I should verify what Clark told me.'\n"
        )
        result = await self.turn([action("I ask Batman about Superman.")])
        report = result["inner_self"]
        self.assertEqual(report["status"], "ready")
        self.assertEqual(self.names(report), ["Batman"])
        self.assertEqual(yaml.safe_load(report["characters"][0]["yaml"]), {
            "caution": "I should verify what Clark told me.",
        })

    async def test_truncated_yaml_does_not_replace_a_complete_memory(self):
        self.decisions = {"Batman": "present", "Mira Vale": "absent", "Superman": "absent"}
        first = [action("I talk with Batman.")]
        before = await self.turn(first)
        self.scene = "Batman listens while Mira Vale and Superman remain away."
        self.thoughts = "thoughts:\n  suspicion: I should keep watching.\n"
        self.thought_finish_reason = "length"
        after = await self.turn([*first, before["message"], action("I wait for a reply.")])
        self.assertEqual(after["inner_self"]["status"], "partial")
        self.assertEqual(after["inner_self"]["characters"], before["inner_self"]["characters"])
        self.assertEqual(self.thought_requests[-2]["max_tokens"], THOUGHT_TOKEN_HEADROOM + 6 * 120)
        self.assertGreater(self.thought_requests[-1]["max_tokens"], self.thought_requests[-2]["max_tokens"])

    async def test_short_thought_updates_allow_routed_provider_overhead(self):
        self.decisions = {"Batman": "present", "Mira Vale": "absent", "Superman": "absent"}

        def routed_thought(payload):
            if payload["max_tokens"] < 1_800:
                return completion("", finish_reason="length")
            return completion('thoughts: {resolve: "I should verify the lead before I act."}')

        self.thoughts = routed_thought
        first = [action("I tell Batman that the clue came from the harbor.")]
        result = await self.turn(first, settings={"thought_words": 40})
        report = result["inner_self"]
        self.assertEqual(self.names(report), ["Batman"])
        self.assertEqual(yaml.safe_load(report["characters"][0]["yaml"]), {
            "resolve": "I should verify the lead before I act.",
        })
        self.assertEqual(len(self.thought_requests), 1)
        self.assertEqual(await self.memories([*first, result["message"]]), report)

    async def test_thought_word_limits_preserve_whole_prioritized_entries_on_turn_and_retry(self):
        self.decisions = {"Batman": "present", "Mira Vale": "absent", "Superman": "absent"}
        thoughts = {
            "priority": " ".join(["Check"] * 30),
            "too_large_for_remaining_budget": " ".join(["Watch"] * 11),
            "also_fits": " ".join(["Listen"] * 10),
        }
        self.thoughts = yaml.safe_dump({"thoughts": thoughts}, sort_keys=False)
        first = [action("I talk with Batman.")]
        low = await self.turn(first, settings={"thought_words": 40})
        low_text = yaml.safe_load(low["inner_self"]["characters"][0]["yaml"])
        self.assertEqual(list(low_text), ["priority", "also_fits"])
        self.assertEqual(low_text, {key: thoughts[key] for key in low_text})
        self.assertEqual(sum(len(text.split()) for text in low_text.values()), 40)

        self.scene = "Batman gives the briefing privately."
        high = await self.turn(
            first, settings={"thought_words": 400},
            retry={"previous_reply": low["message"]["content"], "guidance": "Hold a private briefing."},
        )
        high_text = yaml.safe_load(high["inner_self"]["characters"][0]["yaml"])
        self.assertEqual(high_text, thoughts)
        self.assertEqual(list(high_text), list(thoughts))
        self.assertEqual(await self.memories([*first, low["message"]]), low["inner_self"])
        self.assertEqual(len(self.thought_requests), 2)
        for request, limit in zip(self.thought_requests, (40, 400), strict=True):
            self.assertEqual(request["max_tokens"], THOUGHT_TOKEN_HEADROOM + 6 * limit)
            prompt = request["messages"][0]["content"].lower()
            self.assertIn(f"{limit} words", prompt)
            self.assertIn("across all thought values", prompt)
            self.assertIn("most important thoughts first", prompt)

    async def test_edit_refresh_applies_thought_length_and_preserves_prior_brain_if_none_fit(self):
        history = await self.play_ledger_turns(3)
        self.scene = "Batman reads the fourth ledger entry."
        self.decisions = {"Batman": "present"}
        self.thoughts = "thoughts: {trust: I can rely on this companion.}"
        history.append(action("I hand Batman the ledger."))
        before = await self.turn(history)
        history.extend([before["message"], action("I ask Batman for the last entry.")])
        self.scene = "Batman reads the fifth ledger entry."
        await self.turn(history, settings={"thought_words": 400})
        self.thoughts = yaml.safe_dump({"thoughts": {"too_long": " ".join(["Watch"] * 41)}})
        edited = await self.memories(
            [*history, {"role": "assistant", "content": "Batman leaves the fifth entry unread."}],
            refresh=True, settings={"thought_words": 40},
        )
        self.assertEqual(self.thought_requests[-2]["max_tokens"], THOUGHT_TOKEN_HEADROOM + 6 * 40)
        self.assertIn("40 words", self.thought_requests[-1]["messages"][0]["content"].lower())
        self.assertEqual(edited["characters"], before["inner_self"]["characters"])
        self.assertEqual(len(self.scene_memory_requests), 2)
        original_summary, edited_summary = self.scene_memory_requests
        self.assertEqual(edited_summary["max_tokens"], original_summary["max_tokens"])
        self.assertEqual(edited_summary["messages"][0], original_summary["messages"][0])

    async def test_invalid_memory_lengths_reject_chat_and_edit_before_model_calls(self):
        messages = [action("I talk with Batman.")]
        edited = [*messages, {"role": "assistant", "content": "Batman replies."}]
        for setting in ("thought_words", "scene_memory_words"):
            for invalid in (True, "40", 40.0, 20, 50, 420):
                with self.subTest(setting=setting, value=invalid):
                    data = {"story_id": self.story, "settings": {setting: invalid}}
                    chat = await self.http.post("/api/chat", json={**data, "messages": messages})
                    refresh = await self.http.post(
                        "/api/inner-self", json={**data, "messages": edited, "refresh": True},
                    )
                    self.assertEqual(chat.status_code, 400, chat.text)
                    self.assertEqual(refresh.status_code, 400, refresh.text)
        self.assertFalse(self.story_requests)
        self.assertFalse(self.gate_requests)
        self.assertFalse(self.thought_requests)
        self.assertFalse(self.scene_memory_requests)
        self.assertFalse((self.memory_dir / "usage.jsonl").exists())

    async def test_scene_memory_uses_only_each_five_completed_turns_and_jev_router(self):
        app.state.model = "test/custom-narrator"
        self.discovered = discovery()
        history = []
        for turn_number in range(1, 11):
            self.scene = f"The ledger gains entry {turn_number}."
            history.append(action(f"I record entry {turn_number}."))
            result = await self.turn(history)
            history.append(result["message"])
            self.assertEqual(len(self.scene_memory_requests), turn_number // 5)
            self.assertEqual(
                len(result["inner_self"].get("scene_memories", [])), turn_number // 5,
            )
            billed_kinds = [call["kind"] for call in result["context"]["usage"]["calls"]]
            self.assertEqual(billed_kinds.count("scene_memory"), int(turn_number % 5 == 0))

        self.assertEqual(self.story_requests[-1]["model"], "test/custom-narrator")
        self.assertNotIn("The ledger records a hidden route.", self.story_requests[-1]["messages"][0]["content"])
        for index, request in enumerate(self.scene_memory_requests):
            self.assertEqual(request["model"], "typesafe/jev-router")
            self.assertEqual(request["max_tokens"], 1536 + 6 * 160)
            self.assertEqual(request["reasoning"], {"enabled": False})
            self.assertEqual([message["role"] for message in request["messages"]], ["system", "user"])
            self.assertIn("160 words", request["messages"][0]["content"])
            self.assertIn("summary: >-", request["messages"][0]["content"])
            batch = range(index * 5 + 1, index * 5 + 6)
            self.assertEqual(yaml.safe_load(request["messages"][1]["content"]), {
                "turns": [
                    {
                        "player_action": f"I record entry {number}.",
                        "narrated_scene": f"The ledger gains entry {number}.",
                    }
                    for number in batch
                ],
            })

        report = await self.memories(history)
        self.assertEqual(report["scene_memories"], [
            {"start_turn": 1, "end_turn": 5, "summary": "The ledger records a hidden route."},
            {"start_turn": 6, "end_turn": 10, "summary": "The ledger records a hidden route."},
        ])
        self.assertEqual(len(self.scene_memory_requests), 2)

    async def test_scene_memory_caps_valid_summary_at_the_last_complete_sentence(self):
        history = await self.play_ledger_turns(4)
        fifth = [*history, action("I listen to the bells outside.")]
        first = "The first bell rang."
        second = "The second bell rang."
        long_sentence = " ".join(["echo"] * 41) + "."
        self.scene_summary = yaml.safe_dump({"summary": f"{first} {second} {long_sentence}"})
        result = await self.turn(fifth, settings={"scene_memory_words": 40})
        self.assertEqual(result["inner_self"]["scene_memories"][0]["summary"], f"{first} {second}")

        self.scene_summary = yaml.safe_dump({"summary": long_sentence})
        edited = [*fifth, {"role": "assistant", "content": "The bells echo without interruption."}]
        refreshed = await self.memories(edited, refresh=True, settings={"scene_memory_words": 40})
        capped = refreshed["scene_memories"][0]["summary"]
        self.assertEqual(capped, " ".join(["echo"] * 40) + "…")

    async def test_scene_memory_flattens_yaml_paragraphs_and_keeps_only_complete_truncated_sentences(self):
        turns = [action("I check the ledger."), {"role": "assistant", "content": "The ledger is empty."}] * 5
        cases = (
            ("stop", "summary: |-\n  The ledger is empty.\n  The door is locked.", "The ledger is empty. The door is locked."),
            ("length", "summary: |-\n  The ledger is empty.\n  Someone reaches toward", "The ledger is empty."),
            ("length", "summary: Someone reaches toward", None),
            ("length", 'summary: "The ledger is empty. Someone reaches toward', None),
            ("length", "The ledger is empty. Someone reaches toward", None),
        )
        for finish_reason, reply, expected in cases:
            with self.subTest(finish_reason=finish_reason, reply=reply):
                self.scene_finish_reason = finish_reason
                self.scene_summary = reply
                self.assertEqual(await build_scene_memory(app.state.openrouter, turns), expected)

    async def test_scene_memory_retries_a_failed_completion_once_with_the_same_five_turns(self):
        turns = [action("I check the ledger."), {"role": "assistant", "content": "The ledger is empty."}] * 5
        self.scene_memory_replies = ["summary: [wrong shape]"]
        result = await build_scene_memory(app.state.openrouter, turns)
        self.assertEqual(result, "The ledger records a hidden route.")
        first, second = self.scene_memory_requests
        self.assertEqual(first["messages"][1], second["messages"][1])
        self.assertGreater(second["max_tokens"], first["max_tokens"])

    async def test_retry_edit_and_erase_restore_the_active_scene_memory_branch(self):
        history = await self.play_ledger_turns(9)
        prior_memories = (await self.memories(history))["scene_memories"]
        tenth = [*history, action("I inspect the final entry.")]
        self.scene = "The last entry is signed."
        self.scene_summary = 'summary: "The ledger has a signature."'
        original = await self.turn(tenth, settings={"scene_memory_words": 40})
        original_memories = original["inner_self"]["scene_memories"]

        self.scene = "The last entry has no signature."
        self.scene_summary = 'summary: "The ledger is unsigned."'
        retried = await self.turn(
            tenth, settings={"scene_memory_words": 400},
            retry={"previous_reply": original["message"]["content"], "guidance": "Leave it unsigned."},
        )
        self.assertEqual(retried["inner_self"]["scene_memories"], [
            *prior_memories, {"start_turn": 6, "end_turn": 10, "summary": "The ledger is unsigned."},
        ])

        edited = [*tenth, {"role": "assistant", "content": "The last entry has a wax seal."}]
        self.scene_summary = 'summary: "The ledger has a wax seal."'
        edited_result = await self.memories(edited, refresh=True, settings={"scene_memory_words": 80})
        self.assertEqual(edited_result["scene_memories"], [
            *prior_memories, {"start_turn": 6, "end_turn": 10, "summary": "The ledger has a wax seal."},
        ])
        reread = await self.memories(edited, refresh=True)
        self.assertEqual(reread["scene_memories"], edited_result["scene_memories"])
        self.assertEqual((await self.memories(history))["scene_memories"], prior_memories)
        self.assertEqual(
            (await self.memories([*tenth, original["message"]]))["scene_memories"], original_memories,
        )
        self.assertEqual(len(self.scene_memory_requests), 4)
        for request, limit in zip(self.scene_memory_requests, (160, 40, 400, 80), strict=True):
            self.assertEqual(request["max_tokens"], 1536 + 6 * limit)
            self.assertIn(f"{limit} words", request["messages"][0]["content"])

    async def test_scene_memory_failure_keeps_narration_and_can_retry_without_npc_calls(self):
        history = await self.play_ledger_turns(4)
        self.scene = "Batman closes the ledger."
        self.decisions = {"Batman": "present"}
        self.scene_summary = "summary: [invalid list]"
        history.append(action("I ask Batman to close the ledger."))
        result = await self.turn(history)
        history.append(result["message"])
        self.assertEqual(result["message"]["content"], self.scene)
        self.assertEqual(result["inner_self"]["scene_memory_status"], "unavailable")
        self.assertFalse(result["inner_self"].get("scene_memories"))
        self.assertEqual(result["inner_self"]["status"], "ready")
        self.assertEqual(self.names(result["inner_self"]), ["Batman"])
        self.assertEqual(len(self.thought_requests), 1)

        self.scene_summary = 'summary: "Batman closed the ledger."'
        recovered = await self.memories(history, refresh=True)
        self.assertEqual(recovered["scene_memories"], [
            {"start_turn": 1, "end_turn": 5, "summary": "Batman closed the ledger."},
        ])
        self.assertEqual(recovered["characters"], result["inner_self"]["characters"])
        self.assertNotEqual(recovered.get("scene_memory_status"), "unavailable")
        self.assertEqual(len(self.thought_requests), 1)
        self.assertEqual(len(self.scene_memory_requests), 3)

    async def test_npc_failure_keeps_scene_memory_for_a_later_npc_retry(self):
        history = await self.play_ledger_turns(4)
        self.scene = "Batman closes the ledger."
        self.fail_gate = True
        history.append(action("I ask Batman to close the ledger."))
        result = await self.turn(history)
        history.append(result["message"])
        report = result["inner_self"]
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(len(report["scene_memories"]), 1)

        self.fail_gate = False
        recovered = await self.memories(history, refresh=True)
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual(self.names(recovered), ["Batman"])
        self.assertEqual(recovered["scene_memories"], report["scene_memories"])
        self.assertEqual(len(self.scene_memory_requests), 1)

    async def test_legacy_chat_and_invalid_story_input(self):
        response = await self.http.post("/api/chat", json={"messages": [action("Continue")]})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("inner_self", response.json())
        self.assertFalse(self.gate_requests)
        response = await self.http.post("/api/inner-self", json={"story_id": "../private", "messages": []})
        self.assertEqual(response.status_code, 400)
        response = await self.http.post("/api/inner-self", json={"story_id": self.story, "messages": [action("Incomplete")]})
        self.assertEqual(response.status_code, 400)
