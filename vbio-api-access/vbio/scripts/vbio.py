#!/usr/bin/env python3
"""Send Command Builder requests through the V-Bio API Access gateway."""

import argparse
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode, urlsplit
import zipfile


sys.path.insert(0, str(Path(__file__).resolve().parent))

from task_history import TERMINAL_STATES, TaskHistory, now, redact, summarize_status

PREDICTION_FILES = {"yaml_file", "template_files"}
COMMON_FIELDS = {"backend", "priority", "task_name", "task_summary", "use_msa_server", "msa_mode"}
AFFINITY_MODES = ("score", "pose", "refine", "interface", "dock")
WORKFLOWS = {
    "prediction": ("/predict", PREDICTION_FILES, {"yaml_file"}, {"low_vram", "custom_ccd_molecules"}),
    "virtual_screening": ("/predict", PREDICTION_FILES | {"compounds_file"}, {"yaml_file"}, set()),
    "affinity": (
        "/api/boltz2score",
        {"protein_file", "ligand_file", "pocket_ligand"},
        {"protein_file"},
        {"mode", "compute_ipsae", "seed", "enable_affinity", "target_chain", "ligand_chain",
         "ligand_smiles_map", "ligand_smiles", "ligand_filename", "pocket_residues",
         "center_x", "center_y", "center_z", "size_x", "size_y", "size_z"},
    ),
}
PRIVATE_IPV4 = tuple(ipaddress.ip_network(block) for block in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))
CONNECTION_KEYS = ("VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN")
JSON_MEMBER_LIMIT = 16 * 1024 * 1024
ARCHIVE_LIMIT = 512 * 1024 * 1024
STATUS_BATCH_SIZE = 200
BLIND_DOCKING_BACKENDS = {"protenix", "protenix2dock", "p2d"}
EXIT_ERROR, EXIT_TASK_FAILED, EXIT_WAIT_ENDED, EXIT_USAGE, EXIT_INTERRUPTED = 1, 3, 4, 64, 130
CURL_CAUSES = {
    5: "proxy resolution failed", 6: "host not found", 7: "connection refused",
    28: "timed out", 35: "TLS handshake failed", 52: "empty reply", 56: "connection reset",
    60: "certificate not trusted", 77: "connection timed out",
}


class GatewayError(ValueError):
    def __init__(self, status, message):
        super().__init__(f"Gateway returned HTTP {status}. {message}".rstrip())
        self.status = status


class NetworkError(ValueError):
    def __init__(self, code):
        cause = CURL_CAUSES.get(code, "request failed")
        super().__init__(f"Network request failed ({cause}, curl {code}).")
        self.code = code


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def number(fields, name):
    if name not in fields:
        return None
    value = fields[name]
    try:
        value = float(value if isinstance(value, str) else json.dumps(value))
    except (TypeError, ValueError):
        value = math.nan
    if not math.isfinite(value):
        raise ValueError(f"Set {name} to a finite number.")
    return value


def validate_affinity(fields, files):
    mode = fields["mode"]
    backend = str(fields.get("backend") or "boltz").strip().lower()
    smiles = bool(str(fields.get("ligand_smiles") or "").strip())
    if mode == "dock":
        if "ligand_file" in files:
            raise ValueError("Docking in dock mode takes the ligand as SMILES only; remove ligand_file.")
        if not smiles:
            raise ValueError("Docking in dock mode requires ligand_smiles.")
    elif not smiles and "ligand_file" not in files:
        raise ValueError(f"Affinity mode {mode} requires ligand_smiles or a ligand_file.")
    elif mode != "score" and "ligand_file" not in files:
        raise ValueError(f"Affinity mode {mode} requires ligand_file.")
    center = [number(fields, name) for name in ("center_x", "center_y", "center_z")]
    box = [number(fields, name) for name in ("size_x", "size_y", "size_z")]
    if any(value is None for value in center) and not all(value is None for value in center):
        raise ValueError("Provide all three pocket center coordinates.")
    if any(value is None for value in box) and not all(value is None for value in box):
        raise ValueError("Provide size_x, size_y and size_z together.")
    if any(value is not None and value <= 0 for value in box):
        raise ValueError("size_x, size_y and size_z must be positive.")
    if mode != "dock":
        return
    definitions = sum((center[0] is not None, bool(fields.get("pocket_residues")), "pocket_ligand" in files))
    has_box = any(value is not None for value in box)
    if backend in BLIND_DOCKING_BACKENDS:
        if definitions or has_box:
            raise ValueError(
                f"Docking with backend {backend} is blind and takes no pocket definition. Remove the pocket "
                "fields, or use backend boltz for pocket-guided docking.")
    elif definitions != 1:
        raise ValueError(
            "Docking with backend boltz requires exactly one pocket definition: center coordinates, "
            "pocket_residues or a pocket_ligand file.")


def curl_upload(path):
    return '@"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def load_submission(path, project_id):
    spec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or set(spec) - {"workflow", "fields", "files"}:
        raise ValueError("Expected a manifest object with workflow, fields and files.")
    workflow = spec.get("workflow")
    if workflow == "peptide_design":
        raise ValueError("Peptide Design uses the V-Bio web workflow in this skill. Keep this plan as a draft.")
    if not isinstance(workflow, str) or workflow not in WORKFLOWS:
        raise ValueError("Select prediction, virtual_screening or affinity.")
    endpoint, file_keys, required_files, field_keys = WORKFLOWS[workflow]
    fields, files = spec.get("fields"), spec.get("files")
    if not isinstance(fields, dict) or not isinstance(files, dict):
        raise ValueError("fields and files must be objects.")
    unknown = (fields.keys() - (COMMON_FIELDS | field_keys)) | (files.keys() - file_keys)
    if unknown:
        raise ValueError(f"Unsupported manifest keys for {workflow}: {', '.join(sorted(unknown))}.")
    backend = fields.get("backend")
    if not isinstance(backend, str) or not backend.strip():
        raise ValueError("Set fields.backend to the engine selected in Command Builder.")
    missing = required_files - files.keys()
    if missing:
        raise ValueError("Add the required upload to files: " + ", ".join(sorted(missing)) + ".")
    if workflow == "affinity":
        mode = fields.get("mode")
        if mode not in AFFINITY_MODES:
            raise ValueError("Set fields.mode to one of: " + ", ".join(AFFINITY_MODES) + ".")
        validate_affinity(fields, files)

    fields = dict(fields)
    if project_id:
        fields["project_id"] = project_id
    if endpoint == "/predict":
        fields["workflow"] = workflow
    form = []
    for name, value in fields.items():
        if type(value) not in (str, int, float, bool):
            raise ValueError(f"{name} must be a string, number or boolean.")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number.")
        data = value if isinstance(value, str) else json.dumps(value)
        form.extend(["--form-string", f"{name}={data}"])
    uploads = {}
    for name, value in files.items():
        paths = value if name == "template_files" and isinstance(value, list) else [value]
        if not paths or any(not isinstance(item, str) or not item for item in paths):
            raise ValueError(f"{name} requires a file path.")
        uploads[name] = []
        for item in paths:
            source = (path.parent / Path(item).expanduser()).resolve()
            if not source.is_file():
                raise ValueError(f"Upload file does not exist: {source}")
            form.extend(["--form", f"{name}={curl_upload(source)}"])
            uploads[name].append(str(source))
    return endpoint, form, {
        "method": "POST", "route": endpoint, "fields": {**fields, "project_id": project_id},
        "files": uploads,
    }


def request(url, token, output, form, timeout=300):
    curl = shutil.which("curl")
    if not curl:
        raise ValueError("curl must be available on PATH.")
    config = "header = " + json.dumps(f"X-API-Token: {token}")
    result = subprocess.run(
        [curl, "-q", "--config", "-", "--silent", "--show-error", "--globoff",
         "--connect-timeout", "15", "--max-time", f"{max(0.001, timeout):.3f}", "--output", str(output),
         "--write-out", "%{http_code}", *form, "--url", url],
        input=config, text=True, capture_output=True, check=False,
    )
    if result.returncode:
        raise NetworkError(result.returncode)
    if not result.stdout.startswith("2"):
        message = ""
        try:
            with output.open(encoding="utf-8") as stream:
                payload = json.loads(stream.read(8192))
            if isinstance(payload, dict):
                message = payload.get("error") or payload.get("message") or ""
            if isinstance(message, str):
                message = " ".join(redact(message, token).split())[:300]
            else:
                message = ""
        except (OSError, ValueError):
            pass
        raise GatewayError(result.stdout, message)


def emit(payload, token, indent=None):
    print(redact(json.dumps(payload, ensure_ascii=False, indent=indent), token))


def preview_id(preview, base):
    uploads = {}
    for field, paths in preview["files"].items():
        uploads[field] = []
        for path in paths:
            checksum = hashlib.sha256()
            with Path(path).open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    checksum.update(chunk)
            uploads[field].append((path, checksum.hexdigest()))
    reviewed = {**preview, "files": uploads, "base": base}
    canonical = json.dumps(reviewed, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_api_base(base):
    parts = urlsplit(base)
    if (parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(char.isspace() for char in base)):
        raise ValueError("Set VBIO_API_BASE to the full gateway base from Command Builder.")
    try:
        parts.port
    except ValueError:
        raise ValueError("VBIO_API_BASE contains an invalid port.") from None
    if parts.scheme == "http" and parts.hostname != "localhost":
        try:
            address = ipaddress.ip_address(parts.hostname)
        except ValueError:
            address = None
        if address is None or not (address.is_loopback or any(address in block for block in PRIVATE_IPV4)):
            raise ValueError("Use HTTPS for API Access gateways outside localhost or a private IPv4 network.")


def read_connection(from_stdin):
    if not from_stdin:
        return {key: os.environ.get(key, "").strip() for key in CONNECTION_KEYS}
    try:
        settings = json.loads(sys.stdin.read())
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Expected a connection JSON object on stdin.") from None
    if not isinstance(settings, dict) or settings.keys() - set(CONNECTION_KEYS):
        raise ValueError("Connection JSON accepts only VBIO_API_BASE, VBIO_PROJECT_ID and VBIO_API_TOKEN.")
    if any(not isinstance(value, str) for value in settings.values()):
        raise ValueError("Connection values must be strings.")
    return {key: settings.get(key, "").strip() for key in CONNECTION_KEYS}


def read_json(url, token, form=(), timeout=300):
    with tempfile.TemporaryDirectory() as directory:
        body = Path(directory) / "response"
        request(url, token, body, form, timeout)
        try:
            return json.loads(body.read_text(encoding="utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("Gateway response is not JSON. Check the Command Builder API base.") from None


def project_query(project):
    return urlencode({"project_id": project})


def task_url(base, project, task_id, kind):
    segment = quote(task_id, safe="")
    if kind == "workspace":
        return f"{base}/tasks/{segment}/workspace?{project_query(project)}"
    prefix = "status" if kind == "status" else "results"
    suffix = f"/{kind}" if kind in {"screening", "view"} else ""
    return f"{base}/{prefix}/{segment}{suffix}?{project_query(project)}"


def validate_workspace_archive(path, *, for_import=False):
    try:
        with zipfile.ZipFile(path) as archive:
            entry = archive.getinfo("workspace.json")
            if entry.file_size > JSON_MEMBER_LIMIT:
                raise ValueError("workspace.json in the archive exceeds the supported size.")
            manifest = json.loads(archive.read(entry))
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("File is not a valid V-Bio workspace (.vbio) archive.") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != "vbio.workspace" or manifest.get("version") != 1:
        raise ValueError("Unsupported V-Bio workspace format or version.")
    if for_import:
        if path.stat().st_size > ARCHIVE_LIMIT:
            raise ValueError("The workspace archive exceeds the 512 MiB import limit.")
        task = manifest.get("task")
        if not isinstance(task, dict) or task.get("state") != "SUCCESS":
            raise ValueError("Only workspaces of tasks that ended in SUCCESS can be imported.")
    return manifest


def archive_format(output, flag):
    suffix = output.suffix.lower() if output is not None else ""
    if flag is None:
        if output is not None and suffix not in (".zip", ".vbio"):
            raise ValueError("Name the output with a .zip or .vbio extension, or pass --format.")
        return suffix[1:] or "zip"
    if output is not None and suffix != "." + flag:
        raise ValueError(f"A {flag} archive needs an output name ending in .{flag}.")
    return flag


def download_spec(archive_format):
    return ("workspace", "workspace_path") if archive_format == "vbio" else ("results", "result_path")


def save_result(url, token, task_id, output, timeout=300, *, archive_format="zip"):
    suffix = ".vbio" if archive_format == "vbio" else ".zip"
    if output is not None:
        destination = output.expanduser().absolute()
    else:
        directory = Path.cwd() / "vbio-results"
        directory.mkdir(exist_ok=True)
        safe_id = quote(task_id, safe="-_").replace("%", "_")
        destination = directory / f"vbio-{safe_id}{suffix}"
    if destination.exists():
        raise ValueError("Output already exists. Choose another path.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        body = Path(temporary) / "response"
        request(url, token, body, (), timeout)
        if not zipfile.is_zipfile(body):
            raise ValueError("Gateway did not return a ZIP archive.")
        if archive_format == "vbio":
            validate_workspace_archive(body)
        os.link(body, destination)
    return str(destination)


def upload_workspace(base, project, token, archive_path, timeout=300):
    source = archive_path.expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"Workspace archive does not exist: {source}")
    validate_workspace_archive(source, for_import=True)
    form = [
        "--form-string", f"project_id={project}",
        "--form", f"file={curl_upload(source)}",
    ]
    return read_json(f"{base}/workspaces/import", token, form, timeout=timeout)


def read_compact_metrics(url, token, timeout=300):
    with tempfile.TemporaryDirectory() as temporary:
        body = Path(temporary) / "response"
        request(url, token, body, (), timeout)
        try:
            with zipfile.ZipFile(body) as archive:
                try:
                    entry = archive.getinfo("compact_metrics.json")
                except KeyError:
                    return None
                if entry.file_size > JSON_MEMBER_LIMIT:
                    raise ValueError("Compact result metrics exceed the supported size.")
                data = json.loads(archive.read(entry))
        except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("Gateway returned an invalid result view.") from exc
        if not isinstance(data, dict):
            raise ValueError("Expected an object in compact result metrics.")
        return data


SPARK_BLOCKS = "▁▂▃▄▅▆▇█"
BAR_WIDTH = 26
STATE_COLORS = {"SUCCESS": "2", "FAILURE": "31", "REVOKED": "33"}


def colorize(text, code):
    if not sys.stdout.isatty() or "NO_COLOR" in os.environ:
        return text
    return f"\033[{code}m{text}\033[0m"


def read_timestamp(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def human_span(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, _ = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h{minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours}h"


def bar(count, total, color):
    filled = max(1, round(BAR_WIDTH * count / total))
    return colorize("█" * filled, color) + "░" * (BAR_WIDTH - filled)


def sparkline(counts):
    top = max(counts, default=0)
    if not top:
        return "·" * len(counts)
    return "".join(SPARK_BLOCKS[min(7, 7 * count // top)] if count else "·" for count in counts)


def group_line(records, key, label):
    names = sorted({str(r.get(key) or "unknown").strip().lower() or "unknown" for r in records})
    parts = []
    for name in names:
        subset = [r for r in records
                  if (str(r.get(key) or "unknown").strip().lower() or "unknown") == name]
        finished = [r for r in subset if str(r.get("state") or "").upper() in TERMINAL_STATES]
        if finished:
            success = sum(1 for r in finished if str(r.get("state")).upper() == "SUCCESS")
            parts.append(f"{name} {len(subset)} ({round(100 * success / len(finished))}% ok)")
        else:
            parts.append(f"{name} {len(subset)}")
    return f"{label:<9} " + " · ".join(parts)


def render_stats(records):
    total = len(records)
    if not total:
        return "No V-Bio tasks recorded in this working directory yet."
    state_of = lambda r: str(r.get("state") or "?").upper()
    states = Counter(state_of(r) for r in records)
    finished = sum(count for state, count in states.items() if state in TERMINAL_STATES)
    success = states.get("SUCCESS", 0)
    rate = f"{round(100 * success / finished)}%" if finished else "n/a"
    active = total - finished
    lines = [colorize(
        f"V-Bio task statistics — {total} task(s), {active} active, success {success}/{finished} ({rate})", "1")]
    for state, count in states.most_common():
        lines.append(f"  {state:<10} {bar(count, total, STATE_COLORS.get(state, '36'))} {count}")
    lines.append(group_line(records, "workflow", "workflow"))
    lines.append(group_line(records, "backend", "engine"))
    durations = []
    for record in records:
        if state_of(record) != "SUCCESS":
            continue
        submitted, completed = read_timestamp(record.get("submitted_at")), read_timestamp(record.get("completed_at"))
        if submitted and completed:
            seconds = (completed - submitted).total_seconds()
            if 0 <= seconds < 30 * 86400:
                durations.append(seconds)
    if durations:
        ordered = sorted(durations)
        middle = len(ordered) // 2
        median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
        p90 = ordered[min(len(ordered) - 1, round(0.9 * len(ordered) - 0.5))]
        lines.append(
            f"duration  {len(ordered)} succeeded: median {human_span(median)}, p90 {human_span(p90)}, "
            f"range {human_span(ordered[0])}–{human_span(ordered[-1])}")
    today = datetime.now(timezone.utc).date()
    counts = [
        sum(1 for r in records
            if (ts := read_timestamp(r.get("submitted_at"))) and ts.date() == today - timedelta(days=offset))
        for offset in range(13, -1, -1)
    ]
    lines.append(f"activity  last 14 days {sparkline(counts)}  ({sum(counts)} submitted)")
    failures = Counter()
    for record in records:
        if state_of(record) != "FAILURE":
            continue
        reason = " ".join(str(record.get("status_message") or "unknown reason").split())
        failures[reason[:80]] += 1
    if failures:
        top = " · ".join(f"{count}× {reason}" for reason, count in failures.most_common(3))
        lines.append(colorize(f"failures  {top}", "31"))
    return "\n".join(lines)


def read_statuses(base, project, token, task_ids, timeout=300):
    payload = json.dumps({"task_ids": list(task_ids)})
    response = read_json(f"{base}/status/batch?{project_query(project)}", token,
                         ["--header", "Content-Type: application/json", "--data-binary", payload], timeout=timeout)
    statuses = response.get("statuses") if isinstance(response, dict) else None
    if not isinstance(statuses, list):
        raise ValueError("The gateway returned no status list.")
    return {str(entry.get("task_id")): entry for entry in statuses if isinstance(entry, dict)}


def record_statuses(history, base, project, token, task_ids):
    statuses = read_statuses(base, project, token, task_ids, timeout=120)
    receipts = []
    for task_id in task_ids:
        if task_id not in statuses:
            raise ValueError(f"The gateway returned no status for {task_id}.")
        receipts.append(remember(history, (base, project, task_id), token,
                                 status_checked_at=now(), **summarize_status(statuses[task_id], task_id, token)))
    return receipts


def refresh_group(history, base, project, token, task_ids):
    try:
        return len(record_statuses(history, base, project, token, task_ids)), []
    except (GatewayError, NetworkError, ValueError):
        checked, failures = 0, []
        for task_id in task_ids:
            try:
                status_for(history, (base, project, task_id), token, timeout=60)
                checked += 1
            except (GatewayError, NetworkError, ValueError) as error:
                failures.append(f"{task_id}: {error}")
        return checked, failures


def refresh_workspace(history, base, token):
    active = [r for r in history.records() if str(r.get("state") or "").upper() not in TERMINAL_STATES]
    current = [r for r in active if r.get("api_base") == base]
    checked, failures = 0, []
    projects = sorted({str(record.get("project_id") or "") for record in current})
    for project in projects:
        ids = [str(record.get("task_id") or "") for record in current if str(record.get("project_id") or "") == project]
        for start in range(0, len(ids), STATUS_BATCH_SIZE):
            done, failed = refresh_group(history, base, project, token, ids[start:start + STATUS_BATCH_SIZE])
            checked += done
            failures.extend(failed)
    print(f"Refreshed {checked}/{len(current)} active task(s) recorded for the configured gateway.", file=sys.stderr)
    if failures:
        print("Not refreshed: " + "; ".join(failures), file=sys.stderr)
    if len(active) > len(current):
        print(
            f"{len(active) - len(current)} active task(s) recorded for other gateways were left as last observed; "
            "read them with their original connection.", file=sys.stderr)


def remember(history, key, token, **fields):
    fields = {name: redact(value, token) if isinstance(value, str) else value for name, value in fields.items()}
    try:
        return history.save(*key, **fields)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"V-Bio: Could not save the local task record: {error}", file=sys.stderr)
        base, project, task_id = key
        return {"api_base": base, "project_id": project, "task_id": task_id, **fields}


def status_for(history, key, token, timeout=300):
    response = read_json(task_url(*key, "status"), token, timeout=timeout)
    summary = summarize_status(response, key[2], token)
    receipt = remember(history, key, token, status_checked_at=now(), **summary)
    return response, receipt


def wait_for_result(history, key, token, output, interval, wait_seconds, *, archive_format="zip"):
    deadline = time.monotonic() + wait_seconds
    last_state = None
    last_update = None
    last_error = None
    kind, path_field = download_spec(archive_format)
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            if last_state != "SUCCESS":
                _, receipt = status_for(history, key, token, timeout=min(300, remaining))
                last_state = receipt["state"]
                update = tuple(receipt.get(field) for field in (
                    "state", "status_message", "progress_percent", "estimated_remaining_seconds",
                ))
                if update != last_update:
                    emit(receipt, token)
                    last_update = update
                if last_state in TERMINAL_STATES and last_state != "SUCCESS":
                    return EXIT_TASK_FAILED
            if last_state == "SUCCESS" and (remaining := deadline - time.monotonic()) > 0:
                saved = receipt.get(path_field)
                if output is None and saved and zipfile.is_zipfile(saved):
                    emit(receipt, token)
                    return 0
                path = save_result(
                    task_url(*key, kind),
                    token,
                    key[2],
                    output,
                    min(300, remaining),
                    archive_format=archive_format,
                )
                result = remember(history, key, token, **{path_field: path, "downloaded_at": now()})
                emit(result, token)
                return 0
            last_error = None
        except GatewayError as error:
            if error.status not in {"408", "429", "502", "503", "504"} and (
                last_state != "SUCCESS" or error.status != "404"
            ):
                raise
            last_error = str(error)
        except NetworkError as error:
            if error.code not in {5, 6, 7, 18, 28, 52, 55, 56}:
                raise
            last_error = str(error)
        time.sleep(max(0, min(interval, deadline - time.monotonic())))
    outcome = {"task_id": key[2], "state": last_state, "wait": "ended"}
    if last_state == "SUCCESS":
        outcome["download"] = "archive_unavailable"
    if last_error:
        outcome["last_read_error"] = last_error
    emit(outcome, token)
    return EXIT_WAIT_ENDED


EPILOG = """\
exit codes: 0 ok, 1 error, 3 the task ended in FAILURE or REVOKED, 4 the wait budget ended,
            64 usage error, 130 interrupted
examples:
  vbio.py project
  vbio.py submit draft.json --dry-run
  vbio.py submit draft.json --approved-preview <preview_id>
  vbio.py status <task_id> [<task_id> ...]
  vbio.py wait <task_id> --format vbio
  vbio.py cancel <task_id> --yes

connection: VBIO_API_BASE, VBIO_PROJECT_ID and VBIO_API_TOKEN from the environment, or
            --connection-stdin before the command with a JSON object holding the three
output:      JSON, except the saved path printed by results and workspace and the text
            report printed by stats
"""


def build_parser():
    parser = Parser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--connection-stdin", action="store_true",
                        help="Read connection settings as JSON from stdin instead of the environment.")
    commands = parser.add_subparsers(dest="operation", required=True)
    submit = commands.add_parser("submit", help="Preview or submit a Command Builder manifest.")
    submit.add_argument("manifest", type=Path)
    review = submit.add_mutually_exclusive_group()
    review.add_argument("--dry-run", action="store_true", help="Validate locally without a network request.")
    review.add_argument("--approved-preview", metavar="ID", help="Require an exact match to the reviewed preview.")
    commands.add_parser("project", help="Check the configured project and submission permission.")
    commands.add_parser("capabilities", help="Read the features and constraints each engine supports.")
    residues = commands.add_parser("residues", help="Resolve SMILES into residue definitions for one engine.")
    residues.add_argument("molecules", type=Path,
                          help="JSON list of objects with smiles and base_residue; ccd, kind, backbone and cTerminalAmidated are optional.")
    residues.add_argument("--backend", required=True, help="Engine id listed by capabilities, for example boltz or protenix.")
    commands.add_parser("tasks", help="List the task records saved in this working directory.")
    stats = commands.add_parser("stats", help="Summarize every task recorded in this working directory.")
    stats.add_argument("--refresh", action="store_true",
                       help="Re-read the non-terminal tasks recorded for the configured gateway before summarizing.")
    import_cmd = commands.add_parser("import", help="Upload a .vbio workspace archive into the configured project.")
    import_cmd.add_argument("archive", type=Path)
    for name, help_text in (
        ("status", "Read the current state of one or more tasks."),
        ("results", "Download a completed result archive (.zip or .vbio) to a new file."),
        ("workspace", "Download a completed task as a re-openable .vbio workspace archive."),
        ("metrics", "Read compact metrics from the task result view."),
        ("screening", "Read Virtual Screening results as JSON."),
        ("wait", "Follow one task and download its archive when ready."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("task_id", nargs="+" if name == "status" else None,
                             help="Task ID from the submission receipt. status accepts several.")
        if name in ("results", "workspace", "wait"):
            command.add_argument("output", type=Path, nargs="?",
                                 help="Defaults to vbio-results/vbio-<task_id>.<ext> in the working directory.")
        if name in ("results", "wait"):
            command.add_argument("--format", choices=("zip", "vbio"),
                                 help="Archive format: raw engine zip or re-openable .vbio workspace. "
                                      "Defaults to the output extension, or zip when no output is given.")
        if name == "wait":
            command.add_argument("--interval", type=int, default=15, help="Seconds between checks (default 15).")
            command.add_argument("--timeout", type=int, default=900, help="Maximum seconds to wait (default 900).")
    for name, help_text in (
        ("cancel", "Cancel a running task. Needs the token's Cancel permission."),
        ("delete", "Delete a finished task and its results. Needs the token's Delete permission."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("task_id", help="Task ID from the submission receipt.")
        command.add_argument("--yes", action="store_true", help="Confirm that the user asked for this action.")
    return parser


def main():
    args = build_parser().parse_args()
    may_have_submitted = False
    try:
        history = TaskHistory(Path.cwd())
        if args.operation == "tasks":
            print(json.dumps(history.records(), ensure_ascii=False))
            return 0
        if args.operation == "stats" and not args.refresh:
            print(render_stats(history.records()))
            return 0
        settings = read_connection(args.connection_stdin)
        token = settings["VBIO_API_TOKEN"]
        if token.startswith("<") and token.endswith(">"):
            token = settings["VBIO_API_TOKEN"] = ""
        missing_settings = [key for key, value in settings.items() if not value]
        project = settings["VBIO_PROJECT_ID"]
        base = settings["VBIO_API_BASE"].rstrip("/")
        if args.operation == "submit":
            route, form, preview = load_submission(args.manifest, project or None)
            if args.dry_run:
                preview["preview_id"] = preview_id(preview, base)
                preview["missing_environment"] = missing_settings
                emit(preview, token, 2)
                return 0
        if missing_settings:
            raise ValueError("Set these Command Builder environment variables: " + ", ".join(missing_settings) + ".")
        validate_api_base(base)
        if not token or not token.isascii() or any(not 33 <= ord(char) <= 126 for char in token):
            raise ValueError("Set a valid VBIO_API_TOKEN in the environment of the assistant.")
        if args.operation == "project":
            emit(read_json(f"{base}/project?{project_query(project)}", token), token)
            return 0
        if args.operation == "capabilities":
            emit(read_json(f"{base}/capabilities?{project_query(project)}", token), token)
            return 0
        if args.operation == "residues":
            payload = {"backend": args.backend,
                       "molecules": json.loads(args.molecules.read_text(encoding="utf-8"))}
            resolved = read_json(f"{base}/ccd/resolve?{project_query(project)}", token,
                                 ["--header", "Content-Type: application/json", "--data-binary", json.dumps(payload)])
            emit(resolved, token)
            return 0
        if args.operation == "stats":
            refresh_workspace(history, base, token)
            print(render_stats(history.records()))
            return 0
        if args.operation == "submit" and args.approved_preview:
            if args.approved_preview != preview_id(preview, base):
                raise ValueError("The approved preview is stale. Preview the current plan and confirm it again.")
        if args.operation == "import":
            response = upload_workspace(base, project, token, args.archive)
            task_id = response.get("task_id") if isinstance(response, dict) else None
            if isinstance(task_id, str) and task_id.strip():
                remember(
                    history,
                    (base, project, task_id.strip()),
                    token,
                    state=str(response.get("state") or "SUCCESS").upper(),
                    workflow=str(response.get("workflow") or ""),
                    backend=str(response.get("backend") or ""),
                    task_name=str(response.get("name") or ""),
                    workspace_path=str(args.archive.expanduser().resolve()),
                    imported_at=now(),
                )
            emit(response, token)
            return 0
        if args.operation == "submit":
            may_have_submitted = True
            try:
                response = read_json(base + route, token, form)
            except GatewayError as error:
                if error.status.startswith(("3", "4")) and error.status != "408":
                    may_have_submitted = False
                raise
            task_id = response.get("task_id") if isinstance(response, dict) else None
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("Submission response lacks task_id.")
            may_have_submitted = False
            fields = preview["fields"]
            remember(history, (base, project, task_id.strip()), token, state="ACCEPTED", submitted_at=now(),
                     workflow=fields.get("workflow", "affinity"), backend=fields["backend"],
                     task_name=str(fields.get("task_name", "")))
            emit(response, token)
        else:
            given = args.task_id if args.operation == "status" else [args.task_id]
            if any(not str(task_id or "").strip() for task_id in given):
                raise ValueError("Pass the task ID from the submission receipt.")
            task_ids = list(dict.fromkeys(task_id.strip() for task_id in given))
            key = (base, project, task_ids[0])
            if args.operation in ("cancel", "delete"):
                if not args.yes:
                    raise ValueError(f"Pass --yes once the user has confirmed the {args.operation} of {key[2]}.")
                query = urlencode({"project_id": project, "operation_mode": args.operation})
                read_json(f"{base}/tasks/{quote(key[2], safe='')}?{query}", token, ["--request", "DELETE"])
                if args.operation == "cancel":
                    _, receipt = status_for(history, key, token, timeout=60)
                else:
                    receipt = remember(history, key, token, state="DELETED", deleted_at=now())
                emit(receipt, token)
            elif args.operation == "status":
                for receipt in record_statuses(history, base, project, token, task_ids):
                    emit(receipt, token)
            elif args.operation == "wait":
                if args.interval < 1 or args.timeout < 1:
                    raise ValueError("Wait interval and timeout must be positive seconds.")
                return wait_for_result(
                    history, key, token, args.output, args.interval, args.timeout,
                    archive_format=archive_format(args.output, args.format),
                )
            if args.operation == "metrics":
                metrics = read_compact_metrics(task_url(*key, "view"), token)
                emit({"metrics": metrics}, token)
            elif args.operation == "workspace":
                archive_format(args.output, "vbio")
                path = save_result(
                    task_url(*key, "workspace"), token, key[2], args.output, archive_format="vbio"
                )
                remember(history, key, token, workspace_path=path, downloaded_at=now())
                print(path)
            elif args.operation == "results":
                archive = archive_format(args.output, args.format)
                kind, path_field = download_spec(archive)
                path = save_result(task_url(*key, kind), token, key[2], args.output, archive_format=archive)
                remember(history, key, token, **{path_field: path, "downloaded_at": now()})
                print(path)
            elif args.operation == "screening":
                emit(read_json(task_url(*key, "screening"), token), token)
        return 0
    except KeyboardInterrupt:
        print("V-Bio: Stopped waiting locally. Check the task again using the same ID.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"V-Bio: {error}", file=sys.stderr)
        if may_have_submitted:
            print("Read the task again with status before retrying to avoid a duplicate submission.", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
