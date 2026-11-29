import asyncio
import json
import logging
import math
import os
import re
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from time import perf_counter

import httpx


LOGGER = logging.getLogger(__name__)
MODEL_ID = re.compile(r"[a-zA-Z0-9~_@.\/:+-]{1,220}")
TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")
MEMORY_CALL_KINDS = ("discovery", "presence", "thoughts", "scene_memory")
RECENT_HINDSIGHT_EVENTS = 100
HOSTING_PROFILES = (
    ("REPLIT", "Replit Reserved VM", 35.00),
    ("AWS", "AWS Fargate", 42.53),
)


def token_count(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _unsigned_number(value) -> float | None:
    if type(value) not in (int, float) or value < 0:
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _model_id(value) -> str | None:
    return value if isinstance(value, str) and MODEL_ID.fullmatch(value) else None


def _summary(calls: list[dict]) -> dict:
    aggregate = {"call_count": len(calls)}
    for field in TOKEN_FIELDS:
        counts = [count for call in calls if (count := token_count(call.get(field))) is not None]
        aggregate[field] = sum(counts) if counts or not calls else None
        if field == "total_tokens":
            aggregate["tokens_unreported"] = len(calls) - len(counts)
    costs = [cost for call in calls if (cost := _unsigned_number(call.get("cost"))) is not None]
    aggregate["cost"] = math.fsum(costs) if costs or not calls else None
    aggregate["cost_unreported"] = len(calls) - len(costs)
    aggregate["latency_ms"] = round(math.fsum(_unsigned_number(call.get("latency_ms")) or 0 for call in calls), 3)
    return aggregate


def summarize_usage(calls: list[dict]) -> dict:
    by_model = {}
    for call in calls:
        model = _model_id(call.get("model")) or _model_id(call.get("requested_model")) or "Unknown model"
        by_model.setdefault(model, []).append(call)
    return {
        "totals": _summary(calls),
        "models": [{"model": model, **_summary(model_calls)} for model, model_calls in by_model.items()],
    }


def _hindsight_event(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    kind = value.get("kind")
    scope = value.get("scope")
    status = value.get("status")
    latency = _unsigned_number(value.get("latency_ms"))
    documents = token_count(value.get("documents"))
    if (
        kind not in ("recall", "index")
        or scope not in ("world", "adventure")
        or status not in ("ok", "failed", "timeout", "cancelled", "skipped")
        or latency is None
        or documents is None
    ):
        return None
    return {
        "kind": kind,
        "scope": scope,
        "status": status,
        "latency_ms": round(latency, 3),
        "documents": documents,
    }


def _hindsight_report(calls: list[dict], operations: list[dict], totals: dict | None = None) -> dict:
    memory = _summary([call for call in calls if call.get("kind") in MEMORY_CALL_KINDS])
    return {
        "operations": operations,
        "totals": totals if totals is not None else {
            "operation_count": len(operations),
            "latency_ms": round(math.fsum(event["latency_ms"] for event in operations), 3),
            "documents": sum(event["documents"] for event in operations),
        },
        "memory_model_cost": memory["cost"],
        "memory_model_cost_unreported": memory["cost_unreported"],
    }


def _configured_cost(name: str) -> float | None:
    value = os.getenv(name)
    try:
        return _unsigned_number(float(value)) if value is not None else None
    except (ValueError, OverflowError):
        return None


def _hosting_estimates(narrated_turns: int) -> dict:
    profiles = []
    for provider, name, compute in HOSTING_PROFILES:
        extras = {
            item: _configured_cost(f"HINDSIGHT_{provider}_{item.upper()}_USD_MONTH")
            for item in ("database", "storage", "transfer")
        }
        extra_total = _unsigned_number(sum(cost for cost in extras.values() if cost is not None))
        cost_per_thousand = (
            _unsigned_number((compute + extra_total) / narrated_turns * 1_000)
            if narrated_turns and extra_total is not None else None
        )
        profiles.append({
            "name": name,
            "compute_usd_month": compute,
            "extras_usd_month": extra_total,
            "extras": extras,
            "estimated_usd_per_1000_turns": (
                round(cost_per_thousand, 6) if cost_per_thousand is not None else None
            ),
        })
    return {"turns_last_30_days": narrated_turns, "profiles": profiles}


def _is_recent_narration(entry: dict, calls: list[dict], since: datetime, now: datetime) -> bool:
    if entry.get("operation") not in ("turn", "retry") or entry.get("status") != "ok":
        return False
    if not any(call.get("kind") in ("narrator", "gm_narrator") and call.get("status") in ("ok", "truncated") for call in calls):
        return False
    timestamp = entry.get("recorded_at")
    if not isinstance(timestamp, str):
        return False
    try:
        recorded_at = datetime.fromisoformat(timestamp)
    except ValueError:
        return False
    return recorded_at.tzinfo is not None and since <= recorded_at <= now


class AttemptUsage:
    def __init__(self):
        self.calls = []
        self.hindsight_events = []
        self.observation_events = []
        self.started = perf_counter()
        self.report = None

    def record_hindsight(self, event: dict) -> None:
        if validated := _hindsight_event(event):
            self.hindsight_events.append(validated)


_attempt: ContextVar[AttemptUsage | None] = ContextVar("model_call_attempt", default=None)


def record_observation_capture(status: str, events: int, rejected_grants: int) -> None:
    attempt = _attempt.get()
    if attempt is not None:
        attempt.observation_events.append({
            "status": status, "events": events, "rejected_grants": rejected_grants,
        })


def record_model_result(call: dict, status_code: int, result: object, *, complete: bool = True) -> None:
    call["http_status"] = status_code
    if not isinstance(result, dict):
        return

    call["model"] = _model_id(result.get("model"))
    if complete and 200 <= status_code < 300 and not result.get("error"):
        call["status"] = "ok"
        choices = result.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            if choices[0].get("finish_reason") == "length":
                call["status"] = "truncated"
            elif choices[0].get("finish_reason") in ("error", "content_filter"):
                call["status"] = "failed"

    usage = result.get("usage")
    if not isinstance(usage, dict):
        return
    for field, alternative in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
        count = token_count(usage.get(field))
        call[field] = token_count(usage.get(alternative)) if count is None else count
    total = token_count(usage.get("total_tokens"))
    if total is None and call["input_tokens"] is not None and call["output_tokens"] is not None:
        total = call["input_tokens"] + call["output_tokens"]
    call["total_tokens"] = total
    call["cost"] = _unsigned_number(usage.get("cost"))


@contextmanager
def track_model_call(payload: dict, kind: str):
    attempt = _attempt.get()
    if attempt is None:
        yield None
        return

    call = dict.fromkeys((*TOKEN_FIELDS, "model", "cost", "http_status"))
    call.update(kind=kind, requested_model=_model_id(payload.get("model")), status="failed")
    attempt.calls.append(call)
    started = perf_counter()
    try:
        yield call
    except (asyncio.CancelledError, GeneratorExit):
        call["status"] = "cancelled"
        raise
    finally:
        call["latency_ms"] = round((perf_counter() - started) * 1000, 3)


async def post_model(client: httpx.AsyncClient, url: str, payload: dict, *, kind: str) -> httpx.Response:
    if kind != "presence":
        payload = {**payload, "usage": {"include": True}}
    with track_model_call(payload, kind) as call:
        response = await client.post(url, json=payload)
    if call is not None:
        try:
            result = response.json()
        except (ValueError, RecursionError):
            result = None
        record_model_result(call, response.status_code, result)
    return response


class UsageLog:
    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()

    @asynccontextmanager
    async def record(self, *, operation: str, world_id: str, story_id: str | None, turn_number: int):
        attempt = AttemptUsage()
        token = _attempt.set(attempt)
        status = "failed"
        try:
            yield attempt
            status = "ok"
        except (asyncio.CancelledError, GeneratorExit):
            status = "cancelled"
            raise
        finally:
            _attempt.reset(token)
            attempt.report = {
                "elapsed_ms": round((perf_counter() - attempt.started) * 1000, 3),
                **summarize_usage(attempt.calls),
                "calls": attempt.calls,
                "hindsight": _hindsight_report(attempt.calls, attempt.hindsight_events),
            }
            if attempt.observation_events:
                attempt.report["observations"] = attempt.observation_events
            if attempt.calls or attempt.hindsight_events or attempt.observation_events:
                entry = {
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "operation": operation,
                    "world_id": world_id,
                    "story_id": story_id,
                    "turn_number": turn_number,
                    "status": status,
                    **attempt.report,
                }
                try:
                    await asyncio.to_thread(self._append, entry)
                except OSError as error:
                    LOGGER.warning("Could not write the local usage log (%s)", type(error).__name__)

    def _append(self, entry: dict) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as destination:
                destination.write(json.dumps(entry, separators=(",", ":"), allow_nan=False) + "\n")

    async def totals(self) -> dict:
        return await asyncio.to_thread(self._totals)

    def _totals(self) -> dict:
        calls = []
        recent_operations = deque(maxlen=RECENT_HINDSIGHT_EVENTS)
        hindsight_totals = {"operation_count": 0, "latency_ms": 0.0, "documents": 0}
        narrated_turns = 0
        with self.lock:
            now = datetime.now(UTC)
            since = now - timedelta(days=30)
            try:
                source = self.path.open(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                source = None
            if source is not None:
                with source:
                    for line in source:
                        try:
                            entry = json.loads(line)
                        except (ValueError, RecursionError):
                            continue
                        if not isinstance(entry, dict):
                            continue
                        records = entry.get("calls")
                        if isinstance(records, list):
                            entry_calls = [call for call in records if isinstance(call, dict)]
                            calls.extend(entry_calls)
                            if _is_recent_narration(entry, entry_calls, since, now):
                                narrated_turns += 1
                        hindsight = entry.get("hindsight")
                        events = hindsight.get("operations") if isinstance(hindsight, dict) else None
                        if isinstance(events, list):
                            for value in events:
                                if event := _hindsight_event(value):
                                    recent_operations.append(event)
                                    hindsight_totals["operation_count"] += 1
                                    hindsight_totals["latency_ms"] += event["latency_ms"]
                                    hindsight_totals["documents"] += event["documents"]
        hindsight_totals["latency_ms"] = round(hindsight_totals["latency_ms"], 3)
        hindsight = _hindsight_report(calls, list(recent_operations), hindsight_totals)
        hindsight["hosting"] = _hosting_estimates(narrated_turns)
        return {**summarize_usage(calls), "hindsight": hindsight}
