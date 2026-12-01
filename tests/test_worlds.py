import asyncio
import json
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


def write_world(root, world_id, name, memory, *, metadata=None, prompt_key="world_prompt", prompt_addition=""):
    directory = root / world_id
    directory.mkdir(parents=True)
    documents = {
        "master_prompt.yaml": {
            "world": {"name": name, "description": f"Explore {name}.", **(metadata or {})},
            prompt_key: f"Run a story in {name}.{prompt_addition}  \n\n",
        },
        "characters.yaml": {"characters": {"keeper": {"name": "The Keeper", "summary": memory}}},
        "factions_and_groups.yaml": {"factions_and_groups": {"guild": {"name": f"{name} Guild"}}},
        "races_and_peoples.yaml": {"races_and_peoples": {"human": {"name": f"{name} Human"}}},
        "classes_and_alignments.yaml": {"classes": {"scout": {"name": f"{name} Scout"}}, "alignments": {"neutral": {"name": "Neutral"}}},
        "items.yaml": {"items": {"lantern": {"name": "Lantern"}}},
        "locations.yaml": {"locations": {"port": {"name": f"{name} Port"}}},
    }
    for filename, document in documents.items():
        (directory / filename).write_text(yaml.safe_dump(document), encoding="utf-8")


def completion(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})


class WorldTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        worlds = root / "worlds"
        write_world(worlds, "brass_reach", "Brass Reach", "I remember the Brass Reach.",
                    metadata={"legacy_unscoped_storage": True})
        write_world(
            worlds, "glass_harbor", "Glass Harbor", "I remember the Glass Harbor.",
            metadata={"default": True, "quickstart": {"name": "Bryn Quill", "gender": "female"}},
            prompt_key="prompt", prompt_addition="\n" + "x " * 4_200,
        )
        campus = worlds / "salt_marsh"
        campus.mkdir()
        (campus / "master_prompt.yaml").write_text(yaml.safe_dump({
            "world": {"name": "Salt Marsh", "description": "Meet the navigators.",
                      "creator": "school", "image": "chart.png"},
            "world_prompt": "Write about the tide schools of the marsh.",
        }), encoding="utf-8")
        self.poster = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
            "0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082"
        )
        (campus / "chart.png").write_bytes(self.poster)
        (campus / "campus.yml").write_text(yaml.safe_dump({
            "schools": {
                key: {"name": label, "school_id": key, "description": "A school of navigation."}
                for key, label in (("ebb", "Ebb College"), ("flow", "Flow College"))
            },
            "traditions": {
                "knots": {"name": "Ebb Knot Ceremony", "school_id": "ebb"},
                "flags": {"name": "Flow Flag Ceremony", "school_id": "flow"},
                "market": {"name": "Marsh Market"},
            },
        }), encoding="utf-8")
        shared_prompt = (server.WORLDS_DIR / "master_prompt.yaml").read_text(encoding="utf-8")
        (worlds / "master_prompt.yaml").write_text(shared_prompt, encoding="utf-8")
        self.shared_layers = yaml.safe_load(shared_prompt)
        self.world_prompts = {}
        for world_id, key in (("brass_reach", "world_prompt"), ("glass_harbor", "prompt")):
            definition = yaml.safe_load((worlds / world_id / "master_prompt.yaml").read_text(encoding="utf-8"))
            self.world_prompts[world_id] = definition[key]
        self.enterContext(patch.multiple(server, ROOT=root, WORLDS_DIR=worlds))
        self.enterContext(patch.object(server, "load_api_key", return_value="mock-key"))
        self.documents = {}
        self.recalls = []
        self.ranked_cards = set()
        memory_http = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.MockTransport(self.hindsight)))
        self.enterContext(patch.object(server, "Hindsight", return_value=Hindsight(memory_http, "http://memory.test")))
        self.enterContext(patch.dict("os.environ", {"HINDSIGHT_API_URL": "http://memory.test"}))
        app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)
        await self.enterAsyncContext(server.lifespan(app))
        await asyncio.wait_for(app.state.hindsight_jobs.join(), timeout=5)
        self.app = app
        self.narrations = []
        app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=app),
        ))

    def hindsight(self, request):
        bank = request.url.path.split("/")[4]
        payload = json.loads(request.content)
        documents = self.documents.setdefault(bank, {})
        if request.url.path.endswith("/recall"):
            self.recalls.append((bank, payload))
            return httpx.Response(200, json={"results": [
                {"document_id": key} for key, doc in documents.items()
                if doc["metadata"].get("card_id") in self.ranked_cards
                and set(payload["tags"]).intersection(doc["tags"])
            ]})
        documents.update({doc["document_id"]: doc for doc in payload["items"]})
        return httpx.Response(200, json={"success": True, "items_count": len(payload["items"])})

    def openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            return httpx.Response(200, json={"answers": {
                key: {"type": "choice", "choice": "present"} for key in payload["questions"]
            }})
        messages = payload["messages"]
        system = messages[0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            return completion("[]")
        if system.startswith("Inner Self private thoughts"):
            task = yaml.safe_load(messages[1]["content"])
            return completion(yaml.safe_dump({"thoughts": {"origin": task["character_reference"]["summary"]}}))
        self.narrations.append(messages)
        return completion("The Keeper opens the door.")

    async def test_world_discovery_and_world_scoped_character_options(self):
        all_worlds = (await self.http.get("/api/worlds")).json()["worlds"]
        self.assertEqual({world["id"]: world["name"] for world in all_worlds}, {
            "brass_reach": "Brass Reach", "glass_harbor": "Glass Harbor", "salt_marsh": "Salt Marsh",
        })
        default = (await self.http.get("/api/character-options")).json()
        alternate = (await self.http.get("/api/character-options", params={"world_id": "brass_reach"})).json()
        self.assertEqual(default["class"][0]["name"], "Glass Harbor Scout")
        self.assertEqual(alternate["class"][0]["name"], "Brass Reach Scout")
        self.assertEqual(default["quickstart"], {
            "name": "Bryn Quill", "gender": "female", "class": "scout", "location": "port",
            "race": "human", "faction": "guild", "alignment": "neutral",
        })
        self.assertEqual([w["id"] for w in all_worlds if w.get("legacy_unscoped_storage")], ["brass_reach"])
        campus = next(world for world in all_worlds if world["id"] == "salt_marsh")
        self.assertEqual(campus["creator"], "school")
        artwork = await self.http.get(campus["image"])
        self.assertEqual(artwork.headers["content-type"], "image/png")
        self.assertEqual(artwork.content, self.poster)
        unknown = await self.http.get("/api/character-options", params={"world_id": "missing"})
        self.assertEqual(unknown.status_code, 404)

    def test_two_worlds_cannot_claim_the_same_legacy_saves_or_default(self):
        worlds = self.root / "worlds"
        manifest = worlds / "salt_marsh" / "master_prompt.yaml"
        definition = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        for flag in ("default", "legacy_unscoped_storage"):
            with self.subTest(flag=flag):
                changed = {**definition, "world": {**definition["world"], flag: True}}
                manifest.write_text(yaml.safe_dump(changed), encoding="utf-8")
                with self.assertRaises(ValueError):
                    server.load_worlds(worlds, self.root / ".inner_self")

    async def test_new_school_world_scopes_its_own_lore_on_the_narrator_request(self):
        world_id = "salt_marsh"
        options = (await self.http.get("/api/character-options", params={"world_id": world_id})).json()
        self.assertEqual({school["id"] for school in options["schools"]}, {"ebb", "flow"})
        self.ranked_cards.update(("knots", "flags", "market"))
        world_bank = server.bank_id(self.app, world_id)
        action = {"role": "user", "content": "Which ceremonies will I see at the market?"}
        for scope in ("low", "high"):
            with self.subTest(scope=scope):
                character = {
                    "name": "Kit", "alias": "Plover", "role": "Cartographer", "description": "An archivist.",
                    "power": "None", "costume": "A canvas jacket", "additional_details": "",
                    "school_id": "flow", "context_scope": scope, "school_level": "university",
                }
                save = await self.http.post(f"/api/worlds/{world_id}/saves", json={"character": character})
                self.assertEqual(save.status_code, 201, save.text)
                response = await self.http.post("/api/chat", json={
                    "world_id": world_id, "story_id": save.json()["id"], "messages": [action],
                })
                self.assertEqual(response.status_code, 200, response.text)
                lookup = next(payload for bank, payload in reversed(self.recalls) if bank == world_bank)
                self.assertEqual(lookup["tags_match"], "any_strict")
                self.assertIn("Flow College", lookup["query"])
                filter_tags = set(lookup["tags"])
                eligible = {
                    item["metadata"]["card_id"] for item in self.documents[world_bank].values()
                    if filter_tags.intersection(item["tags"])
                }
                self.assertEqual(eligible, {"flow", "flags", "market"} if scope == "low"
                                 else {"ebb", "flow", "knots", "flags", "market"})
                messages = self.narrations[-1]
                self.assertEqual(messages[-4], action)
                self.assertEqual(messages[-2]["content"], "Write about the tide schools of the marsh.")
                self.assertIn("Flow Flag Ceremony", messages[0]["content"])
                self.assertIn("Marsh Market", messages[0]["content"])
                self.assertEqual("Ebb Knot Ceremony" in messages[0]["content"], scope == "high")
                self.assertEqual(response.json()["context"]["retrieval"], "ready")

    async def test_yaml_prompt_layers_follow_current_action_verbatim(self):
        action = {"role": "user", "content": "I wait."}
        for world_id, world_prompt in self.world_prompts.items():
            with self.subTest(world=world_id):
                response = await self.http.post("/api/chat", json={
                    "world_id": world_id,
                    "messages": [action],
                    "settings": {"context_tokens": 4_000},
                })
                self.assertEqual(response.status_code, 200, response.text)
                context = response.json()["context"]
                layers = [
                    ("master_prompt", self.shared_layers["master_prompt"]),
                    ("world_prompt", world_prompt),
                    ("prose_layer", self.shared_layers["prose_layer"]),
                ]
                self.assertEqual([(section["id"], section["content"]) for section in context["sections"]], layers)
                self.assertEqual(context["adventure_indices"], [0])
                self.assertEqual(self.narrations[-1], [action, *[
                    {"role": "system", "content": content} for _, content in layers
                ]])
                self.assertEqual(context["estimated_retrieval_tokens"], 0)
                if world_id == "glass_harbor":
                    self.assertGreater(context["estimated_input_tokens"], 4_000)

    async def test_world_scoped_narration_and_memory_with_identical_transcript(self):
        character = {
            "name": "Ari", "gender": "unspecified", "race": "human", "class": "scout",
            "faction": "guild", "location": "port", "alignment": "neutral",
        }
        action = {"role": "user", "content": "I greet the Keeper."}
        common = {"story_id": str(uuid4()), "messages": [action], "character": character}
        self.ranked_cards.add("keeper")
        brass = await self.http.post("/api/chat", json={**common, "world_id": "brass_reach"})
        self.assertEqual(brass.status_code, 200, brass.text)
        brass = brass.json()
        self.assertEqual(self.narrations[-1][-2]["content"], self.world_prompts["brass_reach"])
        self.assertIn("Brass Reach Port", self.narrations[-1][0]["content"])
        history = {"story_id": common["story_id"], "world_id": "brass_reach", "messages": [action, brass["message"]]}
        other_history = {**history, "world_id": "glass_harbor"}
        empty = await self.http.post("/api/inner-self", json=other_history)
        self.assertEqual(empty.json(), {"status": "ready", "characters": [], "thought_character_ids": []})

        harbor = await self.http.post("/api/chat", json={**common, "world_id": "glass_harbor"})
        self.assertEqual(harbor.status_code, 200, harbor.text)
        self.assertEqual(harbor.json()["message"], brass["message"])
        self.assertEqual(self.narrations[-1][-2]["content"], self.world_prompts["glass_harbor"])
        self.assertIn("Glass Harbor Port", self.narrations[-1][0]["content"])
        self.assertNotIn("Brass Reach", self.narrations[-1][0]["content"])
        self.assertIn("I remember the Glass Harbor.", self.narrations[-1][0]["content"])
        self.assertTrue((self.root / ".inner_self" / (common["story_id"] + ".yaml")).is_file())
        self.assertTrue((self.root / ".inner_self" / "glass_harbor" / (common["story_id"] + ".yaml")).is_file())
        self.assertIn("I remember the Brass Reach.", (await self.http.post("/api/inner-self", json=history)).text)
        self.assertIn("I remember the Glass Harbor.", (await self.http.post("/api/inner-self", json=other_history)).text)
