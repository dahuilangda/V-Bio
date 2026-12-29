#!/usr/bin/env python3
"""Send Command Builder requests through the V-Bio API Access gateway."""

import argparse
import getpass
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
from typing import NamedTuple
from urllib.parse import quote, urlencode, urlsplit
import zipfile


sys.path.insert(0, str(Path(__file__).resolve().parent))

from task_history import TERMINAL_STATES, TaskHistory, now, redact, summarize_status

PREDICTION_FILES = {"yaml_file", "template_files"}
COMMON_FIELDS = {"backend", "priority", "task_name", "task_summary", "use_msa_server", "msa_mode"}
AFFINITY_MODES = ("score", "pose", "refine", "interface", "dock")
WORKFLOWS = {
    "peptide_design": ("/predict", PREDICTION_FILES, {"yaml_file"},
                       {"peptide_design_options", "peptide_design_target_chain", "custom_ccd_molecules"}),
    "prediction": ("/predict", PREDICTION_FILES, {"yaml_file"},
                   {"low_vram", "custom_ccd_molecules", "seed", "protenix2dock_mode"}),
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
PROTENIX_ENGINES = ("protenix", "protenix2dock")
RFD4_BINDER_LENGTH = (12, 22)
PEPTIDE_PRESETS = {
    "AIB": "A", "NLE": "L", "NVA": "V", "ORN": "K", "CIT": "R", "HSE": "S", "HCY": "C", "MSE": "M",
    "SEC": "C", "HYP": "P", "PCA": "E", "SEP": "S", "TPO": "T", "PTR": "Y", "CSO": "C", "MLY": "K",
    "DAL": "A", "BALA": "A", "MANS": "S", "MANT": "T", "MANN": "N", "NAGS": "S", "NAGT": "T",
    "NAGN": "N", "GALS": "S", "GALT": "T", "FUCS": "S", "GLCS": "S", "XYLS": "S",
}
STANDARD_RESIDUES = set("ACDEFGHIKLMNPQRSTVWY")
EXIT_ERROR, EXIT_TASK_FAILED, EXIT_WAIT_ENDED, EXIT_USAGE, EXIT_INTERRUPTED = 1, 3, 4, 64, 130
UNCONFIRMED_SUBMISSION = "Read the task again with status before retrying to avoid a duplicate submission."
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


class Connection(NamedTuple):
    history: TaskHistory
    base: str
    project: str
    token: str
    missing: list
    source: str = "environment"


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


def validate_peptide_residues(fields, options, length):
    fixed = options.get("peptideFixedModifications", [])
    pool = options.get("peptideResiduePool", [])
    if not isinstance(fixed, list):
        raise ValueError("peptideFixedModifications must be a list.")
    if not isinstance(pool, list) or not all(isinstance(row, dict) for row in pool):
        raise ValueError("peptideResiduePool must be a list of residue definitions.")
    definitions = fields.get("custom_ccd_molecules", [])
    if isinstance(definitions, str):
        definitions = json.loads(definitions)
    if not isinstance(definitions, list) or not all(isinstance(row, dict) for row in definitions):
        raise ValueError("custom_ccd_molecules must be a list.")
    by_code = {str(row.get("ccd", "")).upper(): row for row in definitions if row.get("smiles")}
    positions = set()
    for item in fixed:
        if not isinstance(item, dict) or not isinstance(item.get("ccd"), str) or not item["ccd"].strip():
            raise ValueError("Each fixed modification requires a CCD and position.")
        pos = item.get("position")
        if type(length) is not int or type(pos) is not int or not 1 <= pos <= length or pos in positions:
            raise ValueError("Use distinct fixed positions within the shortest peptide.")
        positions.add(pos)
        if "custom" not in item:
            continue
        custom = item["custom"]
        code = item["ccd"].strip().upper()
        if (not isinstance(custom, dict) or str(custom.get("ccd", "")).upper() != code
                or not isinstance(custom.get("smiles"), str) or not custom["smiles"].strip()
                or custom.get("kind", "residue") != "residue"):
            raise ValueError(f"Invalid custom structure for {code}.")
        if code in by_code:
            existing = by_code[code]
            if any(existing.get(key) != custom.get(key) for key in ("smiles", "backbone", "cTerminalAmidated")):
                raise ValueError(f"Conflicting structures for {code}.")
        else:
            by_code[code] = custom
            definitions.append(custom)
            fields["custom_ccd_molecules"] = definitions
    for row in pool:
        if row.get("kind") == "custom" and str(row.get("code") or row.get("ccd") or "").upper() not in by_code:
            raise ValueError("Supply custom_ccd_molecules with a structure for each selected custom residue.")
    return pool


def peptide_engines(fields, options):
    proposer = options.get("peptideProposerBackend", "esm3")
    if proposer not in ("esm3", "rfd4"):
        raise ValueError("Set peptideProposerBackend to esm3 or rfd4.")
    backend = fields["backend"]
    if backend == "rfd4" and proposer != "rfd4":
        raise ValueError("rfd4 proposes peptides but does not score them: keep backend on the scoring engine "
                         "and select rfd4 with peptideProposerBackend.")
    return proposer, scoring_engine(backend, options)


def scoring_engine(backend, options):
    scorer = options.get("peptideScorerBackend") or ("protenix" if backend == "rfd4" else backend)
    if scorer == "rfd4":
        raise ValueError("rfd4 proposes peptides but cannot score them: name the scoring engine "
                         "with peptideScorerBackend.")
    return scorer


def undefined_rfd4_residues(fixed):
    codes = {str(item.get("ccd") or "").upper() for item in fixed
             if isinstance(item, dict) and "custom" not in item}
    return sorted(codes - set(PEPTIDE_PRESETS))


def check_rfd4_fixed_residues(fixed):
    undefined = undefined_rfd4_residues(fixed)
    if undefined:
        raise ValueError(
            f"RFD4 places a fixed residue from its SMILES definition: {undefined} are not platform presets. "
            "Define them as custom residues or choose a preset.")


def validate_rfd4_design(files, options, mode):
    if not files.get("template_files"):
        raise ValueError("RFD4 design needs the target structure: upload it with files.template_files as PDB "
                         "or mmCIF, or predict the target first and use that structure.")
    fixed = options.get("peptideFixedModifications") or []
    if mode == "bicyclic":
        seed = str(options.get("peptideSequenceMask") or "").upper()
        if set(seed) - STANDARD_RESIDUES or "C" in seed:
            raise ValueError("The RFD4 seed names fixed residues only: standard one-letter codes without Cys or X.")
        linker = str(options.get("peptideBicyclicLinkerCcd") or "ZBR").upper()
        if linker != "ZBR":
            raise ValueError(f"RFD4 bicyclic design closes with the ZBR linker only, not {linker}.")
        anchors = {1, len(seed) + 2} | set(range(options.get("peptideLengthMin") or 0,
                                                 (options.get("peptideLengthMax") or -1) + 1))
        on_anchor = sorted(int(item["position"]) for item in fixed
                           if isinstance(item, dict) and item.get("position") in anchors)
        if on_anchor:
            raise ValueError(f"Positions {on_anchor} are Cys anchors of the bicyclic peptide and cannot hold "
                             "a fixed residue.")
        check_rfd4_fixed_residues(fixed)
        return
    if not fixed:
        return
    check_rfd4_fixed_residues(fixed)
    low, high = options.get("peptideLengthMin"), options.get("peptideLengthMax")
    length = low if isinstance(low, int) and low > 0 else (
        high if isinstance(high, int) and high > 0 else RFD4_BINDER_LENGTH[0])
    last = max(int(item.get("position") or 0) for item in fixed if isinstance(item, dict))
    if not RFD4_BINDER_LENGTH[0] <= length <= RFD4_BINDER_LENGTH[1]:
        raise ValueError(
            f"RFD4 designs peptides of {RFD4_BINDER_LENGTH[0]}-{RFD4_BINDER_LENGTH[1]} residues; a peptide with "
            f"fixed residues needs peptideLengthMin in that range (got {length}).")
    if length < last:
        raise ValueError(
            f"peptideLengthMin={length} ends before the last fixed residue at position {last}.")


def validate_peptide_design(fields, files):
    options = fields.get("peptide_design_options")
    if not isinstance(options, dict) or not options:
        raise ValueError("Provide peptide_design_options as a JSON object.")
    chain = fields.get("peptide_design_target_chain")
    if not isinstance(chain, str) or not chain.strip():
        raise ValueError("Set peptide_design_target_chain to the target chain in the YAML.")
    mode = options.get("peptideDesignMode") or "linear"
    if mode not in ("linear", "cyclic", "bicyclic"):
        raise ValueError("Select a peptideDesignMode of linear, cyclic or bicyclic.")
    proposer, scorer = peptide_engines(fields, options)
    docking = options.get("peptideDockingMode", "fixed")
    if docking not in ("fixed", "fit"):
        raise ValueError("Invalid peptideDockingMode.")
    if docking == "fit" and (
        proposer != "esm3" or fields["backend"] != "protenix2dock" or options.get("peptideChirality") != "d"
    ):
        raise ValueError("Fit requires D-peptide design with ESM3 and Protenix2Dock.")
    if mode != "linear" and scorer not in PROTENIX_ENGINES:
        raise ValueError("Cyclic and bicyclic design need a Protenix scoring engine: protenix or protenix2dock.")
    solubility = options.get("peptideSolubility", False)
    oral = options.get("peptideOralDelivery", False)
    if not isinstance(solubility, bool) or not isinstance(oral, bool):
        raise ValueError("peptideSolubility and peptideOralDelivery must be booleans.")
    if (solubility or oral) and mode == "linear":
        raise ValueError("Permeability and solubility ranking require a cyclic or bicyclic peptide.")
    if oral and options.get("peptideChirality", "l") != "l":
        raise ValueError("Permeability requires L chirality.")
    if options.get("peptideChirality") == "d" and fields["backend"] == "protenix":
        raise ValueError("Use Protenix2Dock for D-peptide design with Protenix.")
    if oral and scorer not in PROTENIX_ENGINES:
        raise ValueError("Permeability requires a Protenix scoring engine.")
    if proposer == "rfd4":
        validate_rfd4_design(files, options, mode)
    reference = options.get("peptideInitialSequence")
    use_reference = options.get("peptideUseInitialSequence", False)
    if not isinstance(use_reference, bool):
        raise ValueError("peptideUseInitialSequence must be a boolean.")
    if use_reference:
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("Provide peptideInitialSequence for reference design.")
        if oral and set(reference.strip().upper()) - STANDARD_RESIDUES:
            raise ValueError("Provide a standard amino acid sequence for permeability screening.")
    elif reference:
        raise ValueError("Enable peptideUseInitialSequence or remove peptideInitialSequence.")
    profile = oral and proposer == "esm3"
    low, high = options.get("peptideLengthMin"), options.get("peptideLengthMax")
    if profile or mode == "bicyclic" or low is not None or high is not None:
        if proposer == "rfd4" and mode != "bicyclic" and options.get("peptideFixedModifications"):
            if type(low) is not int or low <= 0:
                raise ValueError("RFD4 designs a peptide with fixed residues at one length: set peptideLengthMin.")
        elif type(low) is not int or type(high) is not int or not 0 < low <= high:
            raise ValueError("Set positive integer peptideLengthMin and peptideLengthMax in order.")
    if mode == "bicyclic":
        mask = str(options.get("peptideSequenceMask") or "").strip().upper()
        if not mask or not (options.get("peptidePocketResidues") or options.get("peptidePocketCenter")):
            raise ValueError("Bicyclic design requires a sequence mask and pocket residues or center.")
        fixed = len(mask.replace("X", "")) if oral or solubility else len(mask)
        if fixed and low < fixed + 7:
            raise ValueError("Bicyclic length must allow seven residues beyond the seed.")
    pool = validate_peptide_residues(fields, options, low or options.get("peptideBinderLength", 20))
    if profile:
        minimum = 8 if mode == "bicyclic" else 6
        if not minimum <= low <= high <= 12:
            raise ValueError("The ESM3 permeability profile designs cyclic (6–12) or bicyclic (8–12) peptides.")
        lower = options.get("peptideNonNaturalMin", 0)
        upper = options.get("peptideNonNaturalMax", 0)
        if type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper <= high:
            raise ValueError("Invalid non-natural residue count range.")
        if upper and not any(row.get("kind") in ("preset", "custom") for row in pool):
            raise ValueError("Select non-natural residues in peptideResiduePool.")


def load_submission(path, project_id):
    spec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or set(spec) - {"workflow", "fields", "files"}:
        raise ValueError("Expected a manifest object with workflow, fields and files.")
    workflow = spec.get("workflow")
    if not isinstance(workflow, str) or workflow not in WORKFLOWS:
        raise ValueError("Select prediction, peptide_design, virtual_screening or affinity.")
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
    if workflow == "prediction":
        if "seed" in fields and (type(fields["seed"]) is not int or fields["seed"] < 0):
            raise ValueError("fields.seed must be a non-negative integer.")
        if "protenix2dock_mode" in fields:
            mode = fields["protenix2dock_mode"]
            if backend != "protenix2dock" or mode not in ("fixed", "fit", "score"):
                raise ValueError("protenix2dock_mode requires backend protenix2dock and one of fixed, fit or score.")
            if mode in ("fit", "score") and not files.get("template_files"):
                raise ValueError(f"{mode} requires template_files.")
    if workflow == "affinity":
        mode = fields.get("mode")
        if mode not in AFFINITY_MODES:
            raise ValueError("Set fields.mode to one of: " + ", ".join(AFFINITY_MODES) + ".")
        validate_affinity(fields, files)

    fields = dict(fields)
    if workflow == "peptide_design":
        validate_peptide_design(fields, files)
    if project_id:
        fields["project_id"] = project_id
    if endpoint == "/predict":
        fields["workflow"] = workflow
    form = []
    for name, value in fields.items():
        if name == "peptide_design_options" or (name == "custom_ccd_molecules" and isinstance(value, list)):
            value = json.dumps(value, allow_nan=False, separators=(",", ":"))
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
    direct = ["--noproxy", "*"] if local_gateway(urlsplit(url).hostname) else []
    result = subprocess.run(
        [curl, "-q", *direct, "--config", "-", "--silent", "--show-error", "--globoff",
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


def local_gateway(host):
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or any(address in block for block in PRIVATE_IPV4)


def validate_api_base(base):
    parts = urlsplit(base)
    if (parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(char.isspace() for char in base)):
        raise ValueError("Set VBIO_API_BASE to the full gateway base from Command Builder.")
    try:
        parts.port
    except ValueError:
        raise ValueError("VBIO_API_BASE contains an invalid port.") from None
    if parts.scheme == "http" and not local_gateway(parts.hostname):
        raise ValueError("Use HTTPS for API Access gateways outside localhost or a private IPv4 network.")


def read_connection(from_stdin):
    if from_stdin:
        return parse_connection(sys.stdin.read()), "--connection-stdin"
    settings = {key: os.environ.get(key, "").strip() for key in CONNECTION_KEYS}
    if any(settings.values()):
        return settings, "environment"
    return read_saved_connection()


def parse_connection(text):
    try:
        settings = json.loads(text)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Expected a connection JSON object holding VBIO_API_BASE, VBIO_PROJECT_ID "
                         "and VBIO_API_TOKEN.") from None
    if not isinstance(settings, dict) or settings.keys() - set(CONNECTION_KEYS):
        raise ValueError("Connection JSON accepts only VBIO_API_BASE, VBIO_PROJECT_ID and VBIO_API_TOKEN.")
    if any(not isinstance(value, str) for value in settings.values()):
        raise ValueError("Connection values must be strings.")
    return {key: settings.get(key, "").strip() for key in CONNECTION_KEYS}


def connection_file():
    return Path(os.environ.get("VBIO_CONNECTION_FILE") or Path.home() / ".vbio" / "connection.json").expanduser()


def read_saved_connection():
    path = connection_file()
    if not path.is_file():
        return dict.fromkeys(CONNECTION_KEYS, ""), "environment"
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{path} is readable by other users. Save the connection again with connection save.")
    return parse_connection(path.read_text(encoding="utf-8")), str(path)


def requested_connection():
    if not sys.stdin.isatty():
        return parse_connection(sys.stdin.read())
    settings = {}
    for key in CONNECTION_KEYS:
        print(f"{key}: ", end="", file=sys.stderr, flush=True)
        settings[key] = getpass.getpass("") if key == "VBIO_API_TOKEN" else input()
    return {key: value.strip() for key, value in settings.items()}


def save_connection(settings):
    path = connection_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        pending = Path(folder) / "connection.json"
        pending.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        pending.chmod(0o600)
        pending.replace(path)
    return path


def missing_connection(conn):
    names = ", ".join(conn.missing)
    if conn.source == "environment":
        return f"Set these Command Builder environment variables: {names}."
    return f"The connection from {conn.source} lacks {names}. Save a complete one with connection save."


def read_json(url, token, form=(), timeout=300):
    with tempfile.TemporaryDirectory() as directory:
        body = Path(directory) / "response"
        request(url, token, body, form, timeout)
        try:
            return json.loads(body.read_text(encoding="utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("Gateway response is not JSON. Check the Command Builder API base.") from None


def post_json(url, token, payload, timeout=300):
    return read_json(url, token, ["--header", "Content-Type: application/json", "--data-binary", json.dumps(payload)],
                     timeout=timeout)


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


def chosen_format(output, flag):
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


def upload_workspace(conn, archive_path, timeout=300):
    source = archive_path.expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"Workspace archive does not exist: {source}")
    validate_workspace_archive(source, for_import=True)
    form = [
        "--form-string", f"project_id={conn.project}",
        "--form", f"file={curl_upload(source)}",
    ]
    return read_json(f"{conn.base}/workspaces/import", conn.token, form, timeout=timeout)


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


def task_key(conn, task_id):
    return (conn.base, conn.project, task_id)


def read_statuses(conn, task_ids, timeout=300):
    response = post_json(f"{conn.base}/status/batch?{project_query(conn.project)}", conn.token,
                         {"task_ids": list(task_ids)}, timeout)
    statuses = response.get("statuses") if isinstance(response, dict) else None
    if not isinstance(statuses, list):
        raise ValueError("The gateway returned no status list.")
    return {str(entry.get("task_id")): entry for entry in statuses if isinstance(entry, dict)}


def record_statuses(conn, keys):
    statuses = read_statuses(conn, [key[2] for key in keys], timeout=120)
    receipts = []
    for key in keys:
        if key[2] not in statuses:
            raise ValueError(f"The gateway returned no status for {key[2]}.")
        receipts.append(remember(conn, key, status_checked_at=now(),
                                 **summarize_status(statuses[key[2]], key[2], conn.token)))
    return receipts


def refresh_group(conn, keys):
    try:
        return len(record_statuses(conn, keys)), []
    except (GatewayError, NetworkError, ValueError):
        checked, failures = 0, []
        for key in keys:
            try:
                status_for(conn, key, timeout=60)
                checked += 1
            except (GatewayError, NetworkError, ValueError) as error:
                failures.append(f"{key[2]}: {error}")
        return checked, failures


def refresh_workspace(conn):
    active = [record for record in conn.history.records()
              if str(record.get("state") or "").upper() not in TERMINAL_STATES]
    current = [record for record in active if record.get("api_base") == conn.base]
    checked, failures = 0, []
    by_project = {}
    for record in current:
        project = str(record.get("project_id") or "")
        by_project.setdefault(project, []).append(task_key(conn, str(record.get("task_id") or "")))
    for project in sorted(by_project):
        keys = by_project[project]
        for start in range(0, len(keys), STATUS_BATCH_SIZE):
            done, failed = refresh_group(conn._replace(project=project), keys[start:start + STATUS_BATCH_SIZE])
            checked += done
            failures.extend(failed)
    print(f"Refreshed {checked}/{len(current)} active task(s) recorded for the configured gateway.", file=sys.stderr)
    if failures:
        print("Not refreshed: " + "; ".join(failures), file=sys.stderr)
    if len(active) > len(current):
        print(
            f"{len(active) - len(current)} active task(s) recorded for other gateways were left as last observed; "
            "read them with their original connection.", file=sys.stderr)


def remember(conn, key, **fields):
    fields = {name: redact(value, conn.token) if isinstance(value, str) else value for name, value in fields.items()}
    try:
        return conn.history.save(*key, **fields)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"V-Bio: Could not save the local task record: {error}", file=sys.stderr)
        return {"api_base": key[0], "project_id": key[1], "task_id": key[2], **fields}


def status_for(conn, key, timeout=300):
    response = read_json(task_url(*key, "status"), conn.token, timeout=timeout)
    receipt = remember(conn, key, status_checked_at=now(), **summarize_status(response, key[2], conn.token))
    return response, receipt


def wait_for_result(conn, key, output, interval, wait_seconds, *, archive_format="zip"):
    deadline = time.monotonic() + wait_seconds
    last_state = None
    last_update = None
    last_error = None
    kind, path_field = download_spec(archive_format)
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            if last_state != "SUCCESS":
                receipt = status_for(conn, key, timeout=min(300, remaining))[1]
                last_state = receipt["state"]
                update = tuple(receipt.get(field) for field in (
                    "state", "status_message", "progress_percent", "estimated_remaining_seconds",
                ))
                if update != last_update:
                    emit(receipt, conn.token)
                    last_update = update
                if last_state in TERMINAL_STATES and last_state != "SUCCESS":
                    return EXIT_TASK_FAILED
            if last_state == "SUCCESS" and (remaining := deadline - time.monotonic()) > 0:
                saved = receipt.get(path_field)
                if output is None and saved and zipfile.is_zipfile(saved):
                    emit(receipt, conn.token)
                    return 0
                path = save_result(
                    task_url(*key, kind),
                    conn.token,
                    key[2],
                    output,
                    min(300, remaining),
                    archive_format=archive_format,
                )
                result = remember(conn, key, **{path_field: path, "downloaded_at": now()})
                emit(result, conn.token)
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
    emit(outcome, conn.token)
    return EXIT_WAIT_ENDED


EPILOG = """\
exit codes: 0 ok, 1 error, 3 the task ended in FAILURE or REVOKED, 4 the wait budget ended,
            64 usage error, 130 interrupted
examples:
  vbio.py connection save < connection.json
  vbio.py project
  vbio.py submit draft.json --dry-run
  vbio.py submit draft.json --approved-preview <preview_id>
  vbio.py status <task_id> [<task_id> ...]
  vbio.py wait <task_id> --format vbio
  vbio.py cancel <task_id> --yes

connection: VBIO_API_BASE, VBIO_PROJECT_ID and VBIO_API_TOKEN from the environment, or
            --connection-stdin before the command with a JSON object holding the three, or
            the file saved by connection save when the environment holds none of them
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
    connection = commands.add_parser("connection", help="Save or remove the connection used when the environment holds none.")
    connection.add_argument("action", choices=("save", "clear"))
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


def connect(history, from_stdin):
    settings, source = read_connection(from_stdin)
    token = settings["VBIO_API_TOKEN"]
    if token.startswith("<") and token.endswith(">"):
        token = settings["VBIO_API_TOKEN"] = ""
    return Connection(
        history, settings["VBIO_API_BASE"].rstrip("/"), settings["VBIO_PROJECT_ID"], token,
        [key for key, value in settings.items() if not value], source,
    )


def require_connection(conn):
    if conn.missing:
        raise ValueError(missing_connection(conn))
    validate_api_base(conn.base)
    if not conn.token or not conn.token.isascii() or any(not 33 <= ord(char) <= 126 for char in conn.token):
        raise ValueError("Set a valid VBIO_API_TOKEN in the environment of the assistant.")


def command_submit(conn, args):
    route, form, preview = load_submission(args.manifest, conn.project or None)
    if args.approved_preview and args.approved_preview != preview_id(preview, conn.base):
        raise ValueError("The approved preview is stale. Preview the current plan and confirm it again.")
    try:
        response = read_json(conn.base + route, conn.token, form)
    except GatewayError as error:
        if error.status.startswith(("3", "4")) and error.status != "408":
            raise
        raise ValueError(f"{error} {UNCONFIRMED_SUBMISSION}") from error
    except (OSError, ValueError) as error:
        raise ValueError(f"{error} {UNCONFIRMED_SUBMISSION}") from error
    task_id = response.get("task_id") if isinstance(response, dict) else None
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError(f"Submission response lacks task_id. {UNCONFIRMED_SUBMISSION}")
    fields = preview["fields"]
    remember(conn, task_key(conn, task_id.strip()), state="ACCEPTED", submitted_at=now(),
             workflow=fields.get("workflow", "affinity"), backend=fields["backend"],
             task_name=str(fields.get("task_name", "")))
    emit(response, conn.token)


def preview_submission(conn, args):
    _, _, preview = load_submission(args.manifest, conn.project or None)
    preview["preview_id"] = preview_id(preview, conn.base)
    preview["missing_environment"] = conn.missing
    emit(preview, conn.token, 2)


def command_connection(args):
    if args.action == "clear":
        path = connection_file()
        existed = path.is_file()
        if existed:
            path.unlink()
        emit({"cleared": str(path), "existed": existed}, "")
        return 0
    settings = requested_connection()
    missing = [key for key, value in settings.items() if not value]
    if missing:
        raise ValueError("The connection lacks " + ", ".join(missing) + ".")
    validate_api_base(settings["VBIO_API_BASE"])
    emit({"saved": str(save_connection(settings)), "VBIO_API_BASE": settings["VBIO_API_BASE"],
          "VBIO_PROJECT_ID": settings["VBIO_PROJECT_ID"]}, settings["VBIO_API_TOKEN"])
    return 0


def command_project(conn, args):
    emit(read_json(f"{conn.base}/project?{project_query(conn.project)}", conn.token), conn.token)


def command_capabilities(conn, args):
    emit(read_json(f"{conn.base}/capabilities?{project_query(conn.project)}", conn.token), conn.token)


def command_residues(conn, args):
    payload = {"backend": args.backend,
               "molecules": json.loads(args.molecules.read_text(encoding="utf-8"))}
    emit(post_json(f"{conn.base}/ccd/resolve?{project_query(conn.project)}", conn.token, payload), conn.token)


def command_import(conn, args):
    response = upload_workspace(conn, args.archive)
    task_id = response.get("task_id") if isinstance(response, dict) else None
    if isinstance(task_id, str) and task_id.strip():
        remember(
            conn,
            task_key(conn, task_id.strip()),
            state=str(response.get("state") or "SUCCESS").upper(),
            workflow=str(response.get("workflow") or ""),
            backend=str(response.get("backend") or ""),
            task_name=str(response.get("name") or ""),
            workspace_path=str(args.archive.expanduser().resolve()),
            imported_at=now(),
        )
    emit(response, conn.token)


def command_stats(conn, args):
    refresh_workspace(conn)
    print(render_stats(conn.history.records()))


def requested_keys(conn, args):
    given = args.task_id if isinstance(args.task_id, list) else [args.task_id]
    if any(not task_id.strip() for task_id in given):
        raise ValueError("Pass the task ID from the submission receipt.")
    return list(dict.fromkeys(task_key(conn, task_id.strip()) for task_id in given))


def command_status(conn, args):
    for receipt in record_statuses(conn, requested_keys(conn, args)):
        emit(receipt, conn.token)


def remove_task(conn, args, key):
    if not args.yes:
        raise ValueError(f"Pass --yes once the user has confirmed the {args.operation} of {key[2]}.")
    query = urlencode({"project_id": conn.project, "operation_mode": args.operation})
    read_json(f"{conn.base}/tasks/{quote(key[2], safe='')}?{query}", conn.token, ["--request", "DELETE"])


def command_cancel(conn, args):
    key = requested_keys(conn, args)[0]
    remove_task(conn, args, key)
    emit(status_for(conn, key, timeout=60)[1], conn.token)


def command_delete(conn, args):
    key = requested_keys(conn, args)[0]
    remove_task(conn, args, key)
    emit(remember(conn, key, state="DELETED", deleted_at=now()), conn.token)


def command_wait(conn, args):
    if args.interval < 1 or args.timeout < 1:
        raise ValueError("Wait interval and timeout must be positive seconds.")
    key = requested_keys(conn, args)[0]
    return wait_for_result(conn, key, args.output, args.interval, args.timeout,
                           archive_format=chosen_format(args.output, args.format))


def command_metrics(conn, args):
    emit({"metrics": read_compact_metrics(task_url(*requested_keys(conn, args)[0], "view"), conn.token)}, conn.token)


def download(conn, key, output, archive_format):
    kind, path_field = download_spec(archive_format)
    path = save_result(task_url(*key, kind), conn.token, key[2], output, archive_format=archive_format)
    remember(conn, key, **{path_field: path, "downloaded_at": now()})
    print(path)


def command_results(conn, args):
    key = requested_keys(conn, args)[0]
    download(conn, key, args.output, chosen_format(args.output, args.format))


def command_workspace(conn, args):
    key = requested_keys(conn, args)[0]
    download(conn, key, args.output, chosen_format(args.output, "vbio"))


def command_screening(conn, args):
    emit(read_json(task_url(*requested_keys(conn, args)[0], "screening"), conn.token), conn.token)


COMMANDS = {
    "submit": command_submit,
    "project": command_project,
    "capabilities": command_capabilities,
    "residues": command_residues,
    "stats": command_stats,
    "import": command_import,
    "status": command_status,
    "cancel": command_cancel,
    "delete": command_delete,
    "wait": command_wait,
    "metrics": command_metrics,
    "results": command_results,
    "workspace": command_workspace,
    "screening": command_screening,
}


def main():
    args = build_parser().parse_args()
    try:
        history = TaskHistory(Path.cwd())
        if args.operation == "tasks":
            print(json.dumps(history.records(), ensure_ascii=False))
            return 0
        if args.operation == "stats" and not args.refresh:
            print(render_stats(history.records()))
            return 0
        if args.operation == "connection":
            return command_connection(args)
        conn = connect(history, args.connection_stdin)
        if args.operation == "submit" and args.dry_run:
            preview_submission(conn, args)
            return 0
        require_connection(conn)
        return COMMANDS[args.operation](conn, args) or 0
    except KeyboardInterrupt:
        print("V-Bio: Stopped waiting locally. Check the task again using the same ID.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"V-Bio: {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
