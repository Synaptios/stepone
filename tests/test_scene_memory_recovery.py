import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import yaml
from starlette.applications import Starlette

import server
from inner_self_store import Brain, MemoryTurn
from observations import ObservationCapture
from turn_usage import UsageLog


RECOVER = "/api/inner-self/recover"


def completed_turns(count):
    return [
        message
        for number in range(1, count + 1)
        for message in (
            {"role": "user", "content": f"I investigate clue {number}."},
            {"role": "assistant", "content": f"You discover clue {number}."},
        )
    ]


class SceneMemoryRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.story = str(uuid4())
        self.usage_path = root / "usage.jsonl"
        self.requests = []
        self.summary = "The clues point to the station."
        self.reply_action = None
        self.app = Starlette(
            routes=server.app.routes, middleware=server.app.user_middleware,
            exception_handlers=server.app.exception_handlers,
        )
        self.app.state.worlds = server.load_worlds(server.WORLDS_DIR, root / ".inner_self")
        self.app.state.usage_log = UsageLog(self.usage_path)
        self.app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=self.app),
        ))
        self.queue_snapshot = self.enterContext(patch.object(server, "queue_adventure_snapshot", AsyncMock()))

    async def openrouter(self, request):
        payload = json.loads(request.content)
        self.assertTrue(payload["messages"][0]["content"].startswith("Inner Self scene memory"))
        self.requests.append(payload)
        if self.reply_action is not None:
            await self.reply_action()
        return httpx.Response(200, json={
            "choices": [{"message": {"content": yaml.safe_dump({"summary": self.summary})}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 123, "completion_tokens": 18},
        })

    async def recover(self, messages, *, end_turn=5, world_id="dc_world", story_id=None, settings=None, headers=None):
        return await self.http.post(RECOVER, json={
            "world_id": world_id, "story_id": story_id or self.story,
            "messages": messages, "end_turn": end_turn,
            "settings": settings if settings is not None else {"scene_memory_words": 80},
        }, headers=headers)

    async def test_retry_recovers_one_older_block_and_keeps_current_projection(self):
        history = completed_turns(11)
        world = self.app.state.worlds["dc_world"]
        store = world.inner_self
        await store.save_turn(self.story, history[:10], MemoryTurn(("npc",), {
            "npc": Brain("Detective", {"intent": "Follow the clues."}),
        }))
        await store.save_turn(self.story, history[:20], MemoryTurn((), {}, scene_summary="The patrol departed."))
        await store.save_turn(self.story, history, MemoryTurn(("witness",), {
            "witness": Brain("Witness", {"intent": "Leave before dark."}),
        }))
        original = await store.load(self.story, history)
        self.summary = ["Invalid output."]
        failed = await self.recover(history)
        self.assertEqual(failed.status_code, 502, failed.text)
        self.assertEqual(await store.load(self.story, history), original)
        self.queue_snapshot.assert_not_awaited()

        self.summary = "The clues point to the station."
        response = await self.recover(history)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        report = response.json()
        self.assertEqual(report["scene_memories"], [
            {"start_turn": 1, "end_turn": 5, "summary": self.summary},
            {"start_turn": 6, "end_turn": 10, "summary": "The patrol departed."},
        ])
        self.assertEqual(report["characters"], server.memory_report(original)["characters"])
        self.assertEqual((await store.load(self.story, history)).present, original.present)
        self.assertEqual((await store.load(self.story, history[:10])).present, ("npc",))
        self.assertEqual(len(self.requests), 3)
        expected_turns = [
            {"player_action": history[index]["content"], "narrated_scene": history[index + 1]["content"]}
            for index in range(0, 10, 2)
        ]
        for request in self.requests:
            self.assertIn("80 words", request["messages"][0]["content"])
            self.assertEqual(yaml.safe_load(request["messages"][1]["content"]), {"turns": expected_turns})
        self.queue_snapshot.assert_awaited_once()
        self.assertEqual(self.queue_snapshot.await_args.args, (self.app, world, self.story, history))
        entries = [json.loads(line) for line in self.usage_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(entry["operation"], entry["turn_number"], entry["status"]) for entry in entries], [
            ("scene_memory_recovery", 5, "failed"), ("scene_memory_recovery", 5, "ok"),
        ])

        repeated = await self.recover(history)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["scene_memories"], report["scene_memories"])
        self.assertEqual(len(self.requests), 3)

    async def test_rejects_invalid_ranges_settings_transcripts_and_cross_origin(self):
        history = completed_turns(6)
        for end_turn in (True, "5", 0, 4, 10):
            with self.subTest(end_turn=end_turn):
                response = await self.recover(history, end_turn=end_turn)
                self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual((await self.recover(history[:-1])).status_code, 400)
        self.assertEqual((await self.recover(history, settings={"scene_memory_words": 45})).status_code, 400)
        self.assertEqual((await self.recover(history, headers={"Origin": "http://other.test"})).status_code, 403)
        self.assertEqual(self.requests, [])
        self.queue_snapshot.assert_not_awaited()

    async def test_new_turns_automatically_recover_missed_blocks_after_the_current_block(self):
        self.app.state.model = server.JEV_ROUTER_MODEL
        memory_call = AsyncMock(return_value=MemoryTurn((), {}))
        narration = AsyncMock()
        history = completed_turns(18)
        blocks = (range(11, 16), range(1, 6), range(6, 11))
        with patch.object(server, "narrate", narration), patch.object(server, "build_turn_memories", memory_call):
            for turn, expected in enumerate(([15], [5, 15], [5, 10, 15], [5, 10, 15]), start=15):
                narration.return_value = (history[2 * turn - 1]["content"], {})
                response = await self.http.post("/api/chat", json={
                    "story_id": self.story, "messages": history[:2 * turn - 1],
                    "settings": {"context_tokens": 4_000, "scene_memory_words": 80},
                })
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([
                    memory["end_turn"] for memory in response.json()["inner_self"]["scene_memories"]
                ], expected)
                self.assertEqual(memory_call.await_args.args[2], history[:2 * turn])

        self.assertEqual(memory_call.await_count, 4)
        self.assertEqual(len(self.requests), len(blocks))
        for request, numbers in zip(self.requests, blocks, strict=True):
            self.assertEqual(yaml.safe_load(request["messages"][1]["content"]), {"turns": [
                {"player_action": history[2 * number - 2]["content"], "narrated_scene": history[2 * number - 1]["content"]}
                for number in numbers
            ]})
        state = await self.app.state.worlds["dc_world"].inner_self.load(self.story, history)
        self.assertEqual([memory.end_turn for memory in state.scene_memories], [5, 10, 15])

    async def test_school_recovery_rejects_changes_before_or_during_generation(self):
        world = self.app.state.worlds["villains"]
        store = world.save_store
        save = await store.create({"name": "Ari", "school_level": "university"}, "Apex")
        story_id = save["id"]
        history = completed_turns(5)
        changed = [*history[:-1], {"role": "assistant", "content": "You discover something else."}]
        await store.update(story_id, save["revision"], history, [None] * 5)
        stale = await self.recover(changed, world_id=world.id, story_id=story_id)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self.requests, [])

        async def advance_save():
            await store.update(story_id, 2, changed, [None] * 5)

        self.reply_action = advance_save
        response = await self.recover(history, world_id=world.id, story_id=story_id)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual((await world.inner_self.load(story_id, history)).scene_memories, ())
        self.assertEqual((await world.inner_self.load(story_id, changed)).scene_memories, ())
        self.queue_snapshot.assert_not_awaited()

    async def test_observation_resume_replays_three_prefixes_without_regenerating_scene_memory(self):
        history = completed_turns(6)
        world = self.app.state.worlds["dc_world"]
        self.app.state.model = server.JEV_ROUTER_MODEL
        self.app.state.observation_jobs = {}
        self.app.state.observation_slots = asyncio.Semaphore(1)
        await world.inner_self.save_turn(self.story, history[:10], MemoryTurn((), {}, scene_summary="Prior summary."))
        started, finish = asyncio.Event(), asyncio.Event()
        visited = []

        async def capture(_client, _model, prefix, *_args, **_kwargs):
            visited.append(prefix)
            started.set()
            await finish.wait()
            return MemoryTurn((), {}, observations=ObservationCapture("ready"))

        request = {"story_id": self.story, "messages": history, "resume": True}
        with patch.object(server, "build_turn_memories", capture):
            response = await self.http.post("/api/inner-self", json=request)
            self.assertEqual(response.status_code, 200)
            await asyncio.wait_for(started.wait(), 2)
            await self.http.post("/api/inner-self", json=request)
            self.assertEqual(len(self.app.state.observation_jobs), 1)
            job = next(iter(self.app.state.observation_jobs.values()))
            finish.set()
            await asyncio.wait_for(job.task, 4)

        self.assertEqual(visited, [history[:12], history[:10], history[:2]])
        self.assertEqual(self.requests, [])
        state = await world.inner_self.load(self.story, history)
        self.assertEqual([(row.end_turn, row.summary) for row in state.scene_memories], [(5, "Prior summary.")])
        self.assertEqual(list(state.observation_statuses.values()).count("ready"), 3)
        records = [json.loads(line) for line in self.usage_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["turn_number"] for row in records if row["operation"] == "observation_backfill"], [6, 5, 1])

    async def test_resume_recovers_a_missed_summary_from_its_original_five_turns(self):
        history = completed_turns(7)
        world = self.app.state.worlds["dc_world"]
        self.app.state.observation_jobs = {}
        self.app.state.observation_slots = asyncio.Semaphore(1)
        for turn in range(1, 8):
            await world.inner_self.save_turn(self.story, history[:2 * turn], MemoryTurn(
                (), {}, observations=ObservationCapture("ready"),
            ))
        response = await self.http.post("/api/inner-self", json={
            "story_id": self.story, "messages": history, "resume": True,
            "settings": {"context_tokens": 4_000, "scene_memory_words": 80},
        })
        self.assertEqual(response.status_code, 200, response.text)
        job = self.app.state.observation_jobs.get((world.id, self.story))
        if job:
            await asyncio.wait_for(job.task, 4)

        state = await world.inner_self.load(self.story, history)
        self.assertEqual([(row.end_turn, row.summary) for row in state.scene_memories], [(5, self.summary)])
        request, = self.requests
        self.assertIn("80 words", request["messages"][0]["content"])
        self.assertEqual(yaml.safe_load(request["messages"][1]["content"]), {"turns": [
            {"player_action": action["content"], "narrated_scene": reply["content"]}
            for action, reply in zip(history[:10:2], history[1:10:2], strict=True)
        ]})
