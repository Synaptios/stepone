"""The Hindsight HTTP client used for catalog and adventure retrieval."""

import asyncio
import re
import string
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from functools import lru_cache
from itertools import batched
from pathlib import Path
from time import perf_counter
from urllib.parse import quote

import httpx
import tiktoken

from narrator_context import Source

RECALL_TIMEOUT = 2.0
INDEX_TIMEOUT = 15.0
INDEX_BATCH_SIZE = 16
INDEX_CACHE_SIZE = 8_192
# An empty tag list means 'search everything' to Hindsight. No source uses this tag.
NO_CANDIDATES_TAG = "scope:no-eligible-documents"
# Hindsight 1.3.0 caps input at 500 o200k tokens; the local BGE model embeds
# 512 WordPieces including special tokens. Both limits apply to each request.
_QUERY_LIMIT = 500
_PUNCTUATION = re.escape(string.punctuation)
_LEXEMES = re.compile(rf"\s+|[{_PUNCTUATION}]+|[^\s{_PUNCTUATION}]+")
_RRF_OFFSET = 60

OperationReporter = Callable[[dict], None]


class _BankNotFound(Exception):
    """A new adventure may not have indexed its first document yet."""


@lru_cache(maxsize=1)
def _whole_wordpieces() -> frozenset[str]:
    lines = Path(__file__).with_name("hindsight_wordpieces.txt").read_text(encoding="ascii").splitlines()
    return frozenset(word for line in lines if not line.startswith("#") for word in line.split())


def _byte_windows(text: str) -> Iterator[str]:
    start = 0
    size = 0
    for index, char in enumerate(text):
        width = len(char.encode("utf-8", errors="replace"))
        if size + width > _QUERY_LIMIT:
            yield text[start:index]
            start = index
            size = 0
        size += width
    if start < len(text):
        yield text[start:]


def _wordpiece_windows(text: str) -> Iterator[str]:
    words = _whole_wordpieces()
    start = 0
    count = 0
    for match in _LEXEMES.finditer(text):
        word = match[0]
        if word.isspace():
            continue
        # A known whole word is one BGE token. Counting bytes for the rest
        # leaves room for punctuation, uncommon words, and non-Latin scripts.
        cost = 1 if word.isascii() and word.lower() in words else len(word.encode("utf-8", errors="replace"))
        if count + cost > _QUERY_LIMIT:
            if start < match.start():
                yield text[start:match.start()]
            start = match.start()
            count = 0
        if cost > _QUERY_LIMIT:
            yield from _byte_windows(word)
            start = match.end()
        else:
            count += cost
    if start < len(text):
        yield text[start:]


def _query_windows(query: str) -> Iterator[str]:
    try:
        encoding = tiktoken.get_encoding("o200k_base")
    except OSError:
        encoding = None
    for window in _wordpiece_windows(query):
        if encoding is None:
            yield from _byte_windows(window)
            continue
        pending = [window]
        while pending:
            portion = pending.pop()
            # The service skips its token cap for strings of <= 500 characters.
            if len(portion) <= _QUERY_LIMIT or len(encoding.encode_ordinary(portion)) <= _QUERY_LIMIT:
                yield portion
                continue
            middle = len(portion) // 2
            split = portion.rfind(" ", middle // 2, middle + 1) + 1 or middle
            pending.extend((portion[split:], portion[:split]))


class Hindsight:
    def __init__(self, client: httpx.AsyncClient, url: str, api_key: str = ""):
        self._client = client
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._index_lock = asyncio.Lock()
        self._recall_slots = asyncio.Semaphore(2)
        self._indexed: OrderedDict[tuple[str, str], str] = OrderedDict()

    def needs_index(self, bank_id: str, sources: Iterable[Source]) -> bool:
        return any(self._indexed.get((bank_id, source.id)) != source.recall_tag for source in sources)

    async def recall(
        self, bank_id: str, query: str, max_tokens: int, *, scope: str,
        report: OperationReporter | None = None, tags: tuple[str, ...] = (),
    ) -> list[str] | None:
        # Reciprocal rank fusion uses only the order Hindsight returned for
        # each window. An interrupted query must not masquerade as a complete
        # ranking over the entire history.
        ranks: dict[str, float] = {}
        for window in _query_windows(query):
            async with self._recall_slots:
                try:
                    document_ids = await self._recall_window(bank_id, window, max_tokens, scope, report, tags)
                except _BankNotFound:
                    return []
            if document_ids is None:
                return None
            for position, document_id in enumerate(document_ids, start=1):
                ranks[document_id] = ranks.get(document_id, 0) + 1 / (_RRF_OFFSET + position)
        return sorted(ranks, key=ranks.__getitem__, reverse=True)

    async def _recall_window(
        self, bank_id: str, query: str, max_tokens: int, scope: str,
        report: OperationReporter | None, tags: tuple[str, ...],
    ) -> list[str] | None:
        started = perf_counter()
        status = "failed"
        document_ids: dict[str, None] = {}
        payload = {
            "query": query,
            "budget": "low",
            "max_tokens": max_tokens,
            "include": {"entities": None},
            "tags": list(tags) if tags else [NO_CANDIDATES_TAG],
            "tags_match": "any_strict",
        }
        try:
            response = await self._post(bank_id, "/recall", payload, RECALL_TIMEOUT)
            if response.status_code == 404:
                body = response.json()
                if isinstance(body, dict) and body.get("detail") == f"Bank '{bank_id}' not found":
                    self._indexed = OrderedDict((key, tag) for key, tag in self._indexed.items() if key[0] != bank_id)
                    status = "ok"
                    raise _BankNotFound
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                return None
            for result in data["results"]:
                if not isinstance(result, dict):
                    continue
                document_id = result.get("document_id")
                if isinstance(document_id, str) and document_id:
                    document_ids.setdefault(document_id, None)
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
        self, bank_id: str, sources: Iterable[Source], *, scope: str,
        report: OperationReporter | None = None,
    ) -> bool:
        for batch in batched(sources, INDEX_BATCH_SIZE):
            # Serializing only Retain lets Recall continue while keeping indexing work bounded.
            async with self._index_lock:
                pending = {}
                for source in batch:
                    key = (bank_id, source.id)
                    if self._indexed.get(key) == source.recall_tag:
                        self._indexed.move_to_end(key)
                    else:
                        pending[key] = source
                if not pending:
                    continue
                if not await self._retain(bank_id, [s.index_record() for s in pending.values()], scope, report):
                    return False
                for key, source in pending.items():
                    self._indexed[key] = source.recall_tag
                    self._indexed.move_to_end(key)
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
