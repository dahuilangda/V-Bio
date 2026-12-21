import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import quote, urlencode

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateError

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


_ACTIONS = {
    "prediction": "View prediction",
    "peptide_design": "Review peptide candidates",
    "virtual_screening": "View ranked compounds",
    "dock": "View docking poses",
    "peptide": "View docking poses",
    "score": "View scores",
    "pose": "View poses",
    "refine": "View refined structure",
    "interface": "View interface analysis",
}
_FAILURES = {
    "input": "V-Bio couldn’t process the inputs. Open the task to see what needs correcting before you resubmit.",
    "timeout": "This run exceeded its time limit. Contact your V-Bio administrator with the task ID below to review the limit.",
    "upload": "The calculation finished, but V-Bio couldn’t confirm the upload. Check for saved results before starting another run.",
    "connection": "V-Bio lost contact with a service during this run. Check the task status before you retry.",
}
_TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True,
)


@dataclass(frozen=True)
class Notification:
    subject: str
    text: str
    html: str | None


@dataclass(frozen=True)
class Task:
    name: str
    description: str
    timing: str
    message: str
    reference: str
    action: str
    url: str


def _elapsed(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def _task(event: dict, base: str, single: bool) -> Task:
    state = event["state"]
    task_id = str(event["task_id"])
    workflow = event.get("workflow") or event.get("kind")
    run = _WORKFLOWS.get(workflow, "Task")
    name = _label(event.get("name")) or f"{run} #{task_id[:8]}"
    info = [_label(event.get("project")), run if event.get("name") else "", event.get("engine")]
    seed = event.get("seed")
    if isinstance(seed, int):
        info.append(f"Seed {seed}")
    timing = []
    if event.get("time"):
        timing.append(f"{event['time']} UTC")
    if event.get("elapsed"):
        timing.append(f"Elapsed {_elapsed(event['elapsed'])}")
    if not single and state == "SUCCESS" and event.get("name") and event.get("project_id"):
        timing.append(f"#{task_id[:8]}")

    message = ""
    if state == "FAILURE":
        message = _FAILURES.get(event.get("reason"), "Review the error in the task details before you retry.")
    elif state == "REVOKED":
        message = "This run was cancelled."
    success = state == "SUCCESS"
    project = event.get("project_id")
    direct = base and project and project not in {".", ".."}
    url = ""
    action = ""
    if direct:
        query = urlencode({"tab": "results" if success else "components", "task_id": task_id})
        url = f"{base}/projects/{quote(project, safe='')}?{query}"
        action = _ACTIONS.get(workflow, "View results") if success else "Review task"
    elif base and single:
        url, action = f"{base}/projects", "Open projects"
    reference = f"Task ID  {task_id}" if not direct or state == "FAILURE" else ""
    return Task(name, " · ".join(filter(None, info)), " · ".join(timing), message, reference, action, url)


def _headline(counts: Counter, total: int) -> str:
    verbs = {"SUCCESS": "completed", "FAILURE": "failed", "REVOKED": "cancelled"}
    if len(counts) == 1:
        return f"{total} tasks {verbs.get(next(iter(counts)), 'updated')}"
    summary = [f"{counts[k]} {verb}" for k, verb in verbs.items() if counts[k]]
    other = sum(counts[k] for k in counts.keys() - verbs.keys())
    if other:
        summary.append(f"{other} updated")
    return f"{total} tasks · {', '.join(summary)}"


def render_notification(events: list[dict], limit: int) -> Notification:
    base = str(config.FRONTEND_URL or "").rstrip("/")
    total = len(events)
    single = total == 1
    counts = Counter(e["state"] for e in events)
    groups = []
    remaining = limit
    for state in dict.fromkeys(["FAILURE", "REVOKED", "SUCCESS", *counts]):
        if not counts[state] or not remaining:
            continue
        rows = []
        for event in events:
            if event["state"] == state:
                rows.append(_task(event, base, single))
                remaining -= 1
                if not remaining:
                    break
        groups.append((_STATUS.get(state, "Task update"), counts[state], rows))

    status, _, tasks = groups[0]
    first = tasks[0]
    headline = f"{status} · {first.name}" if single else _headline(counts, total)
    preview = first.message or " · ".join(filter(None, [first.description, first.timing]))
    if not single:
        preview = " · ".join(task.name for _, _, rows in groups for task in rows[:2])[:120]
    overflow = f"Showing {limit} of {total} tasks." if total > limit else ""
    projects = f"{base}/projects" if base and (overflow or (not single and any(not e.get("project_id") for e in events))) else ""

    lines = [status if single else headline]
    for title, count, rows in groups:
        if not single:
            lines.extend(["", f"{title} ({count})"])
        for task in rows:
            lines.append("")
            lines.extend(filter(None, (task.name, task.description, task.timing, task.message)))
            if task.url:
                lines.extend([task.action, task.url])
            if task.reference:
                lines.append(task.reference)
    if overflow:
        lines.extend(["", overflow])
    if projects:
        lines.extend(["", "Open projects", projects])
    try:
        html = _TEMPLATES.get_template("task_email.html").render(
            headline=headline, preview=preview, single=single, groups=groups,
            overflow=overflow, projects=projects,
        )
    except TemplateError:
        logging.getLogger(__name__).exception("Task email template failed, sending plain text")
        html = None
    return Notification(f"[V-Bio] {headline}", "\n".join(lines), html)
