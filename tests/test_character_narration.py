import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import httpx
import yaml
from starlette.applications import Starlette

import server
from hindsight import Hindsight
from observations import project_observations
from turn_usage import UsageLog


VICTORIA = "victoria_iron_countess_von_vortex"
MARIANNA = "marianna_mirror_girl_masters"
QUESTION = "I ask Victoria whether Dallas is here."
ANSWER = 'Victoria answers you, "Dallas is already warming up." Marianna stands beside her.'
DISCLOSURE = 'Marianna tells Victoria, "I brought him coffee."'
FAMILY_ACCOUNT = 'Victoria tells you, "At an auction. Dad swears he meant to buy the painting."'


def grant(character, via, evidence, source=None):
    return {"character": character, "via": via, "evidence": evidence, "perceived_source": source}


def span(message, quote):
    return {"message": message, "quote": quote}


def event(kind, actor, detail, source, *recipients):
    return {"kind": kind, "actor": actor, "content": detail, "source": source, "recipients": list(recipients)}


class CharacterNarrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)
        self.app.state.worlds = server.load_worlds(server.WORLDS_DIR, root / ".inner_self")
        self.world = self.app.state.worlds["villains"]
        self.app.state.usage_log = UsageLog(root / "usage.jsonl")
        self.app.state.model = server.JEV_ROUTER_MODEL
        self.app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.model),
        ))
        recall = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.MockTransport(self.recall)))
        self.app.state.hindsight = Hindsight(recall, "http://hindsight.test")
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=self.app),
        ))
        self.calls, self.recalls, self.thoughts = [], [], []
        self.discovery_scenes = []
        self.choices = []
        self.timeout = False

    async def new_save(self):
        return await self.world.save_store.create({
            "name": "Ari", "alias": "Paperwing", "role": "Freshman", "description": "A student.",
            "power": "None", "costume": "A coat.", "additional_details": "A secret only the player knows.",
            "school_id": "apex", "school_level": "university", "context_scope": "high",
        }, "Apex Institute for Villainous Arts")

    def recall(self, request):
        data = json.loads(request.content)
        self.recalls.append(data)
        if self.timeout:
            raise httpx.ReadTimeout("Fixture timeout", request=request)
        results = [{"document_id": "legacy-raw-diary"}]
        results.extend({"document_id": tag.removeprefix("scope-doc-")} for tag in data.get("tags", [])
                       if tag.startswith("scope-doc-scoped-observation-"))
        return httpx.Response(200, json={"results": results})

    def model(self, request):
        payload = json.loads(request.content)
        if request.url.path.endswith("/decisions"):
            scene = payload["state"]["narrated_scene"]
            answers = {}
            for key, question in payload["questions"].items():
                if "granted" in question["criteria"]:
                    choice = "granted"
                elif key == MARIANNA and "Marianna" in scene or key == VICTORIA and "Victoria" in scene:
                    choice = "present"
                else:
                    choice = "absent"
                answers[key] = {"type": "choice", "choice": choice}
            return httpx.Response(200, json={"answers": answers, "usage": {"cost": 0.001}})
        system = payload["messages"][0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            numbered = yaml.safe_load(payload["messages"][1]["content"])["transcript"]
            scene = {key: " ".join(text for _, text in spans) for key, spans in numbered.items()}
            self.discovery_scenes.append(scene)
            answer = json.dumps({"characters": [], "events": self.extract(scene)}, ensure_ascii=False)
        elif system.startswith("Inner Self private thoughts"):
            self.thoughts.append(payload["messages"])
            answer = "thoughts: {plan: 'I will wait for an answer.'}"
        else:
            self.calls.append(payload["messages"])
            answer = self.choices.pop(0)
            if answer is None:
                return httpx.Response(503, json={"error": {"code": 503, "message": "fixture"}})
        usage = {"prompt_tokens": 85, "completion_tokens": 30, "cost": 0.002}
        return httpx.Response(200, json={
            "model": "test/jev", "choices": [{"message": {"content": answer}, "finish_reason": "stop"}], "usage": usage,
        })

    @staticmethod
    def extract(scene):
        reply = scene["narrated_scene"]
        evidence = span("narrated_scene", reply)
        if reply.startswith("Marianna hands you"):
            return [event("action", "Marianna", reply, evidence,
                          grant("Marianna", "acted", evidence), grant("player", "saw", evidence, "Marianna"))]
        if reply == ANSWER:
            action = span("player_action", QUESTION)
            return [event("statement", "player", QUESTION, action,
                          grant("Victoria", "heard", evidence), grant("Marianna", "heard", evidence))]
        if reply in (DISCLOSURE, FAMILY_ACCOUNT):
            speaker = "Marianna" if reply == DISCLOSURE else "Victoria"
            recipient = "Victoria" if reply == DISCLOSURE else "player"
            return [event("statement", speaker, reply.split('"')[1], evidence,
                          grant(speaker, "said", evidence), grant(recipient, "heard", evidence, speaker))]
        return []

    async def turn(self, save, action, replies, *, streaming=False, retry=None):
        self.choices.extend(replies)
        first_call = len(self.calls)
        body = {"world_id": self.world.id, "story_id": save["id"], "messages": [
            *save["messages"], {"role": "user", "content": action},
        ]}
        if retry:
            body["retry"] = {"guidance": retry, "previous_reply": "A superseded reply."}
        headers = {"Accept": server.CHAT_STREAM_TYPE} if streaming else {}
        response = await self.http.post("/api/chat", json=body, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        if streaming:
            events = [json.loads(line) for line in response.text.splitlines()]
            self.assertEqual([row["type"] for row in events].count("done"), 1)
            result = events[-1]
            self.assertEqual("".join(row["text"] for row in events if row["type"] == "delta"), result["message"]["content"])
        else:
            result = response.json()
        self.assertEqual([entry["messages"] for entry in result["context"]["writing_calls"]], self.calls[first_call:])
        save = await self.world.save_store.update(
            save["id"], save["revision"], [*body["messages"], result["message"]],
            [*save["contexts"], result["context"]],
        )
        return save, result

    async def test_private_kitchen_detail_does_not_change_victorias_inputs_or_queries(self):
        for timeout in (False, True):
            self.timeout = timeout
            branches = []
            for item in ("coffee", "book"):
                save, _ = await self.turn(await self.new_save(), "I wait.", [f"Marianna hands you the {item} while you are alone with her."])
                thought_start, recall_start = len(self.thoughts), len(self.recalls)
                _, result = await self.turn(save, f"I silently remember the {item}. {QUESTION}", [ANSWER])
                victoria = next(row for row in self.thoughts[thought_start:] if "name: Victoria" in row[-1]["content"])
                self.assertNotIn(f"the {item}", str(victoria))
                writer = result["context"]["writing_calls"][0]["messages"]
                self.assertNotIn(f"the {item}", str(writer))
                self.assertNotIn("private diary", str(writer))
                self.assertEqual(len(result["context"]["usage"]["calls"]), 5)
                branches.append((victoria, writer, self.recalls[recall_start:]))
            self.assertEqual(*branches)

    async def test_disclosure_family_account_and_erased_claim(self):
        save, _ = await self.turn(await self.new_save(), "I wait.", ["Marianna hands you the coffee while you are alone with her."])
        save, _ = await self.turn(save, QUESTION, [ANSWER])
        before_disclosure = save["messages"]
        save, _ = await self.turn(save, "I ask Marianna what happened.", [DISCLOSURE])
        state = await self.world.inner_self.load(save["id"], save["messages"])
        disclosed = project_observations(state.observations, VICTORIA)
        self.assertIn(("I brought him coffee.", "Marianna"), [(row.content, row.source) for row in disclosed])
        self.assertNotIn("Marianna hands you", str(disclosed))
        save, result = await self.turn(save, "I ask Victoria how her parents met.", [FAMILY_ACCOUNT])
        self.assertIn("I brought him coffee.", str(result["context"]["writing_calls"]))
        state = await self.world.inner_self.load(save["id"], save["messages"])
        self.assertIn("At an auction.", str(project_observations(state.observations, "player")))
        erased = await self.world.inner_self.load(save["id"], before_disclosure)
        self.assertNotIn("I brought him coffee.", str(project_observations(erased.observations, VICTORIA)))

    async def test_verified_handoff_produces_one_turn_and_survives_second_call_failure(self):
        for streaming, response in ((False, "Victoria raises a brow."), (True, None)):
            save, _ = await self.turn(await self.new_save(), QUESTION, [ANSWER])
            setup = "With Victoria beside me, I ask Marianna to tell Victoria what happened."
            first = json.dumps({"prose": "Marianna steadies the notebook against her hip.", "cue": "I brought him coffee."})
            save, result = await self.turn(save, setup, [first, response], streaming=streaming)
            calls = result["context"]["writing_calls"]
            self.assertEqual(len(calls), 2)
            self.assertIn("coffee", str(calls[1]["messages"]))
            self.assertNotIn("notebook against her hip", str(calls[1]["messages"]))
            self.assertNotIn("private diary", str(calls[1]["messages"]))
            self.assertEqual(calls[1]["status"], "failed" if response is None else "ok")
            self.assertIn('"I brought him coffee."', result["message"]["content"])
            self.assertEqual(len(save["messages"]), 4)

    async def test_saved_private_reply_stays_out_of_future_narration_and_memory(self):
        save, _ = await self.turn(await self.new_save(), QUESTION, [ANSWER])
        private_action = "I secretly use my psionics to read Victoria's mind."
        private_reply = 'Victoria says, "The crown is behind the screen."'
        public_reply = "Victoria rubs her temple."
        saved_reply = {
            "role": "assistant", "content": f"{private_reply}\n\n{public_reply}",
            "gm_public": {"action": "", "reply": public_reply, "keeps_scene": True},
        }
        save = await self.world.save_store.update(save["id"], save["revision"], [
            *save["messages"], {"role": "user", "content": private_action}, saved_reply,
        ], [*save["contexts"], None])
        response = await self.http.post("/api/inner-self", json={
            "world_id": self.world.id, "story_id": save["id"], "messages": save["messages"], "refresh": True,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.discovery_scenes[-1]["narrated_scene"], public_reply)
        self.assertEqual(self.discovery_scenes[-1]["player_action"], "")
        self.assertEqual((await self.world.save_store.load(save["id"]))["messages"][-1], saved_reply)
        start = len(self.recalls)
        _, reply = await self.turn(save, QUESTION, [ANSWER])
        call, = reply["context"]["writing_calls"]
        self.assertNotIn("The crown is behind the screen", str(call["messages"]))
        self.assertNotIn("The crown is behind the screen", str(self.recalls[start:]))


if __name__ == "__main__":
    unittest.main()
