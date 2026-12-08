from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import replace as dataclass_replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import requests

from management_api.copilot_capabilities import (
    WORKFLOW_INPUT_CONTRACT,
    build_cross_context_skill_definitions,
    build_registered_capability_catalog,
    infer_workflow_key,
)
from management_api.copilot_skill_harness import (
    CopilotSkillHarness,
    RECORD_IDENTITY_FIELDS,
    RECORD_LONG_FIELDS,
)
from management_api.copilot_skills.compute_skills import register_compute_skills
from management_api.copilot_prompts import build_system_prompt as build_planner_system_prompt, select_guidance_section_ids as select_planner_guidance_ids
from management_api.copilot_skills.translation import register_translation_skills
from management_api.copilot_skills.online_databases import OnlineDatabaseSkills, OnlineSkillDefinition
from management_api.copilot_trace import (
    TRACE_WRITES_MATERIALIZED,
    TRACE_AUDIT_REJECTED,
    TRACE_MALFORMED_OUTPUT,
    TRACE_MODEL_REQUEST,
    TRACE_NO_CONVERGENCE,
    TRACE_OUTLINE,
    TRACE_SKILL_OBSERVATIONS,
    TRACE_PROGRESS_NOTE,
    TRACE_STEP_DONE,
    TRACE_TERMINAL,
    PlannerTrace,
    compact_observations,
    compact_operations,
    compact_usage,
    usage_total_tokens,
)


MAX_CONTEXT_STRING_CHARS = 1600
MAX_CONTEXT_LIST_ITEMS = 40
MAX_CONTEXT_DICT_KEYS = 80
MAX_CONTEXT_TOTAL_CHARS = 120_000
MAX_MODEL_MESSAGE_CHARS = 800_000
CONTEXT_SOFT_LIMIT_CHARS = 600_000
MAX_OBSERVATION_LONG_CHARS = 16_000
MAX_LEDGER_LONG_CHARS = 4_000
MAX_TURN_TOTAL_TOKENS = 500_000

_SUMMARY_META_KEYS = frozenset({"source", "query", "count", "ok", "error", "metadata", "index"})


def _observation_field_line(key: str, value: Any) -> str:
    """Render one record field as ``key=value`` for the observation summary, or "" to skip."""
    if not key or key.startswith("_") or key in _SUMMARY_META_KEYS:
        return ""
    if key.endswith(("Url", "url")):
        return ""
    if value is None or isinstance(value, dict):
        return ""
    if isinstance(value, (list, tuple)):
        text = ", ".join(str(item).strip() for item in value if item is not None and str(item).strip())
    else:
        text = str(value).strip()
    if not text:
        return ""
    if key in RECORD_LONG_FIELDS:
        if len(text) > MAX_OBSERVATION_LONG_CHARS:
            return (
                f"{key}={text[:MAX_OBSERVATION_LONG_CHARS]}"
                f"... [truncated at {MAX_OBSERVATION_LONG_CHARS} of {len(text)} chars — the full "
                "value stays in the observation: consume it via $fromObservation, never retype it]"
            )
        return f"{key}={text}"
    if len(text) > 80:
        return ""
    return f"{key}={text}"


def _ledger_field_line(key: str, value: Any) -> str:
    """Render one record field for the observation ledger (compact: long fields capped tight)."""
    if not key or key.startswith("_") or key in _SUMMARY_META_KEYS:
        return ""
    if key.endswith(("Url", "url")):
        return ""
    if value is None or isinstance(value, dict):
        return ""
    if isinstance(value, (list, tuple)):
        text = ", ".join(str(item).strip() for item in value if item is not None and str(item).strip())
    else:
        text = str(value).strip()
    if not text:
        return ""
    if key in RECORD_LONG_FIELDS:
        return f"{key}={text[:MAX_LEDGER_LONG_CHARS]}{'…' if len(text) > MAX_LEDGER_LONG_CHARS else ''}"
    if len(text) > 80:
        return ""
    return f"{key}={text}"


def _observation_ledger(observations: Dict[str, Dict[str, Any]], *, max_records_per_observation: int = 2) -> str:
    """Render every observation as a compact ledger the planner can consume via $fromObservation."""
    lines: List[str] = []
    for obs_id, obs in observations.items():
        if not isinstance(obs, dict):
            continue
        skill = str(obs.get("skill") or obs_id)
        status = CopilotSkillHarness.classify_observation(obs)
        if status != "SUCCESS":
            lines.append(f"- {obs_id} [{skill}] {status}")
            continue
        records = CopilotSkillHarness._observation_records(obs)
        line = f"- {obs_id} [{skill}] SUCCESS {len(records)} record(s)"
        rendered: List[str] = []
        for record in records[:max_records_per_observation]:
            parts = [_ledger_field_line(key, value) for key, value in record.items()]
            parts = [part for part in parts if part]
            if parts:
                rendered.append(" | ".join(parts)[:400])
        if rendered:
            line += ": " + "; ".join(rendered)
        if len(records) > max_records_per_observation:
            line += f" (+{len(records) - max_records_per_observation} more)"
        lines.append(line)
    return "\n".join(lines) if lines else "(no observations yet)"
REDACTED_FILE_TEXT_KEYS = {
    "content",
    "structure_text",
    "structuretext",
    "cif_text",
    "pdb_text",
    "sdf_text",
    "mol_text",
    "file_content",
    "filecontent",
    "raw",
    "blob",
    "bytes",
    "data",
}
FILE_METADATA_KEYS = {
    "filename",
    "file_name",
    "format",
    "type",
    "mimetype",
    "size",
    "chainid",
    "chainids",
    "template_chain_id",
    "templat_chain_id",
    "templatechainid",
    "target_chain_ids",
    "targetchainids",
}

CAPABILITY_CATALOG_SKILL = "platform.capability_catalog"
SKILLS_CONTRACT_SKILL = "skills.contract"
WORKER_STATUS_SKILL = "platform.worker_status"
CAPABILITY_LOAD_FIELDS = (
    "online",
    "active_tasks_count",
    "reserved_tasks_count",
    "cpu_slots_total",
    "gpu_slots_total",
    "max_running_tasks_upper_bound",
)


def _capability_load(entry: Any) -> Dict[str, Any]:
    if not isinstance(entry, dict):
        return {}
    return {field: entry[field] for field in CAPABILITY_LOAD_FIELDS if field in entry}

MAX_MEMORY_RECORDS = 100


def _compact_memory_records(observations: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Project a turn's observations into compact, carry-forwardable records for copilot_memory."""
    records: List[Dict[str, Any]] = []
    for observation in observations.values():
        if not isinstance(observation, dict) or not observation.get("ok"):
            continue
        for value in observation.get("values") or []:
            if not isinstance(value, dict):
                continue
            nested = value.get("results")
            candidates = nested if isinstance(nested, list) else [value]
            source = str(value.get("source") or "")
            for record in candidates:
                if not isinstance(record, dict):
                    continue
                entry: Dict[str, Any] = {}
                if source:
                    entry["source"] = source
                for field in RECORD_IDENTITY_FIELDS:
                    text = str(record.get(field) or "").strip()
                    if text:
                        entry[field] = text[:80]
                if len(entry) > (1 if source else 0):
                    records.append(entry)
    if len(records) <= MAX_MEMORY_RECORDS:
        return records
    anchored = [r for r in records if "taskId" in r]
    floating = [r for r in records if "taskId" not in r]
    return (anchored + floating)[:MAX_MEMORY_RECORDS]


def _allowed_source_text(
    planner_messages: List[Dict[str, str]],
    observations: Dict[str, Dict[str, Any]],
) -> str:
    """The whitelisted text for the fabrication audit, as one lowercased blob."""
    system_texts: List[str] = []
    for entry in planner_messages:
        role = str(entry.get("role") or "")
        if role == "system" and not system_texts:
            system_texts.append(str(entry.get("content") or ""))
    return (
        "\n".join(system_texts)
        + "\n"
        + "\n".join(
            str(entry.get("content") or "")
            for entry in planner_messages
            if str(entry.get("role") or "") == "user"
        )
        + "\n"
        + json.dumps(observations or {}, ensure_ascii=False, default=str)
    ).lower()


def _turn_user_text(planner_messages: List[Dict[str, str]]) -> str:
    """ALL user text of this turn (original + steering interjections joined) — values named
    anywhere here are user pre-choices, not silent picks."""
    parts = [
        str(msg.get("content") or "")
        for msg in planner_messages
        if str(msg.get("role") or "") == "user"
    ]
    return "\n".join(part for part in parts if part)


def _held_writes_reconsideration_prompt(pending_held_writes: List[Any]) -> str:
    """Force one reconsideration when a turn would end with unresolved held writes."""
    return (
        "You are ending the turn with questions, but these confirmation "
        "operations you declared earlier were HELD and never applied: "
        + ", ".join(sorted({op.skill for op in pending_held_writes}))
        + ". Either re-emit them now, or reply with a plain message that "
        "states clearly these steps were NOT applied and why — your "
        "questions, if still needed, can follow in the next round."
    )


def _state_claim_correction_prompt(issue: str) -> str:
    """Feedback for a turn whose message/questions assert host state no source supports."""
    return (
        f"The audit rejected your reply: {issue}\n"
        "Host state is only what context_payload and copilot_conversation."
        "recent_action_resolutions actually say:\n"
        "- Quote runBlockedReason (and any machine value) VERBATIM from the context, or do "
        "not cite it — never paraphrase, never invent one.\n"
        "- A task/project/draft is created/submitted/opened ONLY when an applied receipt "
        "(status=applied) says so; operations awaiting the user's confirmation are proposals "
        "you present for confirmation, not completed work.\n"
        "- If the user's request needs a decision the environment genuinely leaves open, ask "
        "THAT question, with options that are real capabilities (a registered skill, a schema "
        "parameter, or a concrete entity from the context or this turn's observations) — never "
        "concepts or parameters no skill schema or context field declares.\n"
        "Re-emit the turn."
    )


def _recent_action_resolutions(context_payload: Mapping[str, Any]) -> List[Any]:
    conversation = context_payload.get("copilot_conversation") if isinstance(context_payload, Mapping) else None
    resolutions = conversation.get("recent_action_resolutions") if isinstance(conversation, Mapping) else None
    return resolutions if isinstance(resolutions, list) else []


def _questions_audit_text(questions: Any) -> str:
    """Join a turn's questions and option labels into one audit text — fabricated state must
    not reach the user through the question chips either."""
    if not isinstance(questions, list):
        return ""
    parts: List[str] = []
    for question in questions:
        if not isinstance(question, Mapping):
            continue
        parts.append(str(question.get("text") or ""))
        options = question.get("options")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, Mapping):
                    parts.append(str(option.get("label") or ""))
                    parts.append(str(option.get("value") or ""))
                    parts.append(str(option.get("hint") or ""))
    return "\n".join(part for part in parts if part)


def _user_text_looks_chinese(text: str) -> bool:
    """The harness-authored failure terminal must speak the user's language."""
    cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    return cjk >= max(2, int(len(text.strip()) * 0.2))


def _honest_state_fallback_message(planner_messages: List[Dict[str, str]]) -> str:
    """Last resort when sentence-level redaction leaves nothing shippable: the raw fabrication must NOT ship to the user as if it were verified."""
    if _user_text_looks_chinese(_turn_user_text(planner_messages)):
        return "这条回复里关于任务状态的描述无法通过核验，我没有采信它，也没有执行任何操作。请把需求再说一次。"
    return (
        "This reply described task state that could not be verified; I discarded it and "
        "applied nothing. Please state your request again."
    )


CONFIRMATION_PENDING_FOOTER = (
    "\n\n---\n⚠️ "
    "以下操作需您点击确认后才会执行。/ These operations run only after you confirm them."
)


def _confirmation_footer(message: str) -> str:
    """Deterministic user-facing anchoring for confirmation turns."""
    if CONFIRMATION_PENDING_FOOTER in message:
        return message
    return f"{message}{CONFIRMATION_PENDING_FOOTER}"


def _no_convergence_failure_message(
    last_issues: List[str],
    *,
    context_row_count: int,
    pending_held_writes: List[Any],
    user_text: str,
) -> str:
    """Honest, user-facing message for a turn that exhausted its planning budget."""
    chinese = _user_text_looks_chinese(user_text)
    if any("aborted" in str(issue).lower() for issue in last_issues):
        return (
            "已按您的要求停止本轮操作；已检索的数据保留在对话中，可随时继续。"
            if chinese
            else "Stopped at your request. Retrieved data is kept in the conversation — continue anytime."
        )
    fabricated_row_id: str = ""
    for issue in last_issues:
        match = re.search(r"taskRowId \(([^)]+)\) is not a task row", str(issue))
        if match:
            fabricated_row_id = match.group(1)
            break
    if fabricated_row_id:
        if chinese:
            message = (
                f"这次没能完成：我尝试引用一个不存在的任务（{fabricated_row_id}），但当前项目里"
                + ("没有任何任务。" if context_row_count == 0 else f"没有这个任务 id。")
                + "你的请求本身没有问题——用原话再发一次即可，我会改用创建新任务的方式完成，"
                "不再引用已有任务。"
            )
        else:
            message = (
                f"I could not complete this: I tried to reference a task that does not exist "
                f"({fabricated_row_id}), but this project "
                + ("has no tasks at all." if context_row_count == 0 else "has no such task id.")
                + " Your request is fine as written — send it again and I will create a NEW task "
                "instead of referencing one."
            )
    else:
        if chinese:
            message = "这次我没能在内部规划出合法的执行步骤，已放弃执行，没有对你做任何修改。"
        else:
            message = "I could not settle on a legal plan this time; nothing was applied."
    if pending_held_writes:
        declared = ", ".join(sorted({op.skill for op in pending_held_writes}))
        message += ("（已声明但未执行的操作：" + declared + "）") if chinese else (
            f" (Declared but never applied: {declared}.)"
        )
    return message


def _full_observation_records(observations: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Project a turn's observations into full records for user-facing display."""
    records: List[Dict[str, Any]] = []
    for observation in observations.values():
        if not isinstance(observation, dict) or not observation.get("ok"):
            continue
        for value in observation.get("values") or []:
            if not isinstance(value, dict):
                continue
            nested = value.get("results")
            candidates = nested if isinstance(nested, list) else [value]
            source = str(value.get("source") or "")
            for record in candidates:
                if not isinstance(record, dict):
                    continue
                entry: Dict[str, Any] = {}
                if source:
                    entry["source"] = source
                for key, val in record.items():
                    if not key or key.startswith("_") or key in _SUMMARY_META_KEYS:
                        continue
                    if key.endswith(("Url", "url")):
                        continue
                    if val is None or isinstance(val, (dict, list)):
                        continue
                    text = str(val).strip()
                    if text:
                        entry[key] = text
                if len(entry) > (1 if source else 0):
                    records.append(entry)
                    if len(records) >= MAX_MEMORY_RECORDS:
                        return records
    return records

_GRAMMAR_UNSUPPORTED_KEYS = frozenset({"uniqueItems", "pattern", "format"})


def _sanitize_schema_for_grammar(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {
            key: _sanitize_schema_for_grammar(value)
            for key, value in schema.items()
            if key not in _GRAMMAR_UNSUPPORTED_KEYS
        }
    if isinstance(schema, list):
        return [_sanitize_schema_for_grammar(item) for item in schema]
    return schema


def _read_skill_contracts(arguments: Dict[str, Any], definitions: Dict[str, Any]) -> Dict[str, Any]:
    """Return FULL read-skill contracts on demand (two-tier disclosure's detail tier)."""
    requested = arguments.get("skills")
    names = (
        [str(item).strip() for item in requested if str(item).strip()]
        if isinstance(requested, list)
        else []
    )
    if not names:
        selected = dict(definitions)
    else:
        wanted = set(names)
        selected = {name: definition for name, definition in definitions.items() if name in wanted}
    return {
        "contracts": {
            name: {
                "name": definition.name,
                "description": definition.description,
                "input_schema": definition.input_schema,
            }
            for name, definition in sorted(selected.items())
        },
        "note": "full contracts; consume values via $fromObservation, never retype them",
    }


def _read_registered_capability_catalog(_arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Return the registered capability catalog as structured data."""
    return build_registered_capability_catalog()


def _compact_string(value: str, limit: int = MAX_CONTEXT_STRING_CHARS) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... [truncated, original_chars={len(text)}]"


def _normalized_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9_]", "", str(key or "").strip().lower())


def _looks_like_file_payload(parent: Dict[str, Any]) -> bool:
    normalized_keys = {_normalized_key(key) for key in parent.keys()}
    return any(key in normalized_keys for key in FILE_METADATA_KEYS)


def sanitize_context_payload(
    value: Any,
    *,
    depth: int = 0,
    parent: Dict[str, Any] | None = None,
    key: Any = None,
    list_item_cap: int = MAX_CONTEXT_LIST_ITEMS,
    string_char_cap: int = MAX_CONTEXT_STRING_CHARS,
    dict_key_cap: int = MAX_CONTEXT_DICT_KEYS,
) -> Any:
    """Return a model-safe copy of Copilot context without raw uploaded file bodies."""
    if depth > 8:
        return "[truncated: max depth reached]"

    normalized_key = _normalized_key(key)
    if isinstance(value, str):
        if normalized_key in REDACTED_FILE_TEXT_KEYS and (parent is None or _looks_like_file_payload(parent) or len(value) > string_char_cap):
            return f"[omitted file/text payload, chars={len(value)}]"
        return _compact_string(value, limit=string_char_cap)

    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, list):
        safe_items = [
            sanitize_context_payload(item, depth=depth + 1, parent=None, key=None, list_item_cap=list_item_cap, string_char_cap=string_char_cap, dict_key_cap=dict_key_cap)
            for item in value[:list_item_cap]
        ]
        if len(value) > list_item_cap:
            safe_items.append({"_truncated_items": len(value) - list_item_cap})
        return safe_items

    if isinstance(value, dict):
        safe: Dict[str, Any] = {}
        for index, (child_key, child_value) in enumerate(value.items()):
            if index >= dict_key_cap:
                safe["_truncated_keys"] = len(value) - dict_key_cap
                break
            safe[str(child_key)] = sanitize_context_payload(
                child_value,
                depth=depth + 1,
                parent=value,
                key=child_key,
                list_item_cap=list_item_cap,
                string_char_cap=string_char_cap,
                dict_key_cap=dict_key_cap,
            )
        return safe

    return _compact_string(str(value), limit=string_char_cap)


def _payload_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str))


def _largest_payload_paths(value: Any, top: int = 5) -> List[str]:
    """Dotted paths of the largest direct children, for honest budget diagnostics."""
    if not isinstance(value, dict):
        return []
    scored = sorted(
        ((str(k), _payload_size(v)) for k, v in value.items()),
        key=lambda item: item[1],
        reverse=True,
    )
    return [f"{path} ({size} chars)" for path, size in scored[:top]]


def sanitize_context_payload_budgeted(value: Any, logger: Any = None) -> Any:
    """Sanitize under a TOTAL budget: tighten per-item caps in tiers until the payload fits."""
    tiers = (
        (MAX_CONTEXT_LIST_ITEMS, MAX_CONTEXT_STRING_CHARS),
        (12, 400),
        (4, 120),
    )
    safe: Any = value
    for list_cap, string_cap in tiers:
        safe = sanitize_context_payload(value, list_item_cap=list_cap, string_char_cap=string_cap)
        if _payload_size(safe) <= MAX_CONTEXT_TOTAL_CHARS:
            if (list_cap, string_cap) != tiers[0]:
                note = "[context reduced to fit the context budget — collections are head samples; counts in _truncated markers are authoritative]"
                if isinstance(safe, dict):
                    safe = {**safe, "_context_budget_note": note}
                else:
                    safe = {"_context_budget_note": note, "value": safe}
            return safe
    if logger is not None:
        logger.warning(
            "Copilot context payload still over budget after tightest sanitize tier (%d chars); dominant paths: %s",
            _payload_size(safe),
            ", ".join(_largest_payload_paths(safe)),
        )
    return safe


def normalize_chat_messages_for_template(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    system_parts: List[str] = []
    non_system: List[Dict[str, str]] = []
    for message in messages:
        role = str(message.get("role") or "").strip() or "user"
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            system_parts.append(content)
            continue
        non_system.append({"role": role, "content": content})
    if not system_parts:
        return non_system
    return [{"role": "system", "content": "\n\n".join(system_parts)}] + non_system


def _normalize_json_control_chars(text: str) -> str:
    """Escape literal control characters inside JSON string values."""
    result: list[str] = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                result.append(char)
                escaped = False
                continue
            if char == "\\":
                result.append(char)
                escaped = True
                continue
            if char == '"':
                result.append(char)
                in_string = False
                continue
            if char == "\n":
                result.append("\\n")
            elif char == "\r":
                result.append("\\r")
            elif char == "\t":
                result.append("\\t")
            elif ord(char) < 0x20:
                result.append(f"\\u{ord(char):04x}")
            else:
                result.append(char)
        else:
            if char == '"':
                in_string = True
            result.append(char)
    return "".join(result)


def _extract_chat_message_content(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
                elif isinstance(item.get("content"), str):
                    parts.append(str(item.get("content")))
        return "\n".join(part.strip() for part in parts if part and part.strip()).strip()
    for key in ("text",):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _extract_first_json_object(text: str) -> Any:
    """Return the first complete JSON object in ``text``, or None."""
    decoder = json.JSONDecoder()
    for start in (index for index, char in enumerate(text) if char == "{"):
        try:
            obj, _consumed = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        return obj
    return None


_HTTP_STATUS_PATTERN = re.compile(r"HTTP (\d{3})")


def _failure_kind(error_messages: List[str]) -> str:
    """Classify a failed observation by its errors: 'rejected' vs 'unreachable'."""
    statuses: List[int] = []
    for message in error_messages:
        match = _HTTP_STATUS_PATTERN.search(str(message or ""))
        statuses.append(int(match.group(1)) if match else -1)
    if statuses and all(
        400 <= status < 500 and status not in (404, 408, 429) for status in statuses
    ):
        return "rejected"
    return "unreachable"


class CopilotAssistant:
    MAX_CANDIDATE_HOLDS = 2
    MAX_TURN_SECONDS = 600

    _config_lock = threading.Lock()

    def __init__(
        self,
        *,
        chat_api_url: str,
        chat_api_key: str,
        chat_model: str,
        timeout_seconds: float,
        session: requests.Session,
        logger: Any,
        max_planner_rounds: int = 8,
        max_malformed_retries: int = 3,
        enable_thinking: bool = False,
        goal_store: Any = None,
        read_disclosure: str = "full",
        task_access: Optional[Callable[[str, str], bool]] = None,
    ) -> None:
        self.read_disclosure = "summary" if str(read_disclosure).strip().lower() == "summary" else "full"
        self.chat_api_url = chat_api_url.rstrip("/")
        self.chat_api_key = chat_api_key.strip()
        self.chat_model = chat_model.strip() or "gemma4-31b"
        self._default_api_url = self.chat_api_url
        self._default_api_key = self.chat_api_key
        self._default_model = self.chat_model
        self.timeout_seconds = float(timeout_seconds)
        self.session = session
        self.logger = logger
        self._task_access = task_access
        self.max_planner_rounds = max(1, min(20, int(max_planner_rounds)))
        self.max_malformed_retries = max(0, min(6, int(max_malformed_retries)))
        self.enable_thinking = bool(enable_thinking)
        self._proxies: Optional[Dict[str, str]] = None
        skills = OnlineDatabaseSkills(session=session, timeout_seconds=min(self.timeout_seconds, 30.0), access_check=self._skill_access)
        skills.register(
            OnlineSkillDefinition(
                name=CAPABILITY_CATALOG_SKILL,
                description=(
                    "Read the canonical platform workflow, operation, input, parameter, and option catalog "
                    "from the registered schemas before answering what the platform supports."
                ),
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            ),
            _read_registered_capability_catalog,
        )
        skills.register(
            OnlineSkillDefinition(
                name=WORKER_STATUS_SKILL,
                description=(
                    "Read the LIVE worker/queue snapshot: which platform capabilities (boltz2, "
                    "alphafold3, protenix, nesso, boltz2score, lead_opt, peptide_design, export) "
                    "have online workers right now, and how many tasks are queued/running. Read "
                    "this BEFORE planning any task submission when the context does not already "
                    "show a healthy runtime; if the needed capability is offline, say so as an "
                    "environment fact and offer alternatives instead of submitting into a "
                    "guaranteed rejection."
                ),
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            ),
            self._worker_status_handler,
        )
        skills.register(
            OnlineSkillDefinition(
                name="tasks.status",
                description=(
                    "Read a platform task's live state by task id: state "
                    "(queued/running/success/failure/revoked), status text, and whether a "
                    "result archive exists. Use it when the user asks whether a task finished, "
                    "wants progress, or references a task that is not visible on the current "
                    "page. Prefer the taskRowId the context exposes; otherwise use the task id "
                    "from copilot_memory."
                ),
                scoped=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "task_id": {
                            "type": "string",
                            "description": "Platform task id (UUID) — from task rows, lifecycle receipts, or copilot_memory.",
                        },
                    },
                    "required": ["task_id"],
                    "additionalProperties": False,
                },
            ),
            self._task_status_handler,
        )
        register_compute_skills(skills)
        register_translation_skills(skills)
        if self.read_disclosure == "summary":
            skills.register(
                OnlineSkillDefinition(
                    name=SKILLS_CONTRACT_SKILL,
                    description=(
                        "Load the FULL description and argument contract of the named read skills "
                        "(their query-language rules, units, and semantics). Read it before "
                        "calling a skill whose summary line does not settle how to shape the query."
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "skills": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Skill names; omit or empty for all read skills.",
                            }
                        },
                        "additionalProperties": False,
                    },
                ),
                self._skill_contracts_handler,
            )
        self.skill_harness = CopilotSkillHarness(skills=skills)
        self.goal_store = goal_store

    def _skill_access(self, caller: str, skill: str, arguments: Dict[str, Any]) -> bool:
        task_id = str(arguments.get("task_id") or "").strip()
        return bool(caller) and self._task_access is not None and bool(self._task_access(caller, task_id))

    def _worker_status_handler(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Live worker/queue snapshot from the runtime backend's monitor store."""
        import os as _os

        import requests as _requests

        base_url = _os.environ.get("VBIO_RUNTIME_API_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        token = (
            _os.environ.get("VBIO_RUNTIME_API_TOKEN", "").strip()
            or _os.environ.get("VBIO_API_TOKEN", "").strip()
        )
        headers = {"X-API-Token": token} if token else {}
        try:
            response = self.session.get(
                f"{base_url}/workers/capabilities", headers=headers, timeout=15
            )
        except _requests.RequestException as exc:
            return {
                "ok": False,
                "error": f"worker snapshot unavailable: {exc}",
                "hint": "The runtime backend could not be reached; treat worker availability as UNKNOWN.",
            }
        if not response.ok:
            return {
                "ok": False,
                "error": f"worker snapshot unavailable: HTTP {response.status_code}",
                "hint": "Treat worker availability as UNKNOWN; do not claim a capability is offline.",
            }
        payload = response.json()
        capabilities = payload.get("capabilities")
        if not isinstance(capabilities, dict):
            return {"ok": True, "capabilities": {}}
        return {
            "ok": True,
            "capabilities": {name: _capability_load(entry) for name, entry in capabilities.items()},
        }

    def _task_status_handler(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Live task status from the runtime backend by task id."""
        import os as _os

        import requests as _requests

        task_id = str((arguments or {}).get("task_id") or "").strip()
        if not task_id:
            return {"ok": False, "error": "task_id is required."}
        base_url = _os.environ.get("VBIO_RUNTIME_API_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        token = (
            _os.environ.get("VBIO_RUNTIME_API_TOKEN", "").strip()
            or _os.environ.get("VBIO_API_TOKEN", "").strip()
        )
        headers = {"X-API-Token": token} if token else {}
        try:
            response = self.session.get(
                f"{base_url}/status/{task_id}", headers=headers, timeout=20
            )
        except _requests.RequestException as exc:
            return {"ok": False, "task_id": task_id, "error": f"status unavailable: {exc}"}
        if not response.ok:
            return {
                "ok": False,
                "task_id": task_id,
                "error": f"status lookup failed: HTTP {response.status_code}",
            }
        payload = response.json() if isinstance(response.json(), dict) else {}
        state = str(payload.get("state") or "").strip()
        info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
        projected = {
            "ok": True,
            "task_id": task_id,
            "state": state or "UNKNOWN",
            "status": str(info.get("status") or info.get("message") or "")[:200],
        }
        if info.get("result_file"):
            projected["result_ready"] = True
        return projected

    def _skill_contracts_handler(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        definitions = self.skill_harness._read_definitions()
        return _read_skill_contracts(arguments, definitions)

    def update_runtime_overrides(
        self,
        *,
        proxies: Optional[Dict[str, str]] = None,
        chat_api_url: str = "",
        chat_api_key: str = "",
        chat_model: str = "",
    ) -> None:
        """Apply runtime settings (proxy / LLM endpoint) without restarting."""
        self._proxies = proxies
        with self._config_lock:
            self.chat_api_url = chat_api_url.strip().rstrip("/") or self._default_api_url
            self.chat_api_key = chat_api_key.strip() or self._default_api_key
            self.chat_model = chat_model.strip() or self._default_model
        skills_obj = getattr(self.skill_harness, "skills", None)
        if skills_obj is not None and hasattr(skills_obj, "_proxies"):
            skills_obj._proxies = self._proxies

    def _compact_for_send(self, messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
        """Return a compacted copy of the planner conversation that fits the context budget."""
        total = sum(len(str(message.get("content") or "")) for message in messages)
        if total <= CONTEXT_SOFT_LIMIT_CHARS:
            return list(messages)
        system_positions = [
            index for index, message in enumerate(messages)
            if str(message.get("role") or "").strip() == "system"
        ]
        keep_system = set(system_positions[:1]) | set(system_positions[-2:])
        compacted: List[Dict[str, str]] = []
        for index, message in enumerate(messages):
            role = str(message.get("role") or "").strip()
            content = str(message.get("content") or "")
            if role == "system" and index not in keep_system and len(system_positions) > 3:
                compacted.append({
                    "role": "system",
                    "content": (
                        "[earlier harness feedback elided for context budget — the observation "
                        "ledger in the latest report lists every value retrieved this turn]"
                    ),
                })
            elif role == "assistant" and len(content) > 800:
                compacted.append({"role": "assistant", "content": content[:800] + "… [elided]"})
            else:
                compacted.append({"role": role, "content": content})
        for index in range(1, len(compacted)):
            content = str(compacted[index].get("content") or "")
            if len(content) > 12000:
                compacted[index] = {**compacted[index], "content": content[:12000] + "… [elided]"}
        self.logger.info(
            "Copilot context compacted for send: %d -> %d chars over %d messages",
            total,
            sum(len(str(m.get("content") or "")) for m in compacted),
            len(compacted),
        )
        return compacted

    def _call_model(
        self,
        messages: List[Dict[str, str]],
        *,
        response_schema: Dict[str, Any],
        schema_name: str = "vbio_copilot_turn",
    ) -> Tuple[str, Dict[str, Any]]:
        with self._config_lock:
            api_url, api_key, chat_model = self.chat_api_url, self.chat_api_key, self.chat_model
        if not api_url:
            raise RuntimeError("Copilot API URL is not configured.")
        messages = normalize_chat_messages_for_template(self._compact_for_send(messages))
        total_chars = sum(len(str(message.get("content") or "")) for message in messages)
        if total_chars > MAX_MODEL_MESSAGE_CHARS:
            raise ValueError(f"Copilot context is too large after compaction ({total_chars} chars).")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body: Dict[str, Any] = {
            "model": chat_model,
            "messages": messages,
            "max_tokens": 16384 if self.enable_thinking else 8192,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": _sanitize_schema_for_grammar(response_schema),
                },
            },
        }
        response = None
        for gateway_attempt in range(3):
            response = self.session.post(
                api_url,
                headers=headers,
                json=body,
                timeout=self.timeout_seconds,
            )
            status = response.status_code
            if status < 400:
                break
            retryable = status == 429 or status in (500, 502, 503, 504)
            if not retryable or gateway_attempt == 2:
                break
            retry_after = response.headers.get("Retry-After", "")
            try:
                delay = min(8.0, float(retry_after))
            except (TypeError, ValueError):
                delay = 1.0 * (gateway_attempt + 1)
            self.logger.warning(
                "Copilot model endpoint returned %s (attempt %d); retrying in %.1fs",
                status,
                gateway_attempt + 1,
                delay,
            )
            time.sleep(delay)
        if not response.ok:
            self.logger.error(
                "Copilot model rejected the required structured-output contract: status=%s response=%s",
                response.status_code,
                str(response.text or "")[:1000],
            )
            raise RuntimeError("Copilot model rejected the required structured-output contract.")
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Copilot model returned an invalid protocol response.") from exc
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError("Copilot model returned no planner choice.")
        finish_reason = str(choices[0].get("finish_reason") or "").strip().lower()
        if finish_reason == "length":
            raise RuntimeError("model output truncated by token limit (finish_reason=length)")
        content = _extract_chat_message_content(choices[0].get("message"))
        if not content:
            raise RuntimeError("Copilot model returned an empty structured response.")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return content, usage

    @staticmethod
    def _parse_planner_turn(raw_content: str) -> Dict[str, Any]:
        text = str(raw_content or "").strip()
        if not text:
            raise ValueError("planner output is empty")
        text = _normalize_json_control_chars(text)
        try:
            candidate = json.loads(text)
            if isinstance(candidate, dict):
                return candidate
        except json.JSONDecodeError:
            pass
        candidate = _extract_first_json_object(text)
        if candidate is None:
            raise ValueError("planner output contains no JSON object")
        if not isinstance(candidate, dict):
            raise ValueError("planner output must be a JSON object")
        return candidate

    def _generate_full_answer(
        self,
        planner_messages: List[Dict[str, str]],
        short_message: str,
        *,
        observations: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> str:
        """Second-phase generation: produce a complete natural-language answer without grammar."""
        answer_messages: List[Dict[str, str]] = []
        system_parts: List[str] = []
        for msg in planner_messages:
            role = str(msg.get("role") or "").strip()
            content = str(msg.get("content") or "").strip()
            if not content:
                continue
            if role == "system":
                system_parts.append(content)
            elif role == "user":
                answer_messages.append({"role": role, "content": content})
        if len(system_parts) > 2:
            elided = len(system_parts) - 2
            merged_system = "\n\n".join(
                [
                    system_parts[0][:30000],
                    f"[{elided} earlier harness feedback rounds elided — the report below lists "
                    "every value retrieved this turn]",
                    system_parts[-1][:20000],
                ]
            )
        else:
            merged_system = "\n\n".join(part[:30000] for part in system_parts)
        if observations:
            merged_system += (
                "\n\nThe turn is complete and the retrieved data is included above. Now write your "
                "COMPLETE final answer to the user as plain text — no JSON, no code blocks. Ground "
                "every claim in the retrieved records: quote the identifiers, values, and units the "
                "observations actually returned, and never introduce entities the observations do "
                "not contain. Use Markdown for readability. Write in the user's language. Be "
                "helpful, specific, and complete."
            )
        else:
            merged_system += (
                "\n\nYou decided no tools are needed for this request. Now write your COMPLETE answer "
                "to the user as plain text — no JSON, no code blocks. Use Markdown for readability. "
                "Write in the user's language. Be helpful, specific, and complete."
            )
        answer_messages = [{"role": "system", "content": merged_system}] + answer_messages
        answer_messages = self._compact_for_send(answer_messages)
        with self._config_lock:
            api_url, api_key, chat_model = self.chat_api_url, self.chat_api_key, self.chat_model
        body: Dict[str, Any] = {
            "model": chat_model,
            "messages": answer_messages,
            "max_tokens": 2048,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "text"},
        }
        headers = {"Content-Type": "application/json"}
        if self.chat_api_key:
            headers["Authorization"] = f"Bearer {self.chat_api_key}"
        try:
            response = self.session.post(
                api_url,
                headers=headers,
                json=body,
                timeout=self.timeout_seconds,
            )
        except (requests.RequestException, OSError, ValueError, TypeError) as exc:
            self.logger.warning("Copilot phase-2 answer generation failed: %s", str(exc)[:200])
            return short_message
        if not response.ok:
            self.logger.warning("Copilot phase-2 answer rejected: status=%s", response.status_code)
            return short_message
        try:
            payload = response.json()
        except (TypeError, ValueError):
            return short_message
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices or not isinstance(choices[0], dict):
            return short_message
        full_answer = _extract_chat_message_content(choices[0].get("message"))
        self.logger.info(
            "Copilot phase-2 answer: short=%d chars, full=%d chars, preview=%s",
            len(short_message), len(full_answer or ""),
            repr((full_answer or "")[:100]),
        )
        if not full_answer or len(full_answer) < len(short_message):
            return short_message
        stripped = full_answer.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                payload_obj = json.loads(stripped)
            except json.JSONDecodeError:
                payload_obj = None
            if isinstance(payload_obj, dict) and "message" in payload_obj:
                inner = str(payload_obj.get("message") or "").strip()
                self.logger.warning("Copilot phase-2 answer came back as planner JSON; keeping the planner message")
                return inner if inner and len(inner) >= len(short_message) else short_message
        return full_answer

    def _fabricated_state_gate_issue(
        self,
        *,
        message: Any,
        questions: Any,
        safe_context_payload: Mapping[str, Any],
    ) -> Optional[str]:
        """Audit a turn's message AND question chips for fabricated host state."""
        return CopilotSkillHarness.fabricated_state_issue(
            message=str(message or ""),
            questions=_questions_audit_text(questions),
            context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
            recent_action_resolutions=_recent_action_resolutions(safe_context_payload),
        )

    def _question_fabrication_gate_issue(
        self,
        *,
        questions: Any,
        planner_messages: List[Dict[str, str]],
        observations: Dict[str, Dict[str, Any]],
    ) -> Optional[str]:
        """Audit the question chips for machine values no source provided."""
        return CopilotSkillHarness.question_fabrication_issue(
            questions_text=_questions_audit_text(questions),
            allowed_text=_allowed_source_text(planner_messages, observations),
        ) or CopilotSkillHarness.vacuous_entity_choice_issue(
            questions=questions,
            observation_count=len(observations or {}),
        )

    def _numeric_claim_gate_issue(
        self,
        *,
        message: Any,
        safe_context_payload: Mapping[str, Any],
        planner_messages: List[Dict[str, str]],
        observations: Dict[str, Dict[str, Any]],
    ) -> Optional[str]:
        """Audit the final message for numbers no source supports."""
        return CopilotSkillHarness.numeric_claim_issue(
            message=str(message or ""),
            context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
            numeric_sources=(
                json.dumps(safe_context_payload, ensure_ascii=False, sort_keys=True, default=str)
                if isinstance(safe_context_payload, Mapping)
                else ""
            )
            + "\n"
            + _allowed_source_text(planner_messages, observations),
        )

    def _verify_no_fabricated_state_and_identifiers(
        self,
        planner_messages: List[Dict[str, str]],
        message: str,
        *,
        questions: Any,
        observations: Dict[str, Dict[str, Any]],
        safe_context_payload: Mapping[str, Any],
        response_schema: Dict[str, Any],
    ) -> str:
        """Final-message verification with the state gate in front of the identifier audit."""
        state_issue = self._fabricated_state_gate_issue(message=message, questions=questions, safe_context_payload=safe_context_payload)
        if state_issue:
            self.logger.warning("Copilot final message state audit: %s", state_issue[:300])
            corrected = self._correct_final_message(planner_messages, message, state_issue, response_schema)
            if corrected and not self._fabricated_state_gate_issue(
                message=corrected, questions=questions, safe_context_payload=safe_context_payload
            ):
                message = corrected
            else:
                redacted = CopilotSkillHarness.redact_unlicensed_state_sentences(
                    corrected or message,
                    context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
                    recent_action_resolutions=_recent_action_resolutions(safe_context_payload),
                )
                message = redacted.strip() or _honest_state_fallback_message(planner_messages)
        numeric_issue = self._numeric_claim_gate_issue(
            message=message,
            safe_context_payload=safe_context_payload,
            planner_messages=planner_messages,
            observations=observations,
        )
        if numeric_issue:
            self.logger.warning("Copilot final message numeric audit: %s", numeric_issue[:300])
            corrected = self._correct_final_message(planner_messages, message, numeric_issue, response_schema)
            if corrected and not self._numeric_claim_gate_issue(
                message=corrected,
                safe_context_payload=safe_context_payload,
                planner_messages=planner_messages,
                observations=observations,
            ):
                message = corrected
            else:
                redacted = message
                for pattern in (
                    CopilotSkillHarness._COUNT_CLAIM_PATTERN,
                    CopilotSkillHarness._COMPLETED_COUNT_PATTERN,
                ):
                    for match in pattern.finditer(redacted):
                        redacted = redacted.replace(match.group(0), "[unverified count removed]", 1)
                for match in CopilotSkillHarness._METRIC_CLAIM_PATTERN.finditer(redacted):
                    redacted = redacted.replace(match.group(0), "[unverified value removed]", 1)
                if not self._numeric_claim_gate_issue(
                    message=redacted,
                    safe_context_payload=safe_context_payload,
                    planner_messages=planner_messages,
                    observations=observations,
                ):
                    message = redacted
        return self._verify_no_fabricated_identifiers(
            planner_messages, message, observations, response_schema=response_schema
        )

    def _verify_no_fabricated_identifiers(
        self,
        planner_messages: List[Dict[str, str]],
        message: str,
        observations: Dict[str, Dict[str, Any]],
        *,
        response_schema: Dict[str, Any],
    ) -> str:
        """Reject-and-correct fabricated identifiers in ANY turn-final message."""
        allowed_text = _allowed_source_text(planner_messages, observations)
        issue = CopilotSkillHarness.fabricated_identifier_issue(message, allowed_text)
        if not issue:
            return message
        self.logger.warning("Copilot final message fabrication: %s", issue)
        corrected = self._correct_final_message(planner_messages, message, issue, response_schema)
        if corrected and not CopilotSkillHarness.fabricated_identifier_issue(corrected, allowed_text):
            return corrected
        redacted = message
        for token in CopilotSkillHarness.iter_fabricated_tokens(message, allowed_text):
            redacted = redacted.replace(token, "[unverified identifier removed]")
        if not CopilotSkillHarness.fabricated_identifier_issue(redacted, allowed_text):
            return redacted
        return message

    def _finalize_answer(
        self,
        planner_messages: List[Dict[str, str]],
        short_message: str,
        observations: Dict[str, Dict[str, Any]],
        *,
        response_schema: Dict[str, Any],
        safe_context_payload: Mapping[str, Any] | None = None,
    ) -> str:
        """Final-answer assembly with audit: verify grounding, then enrich, then re-verify."""
        message = self._verify_no_fabricated_identifiers(
            planner_messages, short_message, observations, response_schema=response_schema
        )
        numeric_issue = self._numeric_claim_gate_issue(
            message=message,
            safe_context_payload=safe_context_payload or {},
            planner_messages=planner_messages,
            observations=observations,
        )
        if numeric_issue:
            self.logger.warning("Copilot pure-answer numeric audit: %s", numeric_issue[:300])
            corrected = self._correct_final_message(planner_messages, message, numeric_issue, response_schema)
            if corrected and not self._numeric_claim_gate_issue(
                message=corrected,
                safe_context_payload=safe_context_payload or {},
                planner_messages=planner_messages,
                observations=observations,
            ):
                message = corrected
            else:
                redacted = message
                for pattern in (
                    CopilotSkillHarness._COUNT_CLAIM_PATTERN,
                    CopilotSkillHarness._COMPLETED_COUNT_PATTERN,
                ):
                    for match in pattern.finditer(redacted):
                        redacted = redacted.replace(match.group(0), "[unverified count removed]", 1)
                for match in CopilotSkillHarness._METRIC_CLAIM_PATTERN.finditer(redacted):
                    redacted = redacted.replace(match.group(0), "[unverified value removed]", 1)
                if not self._numeric_claim_gate_issue(
                    message=redacted,
                    safe_context_payload=safe_context_payload or {},
                    planner_messages=planner_messages,
                    observations=observations,
                ):
                    message = redacted
        state_issue = self._fabricated_state_gate_issue(
            message=message, questions=[], safe_context_payload=safe_context_payload or {}
        )
        if state_issue:
            self.logger.warning("Copilot pure-answer state audit: %s", state_issue[:300])
            corrected = self._correct_final_message(planner_messages, message, state_issue, response_schema)
            if corrected and not self._fabricated_state_gate_issue(
                message=corrected, questions=[], safe_context_payload=safe_context_payload or {}
            ):
                message = corrected
            else:
                redacted = CopilotSkillHarness.redact_unlicensed_state_sentences(
                    corrected or message,
                    context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
                    recent_action_resolutions=_recent_action_resolutions(safe_context_payload),
                )
                message = redacted.strip() or _honest_state_fallback_message(planner_messages)
        if observations:
            issue = CopilotSkillHarness.final_message_issue(message, observations)
            if issue:
                corrected = self._correct_final_message(planner_messages, message, issue, response_schema)
                if corrected and not CopilotSkillHarness.final_message_issue(corrected, observations):
                    message = corrected
                self.logger.warning("Copilot final message grounding: %s", issue)
        if len(message) >= 400:
            return message
        enriched = self._generate_full_answer(planner_messages, message, observations=observations or None)
        if enriched is message:
            return message
        if str(enriched).lstrip().startswith('{"message"') or (
            str(enriched).lstrip().startswith("```")
            and CopilotSkillHarness._fenced_block_is_double_encoded(str(enriched))
        ):
            self.logger.warning(
                "Copilot phase-2 answer double-encoded its round; keeping the planner message"
            )
            return message
        enriched_numeric_issue = self._numeric_claim_gate_issue(
            message=enriched,
            safe_context_payload=safe_context_payload or {},
            planner_messages=planner_messages,
            observations=observations,
        )
        if enriched_numeric_issue:
            self.logger.warning(
                "Copilot phase-2 answer introduced numbers no source supports; keeping the planner message (%s)",
                enriched_numeric_issue[:200],
            )
            return message
        enriched_state_issue = self._fabricated_state_gate_issue(
            message=enriched, questions=[], safe_context_payload=safe_context_payload or {}
        )
        if enriched_state_issue:
            self.logger.warning("Copilot phase-2 state audit: %s", enriched_state_issue[:300])
            return message
        if observations and CopilotSkillHarness.final_message_issue(enriched, observations):
            self.logger.warning(
                "Copilot phase-2 answer lost grounding; keeping the planner message (%d vs %d chars)",
                len(message), len(enriched),
            )
            return message
        enriched_fabrication = CopilotSkillHarness.fabricated_identifier_issue(
            enriched, _allowed_source_text(planner_messages, observations)
        )
        if enriched_fabrication:
            self.logger.warning(
                "Copilot phase-2 answer introduced an identifier no source provided; keeping the planner message"
            )
            return message
        return enriched

    def _correct_final_message(
        self,
        planner_messages: List[Dict[str, str]],
        rejected_message: str,
        issue: str,
        response_schema: Dict[str, Any],
    ) -> Optional[str]:
        """One corrective model round for a final message the grounding audit rejected."""
        messages = list(planner_messages) + [
            {"role": "assistant", "content": json.dumps(
                {"message": rejected_message, "questions": [], "operations": []}, ensure_ascii=False)},
            {
                "role": "system",
                "content": (
                    f"The audit rejected your final message: {issue}\n"
                    "Re-emit ONLY the corrected final message as the usual JSON object with empty "
                    "operations and questions. Ground it in the retrieved observations above."
                ),
            },
        ]
        try:
            raw_content, usage = self._call_model(messages, response_schema=response_schema)
            candidate = self._parse_planner_turn(raw_content)
        except (RuntimeError, ValueError) as exc:
            self.logger.warning("Copilot final-message correction round failed: %s", str(exc)[:200])
            return None
        self.logger.info(
            "Copilot final-message correction consumed ~%d tokens (excluded from the loop budget check).",
            usage_total_tokens(usage),
        )
        corrected = str(candidate.get("message") or "").strip()
        return corrected or None

    @staticmethod
    def _collect_consumed_indexes(value: Any, observation_id: str, consumed: set) -> None:
        """Record which record indexes of ``observation_id`` a write's references consume."""
        if isinstance(value, list):
            for item in value:
                CopilotAssistant._collect_consumed_indexes(item, observation_id, consumed)
        elif isinstance(value, dict):
            if value.get("$fromObservation") == observation_id:
                if value.get("all") is True:
                    consumed.add(-1)
                elif isinstance(value.get("index"), int) and value["index"] >= 0:
                    consumed.add(value["index"])
                else:
                    consumed.add(0)
            else:
                for child in value.values():
                    CopilotAssistant._collect_consumed_indexes(child, observation_id, consumed)

    @staticmethod
    def _covers_all_records(consumed: set, total: int) -> bool:
        """Full coverage = an ``all`` reference (-1) or every record index consumed."""
        return -1 in consumed or consumed == set(range(total))

    @staticmethod
    def _step_drive_prompt(
        outline: List[Dict[str, Any]],
        outline_index: int,
        observations: Dict[str, Dict[str, Any]],
        *,
        extra_note: str = "",
    ) -> str:
        """The harness's per-step driving message: progress, ledger, and the step's goal."""
        clamped_index = min(outline_index, len(outline) - 1) if outline else 0
        lines: List[str] = []
        completed = "; ".join(
            f"[{i + 1}]✓ {str(step.get('description') or '')[:60]}"
            for i, step in enumerate(outline[:clamped_index])
        )
        if completed:
            lines.append(f"COMPLETED STEPS: {completed}")
        lines.append("OBSERVATIONS AVAILABLE (consume via $fromObservation — do NOT re-call a lookup that already succeeded):")
        lines.append(_observation_ledger(observations))
        lines.append(
            f"Step {clamped_index + 1} of {len(outline)}: {str(outline[clamped_index].get('description') or '')}"
        )
        lines.append("Emit the operations for this step only." + (f"\n{extra_note}" if extra_note else ""))
        return "\n".join(lines)

    def _plan_turn_impl(
        self,
        *,
        context_type: str,
        context_payload: Dict[str, Any],
        user_id: str,
        username: str,
        content: str,
        on_event: Callable[[Dict[str, Any]], None] | None = None,
        abort: threading.Event | None = None,
        get_steering: Callable[[], List[str]] | None = None,
        get_follow_ups: Callable[[], List[str]] | None = None,
    ) -> Dict[str, Any]:
        normalized_content = str(content or "").strip()
        if not normalized_content:
            raise ValueError("content is required.")
        normalized_context = str(context_type or "").strip()
        safe_context_payload = sanitize_context_payload_budgeted(context_payload, logger=self.logger)
        workflow_key = infer_workflow_key(safe_context_payload, default="")
        host_definitions = build_cross_context_skill_definitions(
            current_context=normalized_context,
            context_payload=safe_context_payload,
            workflow_key=workflow_key,
        )
        definitions = self.skill_harness.definitions(host_definitions)
        context_row_ids: frozenset[str] | None = None
        if normalized_context == "task_list":
            row_ids = {
                str(row.get("id") or "").strip()
                for row in (
                    safe_context_payload.get("rows")
                    if isinstance(safe_context_payload.get("rows"), list)
                    else []
                )
                if isinstance(row, dict) and str(row.get("id") or "").strip()
            }
            summary = safe_context_payload.get("summary")
            if isinstance(summary, dict) and isinstance(summary.get("currentTask"), dict):
                current_id = str(summary["currentTask"].get("id") or "").strip()
                if current_id:
                    row_ids.add(current_id)
            context_row_ids = frozenset(row_ids)
        protocol = self.skill_harness.render_protocol_prompt(definitions, read_disclosure=self.read_disclosure)
        response_schema = self.skill_harness.planner_output_schema_simple(definitions)
        guidance_section_ids = select_planner_guidance_ids(
            context_type=normalized_context,
            copilot_conversation=(
                safe_context_payload.get("copilot_conversation")
                if isinstance(safe_context_payload.get("copilot_conversation"), dict)
                else None
            ),
        )
        system_prompt = build_planner_system_prompt(protocol, guidance_section_ids)
        context_json = json.dumps(safe_context_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        active_goal = (
            safe_context_payload.get("active_goal")
            if isinstance(safe_context_payload.get("active_goal"), dict)
            else None
        )
        active_goal_line = ""
        goal_text = str((active_goal or {}).get("goal_text") or "").strip()
        if goal_text:
            goal_state = str((active_goal or {}).get("state") or "").strip()
            active_goal_line = (
                f"ACTIVE GOAL: {goal_text}"
                + (f" [state: {goal_state}]" if goal_state else "")
                + "\n"
            )
        context_block = (
            active_goal_line
            + f"context_type: {normalized_context}\n"
            + (f"workflow: {workflow_key}\n" if workflow_key else "")
            + (
                "workflow_input_contract: "
                + json.dumps(WORKFLOW_INPUT_CONTRACT[workflow_key], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                + "\n"
                if workflow_key and workflow_key in WORKFLOW_INPUT_CONTRACT
                else ""
            )
            + f"context_payload: {context_json}"
        )
        planner_messages: List[Dict[str, str]] = [
            {"role": "system", "content": f"{system_prompt}\n\n{context_block}"},
            {"role": "user", "content": f"{username or user_id}: {normalized_content}"},
        ]
        observations: Dict[str, Dict[str, Any]] = {}
        trace = PlannerTrace(on_step=on_event)
        last_issues: List[str] = []
        rejected_audits: set[tuple[str, ...]] = set()
        last_rejected_signature: tuple[str, ...] | None = None
        convergence_aid_used = False
        pending_held_writes: List[Any] = []
        pending_held_for_choice: set[str] = set()
        candidate_choice_holds = 0
        max_candidate_holds = self.MAX_CANDIDATE_HOLDS
        held_writes_reconsidered = False
        unresolved_candidates_reconsidered = False
        state_gate_used = False
        grounding_reject_streak = 0
        skill_failures: Dict[str, int] = {}
        unreachable_skills: set[str] = set()
        message: str = ""
        questions: List[Dict[str, Any]] = []
        outline: List[Dict[str, Any]] = []
        outline_index = 0
        all_step_actions: List[Dict[str, Any]] = []
        plan_id = uuid.uuid4().hex

        malformed_attempts = 0
        transport_attempts = 0
        turn_started_monotonic = time.monotonic()
        turn_deadline = turn_started_monotonic + self.MAX_TURN_SECONDS
        round_budget = self.max_planner_rounds
        round_index = -1
        total_turn_tokens = 0
        while True:
            round_index += 1
            if round_index >= round_budget:
                last_issues = [f"turn exhausted its {round_budget}-round budget"]
                break
            if abort is not None and abort.is_set():
                last_issues = ["aborted by user"]
                break
            if get_follow_ups is not None and round_index > 0:
                for queued_text in get_follow_ups():
                    queued = str(queued_text or "").strip()
                    if not queued:
                        continue
                    planner_messages.append({"role": "user", "content": f"{username or user_id} (follow-up): {queued}"})
                    trace.record(round_index, "user_follow_up", text=queued[:160])
                    self.logger.info("Copilot follow-up revived the loop at round %d.", round_index)
            if get_steering is not None and round_index > 0:
                for steered_text in get_steering():
                    steered = str(steered_text or "").strip()
                    if not steered:
                        continue
                    planner_messages.append({"role": "user", "content": f"{username or user_id} (interjects): {steered}"})
                    trace.record(round_index, "user_steered", text=steered[:160])
                    self.logger.info("Copilot steering injected at round %d.", round_index)
            if time.monotonic() > turn_deadline:
                last_issues = [f"turn exceeded its {self.MAX_TURN_SECONDS}s wall-clock budget"]
                trace.record(round_index, TRACE_NO_CONVERGENCE, reason=last_issues[0])
                self.logger.warning("Copilot turn hit the wall-clock deadline.")
                break
            try:
                raw_content, usage = self._call_model(planner_messages, response_schema=response_schema)
            except requests.RequestException as exc:
                transport_attempts += 1
                self.logger.warning(
                    "Copilot model transport failure (attempt %d): %s", transport_attempts, str(exc)[:200]
                )
                trace.record(round_index, TRACE_MALFORMED_OUTPUT, attempt=transport_attempts, error=f"transport: {type(exc).__name__}")
                last_issues = [f"model transport failure: {exc}"]
                if transport_attempts > 2:
                    break
                time.sleep(0.5 * transport_attempts)
                continue
            except (RuntimeError, ValueError) as exc:
                if "planner aborted" in str(exc) or "deadline" in str(exc).lower():
                    last_issues = [str(exc)]
                    trace.record(round_index, TRACE_NO_CONVERGENCE, reason=str(exc)[:120])
                    self.logger.warning("Copilot turn terminated early: %s", str(exc)[:120])
                    break
                if isinstance(exc, ValueError):
                    last_issues = [str(exc)]
                    trace.record(round_index, TRACE_MALFORMED_OUTPUT, attempt=malformed_attempts, error=str(exc)[:200])
                    self.logger.error("Copilot context budget exceeded: %s", str(exc)[:300])
                    break
                if "empty structured response" in str(exc) or "truncated by token limit" in str(exc):
                    truncated_by_limit = "truncated by token limit" in str(exc)
                    malformed_attempts += 1
                    self.logger.warning(
                        "Copilot model returned %s output (attempt %d)",
                        "token-limit-truncated" if truncated_by_limit else "empty",
                        malformed_attempts,
                    )
                    trace.record(
                        round_index,
                        TRACE_MALFORMED_OUTPUT,
                        attempt=malformed_attempts,
                        error="token-limit-truncated" if truncated_by_limit else "empty response",
                    )
                    last_issues = [
                        "model output hit the token limit" if truncated_by_limit else "model returned empty output"
                    ]
                    if malformed_attempts > self.max_malformed_retries:
                        break
                    retry_instruction = (
                        "Your previous response hit the output token limit and was cut off. "
                        "Re-emit the COMPLETE JSON object with a SHORTER message: never retype "
                        "sequences, SMILES, or other long values — reference them via "
                        '{\"$fromObservation\": \"<id>\", \"field\": \"<field>\", \"index\": <n>} in '
                        "operations and summarize them in one line in the message."
                        if truncated_by_limit else
                        "Your previous response was empty. Output a valid JSON object."
                    )
                    planner_messages.extend(
                        [
                            {"role": "system", "content": retry_instruction},
                        ]
                    )
                    continue
                raise
            total_turn_tokens += usage_total_tokens(usage)
            trace.record(
                round_index,
                TRACE_MODEL_REQUEST,
                messages_chars=sum(len(str(msg.get("content") or "")) for msg in planner_messages),
                usage=compact_usage(usage),
                turn_tokens_so_far=total_turn_tokens,
            )
            if total_turn_tokens > MAX_TURN_TOTAL_TOKENS:
                last_issues = [
                    f"turn exceeded its {MAX_TURN_TOTAL_TOKENS}-token aggregate budget"
                    f" (used ~{total_turn_tokens})"
                ]
                trace.record(round_index, TRACE_NO_CONVERGENCE, reason=last_issues[0])
                self.logger.warning(
                    "Copilot turn hit the aggregate token budget (~%d tokens).", total_turn_tokens
                )
                break
            try:
                candidate = self._parse_planner_turn(raw_content)
            except ValueError as exc:
                malformed_attempts += 1
                self.logger.warning(
                    "Copilot model returned unparseable planner JSON (attempt %d): %s | raw_output[:500]=%s",
                    malformed_attempts,
                    str(exc),
                    repr(str(raw_content or "")[:500]),
                )
                trace.record(round_index, TRACE_MALFORMED_OUTPUT, attempt=malformed_attempts, error=str(exc))
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {
                            "role": "system",
                            "content": (
                                "Your previous response was not valid JSON for the required schema (it was "
                                "truncated or malformed). Re-emit ONLY the complete JSON object — no prose, no "
                                "code fences. Keep it CONCISE: reference every retrieved sequence, SMILES, or long "
                                "value with {\"$fromObservation\": \"<id>\", \"field\": \"<field>\", \"index\": <n>} "
                                "and never paste long values into the output."
                            ),
                        },
                    ]
                )
                last_issues = [f"planner output was not valid JSON: {exc}"]
                if malformed_attempts > self.max_malformed_retries:
                    self.logger.error("Copilot exceeded malformed-JSON retry budget (%d).", self.max_malformed_retries)
                    break
                continue

            audit = self.skill_harness.audit_plan(
                candidate,
                definitions,
                observations=observations,
                context_type=normalized_context,
                active_outline=outline if outline else None,
                context_row_ids=context_row_ids,
                unreachable_skills=frozenset(unreachable_skills),
            )
            message = str(candidate.get("message") or "").strip()
            audit_issues = list(audit.issues)
            if audit_issues:
                grounding_only = bool(audit_issues) and all(
                    str(issue).startswith("the answer does not reference") for issue in audit_issues
                )
                if grounding_only and grounding_reject_streak >= 1:
                    footer = CopilotAssistant._retrieved_records_footer(observations)
                    final_message = message if message else "…"
                    if footer:
                        final_message = f"{final_message}\n\n{footer}"
                    trace.record(
                        round_index, TRACE_TERMINAL,
                        state="complete", synthesized="grounding_footer", operations=[],
                        message_chars=len(final_message),
                    )
                    self.logger.info(trace.summary())
                    return {
                        "content": final_message,
                        "actions": [],
                        "state": "complete",
                        "questions": [],
                        "plan_id": plan_id,
                        "trace": trace.steps(),
                        "observations": _full_observation_records(observations),
                    }
                grounding_reject_streak = grounding_reject_streak + 1 if grounding_only else 0
                last_issues = audit_issues
                audit_signature = tuple(audit_issues)
                if audit_signature == last_rejected_signature:
                    if convergence_aid_used:
                        self.logger.warning("Copilot planner repeated a rejected plan: %s", "; ".join(audit_issues))
                        break
                    convergence_aid_used = True
                    trace.record(round_index, TRACE_AUDIT_REJECTED, issues=audit_issues)
                    self.logger.warning(
                        "Copilot round %d rejected (repeat, aid armed): %s",
                        round_index, "; ".join(audit_issues)[:400],
                    )
                    planner_messages.extend(
                        [
                            {"role": "assistant", "content": str(raw_content or "")[:2000]},
                            {
                                "role": "system",
                                "content": (
                                    "You repeated the same rejected output. Do NOT retry that structure. "
                                    "Emit the SIMPLEST legal round now: a plain message with NO operations, "
                                    "NO questions, and NO goal_steps — tell the user in your own words what "
                                    "you found so far, what you would do next, and what you need from them. "
                                    "A message-only round is always valid."
                                ),
                            },
                        ]
                    )
                    continue
                last_rejected_signature = audit_signature
                rejected_audits.add(audit_signature)
                trace.record(round_index, TRACE_AUDIT_REJECTED, issues=audit_issues)
                self.logger.warning(
                    "Copilot round %d rejected (ops=%s): %s",
                    round_index,
                    ",".join(
                        f"{op.get('id')}:{op.get('skill')}"
                        for op in (candidate.get("operations") or [])
                        if isinstance(op, dict)
                    )[:300],
                    "; ".join(audit_issues)[:400],
                )
                simplify_note = (
                    "\n\nYour outputs have been rejected several times this turn. Emit the SIMPLEST "
                    "legal round now: either ONE read operation (correct id / skill / arguments / "
                    "empty depends_on) and nothing else, or a plain message with NO operations and "
                    "NO questions that tells the user what you will do and what you need from them."
                ) if len(rejected_audits) >= 2 else ""
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {
                            "role": "system",
                            "content": (
                                "Your previous output was rejected. Fix these issues and try again:\n"
                                + "\n".join(f"- {issue}" for issue in audit_issues)
                                + simplify_note
                            ),
                        },
                    ]
                )
                continue

            last_rejected_signature = None
            grounding_reject_streak = 0

            if audit.state != "complete" and message and audit.operations:
                trace.record(round_index, TRACE_PROGRESS_NOTE, note=message[:200])

            questions = list(audit.candidate.get("questions") or [])

            if audit.state == "outline" and audit.goal_steps:
                outline = list(audit.goal_steps)
                outline_index = 0
                round_budget = max(
                    round_budget,
                    len(outline) * 2 + 4 + self.max_malformed_retries,
                )
                turn_deadline = min(
                    turn_deadline + (90 * len(outline)),
                    turn_started_monotonic + 1800,
                )
                trace.record(
                    round_index, TRACE_OUTLINE,
                    steps=[str(s.get("description") or "")[:120] for s in outline],
                )
                outline_held_writes = [item for item in audit.operations if not item.definition.read_only]
                if outline_held_writes:
                    pending_held_writes.extend(outline_held_writes)
                held_note = (
                    "\n\nNote: the operations you emitted together with the outline were NOT "
                    "executed. The harness drives the outline step by step — emit the FIRST "
                    "step's operations now."
                    if audit.operations else ""
                )
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": raw_content},
                        {
                            "role": "system",
                            "content": self._step_drive_prompt(outline, outline_index, observations) + held_note,
                        },
                    ]
                )
                continue

            if questions and audit.state == "needs_input" and outline:
                held_blocks_questions = not all(
                    op.operation_id in pending_held_for_choice for op in pending_held_writes
                )
                if pending_held_writes and held_blocks_questions and not held_writes_reconsidered:
                    held_writes_reconsidered = True
                    trace.record(round_index, TRACE_AUDIT_REJECTED, issues=["held confirmation operations unresolved at needs_input"])
                    planner_messages.extend(
                        [
                            {"role": "assistant", "content": str(raw_content or "")[:2000]},
                            {
                                "role": "system",
                                "content": _held_writes_reconsideration_prompt(pending_held_writes),
                            },
                        ]
                    )
                    continue
                state_issue = (
                    self._fabricated_state_gate_issue(
                        message=message, questions=questions, safe_context_payload=safe_context_payload
                    )
                    or self._question_fabrication_gate_issue(
                        questions=questions, planner_messages=planner_messages, observations=observations
                    )
                )
                if state_issue and not state_gate_used:
                    state_gate_used = True
                    trace.record(round_index, TRACE_AUDIT_REJECTED, issues=[state_issue])
                    planner_messages.extend(
                        [
                            {"role": "assistant", "content": str(raw_content or "")[:2000]},
                            {"role": "system", "content": _state_claim_correction_prompt(state_issue)},
                        ]
                    )
                    continue
                if state_issue:
                    self.logger.warning("Copilot needs_input state audit (unresolved): %s", state_issue[:300])
                    questions = []
                    corrected = self._correct_final_message(planner_messages, message, state_issue, response_schema)
                    if corrected and not self._fabricated_state_gate_issue(
                        message=corrected, questions=questions, safe_context_payload=safe_context_payload
                    ):
                        message = corrected
                    else:
                        redacted = CopilotSkillHarness.redact_unlicensed_state_sentences(
                            corrected or message,
                            context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
                            recent_action_resolutions=_recent_action_resolutions(safe_context_payload),
                        )
                        message = redacted.strip() or _honest_state_fallback_message(planner_messages)
                verified_message = self._verify_no_fabricated_identifiers(
                    planner_messages, message, observations, response_schema=response_schema,
                )
                trace.record(
                    round_index,
                    TRACE_TERMINAL,
                    state="needs_input",
                    operations=compact_operations(audit.operations),
                    message_chars=len(verified_message),
                )
                self.logger.info(trace.summary())
                return {
                    "content": verified_message,
                    "actions": list(all_step_actions),
                    "state": "needs_input",
                    "outline": outline,
                    "questions": list(questions),
                    "plan_id": plan_id,
                    "trace": trace.steps(),
                    "observations": _full_observation_records(observations),
                }

            read_operations = [item for item in audit.operations if item.definition.read_only]
            if read_operations:
                try:
                    round_observations = self.skill_harness.execute_operations(
                        read_operations, abort=abort, deadline=turn_deadline, caller=user_id
                    )
                except RuntimeError as exc:
                    self.logger.warning(
                        "Copilot read execution stopped early (%s); surfacing as error observations",
                        exc,
                    )
                    round_observations = {
                        operation.operation_id: {
                            "skill": operation.skill,
                            "items": [
                                {
                                    "index": operation.index,
                                    "arguments": CopilotSkillHarness._json_safe(operation.arguments),
                                    "metadata": {},
                                    "ok": False,
                                    "result": None,
                                    "error": f"read execution stopped early ({exc})",
                                }
                            ],
                            "values": [],
                            "errors": [
                                {
                                    "index": operation.index,
                                    "error": f"read execution stopped early ({exc})",
                                }
                            ],
                            "ok": False,
                            "count": 1,
                            "successCount": 0,
                        }
                        for operation in read_operations
                    }
                except Exception as exc:
                    self.logger.exception("Copilot read execution failed; surfacing as error observations")
                    round_observations = {
                        operation.operation_id: {
                            "skill": operation.skill,
                            "items": [
                                {
                                    "index": operation.index,
                                    "arguments": CopilotSkillHarness._json_safe(operation.arguments),
                                    "metadata": {},
                                    "ok": False,
                                    "result": None,
                                    "error": f"internal error while executing {operation.skill}: {exc}",
                                }
                            ],
                            "values": [],
                            "errors": [
                                {
                                    "index": operation.index,
                                    "error": f"internal error while executing {operation.skill}: {exc}",
                                }
                            ],
                            "ok": False,
                            "count": 1,
                            "successCount": 0,
                        }
                        for operation in read_operations
                    }
                observations.update(round_observations)
                held_writes = [item for item in audit.operations if not item.definition.read_only]
                materialized_writes: List[Any] = []
                still_held_writes: List[Any] = []
                materialize_failures: List[str] = []
                consumed_indexes: Dict[str, set] = {}
                for held_op in held_writes:
                    if not held_op.pending_refs:
                        continue
                    for ref in held_op.pending_refs:
                        consumed = consumed_indexes.setdefault(ref, set())
                        self._collect_consumed_indexes(held_op.arguments, ref, consumed)
                unchosen_notes: List[str] = []
                unchosen_op_ids: set[str] = set()

                def _record_count(observation_id: str) -> int:
                    observation = observations.get(observation_id)
                    if not isinstance(observation, dict):
                        return 0
                    return len(CopilotSkillHarness._observation_records(observation))

                turn_user_text = _turn_user_text(planner_messages)

                def _ref_user_named(ref: str) -> bool:
                    consumed_idx = consumed_indexes.get(ref, set())
                    if not consumed_idx:
                        return False
                    observation = observations.get(ref)
                    records = (
                        CopilotSkillHarness._observation_records(observation)
                        if isinstance(observation, dict)
                        else []
                    )
                    for idx in consumed_idx:
                        if not (0 <= idx < len(records)) or not CopilotSkillHarness.record_named_by_user(
                            records[idx], turn_user_text
                        ):
                            return False
                    return True

                for held_op in held_writes:
                    if not held_op.pending_refs:
                        still_held_writes.append(held_op)
                        continue
                    unchosen = [
                        ref
                        for ref in held_op.pending_refs
                        if (total := _record_count(ref)) > 1
                        and not CopilotAssistant._covers_all_records(consumed_indexes.get(ref, set()), total)
                        and not _ref_user_named(ref)
                    ]
                    if unchosen and candidate_choice_holds >= max_candidate_holds:
                        synth = self.skill_harness.synthesize_candidate_choice_question(
                            [held_op], observations
                        )
                        if synth:
                            question, _ref = synth
                            return self._synthesized_choice_terminal(
                                trace, round_index, question, plan_id, observations
                            )
                    if unchosen:
                        still_held_writes.append(held_op)
                        unchosen_op_ids.add(held_op.operation_id)
                        for ref in unchosen:
                            total = _record_count(ref)
                            unchosen_notes.append(
                                f"{held_op.operation_id} [{held_op.skill}] consumes one record of "
                                f"{ref}, which returned {total} records — the user has not chosen "
                                "one. Either ask a choice question listing the candidates and apply "
                                "only the entry the user picks, fan out one operation per record if "
                                "ALL are intended, or, when the user already chose this entry "
                                "earlier in the conversation, re-emit the operation with the "
                                "concrete value pasted directly instead of $fromObservation."
                            )
                        continue
                    materialized_args, error = self.skill_harness.materialize_pending(
                        held_op,
                        observations,
                        context_row_ids=list(context_row_ids) if context_row_ids is not None else None,
                    )
                    if error is None:
                        materialized_writes.append(
                            dataclass_replace(held_op, arguments=materialized_args, pending_refs=())
                        )
                    else:
                        still_held_writes.append(held_op)
                        materialize_failures.append(f"{held_op.operation_id} [{held_op.skill}]: {error}")
                if materialized_writes:
                    materialized_actions = self.skill_harness.build_confirmation_actions(
                        materialized_writes,
                        plan_id=plan_id,
                        context_type=normalized_context,
                        workflow_key=workflow_key,
                    )
                    all_step_actions.extend(materialized_actions)
                    trace.record(
                        round_index,
                        TRACE_WRITES_MATERIALIZED,
                        materialized=len(materialized_actions),
                        operations=compact_operations(materialized_writes),
                    )
                materialized_note = (
                    "Your CONFIRMATION operations that consumed this round's reads were "
                    "MATERIALIZED from the observations and are already pending user "
                    "confirmation: "
                    + ", ".join(sorted({op.skill for op in materialized_writes}))
                    + ". Do NOT re-emit them — continue with the remaining work.\n"
                ) if materialized_writes else ""
                if still_held_writes:
                    pending_held_writes.extend(still_held_writes)
                    pending_held_for_choice.update(unchosen_op_ids)
                    if unchosen_op_ids:
                        candidate_choice_holds += 1
                    held_note = (
                        "Your CONFIRMATION operations from this round were HELD (not executed): "
                        + ", ".join(sorted({op.skill for op in still_held_writes}))
                        + ". Re-emit them now under NEW operation ids, informed by the observations "
                        "below — they did not run and nothing has been applied.\n"
                    )
                    if unchosen_notes:
                        held_note += (
                            "CANDIDATE CHOICE — do not pick silently for the user:\n- "
                            + "\n- ".join(unchosen_notes)
                            + "\n"
                        )
                    if materialize_failures:
                        held_note += (
                            "Some of them could not be auto-applied from this round's reads:\n- "
                            + "\n- ".join(materialize_failures)
                            + "\nFix the cause (the referenced read failed or produced no usable "
                            "value) or plan a different path.\n"
                        )
                else:
                    held_note = ""
                for obs in round_observations.values():
                    if not isinstance(obs, dict):
                        continue
                    skill = str(obs.get("skill") or "").strip() or "unknown"
                    if obs.get("ok"):
                        skill_failures.pop(skill, None)
                    else:
                        skill_failures[skill] = skill_failures.get(skill, 0) + 1
                        error_rows = obs.get("errors") if isinstance(obs.get("errors"), list) else []
                        error_messages = [
                            str(err.get("error") or "").strip()
                            for err in error_rows
                            if isinstance(err, dict) and err.get("error")
                        ]
                        never_ran = any(
                            message.startswith("required observation failed")
                            or message.startswith("materialize failed")
                            for message in error_messages
                        )
                        if (
                            not never_ran
                            and _failure_kind(error_messages) != "rejected"
                            and skill_failures.get(skill, 0) >= 2
                        ):
                            unreachable_skills.add(skill)
                trace.record(
                    round_index,
                    TRACE_SKILL_OBSERVATIONS,
                    observations=compact_observations(round_observations),
                )
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": raw_content},
                        {
                            "role": "system",
                            "content": (
                                CopilotAssistant._execution_classification(
                                    round_observations, skill_failures=skill_failures
                                )
                                + "\n\n"
                                + "OBSERVATION LEDGER (everything retrieved this turn; consume via "
                                "$fromObservation — a repeat call of a succeeded lookup is rejected):\n"
                                + _observation_ledger(observations)
                                + "\n\n"
                                + "CORRECTION RULES:\n"
                                "- NO_MATCH means the source answered authoritatively that nothing "
                                "matches: re-emit a read with corrected arguments (a NEW operation "
                                "id) or tell the user plainly that nothing was found.\n"
                                "- FAILED splits by cause (see the EXECUTION REPORT): REJECTED "
                                "(HTTP 4xx) means the source refused the request as invalid — fix "
                                "the arguments per the skill's description and retry under a NEW "
                                "operation id, and never describe the source as unavailable; "
                                "UNREACHABLE (transport / HTTP 5xx) means the source could not be "
                                "reached — retry under a NEW operation id or tell the user the "
                                "source is unavailable. Never report failed lookups as 'no data "
                                "exists'.\n"
                                "- Never reuse an operation id that already produced an observation.\n"
                                "- Verify that the results match what the user asked for before "
                                "proceeding (organism, entity, units).\n\n"
                                + held_note
                                + materialized_note
                                + (
                                    "Your questions from this round were HELD while these reads ran: "
                                    "if they are still needed, re-emit them ALONE now (questions "
                                    "only, no operations) — ideally informed by the observations "
                                    "above.\n"
                                    if questions else ""
                                )
                                + (
                                    self._step_drive_prompt(
                                        outline, outline_index, observations,
                                        extra_note=(
                                            "If this step is done, emit no operations."
                                        ),
                                    )
                                    + "\n\n"
                                    if outline else
                                    "Data retrieved. Now emit the action operations the task requires, "
                                    "or answer the question if it is a lookup.\n\n"
                                )
                                + CopilotAssistant._summarize_observations(round_observations)
                            ),
                        },
                    ]
                )
                if (
                    not outline
                    and materialized_writes
                    and not still_held_writes
                    and not questions
                    and not pending_held_writes
                ):
                    verified_message = self._verify_no_fabricated_state_and_identifiers(
                        planner_messages,
                        message,
                        questions=questions,
                        observations=observations,
                        safe_context_payload=safe_context_payload,
                        response_schema=response_schema,
                    )
                    trace.record(
                        round_index,
                        TRACE_TERMINAL,
                        state="await_confirmation",
                        operations=compact_operations(audit.operations),
                        message_chars=len(verified_message),
                    )
                    self.logger.info(trace.summary())
                    return {
                        "content": _confirmation_footer(verified_message),
                        "actions": list(all_step_actions),
                        "state": "await_confirmation",
                        "outline": outline,
                        "questions": [],
                        "plan_id": plan_id,
                        "trace": trace.steps(),
                        "observations": _full_observation_records(observations),
                    }
                continue

            if outline and outline_index < len(outline):
                step_operation_count = len(audit.operations)
                step_write_ops = [op for op in audit.operations if not op.definition.read_only]
                silent_issues = (
                    self.skill_harness.silent_candidate_issues(
                        step_write_ops, observations, allowed_text=_turn_user_text(planner_messages)
                    )
                    if step_write_ops and candidate_choice_holds < max_candidate_holds else {}
                )
                if silent_issues:
                    held_ops = [op for op in step_write_ops if op.operation_id in silent_issues]
                    pending_held_writes.extend(held_ops)
                    pending_held_for_choice.update(op.operation_id for op in held_ops)
                    candidate_choice_holds += 1
                    if candidate_choice_holds >= 2:
                        synth = self.skill_harness.synthesize_candidate_choice_question(held_ops, observations)
                        if synth:
                            question, _ref = synth
                            return self._synthesized_choice_terminal(
                                trace, round_index, question, plan_id, observations
                            )
                    trace.record(
                        round_index, TRACE_AUDIT_REJECTED,
                        issues=[f"silent candidate pick: {op.operation_id}" for op in held_ops],
                    )
                    planner_messages.extend(
                        [
                            {"role": "assistant", "content": str(raw_content or "")[:2000]},
                            {
                                "role": "system",
                                "content": (
                                    "CANDIDATE CHOICE — do not pick silently for the user:\n- "
                                    + "\n- ".join(silent_issues[op.operation_id] for op in held_ops)
                                    + "\n\n"
                                    + self._step_drive_prompt(outline, outline_index, observations)
                                ),
                            },
                        ]
                    )
                    continue
                if audit.operations:
                    step_actions = self.skill_harness.build_confirmation_actions(
                        step_write_ops,
                        plan_id=plan_id,
                        context_type=normalized_context,
                        workflow_key=workflow_key,
                    )
                    all_step_actions.extend(step_actions)
                    if step_actions:
                        pending_held_writes.clear()
                        pending_held_for_choice.clear()
                trace.record(
                    round_index, TRACE_STEP_DONE,
                    step=outline_index + 1, total=len(outline),
                    description=str(outline[outline_index].get("description") or "")[:120],
                    operations=step_operation_count,
                )
                outline_index += 1
                if outline_index < len(outline):
                    step_note = (
                        "Note: the previous step concluded without operations. If it required "
                        "any, emit them now as part of this step."
                        if step_operation_count == 0 else ""
                    )
                    planner_messages.extend(
                        [
                            {"role": "assistant", "content": raw_content},
                            {
                                "role": "system",
                                "content": self._step_drive_prompt(
                                    outline, outline_index, observations,
                                    extra_note=step_note,
                                ),
                            },
                        ]
                    )
                    continue
                else:
                    outline_declares_action = any(
                        re.search(
                            r"创建|提交|设置|打开|复制|改|运行|create|submit|apply|open|copy|rename|run\b",
                            str(step.get("description") or ""),
                            re.IGNORECASE,
                        )
                        for step in outline
                    )
                    if (
                        outline_declares_action
                        and not pending_held_writes
                        and not questions
                        and not all_step_actions
                        and not unresolved_candidates_reconsidered
                    ):
                        unresolved = [
                            obs_id for obs_id, obs in observations.items()
                            if isinstance(obs, dict)
                            and obs.get("ok")
                            and len(CopilotSkillHarness._observation_records(obs)) > 1
                        ]
                        if unresolved:
                            unresolved_candidates_reconsidered = True
                            trace.record(
                                round_index, TRACE_AUDIT_REJECTED,
                                issues=[f"retrieved candidates unresolved at completion: {', '.join(sorted(unresolved))}"],
                            )
                            planner_messages.extend(
                                [
                                    {"role": "assistant", "content": str(raw_content or "")[:2000]},
                                    {
                                        "role": "system",
                                        "content": (
                                            "You are ending the plan, but these lookups returned "
                                            "several candidates each: "
                                            + ", ".join(sorted(unresolved))
                                            + " — and you neither asked the user to choose nor "
                                            "surfaced an operation consuming one. The goal is NOT "
                                            "complete while a candidate the plan depends on is "
                                            "unresolved. Either emit the choice question listing "
                                            "the candidates (identity dimensions stated), or emit "
                                            "the confirmation operation for the entry the user "
                                            "already picked. Do not narrate completion."
                                        ),
                                    },
                                ]
                            )
                            continue
                    if pending_held_writes and not held_writes_reconsidered:
                        held_writes_reconsidered = True
                        trace.record(round_index, TRACE_AUDIT_REJECTED, issues=["held confirmation operations unresolved at outline completion"])
                        planner_messages.extend(
                            [
                                {"role": "assistant", "content": str(raw_content or "")[:2000]},
                                {
                                    "role": "system",
                                    "content": (
                                        "You are ending the outline plan, but these confirmation "
                                        "operations you declared earlier were HELD and never applied: "
                                        + ", ".join(sorted({op.skill for op in pending_held_writes}))
                                        + ". Either re-emit them now (the user will confirm them), or "
                                        "reply with a plain message that states clearly these steps "
                                        "were NOT applied and what the user should do. Do not end "
                                        "silently as if the work were done."
                                    ),
                                },
                            ]
                        )
                        continue
                    final_outline_message = message
                    if not all_step_actions:
                        final_outline_message = self._finalize_answer(
                            planner_messages, message, observations, response_schema=response_schema,
                        )
                    else:
                        final_outline_message = self._verify_no_fabricated_state_and_identifiers(
                            planner_messages,
                            message,
                            questions=[],
                            observations=observations,
                            safe_context_payload=safe_context_payload,
                            response_schema=response_schema,
                        )
                    trace.record(
                        round_index, TRACE_TERMINAL,
                        state="await_confirmation" if all_step_actions else "complete",
                        operations=compact_operations(audit.operations),
                        message_chars=len(final_outline_message),
                    )
                    self.logger.info(trace.summary())
                    return {
                        "content": (
                            _confirmation_footer(final_outline_message)
                            if all_step_actions
                            else final_outline_message
                        ),
                        "actions": all_step_actions,
                        "state": "await_confirmation" if all_step_actions else "complete",
                        "questions": [],
                        "plan_id": plan_id,
                        "trace": trace.steps(),
                        "observations": _full_observation_records(observations),
                    }

            round_write_ops = [op for op in audit.operations if not op.definition.read_only]
            silent_issues = (
                self.skill_harness.silent_candidate_issues(
                    round_write_ops, observations, allowed_text=_turn_user_text(planner_messages)
                )
                if round_write_ops and candidate_choice_holds < max_candidate_holds else {}
            )
            if silent_issues:
                held_ops = [op for op in round_write_ops if op.operation_id in silent_issues]
                pending_held_writes.extend(held_ops)
                pending_held_for_choice.update(op.operation_id for op in held_ops)
                candidate_choice_holds += 1
                if candidate_choice_holds >= 2:
                    synth = self.skill_harness.synthesize_candidate_choice_question(held_ops, observations)
                    if synth:
                        question, _ref = synth
                        return self._synthesized_choice_terminal(
                            trace, round_index, question, plan_id, observations
                        )
                trace.record(
                    round_index, TRACE_AUDIT_REJECTED,
                    issues=[f"silent candidate pick: {op.operation_id}" for op in held_ops],
                )
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {
                            "role": "system",
                            "content": (
                                "CANDIDATE CHOICE — do not pick silently for the user:\n- "
                                + "\n- ".join(silent_issues[op.operation_id] for op in held_ops)
                                + "\nEither ask a choice question listing the candidates and apply "
                                "only the entry the user picks, fan out one operation per record if "
                                "ALL are intended, or reply with a message naming the candidates so "
                                "the user can decide. Do not re-emit the same single-entry operation."
                            ),
                        },
                    ]
                )
                continue
            actions = self.skill_harness.build_confirmation_actions(
                audit.operations,
                plan_id=plan_id,
                context_type=normalized_context,
                workflow_key=workflow_key,
            )
            if all_step_actions:
                actions = list(all_step_actions) + [a for a in actions if a not in all_step_actions]
            if actions:
                pending_held_writes.clear()
                pending_held_for_choice.clear()
                if getattr(audit, "held_questions", ()):
                    self.logger.info(
                        "Copilot held %d question(s) alongside confirmation actions; they resurface via the post-confirmation continuation",
                        len(audit.held_questions),
                    )

            if (
                audit.state == "complete"
                and not actions
                and pending_held_writes
                and not held_writes_reconsidered
            ):
                held_writes_reconsidered = True
                trace.record(round_index, TRACE_AUDIT_REJECTED, issues=["held confirmation operations unresolved at completion"])
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {
                            "role": "system",
                            "content": (
                                "You are ending the turn, but these confirmation operations you "
                                "declared earlier were HELD and never applied: "
                                + ", ".join(sorted({op.skill for op in pending_held_writes}))
                                + ". Either re-emit them now (the user will confirm them), or reply "
                                "with a plain message that states clearly these steps were NOT "
                                "applied and what the user should do. Do not end silently as if "
                                "the work were done."
                            ),
                        },
                    ]
                )
                continue

            if (
                audit.state == "needs_input"
                and pending_held_writes
                and not all(op.operation_id in pending_held_for_choice for op in pending_held_writes)
                and not held_writes_reconsidered
            ):
                held_writes_reconsidered = True
                trace.record(round_index, TRACE_AUDIT_REJECTED, issues=["held confirmation operations unresolved at needs_input"])
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {
                            "role": "system",
                            "content": _held_writes_reconsideration_prompt(pending_held_writes),
                        },
                    ]
                )
                continue

            generic_state_issue = (
                self._fabricated_state_gate_issue(
                    message=message, questions=questions, safe_context_payload=safe_context_payload
                )
                or self._question_fabrication_gate_issue(
                    questions=questions, planner_messages=planner_messages, observations=observations
                )
            )
            if generic_state_issue and questions and not state_gate_used:
                state_gate_used = True
                trace.record(round_index, TRACE_AUDIT_REJECTED, issues=[generic_state_issue])
                planner_messages.extend(
                    [
                        {"role": "assistant", "content": str(raw_content or "")[:2000]},
                        {"role": "system", "content": _state_claim_correction_prompt(generic_state_issue)},
                    ]
                )
                continue
            if generic_state_issue and questions:
                self.logger.warning("Copilot terminal state audit (unresolved): %s", generic_state_issue[:300])
                questions = []
                corrected = self._correct_final_message(planner_messages, message, generic_state_issue, response_schema)
                if corrected and not self._fabricated_state_gate_issue(
                    message=corrected, questions=[], safe_context_payload=safe_context_payload
                ):
                    message = corrected
                else:
                    redacted = CopilotSkillHarness.redact_unlicensed_state_sentences(
                        corrected or message,
                        context_payload=safe_context_payload if isinstance(safe_context_payload, Mapping) else {},
                        recent_action_resolutions=_recent_action_resolutions(safe_context_payload),
                    )
                    message = redacted.strip() or _honest_state_fallback_message(planner_messages)
            final_message = message
            if audit.state == "complete" and not actions:
                if get_follow_ups is not None:
                    revived = [t for t in get_follow_ups() if str(t or "").strip()]
                    if revived:
                        for queued_text in revived:
                            planner_messages.append({"role": "user", "content": f"{username or user_id} (follow-up): {str(queued_text).strip()}"})
                        trace.record(round_index, "user_follow_up", text=str(revived[0])[:160])
                        continue
                final_message = self._finalize_answer(
                    planner_messages, message, observations, response_schema=response_schema,
                    safe_context_payload=safe_context_payload,
                )
            elif actions or questions:
                final_message = self._verify_no_fabricated_state_and_identifiers(
                    planner_messages,
                    message,
                    questions=questions,
                    observations=observations,
                    safe_context_payload=safe_context_payload,
                    response_schema=response_schema,
                )

            trace.record(
                round_index,
                TRACE_TERMINAL,
                state=audit.state,
                operations=compact_operations(audit.operations),
                message_chars=len(final_message),
            )
            self.logger.info(trace.summary())
            return {
                "content": final_message,
                "actions": actions,
                "state": audit.state,
                "questions": list(questions),
                "plan_id": plan_id,
                "trace": trace.steps(),
                "observations": _full_observation_records(observations),
            }

        pressure_break = (
            last_issues
            and len(last_issues) == 1
            and (
                "wall-clock budget" in last_issues[0]
                or "round budget" in last_issues[0]
                or "token aggregate budget" in last_issues[0]
            )
        )
        if pressure_break and (all_step_actions or questions or pending_held_for_choice or observations):
            completed_steps = [str(step.get("description") or "") for step in outline]
            if all_step_actions:
                summary_note = (
                    "时间预算已到，本轮在此收尾：已完成的步骤(" 
                    + "; ".join(completed_steps[:outline_index]) 
                    + f")，未执行的步骤(" 
                    + "; ".join(completed_steps[outline_index:]) 
                    + ")。下方待确认操作已可执行。"
                    if outline
                    else "时间预算已到，本轮在此收尾；下方待确认操作已可执行。"
                )
                if _user_text_looks_chinese(_turn_user_text(planner_messages)):
                    message = summary_note
                else:
                    message = (
                        "Time budget reached; ending this turn here. Completed steps: "
                        + "; ".join(completed_steps[:outline_index])
                        + ". Remaining: "
                        + "; ".join(completed_steps[outline_index:])
                        + ". The confirmation actions below are ready to apply."
                        if outline
                        else "Time budget reached; ending this turn here. The confirmation actions below are ready to apply."
                    )
                trace.record(round_budget, TRACE_TERMINAL, state="await_confirmation", operations=[], message_chars=len(message))
                self.logger.info(trace.summary())
                return {
                    "content": _confirmation_footer(message),
                    "actions": list(all_step_actions),
                    "state": "await_confirmation",
                    "outline": outline,
                    "questions": [],
                    "plan_id": plan_id,
                    "trace": trace.steps(),
                    "observations": _full_observation_records(observations),
                }
            choice_ops = [op for op in pending_held_writes if op.operation_id in pending_held_for_choice]
            synth = self.skill_harness.synthesize_candidate_choice_question(choice_ops, observations) if choice_ops else None
            if synth:
                question, _ref = synth
                return self._synthesized_choice_terminal(trace, round_budget, question, plan_id, observations)
        detail = "; ".join(last_issues) if last_issues else "planner did not reach a terminal state"
        trace.record(round_budget, TRACE_NO_CONVERGENCE, reason=detail)
        self.logger.warning("Copilot turn failed to converge; audit detail: %s", detail)
        if pending_held_for_choice:
            choice_ops = [op for op in pending_held_writes if op.operation_id in pending_held_for_choice]
            synth = self.skill_harness.synthesize_candidate_choice_question(choice_ops, observations)
            if synth:
                question, _ref = synth
                return self._synthesized_choice_terminal(trace, round_budget, question, plan_id, observations)
        failure_message = _no_convergence_failure_message(
            list(last_issues),
            context_row_count=len(context_row_ids or ()),
            pending_held_writes=pending_held_writes,
            user_text=_turn_user_text(planner_messages),
        )
        trace.record(
            round_budget,
            TRACE_TERMINAL,
            state="failed",
            operations=[],
            message_chars=len(failure_message),
        )
        self.logger.info(trace.summary())
        return {
            "content": failure_message,
            "actions": [],
            "state": "failed",
            "questions": [],
            "plan_id": plan_id,
            "trace": trace.steps(),
            "observations": _full_observation_records(observations),
        }

    def plan_turn(
        self,
        *,
        context_type: str,
        context_payload: Dict[str, Any],
        user_id: str,
        username: str,
        content: str,
        on_event: Callable[[Dict[str, Any]], None] | None = None,
        abort: threading.Event | None = None,
        get_steering: Callable[[], List[str]] | None = None,
        get_follow_ups: Callable[[], List[str]] | None = None,
    ) -> Dict[str, Any]:
        """Goal-retention wrapper: run the turn, then persist/clear the session goal object at terminal boundaries (project_copilot_states via the injected goal_store)."""
        result = self._plan_turn_impl(
            context_type=context_type,
            context_payload=context_payload,
            user_id=user_id,
            username=username,
            content=content,
            on_event=on_event,
            abort=abort,
            get_steering=get_steering,
            get_follow_ups=get_follow_ups,
        )
        plan_progress = self._plan_progress_from_trace(result.get("trace") or [])
        if plan_progress:
            result["plan"] = plan_progress
        self._persist_session_goal(context_payload=context_payload, user_id=user_id, content=content, result=result)
        return result

    @staticmethod
    def _plan_progress_from_trace(trace: Any) -> Dict[str, Any] | None:
        """{steps, current, done} derived from outline/step_done trace events."""
        steps: List[str] = []
        current = 0
        seen_outline = False
        for step in trace if isinstance(trace, list) else []:
            if not isinstance(step, dict):
                continue
            detail = step.get("detail") if isinstance(step.get("detail"), dict) else {}
            event = str(step.get("event") or "")
            if event == "outline" and isinstance(detail.get("steps"), list):
                steps = [str(item or "").strip() for item in detail["steps"] if str(item or "").strip()]
                current = 0
                seen_outline = True
            elif event == "step_done" and seen_outline:
                one_based = detail.get("step")
                current = int(one_based) if isinstance(one_based, (int, float)) and int(one_based) > 0 else current + 1
        if len(steps) < 2:
            return None
        return {"steps": steps, "current": min(current, len(steps)), "done": current >= len(steps)}

    def _persist_session_goal(
        self,
        *,
        context_payload: Dict[str, Any],
        user_id: str,
        content: str,
        result: Dict[str, Any],
    ) -> None:
        store = self.goal_store
        if store is None:
            return
        payload_ctx = context_payload if isinstance(context_payload, dict) else {}
        session_id = str(payload_ctx.get("copilot_session_id") or "").strip()
        if not session_id:
            return
        state = str((result or {}).get("state") or "")
        try:
            if state in ("needs_input", "await_confirmation"):
                store.save(
                    user_id=user_id,
                    session_id=session_id,
                    data={
                        "goal_text": str(content or "").strip()[:2000],
                        "outline": [
                            str(step.get("description") or "")
                            for step in (result.get("outline") or [])
                            if isinstance(step, dict)
                        ],
                        "plan_id": str(result.get("plan_id") or ""),
                        "state": state,
                    },
                )
            elif state in ("complete", "failed"):
                store.clear(user_id=user_id, session_id=session_id)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Copilot goal store update failed: %s", exc)

    def _synthesized_choice_terminal(
        self,
        trace: Any,
        round_index: int,
        question: Dict[str, Any],
        plan_id: str,
        observations: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        """End the turn as needs_input with a harness-synthesized candidate-choice question."""
        content = (
            "检索到多条候选记录，需要你选择后才能继续。\n"
            "Multiple matching records were retrieved — choose one to continue."
        )
        trace.record(
            round_index,
            TRACE_TERMINAL,
            state="needs_input",
            synthesized="candidate_choice",
            operations=[],
            message_chars=len(content),
        )
        self.logger.info(trace.summary())
        return {
            "content": content,
            "actions": [],
            "state": "needs_input",
            "questions": [question],
            "plan_id": plan_id,
            "trace": trace.steps(),
            "observations": _full_observation_records(observations),
        }

    @staticmethod
    def _retrieved_records_footer(observations: Dict[str, Dict[str, Any]]) -> str:
        """One compact line per retrieved record (identity — subtitle), deduped, capped."""
        lines: List[str] = []
        for observation in (observations or {}).values():
            if not isinstance(observation, dict) or not observation.get("ok"):
                continue
            for record in CopilotSkillHarness._observation_records(observation):
                label = CopilotSkillHarness.record_identity_label(record)
                if not label:
                    continue
                subtitle = CopilotSkillHarness.record_subtitle(record)
                line = f"· {label}" + (f" — {subtitle}" if subtitle else "")
                if line not in lines:
                    lines.append(line)
        if not lines:
            return ""
        return "检索记录 / Retrieved records:\n" + "\n".join(lines[:6])

    @staticmethod
    def _execution_classification(
        observations: Dict[str, Dict[str, Any]],
        *,
        skill_failures: Dict[str, int] | None = None,
    ) -> str:
        """Render the harness's per-operation audit of the just-executed reads."""
        failures = dict(skill_failures or {})
        statuses: List[str] = []
        for obs_id, obs in observations.items():
            if not isinstance(obs, dict):
                continue
            skill = str(obs.get("skill") or obs_id)
            status = CopilotSkillHarness.classify_observation(obs)
            if status == "FAILED":
                failure_count = failures.get(skill, 0)
                errors = obs.get("errors") if isinstance(obs.get("errors"), list) else []
                error_messages = [
                    str(err.get("error") or "").strip()
                    for err in errors
                    if isinstance(err, dict) and err.get("error")
                ]
                kind = _failure_kind(error_messages)
                if kind == "rejected":
                    if failure_count >= 2:
                        statuses.append(
                            f"{obs_id} [{skill}] FAILED (request rejected as invalid) — the source has now "
                            f"refused this skill's requests {failure_count} times in a row. The query "
                            "construction is wrong: re-read the skill's description for its exact query "
                            "contract, build a DIFFERENT valid query, or ask the user for a precise "
                            "identifier. Do not resend the same request and do not call the source "
                            "unavailable."
                        )
                    else:
                        statuses.append(
                            f"{obs_id} [{skill}] FAILED (request rejected as invalid — NOT a source outage). "
                            "The source answered and refused the request: the query syntax, field name, or "
                            "identifier format is wrong. Fix the arguments per the skill's description and "
                            f"retry under a NEW operation id — the failed id {obs_id} cannot be reused."
                        )
                elif failure_count >= 2:
                    statuses.append(
                        f"{obs_id} [{skill}] FAILED (source unavailable) — this source has now "
                        f"failed {failure_count} times in a row for this request. Do NOT retry it "
                        "again in this turn: further attempts are unlikely to succeed right now. "
                        "Tell the user plainly that the source is currently unavailable, and offer "
                        "a concrete alternative the user can act on."
                    )
                else:
                    statuses.append(
                        f"{obs_id} [{skill}] FAILED (source unavailable). If you retry this "
                        f"lookup, emit it under a NEW operation id — the failed id {obs_id} "
                        "cannot be reused for a retry (re-emitting it is rejected)."
                    )
            elif status == "NO_MATCH":
                statuses.append(f"{obs_id} [{skill}] NO_MATCH (authoritative empty result)")
            else:
                statuses.append(f"{obs_id} [{skill}] SUCCESS")
        return "EXECUTION REPORT (audit of every executed operation):\n" + "\n".join(
            f"- {line}" for line in statuses
        ) if statuses else "EXECUTION REPORT: (no operations executed)"

    @staticmethod
    def _summarize_observations(observations: Dict[str, Dict[str, Any]]) -> str:
        """Render observations as a concise, human-readable summary instead of a raw JSON blob."""
        lines: List[str] = ["<record_data>"]
        for obs_id, obs in observations.items():
            if not isinstance(obs, dict):
                continue
            skill = str(obs.get("skill") or obs_id)
            items = obs.get("items") if isinstance(obs.get("items"), list) else []
            first_item = items[0] if items and isinstance(items[0], dict) else {}
            label_args = first_item.get("arguments") if isinstance(first_item.get("arguments"), dict) else {}
            label_query = str(
                label_args.get("query")
                or label_args.get("identifier")
                or label_args.get("text")
                or label_args.get("accession")
                or label_args.get("name")
                or ""
            ).strip()

            if not obs.get("ok"):
                errors = obs.get("errors") if isinstance(obs.get("errors"), list) else []
                error_messages = [
                    str(err.get("error") or "").strip()
                    for err in errors
                    if isinstance(err, dict) and err.get("error")
                ] or ["unknown error"]
                header = f'Observation "{obs_id}" [{skill}'
                if label_query:
                    header += f"({label_query})"
                if _failure_kind(error_messages) == "rejected":
                    header += (
                        "] REQUEST REJECTED — the source refused the request as invalid (bad query "
                        "syntax, field name, or identifier format), NOT a source outage:"
                    )
                    lines.append(header)
                    for message in error_messages[:2]:
                        lines.append(f"  - error: {message[:300]}")
                    lines.append(
                        "  The source is up; the request was wrong. Re-read the skill's description for its "
                        "exact query contract, build a corrected query, and retry under a new operation id. "
                        "Do not tell the user the source is unavailable."
                    )
                else:
                    header += "] SOURCE UNAVAILABLE — a transport/source error, NOT an authoritative no-match:"
                    lines.append(header)
                    for message in error_messages[:2]:
                        lines.append(f"  - error: {message[:300]}")
                    lines.append(
                        "  The data source could not be reached; it may be temporarily down. Tell the user the "
                        "lookup could not be completed and to retry shortly — do NOT claim the data is absent."
                    )
                continue

            values = obs.get("values") or []
            records: List[Dict[str, Any]] = []
            for val in values:
                if not isinstance(val, dict):
                    continue
                nested = val.get("results")
                if isinstance(nested, list) and nested:
                    records.extend(r for r in nested if isinstance(r, dict))
                else:
                    records.append(val)
            first_val = values[0] if values and isinstance(values[0], dict) else {}
            query = first_val.get("query") or first_val.get("name") or first_val.get("identifier") or first_val.get("text") or ""
            header = f'Observation "{obs_id}" [{skill}'
            if query:
                header += f"({query})"
            header += f"] {len(records)} result(s):"
            lines.append(header)
            for rec in records[:3]:
                if not isinstance(rec, dict):
                    continue
                parts = [
                    _observation_field_line(key, value)
                    for key, value in rec.items()
                ]
                parts = [part for part in parts if part]
                if parts:
                    lines.append("  - " + " | ".join(parts))
            if len(records) > 3:
                lines.append(f"  ... and {len(records) - 3} more.")
        return "\n".join(lines + ["</record_data>"]) if len(lines) > 1 else "(no observations)"

