import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from typing import Any

from llm_gateway.context import Context, read_context
from llm_gateway.formats.breakdown import PART_NAMES, Parts, Tokens
from llm_gateway.formats.protocols import protocol_of
from llm_gateway.pricing.cost import as_usd
from llm_gateway.sessions.context import context_of
from llm_gateway.sessions.totals import Totals, totals_of
from llm_gateway.storage.database import Database

TIMES = ("first_byte_ms", "first_token_ms", "duration_ms")


@dataclass(frozen=True)
class CallContent:
    parts: Parts
    context: Context


def session_view(
    database: Database, session: dict[str, Any], *, after: int = 0, limit: int | None = None
) -> dict[str, Any]:
    calls = database.calls_of("session", session["id"])
    calls_by_turn = defaultdict(list)
    for call in calls:
        calls_by_turn[call["turn_id"]].append(call)
    tools = database.tools_by_turn(session["id"])
    turns = list(enumerate(database.turns_of(session["id"]), start=1))
    page = turns[after:] if limit is None else turns[after : after + limit]
    return {
        "type": "session",
        **session_summary(session),
        **totals_view(totals_of(calls)),
        "turn_count": len(turns),
        "in_progress": _calls_in_progress(database, session),
        "turns": [
            {
                "id": turn["id"],
                "order": order,
                "user_text": turn["user_text"],
                "content_expired_at": _expiry_view(turn),
                **_limits(turn),
                **totals_view(totals_of(calls_by_turn[turn["id"]])),
                "tools": [
                    {"name": name, "count": count}
                    for name, count in tools.get(turn["id"], {}).items()
                ],
            }
            for order, turn in page
        ],
    }


def _calls_in_progress(database: Database, session: Mapping[str, Any]) -> list[dict[str, Any]]:
    if session["reported_id"] is None:
        return []
    calls = []
    for call in database.calls_in_progress(session["agent"]):
        names = {name.lower(): value for name, value in json.loads(call["request_headers"])}
        context = context_of(session["agent"], names, None)
        if context.session == session["reported_id"]:
            calls.append(
                {
                    "id": call["id"],
                    "started_at": date_view(call["started_at"]),
                    "subagent_id": context.subagent,
                }
            )
    return calls


def session_summary(session: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": session["id"],
        "agent": session["agent"],
        "origin": "inferred" if session["reported_id"] is None else "reported",
        "project": session["project"],
        "started_at": date_view(session["started_at"]),
        "last_activity_at": date_view(session["last_activity_at"]),
    }


def turn_view(database: Database, turn: dict[str, Any]) -> dict[str, Any]:
    calls = database.calls_of("turn", turn["id"])
    return {
        "type": "turn",
        "id": turn["id"],
        **turn_place(database, turn),
        "user_text": turn["user_text"],
        "content_expired_at": _expiry_view(turn),
        **_limits(turn),
        **totals_view(totals_of(calls)),
        "calls": [
            {
                "id": call["id"],
                "started_at": date_view(call["started_at"]),
                "duration_ms": call["duration_ms"],
                "outcome": call["outcome"],
                "model": call["response_model"] or call["requested_model"],
                **_place(call),
                "cost": _cost_of_call(call),
            }
            for call in calls
        ],
    }


def turn_place(database: Database, turn: Mapping[str, Any]) -> dict[str, Any]:
    siblings = [other["id"] for other in database.turns_of(turn["session_id"])]
    return {"session_id": turn["session_id"], "order": siblings.index(turn["id"]) + 1}


def call_view(
    database: Database, call: dict[str, Any], content: CallContent | None
) -> dict[str, Any]:
    tokens = {field.name: call[field.name] for field in fields(Tokens)}
    return {
        "type": "call",
        "id": call["id"],
        "session_id": call["session_id"],
        "turn_id": call["turn_id"],
        **_place(call),
        "agent": call["agent"],
        "kind": call["kind"],
        "method": call["method"],
        "path": call["path"],
        "started_at": date_view(call["started_at"]),
        "status": call["status"],
        "outcome": call["outcome"],
        "breakdown": _breakdown_state(call),
        "requested_model": call["requested_model"],
        "response_model": call["response_model"],
        "stop_reason": call["stop_reason"],
        "times": {name: call[name] for name in TIMES},
        "tokens": tokens | {"input_total": Tokens(**tokens).input_total},
        "web_search_requests": call["web_search_requests"],
        "cost": _cost_of_call(call)
        | {
            "missing": call["cost_missing"],
            "applied_rate": json.loads(call["applied_rate"] or "null"),
        },
        "tool_uses": database.read_tool_uses(call["id"]),
        "content_expired_at": _expiry_view(call),
        "part_bytes": content and {name: _size(content.parts.get(name)) for name in PART_NAMES},
        "context": content
        and {
            "previous_call_id": content.context.previous_call_id,
            "inherited_messages": content.context.inherited_messages,
            "complete": content.context.is_complete,
        },
    }


def content_of(database: Database, call: Mapping[str, Any]) -> CallContent | None:
    if call["content_expired_at"] is not None:
        return None
    context = read_context(database, call["id"])
    response = database.read_body(call["id"], "response")
    parts = protocol_of(call["path"]).content_parts(context.request, response)
    return CallContent(parts, context)


def totals_view(totals: Totals) -> dict[str, Any]:
    return {
        "call_count": totals.calls,
        "cost": cost_view(totals.cost_picousd, totals.calls_without_cost),
        "tokens": {
            **totals.tokens,
            "partial": totals.calls_without_tokens > 0,
            "calls_without_tokens": totals.calls_without_tokens,
        },
    }


def cost_view(picousd: int | None, unpriced_calls: int) -> dict[str, Any]:
    return {
        "usd": None if picousd is None else as_usd(picousd),
        "partial": unpriced_calls > 0,
        "unpriced_calls": unpriced_calls,
    }


def date_view(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, UTC).isoformat(timespec="milliseconds")


def expiry_message(expired_at: int) -> str:
    day = datetime.fromtimestamp(expired_at / 1000)
    return f"El contenido de la llamada caducó el {day:%d/%m/%Y}"


def _expiry_view(owner: Mapping[str, Any]) -> str | None:
    expired_at = owner["content_expired_at"]
    return None if expired_at is None else date_view(expired_at)


def _cost_of_call(call: Mapping[str, Any]) -> dict[str, Any]:
    cost = call["cost_picousd"]
    return cost_view(cost, int(cost is None and call["kind"] == "inference"))


def _limits(turn: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "started_at": date_view(turn["started_at"]),
        "ended_at": date_view(turn["ended_at"]),
        "duration_ms": turn["ended_at"] - turn["started_at"],
    }


def _place(call: Mapping[str, Any]) -> dict[str, Any]:
    return {name: call[name] for name in ("thread", "subagent_id", "parent_subagent_id")}


def _breakdown_state(call: Mapping[str, Any]) -> str:
    if call["outcome"] == "in_progress":
        return "in_progress"
    if call["breakdown_pending"]:
        return "pending"
    if not call["interpreted"]:
        return "unparsed"
    return "complete" if call["kind"] == "inference" else "not_applicable"


def _size(part: Any) -> int | None:
    if part is None:
        return None
    text = json.dumps(part, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-8", "surrogatepass"))
