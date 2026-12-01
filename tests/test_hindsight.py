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
from hindsight import Hindsight, NO_CANDIDATES_TAG
from inner_self_store import Brain, InnerSelfStore, MemoryTurn
from narrator_context import estimate_input, world_sources


def exchange(action, reply):
    return [{"role": "user", "content": action}, {"role": "assistant", "content": reply}]


def action(content):
    return {"role": "user", "content": content}


def setting(root, world_id, name):
    references = [
        ("locations", "gate", {
            "name": f"{name} Gate",
            "description": f"The green lantern of {name} marks the secret alley.",
        }),
        ("characters", "warden", {"name": "The Warden", "description": f"Protects {name}."}),
        ("factions_and_groups", "guard", {"name": f"{name} Guard"}),
        ("races_and_peoples", "human", {"name": "Human"}),
        ("classes", "scout", {"name": "Scout"}),
        ("alignments", "neutral", {"name": "Neutral"}),
        ("locations", "dunes", {"name": f"{name} Dunes", "description": "An unrelated desert."}),
        ("locations", "medium", {
            "name": f"{name} Vault", "description": "Medium card detail. " + "x " * 2_100,
        }),
        ("locations", "huge", {
            "name": f"{name} Museum", "description": "Oversized catalog detail. " * 12_000,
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
        self.filtered_limit = None
        self.recalls = []
        self.narrations = []
        self.timed_out_banks = set()
        self.recall_barrier = None
        self.reply = "The light changes."
        self.summary = "The group completes its work."
        self.thought = "I must protect the scroll."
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
            if bank in self.timed_out_banks:
                raise httpx.ReadTimeout("Simulated recall timeout.", request=request)
            if self.recall_barrier:
                if len(self.recalls) == 2:
                    self.recall_barrier.set()
                await self.recall_barrier.wait()
            if bank not in self.indexed and bank not in self.ranks:
                return httpx.Response(404, json={"detail": f"Bank '{bank}' not found"})
            ranked = self.ranks.get(bank, [])
            if self.filtered_limit is not None:
                documents = self.indexed.get(bank, {})
                self.assertEqual(payload.get("tags_match"), "any_strict")
                eligible = set(payload["tags"])
                ranked = [hit for hit in ranked if eligible.intersection(
                    documents.get(hit["document_id"], {}).get("tags", [])
                )][:self.filtered_limit]
            return httpx.Response(200, json={"results": ranked})
        records = self.indexed.setdefault(bank, {})
        records.update({item["document_id"]: item for item in payload["items"]})
        return httpx.Response(200, json={"success": True, "items_count": len(payload["items"])})

    def openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            return httpx.Response(200, json={"answers": {
                key: {"type": "choice", "choice": "present"} for key in payload["questions"]
            }})
        system = payload["messages"][0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            content = "[]"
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
        preamble = context["sections"][:-3]
        layers = context["sections"][-3:]
        self.assertEqual([(section["id"], section["content"]) for section in layers], [
            ("master_prompt", world.master_prompt),
            ("world_prompt", world.world_prompt),
            ("prose_layer", world.prose_layer),
        ])
        tail = [{"role": "system", "content": section["content"]} for section in layers]
        selected = [messages[index] for index in context["adventure_indices"]]
        expected = [*selected, *tail]
        if preamble:
            expected.insert(0, {"role": "system", "content": "\n\n".join(section["content"] for section in preamble)})
        self.assertEqual(self.narrations[-1]["model"], "typesafe/jev-router")
        self.assertEqual(packed, expected)
        self.assertEqual(context["estimated_input_tokens"], estimate_input(packed))
        self.assertNotIn("input_limit", context)
        baseline = [messages[-1], *tail]
        required_preamble = [section["content"] for section in preamble if section["id"] in {"plot", "narration", "retry"}]
        if required_preamble:
            baseline.insert(0, {"role": "system", "content": "\n\n".join(required_preamble)})
        retrieved = estimate_input(packed) - estimate_input(baseline)
        self.assertEqual(context["estimated_retrieval_tokens"], retrieved)
        self.assertGreaterEqual(retrieved, 0)
        self.assertLessEqual(retrieved, context["retrieval_limit"])
        self.assertEqual(packed[-4], messages[-1])
        self.assertEqual(context["prompt_tokens"], 100)
        return result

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
        catalog = world_sources(self.world.references, world_id=self.world.id)
        self.assertEqual(len(self.indexed[world_bank]), len(catalog))
        self.rank(
            world_bank,
            self.indexed_id(world_bank, "green lantern"),
            self.indexed_id(self.bank(world=self.other), "green lantern"),
        )
        self.ranks[world_bank].append({
            "document_id": self.indexed_id(world_bank, "unrelated desert"),
            "scores": {"keyword": 0.1, "semantic": 0.5},
        })
        self.recall_barrier = asyncio.Event()
        result = await self.chat([action("I look for the alley.")], character={
            "name": "Ari", "gender": "unspecified", "location": "gate", "race": "human",
            "class": "scout", "faction": "guard", "alignment": "neutral",
        })
        self.assertCountEqual([bank for bank, _ in self.recalls], [world_bank, adventure_bank])
        requests = dict(self.recalls)
        self.assertCountEqual(requests[world_bank]["tags"], [source.recall_tag for source in catalog.values()])
        self.assertEqual(requests[adventure_bank]["tags"], [NO_CANDIDATES_TAG])
        self.assertTrue(all(payload["tags_match"] == "any_strict" for payload in requests.values()))
        self.assertEqual(result["context"]["retrieval"], "ready")
        self.assertEqual(result["context"]["retrieval_limit"], 10_000)
        self.assertEqual(result["context"]["adventure_indices"], [0])
        system = self.narrations[-1]["messages"][0]["content"]
        self.assertIn("green lantern of Dawn City", system)
        self.assertIn("name: Ari", system)
        self.assertIn("unrelated desert", system)
        self.assertNotIn("Glass Harbor", system)
        self.assertEqual(len(result["context"]["usage"]["hindsight"]["operations"]), 2)
        await self.drain_index()
        self.assertIn(adventure_bank, self.indexed)

    async def test_world_recall_excludes_stale_and_removed_cards_before_ranking(self):
        bank = self.bank()
        indexed = self.indexed[bank]
        gate_id = self.indexed_id(bank, "green lantern")
        dunes_id = self.indexed_id(bank, "unrelated desert")
        warden_id = self.indexed_id(bank, "The Warden")
        self.rank(bank, dunes_id, gate_id, warden_id)
        self.filtered_limit = 1

        updated = []
        for section, key, record, matcher in self.world.references:
            if key == "dunes":
                continue
            if key == "gate":
                record = {**record, "description": "A new bell replaces the old lantern."}
            updated.append((section, key, record, matcher))
        catalog = world_sources(updated, world_id=self.world.id)
        self.app.state.hindsight_catalogs[self.world.id] = catalog
        self.assertIn(gate_id, catalog)
        self.assertNotIn(dunes_id, catalog)
        self.assertNotIn(catalog[gate_id].recall_tag, indexed[gate_id]["tags"])
        # The remote index still holds the old gate and the removed card during catch-up.
        with patch("server.queue_index"):
            result = await self.chat([action("I ask after the gate.")])
        lore = next(section["content"] for section in result["context"]["sections"] if section["id"] == "lore")
        self.assertIn("The Warden", lore)
        self.assertNotIn("bell", lore)
        self.assertNotIn("lantern", lore)
        self.assertNotIn("unrelated desert", lore)
        request = next(payload for request_bank, payload in self.recalls if request_bank == bank)
        self.assertCountEqual(request["tags"], [source.recall_tag for source in catalog.values()])

    async def test_recall_sees_ten_full_turns_and_older_summaries_but_only_its_choices_reach_narrator(self):
        history = exchange("I promise to return through the gate.", "The Warden accepts the promise.")
        for number in range(2, 17):
            history.extend(exchange(f"I inspect crate {number}.", f"Nothing moves around crate {number}."))
        history[12]["content"] += " " + "bell " * 100 + "An inscription appears on its handle."
        history[13]["content"] += " " + "echo " * 100 + "The clock strikes thirteen."
        summaries = ("A promise to return through the gate was made.", "The patrol missed a crate.", "The lid is red.")
        updates = {"warden": Brain("The Warden", {"offer": "I intend to honor the promise."})}
        for end_turn, summary in zip((5, 10, 15), summaries, strict=True):
            await self.world.inner_self.save_turn(self.story_id, history[:end_turn * 2], MemoryTurn(
                ("warden",), updates, scene_summary=summary,
            ))
        adventure_bank = self.bank(story_id=self.story_id)
        await self.resume(history[:10])
        stale_raw_id = self.indexed_id(adventure_bank, "I promise to return through the gate.")
        await self.resume(history)
        records = self.indexed[adventure_bank]
        turn = records[self.indexed_id(adventure_bank, "I inspect crate 7.")]
        self.assertIn("Player: " + history[12]["content"], turn["content"])
        self.assertIn("Narrator: " + history[13]["content"], turn["content"])
        self.assertEqual(turn["metadata"]["turn"], "7")
        summary = records[self.indexed_id(adventure_bank, summaries[0])]
        self.assertEqual((summary["metadata"]["start_turn"], summary["metadata"]["end_turn"]), ("1", "5"))
        thought = records[self.indexed_id(adventure_bank, "I intend to honor the promise.")]
        self.assertEqual((thought["metadata"]["npc_id"], thought["metadata"]["thought_key"]), ("warden", "offer"))
        for record in (turn, summary, thought):
            self.assertEqual(record["timestamp"], "unset")
            self.assertTrue(record["context"].strip())
        self.rank(
            adventure_bank,
            stale_raw_id,
            self.indexed_id(adventure_bank, summaries[0]),
            self.indexed_id(adventure_bank, "I intend to honor the promise."),
            self.indexed_id(adventure_bank, "I inspect crate 7."),
        )
        player = action("I return to the gate. " + "tick " * 200 + "Then I sign the register.")
        result = await self.chat([*history, player])
        self.assertEqual(result["context"]["adventure_indices"], [12, 13, 32])
        sections = {section["id"]: section["content"] for section in result["context"]["sections"]}
        self.assertIn(summaries[0], sections["scene_memories"])
        self.assertNotIn(summaries[1], sections["scene_memories"])
        self.assertIn("The Warden", sections["inner_self"])
        self.assertIn("only for its owner", sections["inner_self"])
        for bank in (self.bank(), adventure_bank):
            requests = [payload for request_bank, payload in self.recalls if request_bank == bank]
            query = "".join(payload["query"] for payload in requests)
            for message in [*history[-20:], player]:
                self.assertIn(message["content"], query)
            positions = [query.index(message["content"]) for message in history[-20:]]
            self.assertEqual(positions, sorted(positions))
            for message in history[:-20]:
                self.assertNotIn(message["content"], query)
            self.assertIn(summaries[0], query)
            self.assertIn(summaries[1], query)
            self.assertNotIn(summaries[2], query)
            if bank == adventure_bank:
                for request in requests:
                    self.assertNotIn(stale_raw_id, request["tags"])
                    self.assertIn(self.indexed_id(bank, summaries[0]), request["tags"])

    async def test_raw_history_expires_after_ten_turns_even_when_a_summary_is_missing(self):
        history = [message for turn in range(1, 12) for message in exchange(f"Action [{turn}]", f"Reply [{turn}]")]
        for turns in (10, 11):
            with self.subTest(completed=turns):
                self.recalls.clear()
                story_id = str(uuid4())
                messages = [*history[:turns * 2], action("Continue")]
                result = await self.chat(messages, story_id=story_id)
                self.assertEqual(result["context"]["adventure_indices"], [turns * 2])
                self.assertEqual(result["context"]["estimated_retrieval_tokens"], 0)
                query = "".join(payload["query"] for bank, payload in self.recalls if bank == self.bank())
                self.assertEqual("Reply [1]" in query, turns == 10)
                self.assertIn("Reply [2]", query)
                self.assertIn(f"Reply [{turns}]", query)

    async def test_retry_edit_erase_and_new_adventure_reject_stale_index_results(self):
        prefix = []
        for number in range(1, 5):
            prefix.extend(exchange(f"I walk past post {number}.", f"Post {number} is empty."))
        fifth = [*prefix, action("I ask for the sign.")]
        original = [*fifth, {"role": "assistant", "content": "The Warden shows the rejected spiral."}]
        story_bank = self.bank(story_id=self.story_id)
        self.summary = "The rejected spiral was shown."
        self.thought = "I fear the rejected spiral."
        await self.resume(original, refresh=True)
        original_ids = list(self.indexed[story_bank])
        self.rank(story_bank, *original_ids)
        self.reply = "The Warden shows the revised diamond."
        self.summary = "The revised diamond was selected."
        self.thought = "I fear the revised diamond."
        result = await self.chat(fifth, retry={
            "guidance": "Choose a different sign.", "previous_reply": original[-1]["content"],
        })
        self.assertNotIn("rejected spiral", str(self.narrations[-1]["messages"][1:]))
        self.assertNotIn("The Warden shows the rejected spiral.", self.narrations[-1]["messages"][0]["content"])
        self.assertNotIn("The rejected spiral was shown.", self.narrations[-1]["messages"][0]["content"])
        self.assertIn("Choose a different sign.", self.narrations[-1]["messages"][0]["content"])
        retried = [*fifth, result["message"]]
        await self.drain_index()
        self.assertTrue(any("revised diamond" in row["content"] for row in self.indexed[story_bank].values()))
        self.assertNotEqual(original[-1], retried[-1])

        edited = [*fifth, {"role": "assistant", "content": "The Warden shows the final star."}]
        self.summary = "The final star was selected."
        self.thought = "I trust the final star."
        await self.resume(edited, refresh=True)
        all_candidates = list(self.indexed[story_bank])
        self.rank(story_bank, *reversed(all_candidates))
        self.reply = "The papers are filed."
        result = await self.chat([*edited, action("Continue")])
        system = self.narrations[-1]["messages"][0]["content"]
        self.assertIn(edited[-1], self.narrations[-1]["messages"])
        self.assertIn("I trust the final star.", system)
        self.assertNotIn("revised diamond", system)
        self.assertNotIn("rejected spiral", system)
        self.assertEqual(result["context"]["adventure_indices"][-3:], [8, 9, 10])

        await self.resume(prefix)
        await self.chat([*prefix, action("I decide to leave instead.")])
        contents = str(self.narrations[-1]["messages"])
        self.assertNotIn("final star", contents)
        self.assertNotIn("revised diamond", contents)
        self.assertNotIn("rejected spiral", contents)

        foreign_story_id = str(uuid4())
        self.rank(self.bank(story_id=foreign_story_id), *all_candidates)
        await self.chat([action("I have just arrived.")], story_id=foreign_story_id)
        self.assertNotIn("final star", self.narrations[-1]["messages"][0]["content"])
        await self.drain_index()

    async def test_retrieval_slider_uses_one_budget_without_restricting_either_bank(self):
        bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        catalog = world_sources(self.world.references, world_id=self.world.id)
        full_world = {key: source.index_record() for key, source in catalog.items()}
        history = [
            *exchange("I decode the archive.", "Archived dispatch. " + "x " * 2_100),
            *exchange("I check the beacon.", "The newest signal stays steady."),
        ]
        await self.resume(history)
        self.rank(adventure_bank, self.indexed_id(adventure_bank, "Archived dispatch."))
        self.rank(
            bank,
            self.indexed_id(bank, "Oversized catalog detail."),
            self.indexed_id(bank, "Medium card detail."),
            self.indexed_id(bank, "green lantern"),
        )
        messages = [*history, action("Find a path.")]
        medium_card = full_world[self.indexed_id(bank, "Medium card detail.")]["content"]
        self.assertLess(estimate_input([{"role": "system", "content": medium_card}]), 4_000)
        for cap in (4_000, 32_000):
            with self.subTest(cap=cap):
                result = await self.chat(messages, settings={"context_tokens": cap})
                context = result["context"]
                self.assertEqual(context["retrieval_limit"], cap)
                self.assertEqual(context["adventure_indices"], [0, 1, 4])
                self.assertGreater(context["estimated_retrieval_tokens"], 2_000)
                packed = self.narrations[-1]["messages"]
                system = packed[0]["content"]
                self.assertIn("Archived dispatch.", packed[2]["content"])
                self.assertIn("green lantern", system)
                self.assertNotIn("Oversized catalog detail.", system)
                self.assertEqual("Medium card detail." in system, cap == 32_000)
                self.assertEqual({bank_id for bank_id, _ in self.recalls}, {bank, adventure_bank})
                self.assertTrue(all(payload["max_tokens"] == 12_000 for _, payload in self.recalls))
                self.assertEqual(self.indexed[bank], full_world)

    async def test_newest_exchange_is_skipped_when_it_would_exceed_the_retrieval_limit(self):
        world_bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        history = exchange("I review the archive.", "The newest dispatch. " + "x " * 5_000)
        await self.resume(history)
        self.rank(world_bank, self.indexed_id(world_bank, "green lantern"))
        self.rank(adventure_bank, self.indexed_id(adventure_bank, "The newest dispatch."))

        current_action = action("I check the way out.")
        result = await self.chat([*history, current_action], settings={"context_tokens": 4_000})
        context = result["context"]
        self.assertEqual(context["adventure_indices"], [2])
        packed = self.narrations[-1]["messages"]
        self.assertEqual(packed[1:-3], [current_action])
        self.assertIn("green lantern", packed[0]["content"])
        self.assertGreater(context["estimated_retrieval_tokens"], 0)

    async def test_large_required_turn_still_runs_narration_and_memory_triggers(self):
        history = []
        for number in range(1, 5):
            history.extend(exchange(f"I check step {number}.", f"Step {number} remains quiet."))
        self.reply = "The Warden stands beside me."
        current_action = action("I read the full text. " + "x " * 13_000)
        result = await self.chat([*history, current_action], settings={"context_tokens": 4_000})
        self.assertGreater(result["context"]["estimated_input_tokens"], 12_000)
        self.assertEqual(result["context"]["retrieval_limit"], 4_000)
        self.assertEqual(result["context"]["retrieval"], "empty")
        self.assertEqual(result["context"]["adventure_indices"], [len(history)])
        self.assertEqual(self.narrations[-1]["messages"][-4], current_action)
        self.assertEqual(result["inner_self"]["scene_memories"], [
            {"start_turn": 1, "end_turn": 5, "summary": self.summary},
        ])
        self.assertIn("The Warden", [entry["name"] for entry in result["inner_self"]["characters"]])
        self.assertCountEqual(
            [call["kind"] for call in result["context"]["usage"]["calls"]],
            ["narrator", "discovery", "presence", "thoughts", "scene_memory"],
        )

    async def test_recall_outage_stops_before_narration_or_memory_writes_and_preserves_retry(self):
        messages = [*exchange("I enter the archive.", "The Warden greets me."), action("I inspect Dawn City Gate.")]
        world_bank = self.bank()
        adventure_bank = self.bank(story_id=self.story_id)
        self.rank(world_bank, self.indexed_id(world_bank, "green lantern"))
        for bank in (world_bank, adventure_bank):
            with self.subTest(failed_bank=bank):
                self.timed_out_banks = {bank}
                response = await self.http.post("/api/chat", json={"story_id": self.story_id, "messages": messages})
                self.assertEqual(response.status_code, 503, response.text)
                self.assertIn("Hindsight", response.json()["error"])
                self.assertEqual(self.narrations, [])
                self.assertFalse(list((self.root / "memories").rglob("*.yaml")))
        totals = (await self.http.get("/api/usage")).json()["hindsight"]
        self.assertCountEqual(
            [event["scope"] for event in totals["operations"] if event["status"] == "timeout"],
            ["world", "adventure"],
        )
        await self.drain_index()
        with patch.object(self.app.state, "hindsight", None):
            offline = await self.http.post("/api/chat", json={"story_id": self.story_id, "messages": messages})
        self.assertEqual(offline.status_code, 503, offline.text)
        self.assertEqual(self.narrations, [])
        self.timed_out_banks.clear()
        result = await self.chat(messages)
        self.assertEqual(result["context"]["adventure_indices"], [2])
        self.assertEqual(len(self.narrations), 1)
