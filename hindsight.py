"""The Hindsight HTTP client used for catalog and adventure retrieval."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from math import isfinite
from time import perf_counter
from urllib.parse import quote

import httpx


RECALL_TIMEOUT = 2.0
INDEX_TIMEOUT = 15.0
INDEX_BATCH_SIZE = 16
INDEX_CACHE_SIZE = 8_192
MAX_RECALLED_DOCUMENTS = 64
MIN_SEMANTIC_SIMILARITY = 0.60
MIN_KEYWORD_SCORE = 0.35

OperationReporter = Callable[[dict], None]


def _score(value: object) -> float | int:
    if type(value) is int or (type(value) is float and isfinite(value)):
        return value
    return 0


def _has_retrieval_evidence(scores: object) -> bool:
    # Older servers may return rank without exposing the semantic and keyword scores.
    if not isinstance(scores, dict) or not ({"keyword", "semantic"} & scores.keys()):
        return True
    return (
        _score(scores.get("keyword")) >= MIN_KEYWORD_SCORE
        or _score(scores.get("semantic")) >= MIN_SEMANTIC_SIMILARITY
    )


class Hindsight:
    def __init__(self, client: httpx.AsyncClient, url: str, api_key: str = ""):
        self._client = client
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._index_lock = asyncio.Lock()
        self._indexed: OrderedDict[tuple[str, str], None] = OrderedDict()

    def needs_index(self, bank_id: str, document_ids) -> bool:
        return any((bank_id, document_id) not in self._indexed for document_id in document_ids)

    async def recall(
        self, bank_id: str, query: str, max_tokens: int, *, scope: str,
        report: OperationReporter | None = None, tags: tuple[str, ...] = (),
    ) -> list[str] | None:
        started = perf_counter()
        status = "failed"
        document_ids: dict[str, None] = {}
        payload = {
            "query": query,
            "budget": "low",
            "max_tokens": max_tokens,
            "include": {"entities": None},
        }
        if tags:
            payload.update(tags=list(tags), tags_match="any_strict")
        try:
            response = await self._post(bank_id, "/recall", payload, RECALL_TIMEOUT)
            if response.status_code == 404:
                self._indexed = OrderedDict((key, None) for key in self._indexed if key[0] != bank_id)
                status = "ok"
                return []
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                return None
            for result in data["results"]:
                if not isinstance(result, dict) or not _has_retrieval_evidence(result.get("scores")):
                    continue
                document_id = result.get("document_id")
                if isinstance(document_id, str) and document_id:
                    document_ids.setdefault(document_id, None)
                    if len(document_ids) == MAX_RECALLED_DOCUMENTS:
                        break
            status = "ok"
            return list(document_ids)
        except (TimeoutError, httpx.TimeoutException):
            status = "timeout"
            return None
        except (httpx.HTTPError, ValueError, RecursionError):
            return None
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            self._report(report, "recall", scope, started, status, len(document_ids))

    async def index(
        self, bank_id: str, records: list[dict], *, scope: str,
        report: OperationReporter | None = None,
    ) -> bool:
        for start in range(0, len(records), INDEX_BATCH_SIZE):
            # Serializing only Retain lets Recall continue while keeping indexing work bounded.
            async with self._index_lock:
                pending = {}
                for record in records[start:start + INDEX_BATCH_SIZE]:
                    key = (bank_id, record["document_id"])
                    if key in self._indexed:
                        self._indexed.move_to_end(key)
                    else:
                        pending[key] = record
                if not pending:
                    continue
                if not await self._retain(bank_id, list(pending.values()), scope, report):
                    return False
                self._indexed.update(dict.fromkeys(pending))
                while len(self._indexed) > INDEX_CACHE_SIZE:
                    self._indexed.popitem(last=False)
        return True

    async def _retain(
        self, bank_id: str, records: list[dict], scope: str, report: OperationReporter | None,
    ) -> bool:
        started = perf_counter()
        status = "failed"
        try:
            response = await self._post(bank_id, "", {"items": records, "async": False}, INDEX_TIMEOUT)
            response.raise_for_status()
            data = response.json()
            if (isinstance(data, dict) and data.get("success") is True
                    and data.get("async", False) is False
                    and data.get("items_count", len(records)) == len(records)):
                status = "ok"
                return True
            return False
        except (TimeoutError, httpx.TimeoutException):
            status = "timeout"
            return False
        except (httpx.HTTPError, ValueError, RecursionError):
            return False
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            self._report(report, "index", scope, started, status, len(records))

    async def _post(self, bank_id: str, suffix: str, payload: dict, timeout: float) -> httpx.Response:
        bank_path = quote(bank_id, safe="")
        async with asyncio.timeout(timeout):
            return await self._client.post(
                f"{self._url}/v1/default/banks/{bank_path}/memories{suffix}",
                headers=self._headers,
                json=payload,
                follow_redirects=False,
            )

    @staticmethod
    def _report(
        report: OperationReporter | None, kind: str, scope: str, started: float, status: str, documents: int,
    ) -> None:
        if report is not None:
            report({
                "kind": kind,
                "scope": scope,
                "latency_ms": round((perf_counter() - started) * 1_000, 3),
                "status": status,
                "documents": documents,
            })
