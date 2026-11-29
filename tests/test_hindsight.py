import asyncio
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import yaml
from starlette.applications import Starlette

import server
from hindsight import Hindsight
from inner_self_store import Brain, InnerSelfStore, MemoryTurn, ScopedThought, turn_keys
from narrator_context import RECENT_SCENE_LIMIT, SOURCE_SECTIONS, Source, estimate_input, pack_scoped_prompt, scoped_world_sources
from observations import (
    ObservationCapture, ObservationEvent, ObservationGrant, SourceSpan,
    observation_basis, observation_event_id, project_observations,
)


def exchange(action, reply):
    return [{"role": "user", "content": action}, {"role": "assistant", "content": reply}]


def action(content):
    return {"role": "user", "content": content}


def setting(root, world_id, name):
    references = [
        ("locations", "gate", {
            "name": f"{name} Gate",
            "public_lore": f"The green lantern of {name} marks the secret alley.",
        }),
        ("characters", "warden", {"name": "The Warden", "owner_lore": f"Privately protects {name}."}),
        ("characters", "inez", {"name": "Inez"}),
        ("factions_and_groups", "guard", {"name": f"{name} Guard"}),
        ("races_and_peoples", "human", {"name": "Human"}),
        ("classes", "scout", {"name": "Scout"}),
        ("alignments", "neutral", {"name": "Neutral"}),
        ("locations", "dunes", {"name": f"{name} Dunes", "public_lore": "An unrelated desert."}),
        ("locations", "medium", {
            "name": f"{name} Vault", "public_lore": "Medium card detail. " + "x " * 2_100,
        }),
        ("locations", "huge", {
            "name": f"{name} Museum", "public_lore": "Oversized catalog detail. " * 12_000,
        }),
    ]
    cards = [
        (section, key, card, re.compile(re.escape(card["name"]), re.IGNORECASE))
        for section, key, card in references
    ]
    return server.World(
        id=world_id,
        name=name,
        description=f"Explore {name}.",
        image=None,
        master_prompt="Narrate the adventure.  \n",
        world_prompt=f"Keep the story set in {name}.\n",
        prose_layer="Write in the present tense.  \n\n",
        references=cards,
        character_catalog=server.build_character_catalog(cards),
        inner_self=InnerSelfStore(root / "memories" / world_id),
    )


class HindsightNarrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = setting(self.root, "dc_world", "Dawn City")
        self.other = setting(self.root, "glass_harbor", "Glass Harbor")
        self.worlds = {world.id: world for world in (self.world, self.other)}
        self.story_id = str(uuid4())
        self.indexed = {}
        self.ranks = {}
        self.recalls = []
        self.narrations = []
        self.timeout = False
        self.recall_barrier = None
        self.reply = "The light changes."
        self.summary = "The group completes its work."
        self.thought = "I must protect the scroll."
        self.capture_replies = set()
        self.app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)

        hindsight_http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.hindsight),
        ))
        service = Hindsight(hindsight_http, "http://hindsight.test")
        self.enterContext(patch.multiple(server, ROOT=self.root, Hindsight=lambda *_: service))
        self.enterContext(patch.object(server, "load_worlds", return_value=self.worlds))
        self.enterContext(patch.dict("os.environ", {
            "OPENROUTER_API_KEY": "test-key",
            "OPENROUTER_MODEL": "typesafe/jev-router",
            "HINDSIGHT_API_URL": "http://hindsight.test",
            "HINDSIGHT_NAMESPACE": "test-stepone",
        }))
        await self.enterAsyncContext(server.lifespan(self.app))
        self.app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=self.app),
        ))
        await self.drain_index()

    async def asyncTearDown(self):
        tasks = [job.task for job in self.app.state.observation_jobs.values() if job.task is not None]
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=3)
        await self.drain_index()

    def bank(self, *, world=None, story_id=None):
        return server.bank_id(self.app, (world or self.world).id, story_id)

    async def drain_index(self):
        await asyncio.wait_for(self.app.state.hindsight_jobs.join(), timeout=3)

    def indexed_id(self, bank, snippet):
        return next(key for key, value in self.indexed[bank].items() if snippet in value["content"])

    async def hindsight(self, request):
        payload = json.loads(request.content)
        bank = request.url.path.split("/")[4]
        if request.url.path.endswith("/recall"):
            self.recalls.append((bank, payload))
            if self.timeout is True or self.timeout == bank:
                raise httpx.ReadTimeout("Simulated recall timeout.", request=request)
            if self.recall_barrier:
                if len(self.recalls) == 2:
                    self.recall_barrier.set()
                await self.recall_barrier.wait()
            if bank not in self.indexed and bank not in self.ranks:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"results": self.ranks.get(bank, [])})
        records = self.indexed.setdefault(bank, {})
        records.update({item["document_id"]: item for item in payload["items"]})
        return httpx.Response(200, json={"success": True, "items_count": len(payload["items"])})

    def openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            return httpx.Response(200, json={"answers": {
                key: {"type": "choice", "choice": "granted" if key.startswith("observation_grant_") else "present"}
                for key in payload["questions"]
            }})
        system = payload["messages"][0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            transcript = yaml.safe_load(payload["messages"][1]["content"])["transcript"]
            scene = " ".join(text for _, text in transcript["narrated_scene"])
            events = []
            if scene in self.capture_replies:
                evidence = {"message": "narrated_scene", "quote": scene}
                events.append({
                    "kind": "action", "actor": "The Warden", "content": scene, "source": evidence,
                    "recipients": [{"character": "The Warden", "via": "acted", "evidence": evidence.copy()}],
                })
            content = yaml.safe_dump({"characters": [], "events": events})
        elif system.startswith("Inner Self private thoughts"):
            content = yaml.safe_dump({"thoughts": {"vow": self.thought}})
        elif system.startswith("Inner Self scene memory"):
            content = yaml.safe_dump({"summary": self.summary})
        else:
            self.narrations.append(payload)
            content = self.reply
        return httpx.Response(200, json={
            "model": "test/actual-model",
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40, "cost": 0.01},
        })

    async def chat(self, messages, **values):
        response = await self.http.post("/api/chat", json={
            "story_id": self.story_id, "messages": messages, **values,
        })
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        context = result["context"]
        packed = self.narrations[-1]["messages"]
        world = self.worlds[values.get("world_id", self.world.id)]
        call, = context["writing_calls"]
        tail = [{"role": "system", "content": layer} for layer in (world.master_prompt, world.world_prompt, world.prose_layer)]
        self.assertEqual(self.narrations[-1]["model"], "typesafe/jev-router")
        self.assertEqual(call["messages"], packed)
        self.assertEqual(packed[-3:], tail)
        self.assertEqual([message["role"] for message in packed], ["system", "user", "system", "system", "system"])
        self.assertEqual(call["estimated_input_tokens"], estimate_input(packed))
        self.assertNotIn("adventure_indices", context)
        preamble = packed[0]["content"]
        retrieval_start = min((start for heading in SOURCE_SECTIONS.values()
                               if (start := preamble.find("\n\n" + heading)) >= 0), default=len(preamble))
        baseline = [{"role": "system", "content": preamble[:retrieval_start]}, packed[-4], *tail]
        retrieved = estimate_input(packed) - estimate_input(baseline)
        self.assertEqual(call["estimated_retrieval_tokens"], retrieved)
        self.assertGreaterEqual(retrieved, 0)
        self.assertLessEqual(retrieved, context["retrieval_limit"])
        self.assertEqual(call["prompt_tokens"], 100)
        return result

    async def seed_observation(self, history, turn, detail, *, thought=None, summary=None):
        prefix = history[:2 * turn]
        previous = await self.world.inner_self.load(self.story_id, prefix[:-2])
        start = prefix[-1]["content"].index(detail)
        source = SourceSpan("narrated_scene", start, start + len(detail))
        event = ObservationEvent(
            observation_event_id(turn_keys(prefix)[-1], "perception", source), "perception", None,
            detail, source, (ObservationGrant("warden", "saw", (source,)),),
        )
        updates = {}
        if thought:
            prior = previous.scoped_brains.get("warden")
            projected = project_observations((*previous.observations, event), "warden")
            basis = observation_basis(projected, prior_thoughts=prior.thoughts if prior else None)
            updates["warden"] = ScopedThought(Brain("The Warden", {"vow": thought}), basis)
        await self.world.inner_self.save_turn(self.story_id, prefix, MemoryTurn(
            ("warden",), {}, scene_summary=summary, observations=ObservationCapture("ready", (event,)),
            scoped_updates=updates,
        ))

    def recall_payload(self, bank):
        return next(payload for selected, payload in reversed(self.recalls) if selected == bank)

    def assert_allowlist(self, bank, *documents):
        payload = self.recall_payload(bank)
        self.assertEqual(payload["tags_match"], "any_strict")
        self.assertCountEqual(payload["tags"], [f"scope-doc-{key}" for key in documents] or ["no-eligible-documents"])

    async def resume(self, history, *, refresh=False):
        response = await self.http.post("/api/inner-self", json={
            "story_id": self.story_id, "messages": history, "refresh": refresh,
        })
        self.assertEqual(response.status_code, 200, response.text)
        await self.drain_index()

    def rank(self, bank, *document_ids):
        self.ranks[bank] = [{"document_id": key} for key in document_ids]

    async def test_first_turn_recalls_world_and_cold_adventure_in_parallel(self):
        world_bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        catalog = scoped_world_sources(self.world.references)
        self.assertEqual(self.indexed[world_bank], {key: source.index_record() for key, source in catalog.items()})
        private = self.indexed_id(world_bank, "Privately protects")
        self.rank(
            world_bank,
            self.indexed_id(world_bank, "green lantern"),
            self.indexed_id(self.bank(world=self.other), "green lantern"),
            private,
        )
        self.ranks[world_bank].append({
            "document_id": self.indexed_id(world_bank, "unrelated desert"),
            "scores": {"keyword": 0.2, "semantic": 0.57},
        })
        self.recall_barrier = asyncio.Event()
        result = await self.chat([action("I look for the alley.")], character={
            "name": "Ari", "gender": "unspecified", "location": "gate", "race": "human",
            "class": "scout", "faction": "guard", "alignment": "neutral",
        })
        self.assertCountEqual([bank for bank, _ in self.recalls], [world_bank, adventure_bank])
        self.assert_allowlist(world_bank, *(key for key in catalog if key != private))
        self.assert_allowlist(adventure_bank)
        self.assertEqual(result["context"]["writing_calls"][0]["retrieval"], "ready")
        self.assertEqual(result["context"]["retrieval_limit"], 10_000)
        system = self.narrations[-1]["messages"][0]["content"]
        self.assertIn("green lantern of Dawn City", system)
        self.assertIn("name: Ari", system)
        self.assertNotIn("unrelated desert", system)
        self.assertNotIn("Glass Harbor", system)
        self.assertNotIn("Privately protects", system)
        self.assertEqual(len(result["context"]["usage"]["hindsight"]["operations"]), 2)
        await self.drain_index()
        self.assertNotIn(adventure_bank, self.indexed)

    async def test_resumed_adventure_recalls_old_promise_and_private_thought(self):
        history = exchange("I promise to return through the gate.", "The Warden accepts the promise.")
        await self.seed_observation(history, 1, history[-1]["content"], thought="I intend to honor the promise.")
        for number in range(2, 8):
            history.extend(exchange(f"I inspect crate {number}.", f"Nothing moves around crate {number}."))
            summary = "The omniscient GM remembers an undisclosed agreement." if number == 5 else None
            await self.seed_observation(history, number, history[-1]["content"], summary=summary)
        adventure_bank = self.bank(story_id=self.story_id)
        await self.resume(history)
        self.assertEqual(len(self.indexed[adventure_bank]), 8)
        adventure_documents = tuple(self.indexed[adventure_bank])

        self.rank(
            adventure_bank,
            self.indexed_id(adventure_bank, "The Warden accepts the promise."),
            self.indexed_id(adventure_bank, "I intend to honor the promise."),
        )
        self.ranks[adventure_bank].append({
            "document_id": self.indexed_id(adventure_bank, "Nothing moves around crate 2."),
            "scores": {"keyword": None, "semantic": 0.57},
        })
        result = await self.chat([*history, action("I ask The Warden how the watch went.")])
        call, = result["context"]["writing_calls"]
        self.assertEqual(call["label"], "The Warden")
        packed = call["messages"][0]["content"]
        self.assertIn("The Warden accepts the promise.", packed)
        self.assertIn("I intend to honor the promise.", packed)
        self.assertNotIn("crate 2", packed)
        self.assertNotIn("undisclosed agreement", packed)
        self.assertNotIn("I promise to return through the gate.", packed)
        self.assert_allowlist(adventure_bank, *adventure_documents)
        self.assertIn(f"scope-doc-{self.indexed_id(self.bank(), 'Privately protects')}", self.recall_payload(self.bank())["tags"])
        query = self.recall_payload(adventure_bank)["query"]
        self.assertIn("how the watch went", query)
        self.assertIn("crate 7", query)
        self.assertNotIn("promise", query)

    async def test_retry_edit_erase_and_new_adventure_reject_stale_index_results(self):
        prefix = exchange("I look at the gate.", "The Warden watches the gate.")
        await self.seed_observation(prefix, 1, prefix[-1]["content"])
        for number in range(2, 5):
            prefix.extend(exchange(f"I walk past post {number}.", f"Post {number} is empty."))
        fifth = [*prefix, action("I ask The Warden for the sign.")]
        original = [*fifth, {"role": "assistant", "content": "The Warden shows the rejected spiral."}]
        story_bank = self.bank(story_id=self.story_id)
        self.capture_replies.add(original[-1]["content"])
        self.summary = "The rejected spiral was shown."
        self.thought = "I fear the rejected spiral."
        await self.resume(original, refresh=True)
        original_ids = list(self.indexed[story_bank])
        self.rank(story_bank, *original_ids)
        self.reply = "The Warden shows the revised diamond."
        self.capture_replies.add(self.reply)
        self.summary = "The revised diamond was selected."
        self.thought = "I fear the revised diamond."
        result = await self.chat(fifth, retry={
            "guidance": "Use more detail.", "previous_reply": original[-1]["content"],
        })
        self.assertNotIn("rejected spiral", str(self.narrations[-1]["messages"][1:]))
        self.assertNotIn("The Warden shows the rejected spiral.", self.narrations[-1]["messages"][0]["content"])
        self.assertNotIn("The rejected spiral was shown.", self.narrations[-1]["messages"][0]["content"])
        self.assertIn("Use more detail.", self.narrations[-1]["messages"][0]["content"])
        allowed = self.indexed_id(story_bank, "watches the gate")
        self.assert_allowlist(story_bank, allowed)
        retried = [*fifth, result["message"]]
        await self.drain_index()
        self.assertIn("The Warden shows the revised diamond.",
                      self.indexed[story_bank][self.indexed_id(story_bank, "shows the revised diamond")]["content"])
        self.assertNotEqual(original[-1], retried[-1])

        edited = [*fifth, {"role": "assistant", "content": "The Warden shows the final star."}]
        self.capture_replies.add(edited[-1]["content"])
        self.summary = "The final star was selected."
        self.thought = "I trust the final star."
        await self.resume(edited, refresh=True)
        all_candidates = list(self.indexed[story_bank])
        self.rank(story_bank, *reversed(all_candidates))
        self.reply = "The papers are filed."
        await self.chat([*edited, action("I ask The Warden to go on.")])
        system = self.narrations[-1]["messages"][0]["content"]
        self.assertIn("The Warden shows the final star.", system)
        self.assertIn("I trust the final star.", system)
        self.assertNotIn("revised diamond", system)
        self.assertNotIn("rejected spiral", system)
        self.assert_allowlist(story_bank, allowed, self.indexed_id(story_bank, "shows the final star"),
                              self.indexed_id(story_bank, "I trust the final star"))

        await self.resume(prefix)
        await self.chat([*prefix, action("I tell The Warden I am leaving instead.")])
        self.assert_allowlist(story_bank, allowed)
        contents = str(self.narrations[-1]["messages"])
        self.assertNotIn("final star", contents)
        self.assertNotIn("revised diamond", contents)
        self.assertNotIn("rejected spiral", contents)

        foreign_story_id = str(uuid4())
        self.rank(self.bank(story_id=foreign_story_id), *all_candidates)
        await self.chat([action("I ask The Warden what he saw.")], story_id=foreign_story_id)
        self.assert_allowlist(self.bank(story_id=foreign_story_id))
        self.assertNotIn("final star", self.narrations[-1]["messages"][0]["content"])
        await self.drain_index()

    async def test_retrieval_slider_uses_one_budget_without_restricting_either_bank(self):
        bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        full_world = {key: source.index_record() for key, source in scoped_world_sources(self.world.references).items()}
        history = []
        for part in range(1, 4):
            detail = f"Archived dispatch {part}. " + "x " * 730
            history.extend(exchange("I decode the archive.", detail))
            await self.seed_observation(history, part, detail)
        await self.resume(history)
        adventure_documents = tuple(self.indexed[adventure_bank])
        self.rank(adventure_bank, *adventure_documents)
        self.rank(
            bank,
            self.indexed_id(bank, "Oversized catalog detail."),
            self.indexed_id(bank, "Medium card detail."),
            self.indexed_id(bank, "green lantern"),
        )
        messages = [*history, action("I ask The Warden to find a path.")]
        medium_card = full_world[self.indexed_id(bank, "Medium card detail.")]["content"]
        self.assertLess(estimate_input([{"role": "system", "content": medium_card}]), 4_000)
        for cap in (4_000, 32_000):
            with self.subTest(cap=cap):
                result = await self.chat(messages, settings={"context_tokens": cap})
                context = result["context"]
                call, = context["writing_calls"]
                self.assertEqual(context["retrieval_limit"], cap)
                self.assertGreater(call["estimated_retrieval_tokens"], 2_000)
                system = call["messages"][0]["content"]
                for part in range(1, 4):
                    self.assertIn(f"Archived dispatch {part}.", system)
                self.assertIn("green lantern", system)
                self.assertNotIn("Oversized catalog detail.", system)
                self.assertEqual("Medium card detail." in system, cap == 32_000)
                self.assertCountEqual(
                    [(bank_id, payload["max_tokens"]) for bank_id, payload in self.recalls[-2:]],
                    [(bank, cap), (adventure_bank, cap)],
                )
                self.assertEqual(self.indexed[bank], full_world)
                self.assert_allowlist(bank, *full_world)
                self.assert_allowlist(adventure_bank, *adventure_documents)

    async def test_newest_exchange_is_projected_without_raw_transcript_even_when_oversized(self):
        world_bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        visible = "The Warden sees the dispatch receipt."
        history = exchange("I look at the archive.", visible + " Unseen newest dispatch. " + "x " * 5_000)
        await self.seed_observation(history, 1, visible)
        await self.resume(history)
        self.rank(world_bank, self.indexed_id(world_bank, "green lantern"))
        document = self.indexed_id(adventure_bank, visible)
        self.rank(adventure_bank, document, "a-stale-raw-pair")

        current_action = action("I ask The Warden about the way out.")
        result = await self.chat([*history, current_action], settings={"context_tokens": 4_000})
        call, = result["context"]["writing_calls"]
        packed = call["messages"]
        self.assertEqual(packed[1:-3], [current_action])
        self.assertIn("green lantern", packed[0]["content"])
        self.assertIn(visible, packed[0]["content"])
        self.assertNotIn("Unseen newest dispatch", packed[0]["content"])
        self.assertNotIn("Unseen newest dispatch", self.recall_payload(adventure_bank)["query"])
        self.assert_allowlist(adventure_bank, document)
        self.assertGreater(call["estimated_retrieval_tokens"], 0)

    async def test_large_required_turn_still_runs_narration_and_memory_triggers(self):
        history = []
        for number in range(1, 5):
            history.extend(exchange(f"I check step {number}.", f"Step {number} remains quiet."))
        self.reply = "The Warden stands beside me."
        self.capture_replies.add(self.reply)
        current_action = action("I tell The Warden these details: " + "x " * 13_000)
        result = await self.chat([*history, current_action], settings={"context_tokens": 4_000})
        call, = result["context"]["writing_calls"]
        self.assertGreater(call["estimated_input_tokens"], 12_000)
        self.assertEqual(call["estimated_retrieval_tokens"], 0)
        self.assertEqual(result["context"]["retrieval_limit"], 4_000)
        self.assertEqual(call["messages"][-4], {**current_action, "content": current_action["content"].rstrip()})
        self.assertEqual(result["inner_self"]["scene_memories"], [
            {"start_turn": 1, "end_turn": 5, "summary": self.summary},
        ])
        self.assertIn("The Warden", [entry["name"] for entry in result["inner_self"]["characters"]])
        self.assertCountEqual(
            [call["kind"] for call in result["context"]["usage"]["calls"]],
            ["narrator", "discovery", "presence", "thoughts", "scene_memory"],
        )
        state = await self.world.inner_self.load(self.story_id, [*history, current_action, result["message"]])
        self.assertEqual(state.scene_memories[0].summary, self.summary)
        self.assertEqual(state.scoped_brains["warden"].thoughts, {"vow": self.thought})
        self.assertEqual([event.content for event in state.turn_observations.events], [self.reply])

    async def test_ready_recall_decides_optional_lore_and_history(self):
        visible = "The Warden stands by the closed window."
        history = exchange("I enter the room.", visible)
        await self.seed_observation(history, 1, visible, thought=self.thought)
        await self.resume(history)
        world_bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        self.rank(world_bank, self.indexed_id(world_bank, "Medium card detail."))
        self.rank(adventure_bank, self.indexed_id(adventure_bank, self.thought))
        messages = [*history, action("I ask The Warden who is at Dawn City Gate.")]

        result = await self.chat(messages, settings={"context_tokens": 4_000})
        call, = result["context"]["writing_calls"]
        self.assertEqual(call["retrieval"], "ready")
        preamble = call["messages"][0]["content"]
        self.assertIn("Medium card detail.", preamble)
        self.assertIn(self.thought, preamble)
        self.assertNotIn("green lantern", preamble)
        self.assertNotIn("Privately protects", preamble)
        self.assertNotIn(visible, preamble)
        self.assertIn(visible, self.recall_payload(adventure_bank)["query"])

        self.timeout = world_bank
        result = await self.chat(messages, settings={"context_tokens": 4_000})
        call, = result["context"]["writing_calls"]
        self.assertEqual(call["recall_status"], "partial")
        preamble = call["messages"][0]["content"]
        self.assertIn(self.thought, preamble)
        self.assertNotIn("green lantern", preamble)
        self.assertNotIn("Medium card detail.", preamble)
        self.assertNotIn(visible, preamble)

    def test_recall_can_search_every_eligible_document(self):
        sources = {str(i): Source(str(i), "lore", "A setting detail.") for i in range(600)}
        self.assertCountEqual(server.recall_tags(sources), [f"scope-doc-{key}" for key in sources])

    async def test_recall_timeouts_send_no_optional_context_and_still_write_memories(self):
        history = exchange("I hear an old rumor.", "This unrelated old rumor is far away.")
        for number in range(2, 6):
            history.extend(exchange(f"I check step {number}.", f"Step {number} remains quiet."))
            await self.seed_observation(history, number, history[-1]["content"])
        history[-3]["content"] += " Archived fallback. " + "x " * 2_100
        # The transcript edit invalidates the latest two old capture keys.
        await self.seed_observation(history, 5, history[-1]["content"])
        self.reply = "The Warden folds the dispatch."
        self.capture_replies.add(self.reply)
        self.timeout = True
        messages = [
            *history, action("I look at Dawn City Gate and Dawn City Vault. I ask The Warden to follow."),
        ]
        result = await self.chat(messages, settings={"context_tokens": 4_000})
        context = result["context"]
        call, = context["writing_calls"]
        self.assertEqual(call["retrieval"], "unavailable")
        self.assertEqual(call["context_sources"], [])
        self.assertEqual(call["estimated_retrieval_tokens"], 0)
        self.assertEqual(call["messages"][-4]["content"].split(), messages[-1]["content"].split())
        self.assertCountEqual(
            [(event["scope"], event["status"]) for event in context["usage"]["hindsight"]["operations"]],
            [("world", "timeout"), ("adventure", "timeout")],
        )
        await self.drain_index()
        totals = (await self.http.get("/api/usage")).json()["hindsight"]
        self.assertGreaterEqual(totals["totals"]["operation_count"], 4)
        self.assertTrue(any(event["kind"] == "index" for event in totals["operations"]))
        state = await self.world.inner_self.load(self.story_id, [*messages, result["message"]])
        self.assertEqual([event.content for event in state.turn_observations.events], [self.reply])
        self.assertEqual(state.scoped_brains["warden"].thoughts, {"vow": self.thought})
        self.assertEqual(state.scene_memories[0].summary, self.summary)

    async def test_cold_adventure_indexes_history_without_sending_it_before_recall(self):
        visible = "The Warden stands at the ticket booth."
        history = exchange("I step inside.", visible)
        await self.seed_observation(history, 1, visible)
        result = await self.chat([*history, action("I ask The Warden who is waiting for us.")])
        call, = result["context"]["writing_calls"]
        self.assertEqual(call["retrieval"], "indexing")
        self.assertEqual(call["context_sources"], [])
        self.assertNotIn(visible, call["messages"][0]["content"])
        bank = self.bank(story_id=self.story_id)
        self.assertIn(visible, self.recall_payload(bank)["query"])
        await self.drain_index()
        self.assertTrue(self.indexed_id(bank, visible))

    async def test_resumed_group_preindexes_verified_history_for_hindsight(self):
        public_line = '"The market opens at dawn," The Warden says to Inez.'
        history = exchange(
            "I silently remember the private kitchen conversation.",
            f"The Warden and Inez stand beside you. {public_line}",
        )
        await self.world.inner_self.save_turn(self.story_id, history, MemoryTurn(("warden", "inez"), {}))
        await self.resume(history)
        bank = self.bank(story_id=self.story_id)
        indexed = [key for key, row in self.indexed[bank].items() if "market opens at dawn" in row["content"]]
        self.assertTrue(indexed)
        self.rank(bank, *indexed)

        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                self.timeout = timeout
                spoken = 'I say, "Who is minding the stall?"'
                result = await self.chat([*history, action(spoken)])
                call, = result["context"]["writing_calls"]
                self.assertEqual(call["messages"][-4]["content"], spoken)
                self.assertEqual(public_line in call["messages"][0]["content"], not timeout)
                self.assertNotIn("private kitchen", call["messages"][0]["content"])
                self.assertIn("market opens at dawn", self.recall_payload(bank)["query"])
                self.assertTrue(any(key.removeprefix("scope-doc-") in indexed for key in self.recall_payload(bank)["tags"]))
                self.assertEqual(call["recall_status"], "unavailable" if timeout else "ready")
                self.assertEqual(any(section["kind"] == "recent_scene" for section in call["context_sources"]), not timeout)

    def test_recent_scene_budget_leaves_space_for_older_recall(self):
        audience = ("warden",)
        excerpts = [
            Source(str(i), "recent_scene", f"Verified stage {i}. " + "Visible action. " * 100,
                   isolated=True, audience=frozenset(audience), order=i)
            for i in range(15)
        ]
        lore = Source("lore", "lore", "Longer eligible world lore. " * 450, isolated=True)
        packed = pack_scoped_prompt([], "Continue", [*excerpts, lore], 10_000, layers=[], speakers=audience)
        totals = {kind: tokens for kind, _, tokens in packed.context_sources}
        self.assertLessEqual(totals["recent_scene"], RECENT_SCENE_LIMIT)
        self.assertGreater(totals["lore"], RECENT_SCENE_LIMIT)
        self.assertLessEqual(packed.estimated_retrieval_tokens, 10_000)
