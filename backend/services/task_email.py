from collections import Counter
from typing import Any, Mapping
from urllib.parse import quote, urlencode

from backend.core import config

_ENGINES = {
    "alphafold3": "AlphaFold 3", "boltz": "Boltz-2", "boltz2": "Boltz-2",
    "protenix": "Protenix", "esmfold2": "ESMFold2", "mol1": "Mol-1",
    "nesso": "Nesso-1", "boltz2score": "Boltz2Score", "protenix2dock": "Protenix2Dock",
}
_WORKFLOWS = {
    "prediction": "Structure prediction", "peptide_design": "Peptide design",
    "virtual_screening": "Virtual screening", "dock": "Docking", "score": "Scoring",
    "peptide": "Peptide docking", "refine": "Refinement", "pose": "Pose prediction",
    "interface": "Interface analysis",
}
_STATUS = {"SUCCESS": "Results ready", "FAILURE": "Failed", "REVOKED": "Cancelled"}


def _label(value: object, limit: int = 100) -> str:
    return " ".join(str(value or "").split())[:limit]


def notification_context(form: Mapping[str, str]) -> dict[str, str]:
    return {
        "name": _label(form.get("notify_task_name") or form.get("task_name")),
        "project": _label(form.get("notify_project_name")),
    }


def describe_run(args: dict, kind: str) -> dict[str, str]:
    engine = args.get("backend") or kind.partition(" ")[0]
    workflow = args.get("workflow") or args.get("mode") or kind
    return {"workflow": workflow, "engine": _ENGINES.get(engine, "")}


def _link(event: dict, base: str) -> list[str]:
    if not base:
        return []
    project = event.get("project_id")
    if not project or project in {".", ".."}:
        return ["Open projects", f"{base}/projects"]
    success = event["state"] == "SUCCESS"
    query = urlencode({"tab": "results" if success else "components", "task_id": event["task_id"]})
    return ["View results" if success else "Review task", f"{base}/projects/{quote(project, safe='')}?{query}"]


def _task_lines(event: dict, base: str) -> list[str]:
    run = _WORKFLOWS.get(event.get("workflow") or event.get("kind"))
    project = _label(event.get("project"))
    reference = str(event["task_id"])[:8]
    name = _label(event.get("name")) or f"{run or 'Task'} #{reference}"
    info = [project, run if event.get("name") else "", event.get("engine")]
    meta = []
    if event.get("time"):
        meta.append(f"{event['time']} UTC")
    if event.get("name"):
        meta.append(f"#{reference}")
    description = " · ".join(filter(None, info))
    return [name, "\n".join(filter(None, [description, " · ".join(meta)])), *_link(event, base)]


def render_notification(events: list[dict[str, Any]], limit: int) -> tuple[str, str]:
    base = str(config.FRONTEND_URL or "").rstrip("/")
    if len(events) == 1:
        event = events[0]
        name, info, *link = _task_lines(event, base)
        state = event["state"]
        status = _STATUS.get(state, "Task update")
        subject = f"[V-Bio] {status} · {name}"
        workflow = event.get("workflow") or event.get("kind")
        result = {
            "prediction": "Explore the predicted structure in 3D and check confidence scores by residue.",
            "peptide_design": "Review the candidate peptides and compare their scores.",
            "virtual_screening": "Review the ranked compounds and compare their scores.",
            "dock": "Inspect the predicted binding poses in 3D.",
            "score": "The scores for this run are ready to review.",
        }.get(workflow, "Your results are available in V-Bio.")
        message = {
            "SUCCESS": result,
            "FAILURE": "This run failed. Review the error and inputs before you retry.",
            "REVOKED": "This task was cancelled.",
        }.get(state, "Check the task for its latest status.")
        lines = [name]
        if info:
            lines.append(info)
        lines.extend(["", message])
        if link:
            lines.extend(["", *link])
        if not base or not event.get("project_id") or state == "FAILURE":
            lines.extend(["", f"Task ID  {event['task_id']}"])
        if event.get("detail"):
            lines.extend(["", _label(event["detail"], 500)])
        return subject, "\n".join(lines)

    counts = Counter(event["state"] for event in events)
    verbs = {"SUCCESS": "completed", "FAILURE": "failed", "REVOKED": "cancelled"}
    if len(counts) == 1:
        verb = verbs.get(events[0]["state"], "updated")
        headline = f"{len(events)} tasks {verb}"
    else:
        summary = [f"{counts[key]} {word}" for key, word in verbs.items() if counts[key]]
        other = sum(counts[key] for key in counts.keys() - verbs.keys())
        if other:
            summary.append(f"{other} updated")
        headline = f"{len(events)} tasks · {', '.join(summary)}"
    subject = f"[V-Bio] {headline}"
    lines = [headline]
    remaining = limit
    for state in dict.fromkeys(["FAILURE", "REVOKED", "SUCCESS", *counts]):
        if not counts[state] or not remaining:
            continue
        lines.extend(["", f"{_STATUS.get(state, 'Updates')} ({counts[state]})"])
        if state == "FAILURE":
            lines.append("Review the errors and inputs before trying again.")
        for event in events:
            if event["state"] == state:
                lines.extend(["", *_task_lines(event, base)])
                remaining -= 1
                if not remaining:
                    break
    if len(events) > limit:
        lines.extend(["", f"Showing {limit} of {len(events)} tasks."])
        if base:
            lines.extend(["Open all projects", f"{base}/projects"])
    return subject, "\n".join(lines)
