import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import yaml
from starlette.applications import Starlette

import server
from inner_self_store import InnerSelfStore
from turn_usage import UsageLog


def completion(model, content, tokens_in, tokens_out, cost=None):
    usage = {"prompt_tokens": tokens_in, "completion_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}
    if cost is not None:
        usage["cost"] = cost
    return httpx.Response(200, json={
        "model": model,
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": usage,
    })


def sse(chunk):
    return f"data: {json.dumps(chunk)}\r\n\r\n".encode("utf-8")


class NarrationStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        return self.chunks


class TurnUsageTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = server.load_worlds(server.WORLDS_DIR, server.ROOT / ".inner_self")["dc_world"]

    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "usage" / "turns.jsonl"
        self.fail = False
        self.narrator_payloads = []
        self.npc_payloads = []
        self.presence_payloads = []
        self.scene_memory_payloads = []
        self.stream_chunks = None
        self.story_id = str(uuid4())
        self.action = {"role": "user", "content": "I greet Batman and Superman. Private story test line."}
        self.prompt_layers = {
            "master_prompt": "Universal narrator instructions.\n",
            "world_prompt": "\nDC campaign instructions.",
            "prose_layer": "Prose instructions.\n\n",
        }
        self.enterContext(patch.object(server, "ranked_context_sources", return_value=([], "empty")))
        app = Starlette(routes=server.app.routes, exception_handlers=server.app.exception_handlers)
        app.state.worlds = {"dc_world": replace(
            self.world, inner_self=InnerSelfStore(root / "memory"), **self.prompt_layers,
        )}
        app.state.usage_log = UsageLog(self.path)
        app.state.model = "typesafe/jev-router"
        app.state.openrouter = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.openrouter),
        ))
        self.app = app
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://localhost:3000", transport=httpx.ASGITransport(app=app),
        ))

    def openrouter(self, request):
        payload = json.loads(request.content)
        if payload.get("stream"):
            self.narrator_payloads.append(payload)
            self.assertEqual(request.headers["accept"], "text/event-stream")
            self.assertTrue(payload["stream_options"]["include_usage"])
            self.assertEqual(payload["messages"][-4:], [
                self.action, *({"role": "system", "content": content} for content in self.prompt_layers.values()),
            ])
            return httpx.Response(
                200, headers={"content-type": "text/event-stream; charset=utf-8"},
                stream=NarrationStream(self.stream_chunks),
            )
        if request.url.path.endswith("/decisions"):
            self.presence_payloads.append(payload)
            return httpx.Response(200, json={
                "model": "typesafe/jev-1.14-20261014",
                "answers": {key: {"type": "choice", "choice": "present"} for key in payload["questions"]},
                "usage": {"input_tokens": 24, "output_tokens": 6, "cost": 0.00003},
            })
        messages = payload["messages"]
        system = messages[0]["content"]
        if system.startswith("Inner Self NPC discovery"):
            self.npc_payloads.append(payload)
            return completion("test/discovery-model", "[]", 29, 11, 0.002)
        if system.startswith("Inner Self private thoughts"):
            self.npc_payloads.append(payload)
            subject = yaml.safe_load(messages[1]["content"])["npc"]["name"]
            if subject == "Batman":
                return completion("test/narrator-model", "thoughts: {trust: 'I should wait.'}", 35, 20, 0.004)
            return completion("test/discovery-model", "thoughts: {trust: 'I am listening.'}", 45, 23)
        if system.startswith("Inner Self scene memory"):
            self.scene_memory_payloads.append(payload)
            return completion("test/summary-model", 'summary: "Batman and Superman greeted us."', 55, 15)
        if self.fail:
            return httpx.Response(503, json={"error": {"code": 503, "message": "Private error body."}})
        self.narrator_payloads.append(payload)
        return completion("test/narrator-model", "Batman and Superman greet me.", 100, 40, 0.01)

    async def test_legacy_jev_cost_tier_applies_only_to_routed_narration(self):
        compression = {"id": "context-compression", "enabled": False}
        for tier in (None, "default", "low", "medium", "high"):
            with self.subTest(tier=tier):
                settings = {} if tier is None else {"jev_cost_tier": tier}
                expected = [compression]
                if tier in ("low", "medium", "high"):
                    expected.append({"id": "jev-router", "cost_tier": tier})
                self.npc_payloads.clear()
                response = await self.http.post("/api/chat", json={
                    "story_id": str(uuid4()), "messages": [self.action], "settings": settings,
                })
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.narrator_payloads[-1]["plugins"], expected)
                self.assertEqual([p["plugins"] for p in self.npc_payloads], [[compression]] * 3)

        sent = len(self.narrator_payloads)
        invalid = await self.http.post("/api/chat", json={
            "messages": [self.action], "settings": {"jev_cost_tier": "maximum"},
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(len(self.narrator_payloads), sent)

        self.app.state.model = "test/fixed-model"
        self.npc_payloads.clear()
        fixed = await self.http.post("/api/chat", json={
            "story_id": self.story_id, "messages": [self.action],
            "settings": {"jev_cost_tier": "high", "npc_jev_cost_tier": "low"},
        })
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual(self.narrator_payloads[-1]["plugins"], [compression])
        self.assertEqual([p["plugins"] for p in self.npc_payloads], [[compression]] * 3)

    async def test_npc_routing_is_independent_on_turns_and_edits(self):
        compression = {"id": "context-compression", "enabled": False}
        previous = []
        for turn in range(4):
            previous.extend([
                {"role": "user", "content": f"I wait at post {turn}."},
                {"role": "assistant", "content": "The square is quiet."},
            ])
        fifth = [*previous, self.action]
        result = await self.http.post("/api/chat", json={
            "story_id": self.story_id, "messages": fifth, "settings": {"npc_jev_cost_tier": "low"},
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.narrator_payloads[0]["plugins"], [compression])
        self.assertEqual([p["plugins"] for p in self.npc_payloads], [
            [compression, {"id": "jev-router", "cost_tier": "low"}]
        ] * 3)
        self.npc_payloads.clear()
        edited = await self.http.post("/api/inner-self", json={
            "story_id": self.story_id, "refresh": True,
            "messages": [*fifth, {"role": "assistant", "content": "Batman and Superman return a wave."}],
            "settings": {"npc_jev_cost_tier": "medium", "jev_cost_tier": "high"},
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual([p["plugins"] for p in self.npc_payloads], [
            [compression, {"id": "jev-router", "cost_tier": "medium"}]
        ] * 3)
        self.assertEqual([p["plugins"] for p in self.scene_memory_payloads], [[compression]] * 2)
        self.assertEqual([p["model"] for p in self.presence_payloads], ["typesafe/jev-1.14"] * 2)
        for payload in self.presence_payloads:
            self.assertNotIn("jev-router", [plugin["id"] for plugin in payload.get("plugins", [])])
        self.assertEqual(len(self.narrator_payloads), 1)

    async def test_invalid_npc_routing_tier_is_rejected_before_calls_or_writes(self):
        data = {"story_id": self.story_id, "settings": {"npc_jev_cost_tier": "expensive"}}
        turn = await self.http.post("/api/chat", json={**data, "messages": [self.action]})
        edit = await self.http.post("/api/inner-self", json={
            **data, "refresh": True,
            "messages": [self.action, {"role": "assistant", "content": "Batman and Superman greet me."}],
        })
        self.assertEqual((turn.status_code, edit.status_code), (400, 400))
        self.assertFalse(self.narrator_payloads or self.npc_payloads or self.presence_payloads)
        self.assertFalse(self.path.exists())

    async def test_stream_releases_text_before_completion_and_reports_usage_and_memories(self):
        first_delta = asyncio.Event()

        async def chunks():
            yield b": OPENROUTER PROCESSING\r\n\r\n" + sse({
                "model": "test/narrator-stream",
                "choices": [{"delta": {"reasoning": "private upstream reasoning"}}],
            })
            first = sse({"choices": [{"delta": {"content": "Batman and "}}]})
            yield first[:14]
            yield first[14:]
            await asyncio.wait_for(first_delta.wait(), timeout=2)
            yield sse({"choices": [{"delta": {"content": "Superman greet me."}, "finish_reason": "stop"}]})
            yield sse({
                "choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 40, "cost": 0.01},
            })
            yield b"data: [DONE]\r\n\r\n"

        self.stream_chunks = chunks()
        body = json.dumps({
            "story_id": self.story_id, "messages": [self.action],
            "settings": {"jev_cost_tier": "medium", "npc_jev_cost_tier": "high"},
        }).encode("utf-8")
        events = []

        async def receive():
            return {"type": "http.request", "body": body}

        async def send(message):
            if message["type"] == "http.response.start":
                headers = dict(message["headers"])
                self.assertEqual(headers[b"content-type"], b"application/x-ndjson")
            if message["type"] != "http.response.body" or not message["body"]:
                return
            event = json.loads(message["body"])
            events.append(event)
            if event == {"type": "delta", "text": "Batman and "}:
                first_delta.set()
            if event["type"] == "finalizing":
                self.assertFalse(self.path.exists())

        await self.app({
            "type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST", "path": "/api/chat",
            "headers": [(b"host", b"localhost"), (b"content-type", b"application/json"),
                        (b"accept", b"application/x-ndjson")],
        }, receive, send)

        self.assertEqual(self.narrator_payloads[0]["plugins"], [
            {"id": "context-compression", "enabled": False},
            {"id": "jev-router", "cost_tier": "medium"},
        ])
        self.assertEqual([p["plugins"] for p in self.npc_payloads], [[
            {"id": "context-compression", "enabled": False}, {"id": "jev-router", "cost_tier": "high"},
        ]] * 3)
        self.assertEqual(events[:-1], [
            {"type": "delta", "text": "Batman and "},
            {"type": "delta", "text": "Superman greet me."},
            {"type": "finalizing"},
        ])
        done = events[-1]
        self.assertEqual(done["type"], "done")
        self.assertEqual(done["message"], {"role": "assistant", "content": "Batman and Superman greet me."})
        self.assertEqual(done["context"]["model"], "test/narrator-stream")
        self.assertEqual(done["context"]["prompt_tokens"], 100)
        self.assertEqual(done["context"]["completion_tokens"], 40)
        self.assertEqual(
            [(section["id"], section["content"]) for section in done["context"]["sections"][-3:]],
            list(self.prompt_layers.items()),
        )
        self.assertEqual(done["inner_self"]["status"], "ready")
        calls = done["context"]["usage"]["calls"]
        self.assertCountEqual([call["kind"] for call in calls], ["narrator", "discovery", "presence", "thoughts", "thoughts"])
        self.assertEqual(calls[0]["total_tokens"], 140)
        self.assertEqual(calls[0]["cost"], 0.01)

    async def test_incomplete_stream_discards_partial_narration_and_logs_the_failed_call(self):
        async def chunks():
            yield sse({"choices": [{"delta": {"content": "Incomplete narration."}}]})

        self.stream_chunks = chunks()
        response = await self.http.post("/api/chat", headers={"Accept": "application/x-ndjson"}, json={
            "story_id": self.story_id, "messages": [self.action],
        })
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[0], {"type": "delta", "text": "Incomplete narration."})
        self.assertEqual(events[1]["type"], "error")
        self.assertIn("before the reply was complete", events[1]["error"])
        self.assertEqual(len(events), 2)
        entry = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(entry["status"], "failed")
        self.assertEqual([(call["kind"], call["status"]) for call in entry["calls"]], [("narrator", "failed")])

    async def test_usage_covers_narration_and_inner_self_and_aggregates_across_actions(self):
        response = await self.http.post("/api/chat", json={
            "story_id": self.story_id, "messages": [self.action],
            "settings": {"reply_length": "short", "panel_headings": "obsolete value"},
        })
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()
        usage = turn["context"]["usage"]
        self.assertEqual(turn["context"]["prompt_tokens"], 100)
        self.assertEqual(turn["context"]["completion_tokens"], 40)
        narration = next(section["content"] for section in turn["context"]["sections"] if section["id"] == "narration")
        self.assertIn("80–150", narration)
        self.assertNotIn("headings", narration)

        self.assertCountEqual([call["kind"] for call in usage["calls"]], [
            "narrator", "discovery", "presence", "thoughts", "thoughts",
        ])
        self.assertTrue(all(call["latency_ms"] >= 0 for call in usage["calls"]))
        self.assertGreaterEqual(usage["elapsed_ms"], 0)
        self.assertAlmostEqual(usage["totals"]["latency_ms"], sum(call["latency_ms"] for call in usage["calls"]), delta=0.1)
        self.assertEqual(usage["totals"]["total_tokens"], 333)
        self.assertEqual(usage["totals"]["cost_unreported"], 1)
        self.assertAlmostEqual(usage["totals"]["cost"], 0.01603)
        self.assertAlmostEqual(usage["hindsight"]["memory_model_cost"], 0.00603)
        self.assertEqual(usage["hindsight"]["memory_model_cost_unreported"], 1)
        models = {entry["model"]: entry for entry in usage["models"]}
        self.assertEqual(models["test/narrator-model"]["total_tokens"], 195)
        self.assertAlmostEqual(models["test/narrator-model"]["cost"], 0.014)
        self.assertEqual(models["typesafe/jev-1.14-20261014"]["total_tokens"], 30)

        edit = await self.http.post("/api/inner-self", json={
            "story_id": self.story_id, "refresh": True,
            "messages": [self.action, {"role": "assistant", "content": "Batman and Superman wait by the door."}],
        })
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual(edit.json()["usage"]["totals"]["call_count"], 4)
        totals = (await self.http.get("/api/usage")).json()["totals"]
        self.assertEqual(totals["call_count"], 9)
        self.assertEqual(totals["cost_unreported"], 2)
        self.assertAlmostEqual(totals["cost"], 0.02206)
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("Private story test line.", raw)
        self.assertNotIn("Batman and Superman wait by the door.", raw)
        self.assertEqual([json.loads(line)["operation"] for line in raw.splitlines()], ["turn", "edit"])

    async def test_failed_call_is_logged_with_latency_and_missing_usage(self):
        self.fail = True
        response = await self.http.post("/api/chat", json={"story_id": self.story_id, "messages": [self.action]})
        self.assertEqual(response.status_code, 502)
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("Private error body.", raw)
        self.assertEqual(json.loads(raw)["status"], "failed")
        totals = (await self.http.get("/api/usage")).json()["totals"]
        self.assertEqual(totals["call_count"], 1)
        self.assertGreaterEqual(totals["latency_ms"], 0)
        self.assertIsNone(totals["cost"])
        self.assertEqual(totals["cost_unreported"], 1)
        self.assertIsNone(totals["total_tokens"])

    async def test_hindsight_only_attempts_and_hosting_estimates_are_separate_from_model_usage(self):
        log = UsageLog(self.path)
        self.path.parent.mkdir()
        old_narration = {
            "status": "ok", "operation": "turn",
            "recorded_at": (datetime.now(UTC) - timedelta(days=31)).isoformat(),
            "calls": [{"kind": "narrator", "status": "ok", "cost": 0.01}],
        }
        self.path.write_text(json.dumps(old_narration) + "\n", encoding="utf-8")
        async with log.record(operation="retry", world_id="dc_world", story_id=self.story_id, turn_number=1) as attempt:
            attempt.calls.append({"kind": "narrator", "status": "ok", "cost": 0.02})
            attempt.record_hindsight({
                "kind": "recall", "scope": "adventure", "status": "timeout",
                "latency_ms": 2000, "documents": 0, "text": "Do not store this text.",
            })
        self.assertEqual(attempt.report["hindsight"]["totals"]["operation_count"], 1)
        async with log.record(
            operation="hindsight_index", world_id="dc_world", story_id=self.story_id, turn_number=1,
        ) as index:
            index.record_hindsight({
                "kind": "index", "scope": "world", "status": "ok", "latency_ms": 10, "documents": 3,
            })
        with patch.dict("os.environ", {"HINDSIGHT_REPLIT_DATABASE_USD_MONTH": "12"}, clear=True):
            report = await log.totals()
        self.assertEqual(report["totals"]["call_count"], 2)
        self.assertAlmostEqual(report["totals"]["cost"], 0.03)
        hindsight = report["hindsight"]
        self.assertEqual(hindsight["totals"], {"operation_count": 2, "latency_ms": 2010, "documents": 3})
        self.assertEqual(hindsight["memory_model_cost"], 0)
        self.assertEqual([event["kind"] for event in hindsight["operations"]], ["recall", "index"])
        self.assertEqual(hindsight["hosting"]["turns_last_30_days"], 1)
        replit, aws = hindsight["hosting"]["profiles"]
        self.assertEqual(replit["compute_usd_month"], 35)
        self.assertEqual(replit["extras"]["database"], 12)
        self.assertEqual(replit["estimated_usd_per_1000_turns"], 47_000)
        self.assertEqual(aws["compute_usd_month"], 42.53)
        self.assertEqual(aws["estimated_usd_per_1000_turns"], 42_530)
        self.assertNotIn("Do not store this text.", self.path.read_text(encoding="utf-8"))
