import json
import unittest

import httpx

from hindsight import Hindsight, NO_CANDIDATES_TAG
from narrator_context import world_sources


class HindsightWindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_index_updates_one_lore_document_after_edit_move_and_revert(self):
        def card(description, school, *, world_id="villains"):
            refs = [("characters", "warden", {
                "name": "The Warden", "description": description, "school_id": school,
            }, None)]
            return next(iter(world_sources(refs, world_id=world_id, scoped=True).values()))

        first = card("Wears a green coat.", "apex")
        edited = card("Wears a blue coat.", "apex")
        moved = card("Wears a blue coat.", "paragon")
        foreign = card("Wears a green coat.", "apex", world_id="another-world")
        self.assertEqual(first.id, edited.id)
        self.assertEqual(first.id, moved.id)
        self.assertNotEqual(first.id, foreign.id)
        self.assertEqual(len({first.recall_tag, edited.recall_tag, moved.recall_tag}), 3)

        writes = []

        def retain(request):
            payload = json.loads(request.content)
            writes.extend(payload["items"])
            return httpx.Response(200, json={"success": True, "items_count": len(payload["items"])})

        async with httpx.AsyncClient(transport=httpx.MockTransport(retain)) as http:
            service = Hindsight(http, "http://test")
            for source in (first, edited, moved, first):
                self.assertTrue(service.needs_index("bank", [source]))
                self.assertTrue(await service.index("bank", [source], scope="world"))
                self.assertFalse(service.needs_index("bank", [source]))
                self.assertTrue(await service.index("bank", [source], scope="world"))

        self.assertEqual([row["document_id"] for row in writes], [first.id] * 4)
        for source, row in zip((first, edited, moved, first), writes, strict=True):
            self.assertEqual(row["content"], source.content)
            self.assertEqual(row["metadata"]["card_id"], "warden")
            self.assertEqual(row["metadata"]["section"], "characters")
            self.assertEqual(row["timestamp"], "unset")
            self.assertTrue(row["context"].strip())
            self.assertIn(source.recall_tag, row["tags"])

    async def test_missing_bank_is_empty_but_missing_endpoint_is_an_outage(self):
        for detail, expected in (("Bank 'world' not found", []), ("Not Found", None)):
            with self.subTest(detail=detail):
                transport = httpx.MockTransport(lambda request: httpx.Response(404, json={"detail": detail}))
                async with httpx.AsyncClient(transport=transport) as http:
                    self.assertEqual(await Hindsight(http, "http://test").recall(
                        "world", "The first turn", 1000, scope="world",
                    ), expected)

    async def test_complete_text_and_hindsight_ranks_survive_windowing(self):
        parts = []
        query = "book " * 600 + "東京🦋" * 250 + "\nThe last line.  "

        def handle(request):
            payload = json.loads(request.content)
            parts.append(payload["query"])
            self.assertEqual(payload["tags"], ["school-apex"])
            self.assertEqual(payload["tags_match"], "any_strict")
            return httpx.Response(200, json={"results": [
                {"document_id": f"window-{len(parts)}"},
                {"document_id": "shared", "scores": {"semantic": 0.1}},
            ]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            hits = await Hindsight(http, "http://test").recall(
                "world", query, 1000, scope="world", tags=("school-apex",),
            )
        self.assertEqual("".join(parts), query)
        self.assertGreater(len(parts), 1)
        self.assertEqual(hits, ["shared", *(f"window-{i}" for i in range(1, len(parts) + 1))])

    async def test_failed_later_window_discards_earlier_hits(self):
        reports = []

        def handle(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["tags_match"], "any_strict")
            self.assertEqual(payload["tags"], [NO_CANDIDATES_TAG])
            if reports:
                raise httpx.ReadTimeout("Late window timed out", request=request)
            return httpx.Response(200, json={"results": [{"document_id": "early-hit"}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            hits = await Hindsight(http, "http://test").recall(
                "world", "word " * 1200, 1000, scope="world", report=reports.append,
            )
        self.assertIsNone(hits)
        self.assertEqual([entry["status"] for entry in reports], ["ok", "timeout"])
