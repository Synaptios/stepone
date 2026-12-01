import asyncio
import hashlib
import json
import tempfile
import unittest
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import yaml
from starlette.applications import Starlette

import server
from hindsight import Hindsight
from inner_self_store import Brain, MemoryTurn
from narrator_context import estimate_input


SAVES = "/api/worlds/villains/saves"
ROSTER = "/api/worlds/villains/roster"
APEX_NAME = "Apex Institute for Villainous Arts"
DOMINIC = "dominic_huntsman_hawthorne"
TRAYDEN = "trayden_titan_boy_thompson"
OFFICER = "officer_chuck_bailey"
VICTORIA = "victoria_iron_countess_von_vortex"


def character(**overrides):
    return {
        "name": "Ari Vale",
        "alias": "Paperwing",
        "role": "Freshman",
        "description": "A curious student.",
        "power": "Turns paper into birds.",
        "costume": "A gray coat with a paper badge.",
        "additional_details": "",
        "school_id": "apex",
        "school_level": "university",
        "context_scope": "low",
        **overrides,
    }


def exchange(action, reply):
    return [{"role": "user", "content": action}, {"role": "assistant", "content": reply}]


class VillainsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.indexed = {}
        self.recalls = []
        self.recalled_cards = ()
        self.narrations = []
        self.timeout = False
        hindsight_client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.hindsight),
        ))
        service = Hindsight(hindsight_client, "http://hindsight.test")
        self.enterContext(patch.multiple(server, ROOT=self.root, Hindsight=lambda *_: service))
        self.enterContext(patch.dict("os.environ", {
            "OPENROUTER_API_KEY": "test-key",
            "OPENROUTER_MODEL": "typesafe/jev-router",
            "HINDSIGHT_API_URL": "http://hindsight.test",
            "HINDSIGHT_NAMESPACE": "test-villains",
        }))
        self.app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)
        await self.enterAsyncContext(server.lifespan(self.app))
        self.app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=self.app),
        ))
        await asyncio.wait_for(self.app.state.hindsight_jobs.join(), timeout=5)
        self.world_bank = server.bank_id(self.app, "villains")

    def hindsight(self, request):
        bank = request.url.path.split("/")[4]
        payload = json.loads(request.content)
        if request.url.path.endswith("/recall"):
            self.recalls.append((bank, payload))
            if self.timeout:
                raise httpx.ReadTimeout("Simulated recall timeout.", request=request)
            # Include a foreign school's card even for low scope to exercise the local filter.
            results = self.recalled_cards if bank == self.world_bank else ()
            return httpx.Response(200, json={"results": [{"document_id": key} for key in results]})
        documents = self.indexed.setdefault(bank, {})
        documents.update({item["document_id"]: item for item in payload["items"]})
        return httpx.Response(200, json={"success": True, "items_count": len(payload["items"])})

    def openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            return httpx.Response(200, json={"answers": {
                key: {"type": "choice", "choice": "absent"} for key in payload["questions"]
            }})
        prompt = payload["messages"][0]["content"]
        if prompt.startswith("Inner Self NPC discovery"):
            content = "[]"
        else:
            self.narrations.append(payload["messages"])
            content = "The bell rings."
        return httpx.Response(200, json={
            "model": "test/model",
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1_100, "completion_tokens": 4, "cost": 0.01},
        })

    async def create(self, **overrides):
        response = await self.http.post(SAVES, json={"character": character(**overrides)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def card_id(self, record):
        return next(
            key for key, document in self.indexed[self.world_bank].items()
            if document["content"].splitlines()[1].strip() == f"{record}:"
        )

    async def test_world_catalog_and_roster_include_every_school(self):
        world = self.app.state.worlds["villains"]
        self.assertEqual(dict(Counter(section for section, *_ in world.references)), {
            "characters": 229, "schools": 6, "factions_and_groups": 5,
            "media": 1, "locations": 43, "events": 37,
        })
        self.assertEqual(len(self.indexed[self.world_bank]), len(world.references))
        options = (await self.http.get("/api/character-options", params={"world_id": "villains"})).json()
        self.assertEqual(options["creator"], "school")
        self.assertEqual([school["id"] for school in options["schools"]], [
            "apex", "paragon", "primal", "meridian", "auxiliary", "bastion",
        ])
        for scope, count in (("low", 1), ("high", 6)):
            with self.subTest(scope=scope):
                response = await self.http.get(ROSTER, params={"school_id": "apex", "context_scope": scope})
                self.assertEqual(response.status_code, 200)
                schools = response.json()["schools"]
                self.assertEqual(len(schools), count)
                self.assertEqual(schools[0]["name"], APEX_NAME)
                self.assertEqual(
                    [group["id"] for group in schools[0]["groups"]],
                    ["freshman", "sophomore", "junior", "senior", "faculty"],
                )
                self.assertEqual(
                    [len(group["members"]) for group in schools[0]["groups"]],
                    [7, 7, 7, 6, 11],
                )
                names = [
                    member["name"] for school in schools for group in school["groups"] for member in group["members"]
                ]
                self.assertIn('Dominic "Huntsman" Hawthorne', names)
                self.assertEqual('Trayden "Titan Boy" Thompson' in names, scope == "high")
                victoria = next(member for member in schools[0]["groups"][0]["members"] if member["id"] == VICTORIA)
                card = next(record for section, record_id, record, _ in world.references
                            if section == "characters" and record_id == VICTORIA)
                self.assertEqual(victoria["entry"], card["entry"])
                self.assertEqual(victoria["aliases"], card["aliases"])
                self.assertEqual((victoria["type"], victoria["role"], victoria["cohort"]),
                                 ("Apex Student", "student", "freshman"))
                if scope == "high":
                    self.assertEqual(len(names), 192)

    async def test_same_school_saves_are_independent_and_revision_guards_turn_replacements(self):
        now = datetime(2026, 1, 1, tzinfo=UTC)
        times = [(now + timedelta(minutes=index)).isoformat() for index in range(6)]
        with patch("world_saves._timestamp", side_effect=times):
            first = await self.create(name="  Ari Vale  ")
            second = await self.create(name="Remi Swift", school_level="high_school")
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(first["character"]["name"], "Ari Vale")
            self.assertEqual(first["school_name"], second["school_name"])
            self.assertEqual((first["created_at"], first["updated_at"]), (times[0], times[0]))
            summary = (await self.http.get(SAVES)).json()["saves"]
            self.assertEqual([row["id"] for row in summary], [second["id"], first["id"]])
            self.assertEqual(summary[0], {
                "id": second["id"], "character_name": "Remi Swift", "school_name": APEX_NAME,
                "school_level": "high_school", "turn_count": 0, "updated_at": times[1],
            })

            path = f"{SAVES}/{first['id']}"
            opening = exchange("I enter the lobby.", "Students fill the lobby.")
            speech = exchange("I greet the librarian.", "The librarian waves.")
            initial = await self.http.put(path, json={
                "revision": 1, "from_turn": 0, "messages": [*opening, *speech], "contexts": [{"first": True}, None],
            })
            self.assertEqual(initial.json(), {"revision": 2})
            retry = exchange("I greet the librarian.", "The librarian smiles.")
            replacement = {"revision": 2, "from_turn": 1, "messages": retry, "contexts": [{"retry": True}]}
            self.assertEqual((await self.http.put(path, json=replacement)).json(), {"revision": 3})
            self.assertEqual((await self.http.put(path, json=replacement)).status_code, 409)

            edited = exchange("I greet the librarian.", "The librarian offers a tour.")
            edit = await self.http.put(path, json={
                "revision": 3, "from_turn": 1, "messages": edited, "contexts": [{"edited": True}],
            })
            self.assertEqual(edit.json(), {"revision": 4})
            reopened = (await self.http.get(path)).json()
            self.assertEqual(reopened["messages"], [*opening, *edited])
            self.assertEqual(reopened["contexts"], [{"first": True}, {"edited": True}])
            self.assertEqual((reopened["created_at"], reopened["updated_at"]), (times[0], times[4]))

            erase = await self.http.put(path, json={
                "revision": 4, "from_turn": 1, "messages": [], "contexts": [],
            })
            self.assertEqual(erase.json(), {"revision": 5})
            after_erase = (await self.http.get(path)).json()
            self.assertEqual(after_erase["messages"], opening)
            self.assertEqual(after_erase["contexts"], [{"first": True}])
            self.assertEqual((await self.http.get(f"{SAVES}/{second['id']}")).json(), second)
            summary = (await self.http.get(SAVES)).json()["saves"]
            self.assertEqual([row["turn_count"] for row in summary], [1, 0])
            self.assertEqual([row["id"] for row in summary], [first["id"], second["id"]])

    async def test_version_two_thoughts_survive_resume_and_the_next_turn(self):
        save = await self.create()
        story_id = save["id"]
        path = f"{SAVES}/{story_id}"
        world = self.app.state.worlds["villains"]
        completed = exchange("I ask Victoria to keep the invitation.", "Victoria folds the invitation.")
        resolution = {
            "version": 1, "ref": "a" * 64, "keeps_scene": False,
            "beats": [{"id": "b1", "start": 0, "end": len(completed[1]["content"]), "scope": "public"}],
        }
        accepted = [completed[0], {**completed[1], "resolution": resolution}]
        await world.save_store.update(story_id, save["revision"], accepted, [None])

        # Compute the historical key using the feature branch format, independent of main's implementation.
        digest = hashlib.sha256(b"stepone-inner-self-v1\x00")
        for message in completed:
            content = message["content"].encode("utf-8")
            digest.update(len(content).to_bytes(8, "big"))
            digest.update(content)
        encoded = json.dumps(resolution, sort_keys=True).encode("ascii")
        digest.update(b"stepone-resolution\x00")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        key = digest.hexdigest()
        victoria_id = "victoria"
        existing_thoughts = {"invitation": "I should keep the invitation somewhere safe."}
        existing_turn = {
            "status": "ready", "present": [victoria_id],
            "updates": {
                victoria_id: {"name": "Victoria", "aliases": ["Iron Countess"], "thoughts": existing_thoughts},
            },
            "observations": {"status": "ready", "events": []},
            "presence_checked": [victoria_id],
        }
        memory_path = self.root / ".inner_self" / "villains" / f"{story_id}.yaml"
        memory_path.parent.mkdir(parents=True)
        memory_path.write_text(
            yaml.safe_dump({"version": 2, "turns": {key: existing_turn}}), encoding="utf-8",
        )

        body = {"world_id": "villains", "story_id": story_id}
        before = await self.http.post("/api/inner-self", json={**body, "messages": completed})
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()["status"], "ready")
        self.assertEqual(before.json()["characters"][0]["id"], victoria_id)
        self.assertEqual(yaml.safe_load(before.json()["characters"][0]["yaml"]), existing_thoughts)
        self.assertEqual(before.json()["thought_character_ids"], [VICTORIA])
        self.assertNotIn("thought_history", before.json())
        history = await self.http.post("/api/inner-self", json={**body, "messages": completed, "character_id": VICTORIA})
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["thought_history"], [{
            "turn": 1, "thoughts": [{"label": "invitation", "text": existing_thoughts["invitation"]}],
        }])

        thought_requests = []
        new_thoughts = {"library": "I can show Ari the library."}

        def provider(request):
            payload = json.loads(request.content)
            if request.url.path.endswith("/decisions"):
                return httpx.Response(200, json={"answers": {
                    key: {"type": "choice", "choice": "present" if "Marianna" in question["instructions"] else "absent"}
                    for key, question in payload["questions"].items()
                }})
            system = payload["messages"][0]["content"]
            if system.startswith("Inner Self NPC discovery"):
                content = "- name: Marianna\n"
            elif system.startswith("Inner Self private thoughts"):
                thought_requests.append(yaml.safe_load(payload["messages"][1]["content"]))
                content = yaml.safe_dump({"thoughts": new_thoughts})
            else:
                self.narrations.append(payload["messages"])
                content = "Marianna offers to show Ari the library."
            return httpx.Response(200, json={
                "model": "test/model",
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            })

        self.app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(provider),
        ))
        action = {"role": "user", "content": "I ask Marianna about the library."}
        response = await self.http.post("/api/chat", json={**body, "messages": [*completed, action]})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(len(thought_requests), 1)
        self.assertIn("Marianna", thought_requests[0]["npc"]["name"])
        self.assertTrue(all(set(message) == {"role", "content"} for message in self.narrations[0]))
        self.assertNotIn(resolution["ref"], json.dumps(self.narrations[0]))

        appended = await self.http.put(path, json={
            "revision": 2, "from_turn": 1, "messages": [action, result["message"]], "contexts": [result["context"]],
        })
        self.assertEqual(appended.json(), {"revision": 3})
        reloaded = (await self.http.get(path)).json()
        self.assertEqual(reloaded["messages"], [*accepted, action, result["message"]])
        after = await self.http.post("/api/inner-self", json={
            **body, "messages": [*completed, action, result["message"]],
        })
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(
            [yaml.safe_load(entry["yaml"]) for entry in after.json()["characters"]], [new_thoughts, existing_thoughts],
        )
        stored = yaml.safe_load(memory_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 2)
        self.assertEqual(stored["turns"][key], existing_turn)
        self.assertEqual(len(stored["turns"]), 2)

    async def test_thought_history_preserves_changes_and_follows_the_accepted_branch(self):
        save = await self.create()
        story_id = save["id"]
        path = f"{SAVES}/{story_id}"
        memory = self.app.state.worlds["villains"].inner_self
        first = exchange("I show the ledger.", "Victoria studies it.")
        second = exchange("I ask what Victoria noticed.", "Victoria points to the date.")
        third = exchange("I put the ledger away.", "Victoria goes to class.")
        history = [*first, *second, *third]
        still = "I should watch the ledger."
        initial = "I trust its date."
        revised = "The date may have been changed."
        extra = "The missing page matters."
        ambiguous_id = "ambiguous_peer"
        unknown_id = "unlisted_librarian"
        snapshots = [
            {
                "victoria": Brain("Victoria", {"ledger": still, "date": initial}),
                ambiguous_id: Brain("Aiden", {"secret": "Keep this thought distinct."}, ("Victoria",)),
                unknown_id: Brain("Asha Brindle", {"book": "One copy is missing."}),
            },
            {
                "victoria": Brain("Victoria", {"ledger": still, "date": revised}),
                VICTORIA: Brain("Victoria von Vortex", {"ledger": still, "date": revised, "page": extra}),
            },
            {"victoria": Brain("Victoria", {}), VICTORIA: Brain("Victoria von Vortex", {})},
        ]
        for number, updates in enumerate(snapshots, start=1):
            await memory.save_turn(story_id, history[:number * 2], MemoryTurn(
                tuple(updates), updates,
            ))
        accepted = await self.http.put(path, json={
            "revision": 1, "from_turn": 0, "messages": history, "contexts": [None, None, None],
        })
        self.assertEqual(accepted.status_code, 200, accepted.text)
        body = {"world_id": "villains", "story_id": story_id, "messages": history}
        index = await self.http.post("/api/inner-self", json=body)
        self.assertEqual(index.status_code, 200, index.text)
        self.assertEqual({row["id"] for row in index.json()["characters"]}, {ambiguous_id, unknown_id})
        self.assertEqual(index.json()["thought_character_ids"], sorted([ambiguous_id, unknown_id, VICTORIA]))
        with patch("server.queue_adventure_snapshot") as queue:
            lookup = await self.http.post("/api/inner-self", json={**body, "character_id": VICTORIA})
            queue.assert_not_awaited()
        self.assertEqual(lookup.status_code, 200, lookup.text)
        self.assertEqual(lookup.json(), {"thought_history": [
            {"turn": 1, "thoughts": [{"label": "ledger", "text": still}, {"label": "date", "text": initial}]},
            {"turn": 2, "thoughts": [{"label": "date", "text": revised}, {"label": "page", "text": extra}]},
        ]})
        with patch("server.load_memories", return_value=None):
            unavailable = await self.http.post("/api/inner-self", json={**body, "character_id": VICTORIA})
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertIn("Try again", unavailable.json()["error"])
        for payload in ({"character_id": "../private"}, {"character_id": VICTORIA, "refresh": True}):
            invalid = await self.http.post("/api/inner-self", json={**body, **payload})
            self.assertEqual(invalid.status_code, 400, invalid.text)

        alternative = exchange("I ask what Victoria noticed.", "Victoria points to the signature.")
        replacement = [*first, *alternative]
        signature = "The signature looks familiar."
        await memory.save_turn(story_id, replacement, MemoryTurn(
            (VICTORIA,), {VICTORIA: Brain("Victoria", {"ledger": still, "signature": signature})},
        ))
        changed = await self.http.put(path, json={
            "revision": 2, "from_turn": 1, "messages": alternative, "contexts": [None],
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        stale = await self.http.post("/api/inner-self", json={**body, "character_id": VICTORIA})
        self.assertEqual(stale.status_code, 409, stale.text)
        refreshed = await self.http.post("/api/inner-self", json={
            **body, "messages": replacement, "character_id": VICTORIA,
        })
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["thought_history"], [
            {"turn": 1, "thoughts": [{"label": "ledger", "text": still}, {"label": "date", "text": initial}]},
            {"turn": 2, "thoughts": [{"label": "signature", "text": signature}]},
        ])

    async def test_chat_uses_saved_level_and_scopes_recalled_cards(self):
        low = await self.create(school_level="high_school")
        high = await self.create(context_scope="high")
        ids = {record: self.card_id(record) for record in (DOMINIC, TRAYDEN, OFFICER)}
        self.recalled_cards = (ids[TRAYDEN], ids[DOMINIC], ids[OFFICER])
        self.assertIn("school-apex", self.indexed[self.world_bank][ids[DOMINIC]]["tags"])
        self.assertIn("world-shared", self.indexed[self.world_bank][ids[OFFICER]]["tags"])
        body = {
            "world_id": "villains",
            "messages": [{"role": "user", "content": "I look for Dominic, Trayden, and Officer Chuck Bailey."}],
            "character": character(name="Untrusted client name", context_scope="high", school_id="paragon"),
        }
        shared = yaml.safe_load((server.WORLDS_DIR / "master_prompt.yaml").read_text(encoding="utf-8"))
        villains = yaml.safe_load((server.WORLDS_DIR / "villains" / "master_prompt.yaml").read_text(encoding="utf-8"))
        layers = [
            ("master_prompt", shared["master_prompt"]),
            ("world_prompt", villains["world_prompt"]),
            ("prose_layer", shared["prose_layer"]),
        ]
        tail = [{"role": "system", "content": content} for _, content in layers]
        full_world = self.indexed[self.world_bank].copy()
        for scope, save, cap in (
            ("low", low, 4_000), ("low", low, 32_000), ("high", high, 4_000),
        ):
            with self.subTest(scope=scope, cap=cap):
                response = await self.http.post("/api/chat", json={
                    **body, "story_id": save["id"], "settings": {"context_tokens": cap},
                })
                self.assertEqual(response.status_code, 200, response.text)
                context = response.json()["context"]
                sections = context["sections"]
                messages = self.narrations[-1]
                self.assertEqual([(section["id"], section["content"]) for section in sections[-3:]], layers)
                preamble = {"role": "system", "content": "\n\n".join(section["content"] for section in sections[:-3])}
                adventure = [body["messages"][index] for index in context["adventure_indices"]]
                self.assertEqual(messages, [preamble, *adventure, *tail])
                self.assertNotIn("input_limit", context)
                self.assertEqual(context["retrieval_limit"], cap)
                self.assertEqual(context["estimated_input_tokens"], estimate_input(messages))
                self.assertLessEqual(context["estimated_retrieval_tokens"], cap)
                self.assertEqual(self.indexed[self.world_bank], full_world)
                self.assertEqual(context["retrieval"], "ready")
                self.assertIn(DOMINIC, messages[0]["content"])
                self.assertIn(OFFICER, messages[0]["content"])
                self.assertEqual(TRAYDEN in messages[0]["content"], scope == "high")
                self.assertIn(APEX_NAME, messages[0]["content"])
                self.assertNotIn("Untrusted client name", messages[0]["content"])
                self.assertEqual("the selected school is a high school." in messages[0]["content"], scope == "low")
                plot = next(section["content"] for section in context["sections"] if section["id"] == "plot")
                self.assertIn("name: Ari Vale", plot)
                self.assertIn("school_level: " + ("High school" if scope == "low" else "University"), plot)
                query = [payload for bank, payload in self.recalls if bank == self.world_bank][-1]
                self.assertEqual(query["max_tokens"], 12_000)
                self.assertEqual(query["tags_match"], "any_strict")
                eligible_ids = {
                    key for key, card in full_world.items()
                    if scope == "high" or {"world-shared", "school-apex"}.intersection(card["tags"])
                }
                catalog = self.app.state.hindsight_catalogs["villains"]
                self.assertCountEqual(query["tags"], [catalog[key].recall_tag for key in eligible_ids])
                rankable = {key for key, card in full_world.items() if set(query["tags"]).intersection(card["tags"])}
                self.assertEqual(rankable, eligible_ids)
                self.assertIn(ids[DOMINIC], rankable)
                self.assertIn(ids[OFFICER], rankable)
                self.assertEqual(ids[TRAYDEN] in rankable, scope == "high")
        self.recalled_cards = ()
        empty = await self.http.post("/api/chat", json={**body, "story_id": high["id"]})
        self.assertEqual(empty.status_code, 200, empty.text)
        context = empty.json()["context"]
        self.assertEqual(context["retrieval"], "empty")
        self.assertEqual(context["estimated_retrieval_tokens"], 0)
        self.assertFalse(any(section["id"] == "lore" for section in context["sections"]))
        self.assertIn(APEX_NAME, self.narrations[-1][0]["content"])
        self.assertIn(APEX_NAME, self.recalls[-2][1]["query"])

        before = (await self.http.get(f"{SAVES}/{low['id']}")).json()
        self.timeout = True
        narration_count = len(self.narrations)
        response = await self.http.post("/api/chat", headers={"Accept": "application/x-ndjson"}, json={
            **body, "story_id": low["id"],
        })
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual([event.get("type") for event in events], ["error"])
        self.assertIn("Hindsight", events[0]["error"])
        self.assertEqual(len(self.narrations), narration_count)
        self.assertEqual((await self.http.get(f"{SAVES}/{low['id']}")).json(), before)
        self.assertEqual(
            (await self.http.post("/api/chat", json={**body, "story_id": str(uuid4())})).status_code, 404,
        )
        self.assertEqual((await self.http.post("/api/chat", json=body)).status_code, 400)
