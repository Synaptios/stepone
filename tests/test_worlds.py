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


def write_world(root, world_id, name, memory, *, prompt_key="world_prompt", prompt_addition=""):
    directory = root / world_id
    directory.mkdir(parents=True)
    documents = {
        "master_prompt.yaml": {
            "world": {"name": name, "description": f"Explore {name}."},
            prompt_key: f"Run a story in {name}.{prompt_addition}  \n\n",
        },
        "characters.yaml": {"characters": {"keeper": {"name": "The Keeper", "owner_lore": memory}}},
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
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        worlds = root / "worlds"
        write_world(worlds, "dc_world", "DC Universe", "I remember the DC world.")
        write_world(
            worlds, "glass_harbor", "Glass Harbor", "I remember the Glass Harbor.",
            prompt_key="prompt", prompt_addition="\n" + "x " * 4_200,
        )
        shared_prompt = (server.WORLDS_DIR / "master_prompt.yaml").read_text(encoding="utf-8")
        (worlds / "master_prompt.yaml").write_text(shared_prompt, encoding="utf-8")
        self.shared_layers = yaml.safe_load(shared_prompt)
        self.world_prompts = {}
        for world_id, key in (("dc_world", "world_prompt"), ("glass_harbor", "prompt")):
            definition = yaml.safe_load((worlds / world_id / "master_prompt.yaml").read_text(encoding="utf-8"))
            self.world_prompts[world_id] = definition[key]
        self.enterContext(patch.multiple(server, ROOT=root, WORLDS_DIR=worlds))
        self.enterContext(patch.object(server, "load_api_key", return_value="mock-key"))
        self.enterContext(patch.dict("os.environ", {"HINDSIGHT_API_URL": ""}))
        app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)
        await self.enterAsyncContext(server.lifespan(app))
        self.narrations = []
        app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=app),
        ))

    def openrouter(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            return httpx.Response(200, json={"answers": {
                key: {"type": "choice", "choice": "present"} for key in payload["questions"]
            }})
        messages = payload["messages"]
        system = messages[0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            return completion("characters: []\nevents: []")
        if system.startswith("Inner Self private thoughts"):
            task = yaml.safe_load(messages[1]["content"])
            return completion(yaml.safe_dump({"thoughts": {"origin": task["character_reference"]["owner_lore"]}}))
        self.narrations.append(messages)
        return completion("The Keeper opens the door.")

    async def test_world_discovery_and_world_scoped_character_options(self):
        all_worlds = (await self.http.get("/api/worlds")).json()["worlds"]
        self.assertEqual({world["id"]: world["name"] for world in all_worlds}, {
            "dc_world": "DC Universe", "glass_harbor": "Glass Harbor",
        })
        default = (await self.http.get("/api/character-options")).json()
        alternate = (await self.http.get("/api/character-options", params={"world_id": "glass_harbor"})).json()
        self.assertEqual(default["class"][0]["name"], "DC Universe Scout")
        self.assertEqual(alternate["class"][0]["name"], "Glass Harbor Scout")
        unknown = await self.http.get("/api/character-options", params={"world_id": "missing"})
        self.assertEqual(unknown.status_code, 404)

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
        dc = await self.http.post("/api/chat", json=common)
        self.assertEqual(dc.status_code, 200, dc.text)
        dc = dc.json()
        self.assertEqual(self.narrations[-1][-2]["content"], self.world_prompts["dc_world"])
        self.assertIn("DC Universe Port", self.narrations[-1][0]["content"])
        history = {"story_id": common["story_id"], "messages": [action, dc["message"]]}
        other_history = {**history, "world_id": "glass_harbor"}
        empty = await self.http.post("/api/inner-self", json=other_history)
        self.assertEqual(empty.json(), {"status": "ready", "characters": [], "observation_status": "unprocessed"})

        harbor = await self.http.post("/api/chat", json={**common, "world_id": "glass_harbor"})
        self.assertEqual(harbor.status_code, 200, harbor.text)
        self.assertEqual(harbor.json()["message"], dc["message"])
        self.assertEqual(self.narrations[-1][-2]["content"], self.world_prompts["glass_harbor"])
        self.assertIn("Glass Harbor Port", self.narrations[-1][0]["content"])
        self.assertNotIn("DC Universe", self.narrations[-1][0]["content"])
        self.assertIn("I remember the DC world.", (await self.http.post("/api/inner-self", json=history)).text)
        self.assertIn("I remember the Glass Harbor.", (await self.http.post("/api/inner-self", json=other_history)).text)
