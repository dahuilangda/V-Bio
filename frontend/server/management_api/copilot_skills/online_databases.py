from __future__ import annotations

import copy
import email.utils
import json
from concurrent.futures import ThreadPoolExecutor
import os
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, urlparse

import requests


_HOST_RATE_SECONDS: Dict[str, float] = {
    "www.ebi.ac.uk": 1.0,
    "eutils.ncbi.nlm.nih.gov": 0.34,
    "pubchem.ncbi.nlm.nih.gov": 0.25,
    "rest.uniprot.org": 0.25,
    "alphafold.ebi.ac.uk": 0.34,
    "data.rcsb.org": 0.25,
    "search.rcsb.org": 0.25,
    "clinicaltrials.gov": 0.25,
}
_DEFAULT_RATE_SECONDS = 0.0
_NCBI_KEYED_RATE_SECONDS = 0.11


@dataclass(frozen=True)
class OnlineSkillDefinition:
    name: str
    description: str
    input_schema: Dict[str, Any]
    accepts_non_english_input: bool = False
    scoped: bool = False


def _required_string(arguments: Dict[str, Any], key: str, *, label: str) -> str:
    """Return a trimmed non-empty string argument, or raise ValueError."""
    value = str(arguments.get(key) or "").strip()
    if not value:
        raise ValueError(f"{label} requires a non-empty {key}.")
    return value


def _resolve_size(arguments: Dict[str, Any], default: int) -> int:
    """Clamp a skill's optional ``size`` argument to the shared [1, 10] result window."""
    raw = arguments.get("size")
    try:
        return max(1, min(10, int(raw))) if raw is not None else default
    except (TypeError, ValueError):
        return default


def _pubdate_year(value: Any) -> str:
    """Extract the first whitespace/delimiter token of a PubMed pubdate as the year."""
    parts = str(value or "").split()
    return parts[0].split(";")[0] if parts else ""


def _is_http_status(exc: Exception, status: int) -> bool:
    """Return whether a fetch RuntimeError reports the given HTTP status."""
    return str(exc).startswith(f"HTTP {status}")


class OnlineDatabaseSkills:
    """Registry of read-only, atomic online-database skills."""

    def __init__(
        self,
        *,
        session: requests.Session,
        timeout_seconds: float = 8.0,
        cache_ttl_seconds: float = 600.0,
        contact_email: str = "",
        ncbi_email: str = "",
        ncbi_api_key: str = "",
        access_check: Optional[Callable[[str, str, Dict[str, Any]], bool]] = None,
    ) -> None:
        self._session = session
        self._access_check = access_check
        self._timeout_seconds = max(1.0, min(30.0, float(timeout_seconds)))
        self._cache_ttl_seconds = max(1.0, min(3600.0, float(cache_ttl_seconds)))
        self._cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()
        self._host_next_allowed: Dict[str, float] = {}
        self._rate_lock = threading.Lock()
        self._definitions: Dict[str, OnlineSkillDefinition] = {}
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        self._proxies: Optional[Dict[str, str]] = None
        self._contact_email = (
            contact_email.strip()
            or os.environ.get("VBIO_COPILOT_CONTACT_EMAIL", "").strip()
        )
        self._ncbi_email = (
            ncbi_email.strip()
            or os.environ.get("VBIO_COPILOT_NCBI_EMAIL", "").strip()
            or self._contact_email
        )
        self._ncbi_api_key = (
            ncbi_api_key.strip()
            or os.environ.get("VBIO_COPILOT_NCBI_API_KEY", "").strip()
        )
        self._register_builtin_skills()

    @property
    def definitions(self) -> List[OnlineSkillDefinition]:
        return list(self._definitions.values())

    def register(
        self,
        definition: OnlineSkillDefinition,
        handler: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> None:
        normalized_name = str(definition.name or "").strip()
        if not normalized_name:
            raise ValueError("Online skill name is required.")
        self._definitions[normalized_name] = definition
        self._handlers[normalized_name] = handler

    def execute(self, name: str, arguments: Dict[str, Any], caller: str = "") -> Dict[str, Any]:
        normalized_name = str(name or "").strip()
        handler = self._handlers.get(normalized_name)
        if handler is None:
            raise ValueError(f"Unknown online skill: {normalized_name}")
        normalized_arguments = arguments if isinstance(arguments, dict) else {}
        if self._definitions[normalized_name].scoped and not self._in_reach(caller, normalized_name, normalized_arguments):
            raise PermissionError(f"{normalized_name} refused: this account cannot reach the requested record.")
        cache_key = json.dumps(
            {"skill": normalized_name, "arguments": normalized_arguments},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        now = time.monotonic()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached and cached[0] > now:
                return copy.deepcopy(cached[1])
            if cached:
                self._cache.pop(cache_key, None)
        result = handler(normalized_arguments)
        with self._cache_lock:
            if len(self._cache) >= 512:
                oldest_key = min(self._cache, key=lambda key: self._cache[key][0])
                self._cache.pop(oldest_key, None)
            self._cache[cache_key] = (time.monotonic() + self._cache_ttl_seconds, copy.deepcopy(result))
        return result

    def _in_reach(self, caller: str, name: str, arguments: Dict[str, Any]) -> bool:
        return bool(caller) and self._access_check is not None and bool(self._access_check(caller, name, arguments))

    def _register_builtin_skills(self) -> None:
        identifier_schema = {
            "type": "object",
            "properties": {"identifier": {"type": "string", "minLength": 1, "maxLength": 512}},
            "required": ["identifier"],
            "additionalProperties": False,
        }
        self.register(
            OnlineSkillDefinition(
                name="uniprot.search",
                description=(
                    "Search UniProtKB and return ranked candidate entries with accession, gene name, protein name, "
                    "organism, and sequence. Use UniProt field syntax for precision — the valid field names are "
                    "gene, protein_name, organism_name, organism_id (a numeric taxonomy id), accession, and "
                    "reviewed; combine fields with AND. Any other field name makes the source reject the whole "
                    "query with an error. Add an explicit organism filter when the entity exists in multiple "
                    "species, and request reviewed entries when curated data is required. An unstated organism "
                    "is an unresolved choice, never a default: query without the organism filter and resolve "
                    "the organism — and the isoform, when the gene names a family — through the user's choice; "
                    "every candidate you present must state its organism and isoform from the record. Never send a bare gene "
                    "name or protein name without field syntax — it returns irrelevant matches across all organisms. "
                    "BOUNDARY: UniProt returns SEQUENCES and protein metadata. Choose it when the consuming field "
                    "needs an amino-acid sequence; when the consuming field needs a 3D structure, use rcsb.search "
                    "(experimental) or alphafold.resolve (predicted) instead. The query must be in English — a "
                    "query in another language returns irrelevant or no matches; convert it with translate.to_english "
                    "first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 512},
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            self._search_uniprot,
        )
        self.register(
            OnlineSkillDefinition(
                name="uniprot.resolve",
                description=(
                    "Resolve one UniProt accession or entry name to its authoritative protein sequence and "
                    "metadata, with the record's organism and gene name stated. The accession must already be "
                    "pinned to one organism and isoform — resolve an ambiguous gene with uniprot.search first "
                    "and let the user choose. Verify the returned organism against the user's intent before "
                    "consuming the sequence. Returns no results when the record does not exist. BOUNDARY: "
                    "returns SEQUENCES and protein metadata; a consuming field that needs a 3D structure wants "
                    "rcsb.search (experimental) or alphafold.resolve (predicted) instead."
                ),
                input_schema=identifier_schema,
            ),
            self._resolve_uniprot,
        )
        self.register(
            OnlineSkillDefinition(
                name="pubchem.search",
                description=(
                    "Look up one PubChem compound and return its SMILES, molecular formula, InChIKey, and InChI. "
                    "Choose the namespace that matches the identifier: 'name' for a compound name, trade name, "
                    "synonym, or registry number (vendor / CAS / internal compound codes resolve as names); 'cid' "
                    "for a numeric PubChem CID; 'smiles' for a SMILES string; 'inchi' for an InChI string; "
                    "'inchikey' for an InChIKey. Defaults to 'name'. Returns no results when there is no "
                    "authoritative match. BOUNDARY: use this to resolve a molecule the user referred to by "
                    "anything other than a SMILES string. When the user already provides a SMILES, no lookup is "
                    "needed — pass the SMILES to the consuming field directly. Never read a compound's identity, "
                    "correctness, or properties out of a SMILES string — inference from SMILES is unreliable; a "
                    "SMILES is an authoritative key only when this lookup (or the user) produced it, so never "
                    "state or imply one is 'ready to use' before the lookup has run. A compound's SMILES is a "
                    "retrieved value, never recalled from memory: writing one from model knowledge — in a "
                    "message, a question, or an operation — is fabrication; resolve the compound here first. "
                    "The identifier must be in "
                    "English (or a registry number): a name in another language returns no match — convert it "
                    "with translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "identifier": {"type": "string", "minLength": 1, "maxLength": 512},
                        "namespace": {
                            "type": "string",
                            "enum": ["name", "cid", "smiles", "inchi", "inchikey"],
                        },
                    },
                    "required": ["identifier"],
                    "additionalProperties": False,
                },
            ),
            self._search_pubchem,
        )
        self.register(
            OnlineSkillDefinition(
                name="rcsb.resolve",
                description=(
                    "Resolve one RCSB PDB identifier to authoritative entry metadata (title with organism, "
                    "method, resolution) and structure file links. The entry's title states its organism and "
                    "the protein it contains — verify both against the user's intent before consuming the "
                    "structure. Returns no results when the id does not exist. BOUNDARY: resolves an EXACT id "
                    "only; find structures by name with rcsb.search."
                ),
                input_schema=identifier_schema,
            ),
            self._resolve_rcsb,
        )
        self.register(
            OnlineSkillDefinition(
                name="rcsb.search",
                description=(
                    "Search RCSB PDB by free text (protein or gene name, organism, complex description) and return "
                    "ranked matching structure entries with title, experimental method, resolution, and download "
                    "links. Use this to FIND structures by name; use rcsb.resolve only for an exact PDB id. Put "
                    "the organism into the search text alongside the protein name so the correct species' entries "
                    "rank first; an unstated organism is an unresolved choice, never a default: search without "
                    "it and resolve the organism — and the isoform, when the name is a gene family — through "
                    "the user's choice among the returned entries: every entry you offer must state its "
                    "organism and isoform from its title. Never assume an unstated organism. Returns no results when there is no match. BOUNDARY: RCSB returns experimental "
                    "3D STRUCTURE entries — choose it when the consuming field needs a structure file (a "
                    "receptor / target structure, a template); when the consuming field needs only an amino-acid "
                    "sequence, use uniprot instead. When several entries match, never select one silently: ask "
                    "the user a choice question listing the entries (pdb id, title, method, resolution) and use "
                    "only the entry the user picks. The search text must be in English; convert a non-English "
                    "name with translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "minLength": 1, "maxLength": 512},
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["text"],
                    "additionalProperties": False,
                },
            ),
            self._search_rcsb,
        )
        self.register(
            OnlineSkillDefinition(
                name="alphafold.resolve",
                description=(
                    "Resolve one UniProt accession to its AlphaFold DB predicted structure: model confidence "
                    "(pLDDT), organism and gene, and PDB / mmCIF download links. Use a UniProt accession, not "
                    "a gene name — the accession must already be pinned to one organism and isoform (resolve "
                    "an ambiguous gene with uniprot.search first and let the user choose), and the returned "
                    "record's organism must be verified against the user's intent before the model is used. "
                    "BOUNDARY: this returns a PREDICTED monomer model, not an experimental structure — choose it "
                    "when the user accepts a predicted model, or when no experimental structure exists for the "
                    "protein; prefer rcsb.search when an experimental structure is required."
                ),
                input_schema=identifier_schema,
            ),
            self._resolve_alphafold,
        )
        self.register(
            OnlineSkillDefinition(
                name="chembl.bioactivity",
                description=(
                    "Compound-directed bioactivity: given a COMPOUND (drug name / ChEMBL molecule), return the "
                    "TARGETS it hits ranked by measured potency (IC50 / Ki / Kd / EC50). The resolver matches "
                    "the name to ChEMBL's best-ranked molecule and echoes its identity in 'compound' — verify "
                    "that identity (name, ChEMBL id) against the user's intent before using the activities; "
                    "when it differs, resolve the compound with pubchem.search or restate the query. For the "
                    "inverse direction — find compounds for a target — use chembl.target_activity instead. "
                    "Returns no results when the compound or its activity is unknown. The query must be in "
                    "English — convert a non-English name with translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 512},
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            self._chembl_bioactivity,
        )
        self.register(
            OnlineSkillDefinition(
                name="chembl.target_activity",
                description=(
                    "Target-directed bioactivity: find known active compounds (inhibitors / ligands) for a "
                    "biological TARGET and return them ranked by measured potency (IC50 / Ki / Kd / EC50), each "
                    "with name and canonical SMILES. Resolve the target one of three ways, most precise first: "
                    "(1) a UniProt accession in 'accession' — resolve a gene symbol to its accession with "
                    "uniprot.search first, then pass that accession here; (2) a ChEMBL target id in "
                    "'target_chembl_id'; (3) a free-text protein name in 'query' alone, matched on ChEMBL's "
                    "preferred name (gene symbols rarely match — prefer the accession path). An unstated "
                    "organism is an unresolved choice, never a default: the resolver ranks candidates by the "
                    "'organism' you pass and returns its best match with the target's organism stated — verify "
                    "the returned organism (and isoform, when the gene names a family) against the user's "
                    "intent before using the activities. Returns no results when the target or its activity "
                    "is unknown. The "
                    "query and organism must be in English — convert a non-English name with "
                    "translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 512,
                            "description": "The user-facing target label (name or gene symbol). Echoed in the result.",
                        },
                        "accession": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 64,
                            "description": "UniProt accession. Most precise target key.",
                        },
                        "target_chembl_id": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 64,
                            "description": "A ChEMBL target id, used directly when already known.",
                        },
                        "organism": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                            "description": "Organism scientific name used to rank matching targets; unstated is allowed — the best match is returned with its organism stated, for verification against the user's intent.",
                        },
                        "activity_type": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                            "description": "Comma-separated ChEMBL standard_type values (default IC50,Ki,Kd,EC50,AC50).",
                        },
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            self._chembl_target_activity,
        )
        self.register(
            OnlineSkillDefinition(
                name="pubmed.search",
                description=(
                    "Search PubMed for biomedical literature by free text and return matching articles with title, "
                    "first author, journal, year, and a PubMed link. Use this to find papers or evidence on a drug, "
                    "target, disease, or method. Returns no results when there is no match. The query "
                    "must be in English — convert a non-English term with translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 512},
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            self._search_pubmed,
        )
        self.register(
            OnlineSkillDefinition(
                name="clinicaltrials.search",
                description=(
                    "Search ClinicalTrials.gov for clinical trials by free text (drug name, disease, "
                    "intervention, sponsor) and return matching trials with NCT ID, title, phase, status, "
                    "conditions (first three listed), and a link. Use this to find clinical evidence or trial status. The "
                    "query must be in English — convert a non-English term with translate.to_english first."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 512},
                        "size": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            self._search_clinical_trials,
        )

    def _http_user_agent(self) -> str:
        agent = "V-Bio-Copilot/1.1 (read-only research lookups"
        if self._contact_email:
            agent += f"; contact: {self._contact_email}"
        return agent + ")"

    _RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
    _RETRY_MAX_ATTEMPTS = 4
    _RETRY_BACKOFF_SECONDS = 0.4
    _RETRY_BACKOFF_FACTOR = 2.5
    _RETRY_BACKOFF_CAP_SECONDS = 8.0
    _RETRY_AFTER_CAP_SECONDS = 8.0
    _NCBI_TOOL = "vbio-copilot"

    def _ncbi_ident_params(self) -> str:
        """URL fragment carrying NCBI's requested tool/email/api_key identification."""
        parts = [f"tool={quote(self._NCBI_TOOL, safe='')}"]
        if self._ncbi_email:
            parts.append(f"email={quote(self._ncbi_email, safe='')}")
        if self._ncbi_api_key:
            parts.append(f"api_key={quote(self._ncbi_api_key, safe='')}")
        return "&".join(parts)

    def _host_rate_interval(self, host: str) -> float:
        if host == "eutils.ncbi.nlm.nih.gov" and self._ncbi_api_key:
            return _NCBI_KEYED_RATE_SECONDS
        return _HOST_RATE_SECONDS.get(host, _DEFAULT_RATE_SECONDS)

    def _wait_for_host_rate(self, url: str) -> None:
        """Space requests to a host per its documented rate limit (reservation pattern)."""
        host = (urlparse(url).hostname or "").lower()
        interval = self._host_rate_interval(host)
        if interval <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            previous = self._host_next_allowed.get(host, 0.0)
            slot = max(now, previous)
            self._host_next_allowed[host] = slot + interval
            sleep_for = slot - now
        if sleep_for > 0:
            time.sleep(sleep_for)

    @staticmethod
    def _parse_retry_after(value: Any) -> Optional[float]:
        """Parse a Retry-After header (delta-seconds or HTTP-date) to a non-negative delay."""
        text = str(value or "").strip()
        if not text:
            return None
        try:
            return max(0.0, float(text))
        except ValueError:
            pass
        try:
            parsed = email.utils.parsedate_tz(text)
            if parsed is None:
                return None
            when = email.utils.mktime_tz(parsed)
            return max(0.0, when - time.time())
        except (TypeError, ValueError, OverflowError, OSError):
            return None

    def _retry_after_seconds(self, response: Any) -> Optional[float]:
        """The server-demanded wait for this response, capped to the turn's patience."""
        headers = getattr(response, "headers", None)
        if not hasattr(headers, "get"):
            return None
        delay = self._parse_retry_after(headers.get("Retry-After"))
        if delay is None:
            return None
        return min(delay, self._RETRY_AFTER_CAP_SECONDS)

    def _sleep_backoff(self, backoff: float) -> None:
        """Equal-jitter exponential backoff (AWS "Exponential Backoff and Jitter")."""
        time.sleep(backoff * 0.5 + random.uniform(0.0, backoff * 0.5))

    def _request_with_retry(self, method: str, url: str, *, data: str | None = None) -> Any:
        """Issue one HTTP request, retrying transient failures with bounded jittered backoff."""
        headers = {"Accept": "application/json", "User-Agent": self._http_user_agent()}
        if method != "GET":
            headers["Content-Type"] = "application/json"
        timeout = (5.0, self._timeout_seconds)
        backoff = self._RETRY_BACKOFF_SECONDS
        response: Any = None
        for attempt in range(self._RETRY_MAX_ATTEMPTS):
            self._wait_for_host_rate(url)
            try:
                if method == "GET":
                    response = self._session.get(url, headers=headers, timeout=timeout, proxies=self._proxies)
                else:
                    response = self._session.post(url, headers=headers, data=data, timeout=timeout, proxies=self._proxies)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
                if attempt + 1 == self._RETRY_MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"online source unreachable: {self._redact_url(url)} ({type(exc).__name__})") from exc
                self._sleep_backoff(backoff)
                backoff = min(backoff * self._RETRY_BACKOFF_FACTOR, self._RETRY_BACKOFF_CAP_SECONDS)
                continue
            status = int(getattr(response, "status_code", 0) or 0)
            if status in self._RETRYABLE_STATUS and attempt + 1 < self._RETRY_MAX_ATTEMPTS:
                wait = self._retry_after_seconds(response) if status in (429, 503) else None
                if wait is not None:
                    time.sleep(wait)
                else:
                    self._sleep_backoff(backoff)
                backoff = min(backoff * self._RETRY_BACKOFF_FACTOR, self._RETRY_BACKOFF_CAP_SECONDS)
                continue
            return response
        return response

    @staticmethod
    def _redact_url(url: str) -> str:
        from urllib.parse import urlparse, parse_qs

        parts = urlparse(url)
        query = parse_qs(parts.query)
        secret_keys = {"api_key", "email", "tool"}
        kept = "&".join(
            f"{key}={values[0]}" for key, values in sorted(query.items()) if key not in secret_keys
        )
        suffix = f"?{kept}" if kept else ""
        return f"{parts.scheme}://{parts.netloc}{parts.path}{suffix}"

    def _get_json(self, url: str) -> Dict[str, Any]:
        return self._fetch_json("GET", url)

    def _post_json(self, url: str, body: str) -> Dict[str, Any]:
        return self._fetch_json("POST", url, data=body)

    def _fetch_json(self, method: str, url: str, *, data: str | None = None) -> Dict[str, Any]:
        response = self._request_with_retry(method, url, data=data)
        if not response.ok:
            detail = " ".join(str(getattr(response, "text", "") or "").split())[:240]
            suffix = f": {detail}" if detail else ""
            status = int(getattr(response, "status_code", 0) or 0)
            if 400 <= status < 500 and status not in (404, 408, 429):
                raise RuntimeError(
                    f"HTTP {status}{suffix} — the source rejected the request as invalid. This is not an "
                    "outage: correct the request arguments (query syntax, field names, identifier format) "
                    "and retry under a new operation id."
                )
            raise RuntimeError(f"HTTP {status}{suffix}")
        if int(getattr(response, "status_code", 0) or 0) == 204:
            return {}
        try:
            payload = response.json()
        except ValueError as exc:
            preview = " ".join(str(getattr(response, "text", "") or "").split())[:120]
            raise RuntimeError(
                f"source returned a non-JSON response{f': {preview}' if preview else ' (empty body)'}"
            ) from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Online database returned a non-object JSON response.")
        return payload

    @staticmethod
    def _nested_text(value: Any, *paths: tuple[str, ...]) -> str:
        for path in paths:
            current = value
            for key in path:
                if not isinstance(current, dict):
                    current = None
                    break
                current = current.get(key)
            if isinstance(current, str) and current.strip():
                return current.strip()
        return ""

    def _search_uniprot(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = _required_string(arguments, "query", label="UniProt search")
        size_int = _resolve_size(arguments, 5)
        url = (
            "https://rest.uniprot.org/uniprotkb/search?query="
            f"{quote(query, safe='')}&format=json"
            "&fields=accession,id,gene_names,protein_name,organism_name,length,reviewed,sequence"
            f"&size={size_int}"
        )
        payload = self._get_json(url)
        raw_results = payload.get("results") if isinstance(payload.get("results"), list) else []
        results: List[Dict[str, Any]] = []
        for entry in raw_results:
            if not isinstance(entry, dict):
                continue
            accession = str(entry.get("primaryAccession") or "").strip().upper()
            if not accession:
                continue
            organism = entry.get("organism") if isinstance(entry.get("organism"), dict) else {}
            genes = entry.get("genes") if isinstance(entry.get("genes"), list) else []
            gene_name = (
                self._nested_text(genes[0], ("geneName", "value"))
                if genes and isinstance(genes[0], dict)
                else ""
            )
            description = entry.get("proteinDescription")
            protein_name = self._nested_text(description, ("recommendedName", "fullName", "value"))
            sequence_data = entry.get("sequence") if isinstance(entry.get("sequence"), dict) else {}
            reviewed = str(entry.get("entryType") or "").lower().startswith("uniprotkb reviewed")
            results.append(
                {
                    "accession": accession,
                    "entryName": str(entry.get("uniProtkbId") or accession).strip(),
                    "geneNames": gene_name,
                    "proteinName": protein_name or gene_name or accession,
                    "organism": str(organism.get("scientificName") or "").strip(),
                    "length": int(sequence_data.get("length") or 0),
                    "sequence": "".join(str(sequence_data.get("value") or "").split()).upper(),
                    "reviewed": reviewed,
                    "sourceUrl": f"https://www.uniprot.org/uniprotkb/{quote(accession, safe='-')}/entry",
                }
            )
        results.sort(key=lambda item: (not item["reviewed"], -int(item.get("length") or 0)))
        return {
            "source": "uniprot",
            "query": query,
            "count": len(results),
            "results": results,
        }

    def _resolve_uniprot(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        identifier = str(arguments.get("identifier") or "").strip()
        url = f"https://rest.uniprot.org/uniprotkb/{quote(identifier, safe='-')}.json"
        try:
            payload = self._get_json(url)
        except RuntimeError as exc:
            if _is_http_status(exc, 404):
                return {"source": "uniprot", "identifier": identifier, "count": 0, "results": []}
            raise
        sequence_data = payload.get("sequence") if isinstance(payload.get("sequence"), dict) else {}
        sequence = "".join(str(sequence_data.get("value") or "").split()).upper()
        if not sequence:
            raise RuntimeError("UniProt record does not contain a sequence.")
        genes = payload.get("genes") if isinstance(payload.get("genes"), list) else []
        gene_name = self._nested_text(genes[0], ("geneName", "value")) if genes and isinstance(genes[0], dict) else ""
        description = payload.get("proteinDescription")
        protein_name = self._nested_text(
            description,
            ("recommendedName", "fullName", "value"),
        )
        accession = str(payload.get("primaryAccession") or identifier).strip().upper()
        organism_payload = payload.get("organism") if isinstance(payload.get("organism"), dict) else {}
        organism = self._nested_text(organism_payload, ("scientificName",))
        return {
            "source": "uniprot",
            "identifier": accession,
            "sourceUrl": f"https://www.uniprot.org/uniprotkb/{quote(accession, safe='-')}/entry",
            "accession": accession,
            "organism": organism,
            "label": gene_name or accession,
            "entryName": str(payload.get("uniProtkbId") or accession).strip(),
            "proteinName": protein_name or gene_name or accession,
            "sequence": sequence,
        }

    def _search_pubchem(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        identifier = _required_string(arguments, "identifier", label="PubChem search")
        namespace = str(arguments.get("namespace") or "name").strip().lower()
        if namespace not in {"name", "cid", "smiles", "inchi", "inchikey"}:
            namespace = "name"
        property_names = "Title,CanonicalSMILES,IsomericSMILES,MolecularFormula,InChIKey,InChI"
        url = (
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/"
            f"{namespace}/{quote(identifier, safe='')}/property/{property_names}/JSON"
        )
        try:
            payload = self._get_json(url)
        except RuntimeError as exc:
            if str(exc).startswith("HTTP 404"):
                return {
                    "source": "pubchem",
                    "namespace": namespace,
                    "query": identifier,
                    "count": 0,
                    "results": [],
                }
            raise
        table = payload.get("PropertyTable") if isinstance(payload.get("PropertyTable"), dict) else {}
        properties = table.get("Properties") if isinstance(table.get("Properties"), list) else []
        results: List[Dict[str, Any]] = []
        for row in properties:
            if not isinstance(row, dict):
                continue
            smiles = next(
                (
                    str(row.get(key) or "").strip()
                    for key in ("IsomericSMILES", "SMILES", "CanonicalSMILES", "ConnectivitySMILES")
                    if str(row.get(key) or "").strip()
                ),
                "",
            )
            cid = str(row.get("CID") or "").strip()
            if not smiles or not cid:
                continue
            entry: Dict[str, Any] = {
                "cid": cid,
                "title": str(row.get("Title") or f"CID {cid}").strip(),
                "smiles": smiles,
                "sourceUrl": f"https://pubchem.ncbi.nlm.nih.gov/compound/{quote(cid, safe='')}",
            }
            for key, source_key in (
                ("molecularFormula", "MolecularFormula"),
                ("inchiKey", "InChIKey"),
                ("inchi", "InChI"),
            ):
                value = str(row.get(source_key) or "").strip()
                if value:
                    entry[key] = value
            results.append(entry)
        return {
            "source": "pubchem",
            "namespace": namespace,
            "query": identifier,
            "count": len(results),
            "results": results,
        }

    @staticmethod
    def _format_rcsb_entry(payload: Dict[str, Any], pdb_id: str) -> Dict[str, Any]:
        struct = payload.get("struct") if isinstance(payload.get("struct"), dict) else {}
        info = payload.get("rcsb_entry_info") if isinstance(payload.get("rcsb_entry_info"), dict) else {}
        methods = info.get("experimental_methods")
        if not isinstance(methods, list) or not methods:
            singular = str(info.get("experimental_method") or "").strip()
            methods = [singular] if singular else []
        resolution = info.get("resolution_combined")
        return {
            "pdbId": pdb_id,
            "title": str(struct.get("title") or pdb_id).strip(),
            "method": ", ".join(str(item) for item in methods if str(item or "").strip()),
            "resolution": (resolution[0] if isinstance(resolution, list) and resolution else None),
            "sourceUrl": f"https://www.rcsb.org/structure/{quote(pdb_id, safe='')}",
            "cifUrl": f"https://files.rcsb.org/download/{quote(pdb_id, safe='')}.cif",
        }

    def _rcsb_entry_summary(self, pdb_id: str) -> Dict[str, Any]:
        payload = self._get_json(
            f"https://data.rcsb.org/rest/v1/core/entry/{quote(pdb_id, safe='')}"
        )
        return self._format_rcsb_entry(payload, pdb_id)

    def _rcsb_entry_summaries(self, pdb_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch per-entry summaries for the hit ids."""
        """Fetch entry summaries one id at a time."""
        unique_ids: List[str] = []
        seen: set[str] = set()
        for pdb_id in pdb_ids:
            normalized = str(pdb_id or "").strip().upper()
            if normalized and normalized not in seen:
                seen.add(normalized)
                unique_ids.append(normalized)
        if not unique_ids:
            return {}
        def _fetch_one(one_id: str) -> tuple[str, Dict[str, Any] | None]:
            try:
                response = self._request_with_retry(
                    "GET", f"https://data.rcsb.org/rest/v1/core/entry/{quote(one_id, safe='')}"
                )
                if not response.ok:
                    return one_id, None
                return one_id, self._format_rcsb_entry(response.json(), one_id)
            except (RuntimeError, TypeError, ValueError):
                return one_id, None

        summaries: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for one_id, formatted in pool.map(_fetch_one, unique_ids):
                if formatted is not None:
                    summaries[one_id] = formatted
        return summaries

    def _resolve_rcsb(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        identifier = str(arguments.get("identifier") or "").strip().upper()
        try:
            summary = self._rcsb_entry_summary(identifier)
        except RuntimeError as exc:
            if _is_http_status(exc, 404):
                return {"source": "rcsb", "identifier": identifier, "count": 0, "results": []}
            raise
        summary.update({"source": "rcsb", "identifier": identifier})
        return summary

    def _search_rcsb(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        text = _required_string(arguments, "text", label="RCSB search")
        size = _resolve_size(arguments, 3)
        search_body = json.dumps(
            {
                "query": {"type": "terminal", "service": "full_text", "parameters": {"value": text}},
                "return_type": "entry",
                "request_options": {"paginate": {"start": 0, "rows": size}},
            }
        )
        payload = self._post_json(
            "https://search.rcsb.org/rcsbsearch/v2/query", search_body
        )
        result_set = payload.get("result_set") if isinstance(payload.get("result_set"), list) else []
        pdb_ids = [
            str(hit.get("identifier") or "").strip().upper()
            for hit in result_set
            if isinstance(hit, dict) and str(hit.get("identifier") or "").strip()
        ]
        summaries = self._rcsb_entry_summaries(pdb_ids)
        results: List[Dict[str, Any]] = []
        dropped: List[str] = []
        for hit in result_set:
            if not isinstance(hit, dict):
                continue
            pdb_id = str(hit.get("identifier") or "").strip().upper()
            if not pdb_id:
                continue
            entry = summaries.get(pdb_id)
            if entry is None:
                dropped.append(pdb_id)
                continue
            entry["score"] = hit.get("score")
            results.append(entry)
        payload = {"source": "rcsb", "query": text, "count": len(results), "results": results}
        if dropped:
            payload["incomplete"] = True
            payload["droppedIds"] = dropped
        return payload

    def _resolve_alphafold(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = _required_string(arguments, "identifier", label="AlphaFold resolve").upper()
        url = f"https://alphafold.ebi.ac.uk/api/prediction/{quote(accession, safe='')}"
        response = self._request_with_retry("GET", url)
        if not response.ok:
            if int(getattr(response, "status_code", 0)) == 404:
                return {
                    "source": "alphafold",
                    "identifier": accession,
                    "count": 0,
                    "results": [],
                }
            detail = " ".join(str(getattr(response, "text", "") or "").split())[:240]
            raise RuntimeError(f"HTTP {response.status_code}{': ' + detail if detail else ''}")
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise RuntimeError("AlphaFold DB returned an invalid JSON response.") from exc
        entries = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
        entry = next((item for item in entries if isinstance(item, dict) and item.get("pdbUrl")), None)
        if entry is None:
            raise RuntimeError("AlphaFold DB has no predicted structure for that accession.")
        return {
            "source": "alphafold",
            "identifier": accession,
            "accession": str(entry.get("uniprotAccession") or accession),
            "description": str(entry.get("uniprotDescription") or "").strip(),
            "organism": str(entry.get("organismScientificName") or "").strip(),
            "gene": str(entry.get("gene") or "").strip(),
            "modelVersion": str(entry.get("latestVersion") or entry.get("modelVersion") or "").strip(),
            "avgPlddt": entry.get("globalMetricValue"),
            "fractionConfident": entry.get("fractionPlddtConfident"),
            "fractionVeryHigh": entry.get("fractionPlddtVeryHigh"),
            "pdbUrl": str(entry.get("pdbUrl") or ""),
            "cifUrl": str(entry.get("cifUrl") or ""),
            "sourceUrl": f"https://alphafold.ebi.ac.uk/entry/{quote(accession, safe='-')}",
        }

    def _chembl_bioactivity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = _required_string(arguments, "query", label="ChEMBL bioactivity search")
        size = _resolve_size(arguments, 5)
        mol_payload = self._get_json(
            f"https://www.ebi.ac.uk/chembl/api/data/molecule/search.json?q={quote(query)}&limit=1"
        )
        molecules = mol_payload.get("molecules") if isinstance(mol_payload.get("molecules"), list) else []
        if not molecules:
            return {"source": "chembl", "query": query, "count": 0, "results": []}
        compound = molecules[0] if isinstance(molecules[0], dict) else {}
        chembl_id = str(compound.get("molecule_chembl_id") or "").strip()
        if not chembl_id:
            return {"source": "chembl", "query": query, "count": 0, "results": []}
        activity_payload = self._get_json(
            "https://www.ebi.ac.uk/chembl/api/data/activity.json?"
            f"molecule_chembl_id={quote(chembl_id, safe='')}"
            "&standard_type__in=IC50,Ki,Kd,EC50,AC50"
            "&standard_value__isnull=false"
            "&target_pref_name__isnull=false"
            f"&order_by=standard_value&limit={size * 4}"
        )
        activities = activity_payload.get("activities") if isinstance(activity_payload.get("activities"), list) else []
        best_by_target: Dict[str, Dict[str, Any]] = {}
        for item in activities:
            if not isinstance(item, dict):
                continue
            target = str(item.get("target_pref_name") or "").strip()
            if not target or target.lower() == "unchecked":
                continue
            try:
                value = float(item.get("standard_value"))
            except (TypeError, ValueError):
                continue
            units = str(item.get("standard_units") or "nM").strip()
            rank = self._potency_rank_nm(value, units)
            existing = best_by_target.get(target)
            if existing is None or rank < existing["_rank"]:
                best_by_target[target] = {
                    "target": target,
                    "activityType": str(item.get("standard_type") or "").strip(),
                    "value": value,
                    "units": units,
                    "organism": str(item.get("organism") or "").strip(),
                    "_rank": rank,
                }
        results = sorted(best_by_target.values(), key=lambda row: row["_rank"])[:size]
        for row in results:
            row.pop("_rank", None)
        return {
            "source": "chembl",
            "query": query,
            "compound": {"chemblId": chembl_id, "name": str(compound.get("pref_name") or query).strip()},
            "count": len(results),
            "results": results,
        }


    _CHEMBL_DATA_API = "https://www.ebi.ac.uk/chembl/api/data"

    @staticmethod
    def _potency_rank_nm(value: float, units: str) -> float:
        """Normalize a measured potency to nanomolar for RANKING only (the record keeps the original value+units)."""
        unit = (units or "").strip().lower()
        if unit in ("nm", "nanomolar"):
            return value
        if unit in ("um", "µm", "micromolar"):
            return value * 1000.0
        if unit in ("pm", "picomolar"):
            return value / 1000.0
        if unit in ("mm", "millimolar"):
            return value * 1_000_000.0
        return float("inf")

    def _resolve_chembl_target(
        self,
        *,
        query: str,
        accession: str | None,
        target_chembl_id: str | None,
        organism: str | None,
    ) -> Dict[str, Any] | None:
        """Resolve a target to one ChEMBL target record."""
        if accession:
            payload = self._get_json(
                f"{self._CHEMBL_DATA_API}/target.json?"
                f"target_components__accession={quote(accession, safe='')}&limit=25"
            )
            raw_targets = payload.get("targets") if isinstance(payload.get("targets"), list) else []
        elif target_chembl_id:
            try:
                payload = self._get_json(
                    f"{self._CHEMBL_DATA_API}/target/{quote(target_chembl_id, safe='')}.json"
                )
            except RuntimeError as exc:
                if "HTTP 404" in str(exc):
                    return None
                raise
            raw_targets = [payload] if isinstance(payload, dict) and payload.get("target_chembl_id") else []
        else:
            payload = self._get_json(
                f"{self._CHEMBL_DATA_API}/target.json?"
                f"pref_name__icontains={quote(query, safe='')}&limit=25"
            )
            raw_targets = payload.get("targets") if isinstance(payload.get("targets"), list) else []

        candidates: List[Dict[str, Any]] = []
        for raw in raw_targets:
            if not isinstance(raw, dict):
                continue
            chembl_id = str(raw.get("target_chembl_id") or "").strip()
            if not chembl_id:
                continue
            target_organism = str(raw.get("organism") or "").strip()
            target_type = str(raw.get("target_type") or "").strip()
            pref_name = str(raw.get("pref_name") or "").strip()
            candidates.append(
                {
                    "chemblId": chembl_id,
                    "name": pref_name or chembl_id,
                    "organism": target_organism,
                    "type": target_type,
                    "_organism_mismatch": bool(organism) and target_organism.lower() != organism.lower(),
                    "_not_single_protein": target_type.upper() != "SINGLE PROTEIN",
                }
            )
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item["_organism_mismatch"], item["_not_single_protein"]))
        chosen = candidates[0]
        return {
            key: value for key, value in chosen.items() if not key.startswith("_")
        } | {"matchedTargets": len(candidates)}

    def _hydrate_chembl_molecules(self, molecule_ids: List[str]) -> Dict[str, Dict[str, str]]:
        """Fetch canonical SMILES + preferred name for a batch of ChEMBL molecule ids."""
        if not molecule_ids:
            return {}
        ids_param = quote(",".join(molecule_ids), safe="")
        payload = self._get_json(
            f"{self._CHEMBL_DATA_API}/molecule.json?"
            f"molecule_chembl_id__in={ids_param}&limit={len(molecule_ids)}"
        )
        molecules = payload.get("molecules") if isinstance(payload.get("molecules"), list) else []
        hydrated: Dict[str, Dict[str, str]] = {}
        for raw in molecules:
            if not isinstance(raw, dict):
                continue
            chembl_id = str(raw.get("molecule_chembl_id") or "").strip()
            if not chembl_id:
                continue
            structures = raw.get("molecule_structures") if isinstance(raw.get("molecule_structures"), dict) else {}
            hydrated[chembl_id] = {
                "name": str(raw.get("pref_name") or "").strip(),
                "smiles": str(structures.get("canonical_smiles") or "").strip(),
            }
        return hydrated

    def _chembl_target_activity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = _required_string(arguments, "query", label="ChEMBL target activity search")
        size = _resolve_size(arguments, 5)
        accession = str(arguments.get("accession") or "").strip().upper() or None
        target_chembl_id = str(arguments.get("target_chembl_id") or "").strip().upper() or None
        organism = str(arguments.get("organism") or "").strip() or None
        activity_type = str(arguments.get("activity_type") or "IC50,Ki,Kd,EC50,AC50").strip() or "IC50,Ki,Kd,EC50,AC50"

        target = self._resolve_chembl_target(
            query=query, accession=accession, target_chembl_id=target_chembl_id, organism=organism
        )
        if target is None:
            return {"source": "chembl", "query": query, "count": 0, "results": []}

        activity_payload = self._get_json(
            f"{self._CHEMBL_DATA_API}/activity.json?"
            f"target_chembl_id={quote(target['chemblId'], safe='')}"
            f"&standard_type__in={quote(activity_type, safe=',')}"
            "&standard_value__isnull=false"
            "&molecule_chembl_id__isnull=false"
            f"&order_by=standard_value&limit={size * 8}"
        )
        activities = activity_payload.get("activities") if isinstance(activity_payload.get("activities"), list) else []
        best_by_molecule: Dict[str, Dict[str, Any]] = {}
        for item in activities:
            if not isinstance(item, dict):
                continue
            molecule_id = str(item.get("molecule_chembl_id") or "").strip()
            try:
                value = float(item.get("standard_value"))
            except (TypeError, ValueError):
                continue
            if not molecule_id:
                continue
            units = str(item.get("standard_units") or "nM").strip()
            rank = self._potency_rank_nm(value, units)
            existing = best_by_molecule.get(molecule_id)
            if existing is None or rank < existing["_rank"]:
                best_by_molecule[molecule_id] = {
                    "molecule_chembl_id": molecule_id,
                    "type": str(item.get("standard_type") or "").strip(),
                    "value": value,
                    "units": units,
                    "name_hint": str(item.get("molecule_pref_name") or "").strip(),
                    "_rank": rank,
                }
        ranked = sorted(best_by_molecule.values(), key=lambda row: row["_rank"])[:size]
        for row in ranked:
            row.pop("_rank", None)
        if not ranked:
            return {"source": "chembl", "query": query, "target": target, "count": 0, "results": []}

        hydrated = self._hydrate_chembl_molecules([row["molecule_chembl_id"] for row in ranked])
        results: List[Dict[str, Any]] = []
        for row in ranked:
            info = hydrated.get(row["molecule_chembl_id"], {})
            results.append(
                {
                    "title": info.get("name") or row["name_hint"] or row["molecule_chembl_id"],
                    "chemblId": row["molecule_chembl_id"],
                    "smiles": info.get("smiles", ""),
                    "activityType": row["type"],
                    "value": row["value"],
                    "units": row["units"],
                }
            )
        return {
            "source": "chembl",
            "query": query,
            "target": target,
            "count": len(results),
            "results": results,
        }

    def _search_pubmed(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = _required_string(arguments, "query", label="PubMed search")
        size = _resolve_size(arguments, 5)
        ident = self._ncbi_ident_params()
        esearch = self._get_json(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
            f"db=pubmed&term={quote(query)}&retmode=json&retmax={size}&{ident}"
        )
        esearch_result = esearch.get("esearchresult") if isinstance(esearch.get("esearchresult"), dict) else {}
        ids = [str(item) for item in (esearch_result.get("idlist") or []) if str(item).isdigit()]
        if not ids:
            return {"source": "pubmed", "query": query, "count": 0, "results": []}
        esummary = self._get_json(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?"
            f"db=pubmed&id={quote(','.join(ids), safe=',')}&retmode=json&{ident}"
        )
        summary = esummary.get("result") if isinstance(esummary.get("result"), dict) else {}
        uids = [str(item) for item in (summary.get("uids") or []) if str(item) in ids]
        results: List[Dict[str, Any]] = []
        for uid in uids:
            entry = summary.get(uid) if isinstance(summary.get(uid), dict) else {}
            authors = entry.get("authors") if isinstance(entry.get("authors"), list) else []
            first_author = str(authors[0].get("name") or "").strip() if authors and isinstance(authors[0], dict) else ""
            author_label = (first_author + (" et al." if len(authors) > 1 else "")).strip()
            results.append(
                {
                    "pmid": uid,
                    "title": str(entry.get("title") or "").strip(),
                    "authors": author_label,
                    "journal": str(entry.get("source") or "").strip(),
                    "year": _pubdate_year(entry.get("pubdate")),
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{quote(uid, safe='')}/",
                }
            )
        return {"source": "pubmed", "query": query, "count": len(results), "results": results}

    def _search_clinical_trials(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = _required_string(arguments, "query", label="ClinicalTrials search")
        size = _resolve_size(arguments, 5)
        payload = self._get_json(
            f"https://clinicaltrials.gov/api/v2/studies?query.term={quote(query)}&pageSize={size}&format=json"
        )
        studies = payload.get("studies") if isinstance(payload.get("studies"), list) else []
        results: List[Dict[str, Any]] = []
        for study in studies:
            if not isinstance(study, dict):
                continue
            proto = study.get("protocolSection") if isinstance(study.get("protocolSection"), dict) else {}
            ident = proto.get("identificationModule") if isinstance(proto.get("identificationModule"), dict) else {}
            nct_id = str(ident.get("nctId") or "").strip()
            if not nct_id:
                continue
            status_mod = proto.get("statusModule") if isinstance(proto.get("statusModule"), dict) else {}
            design = proto.get("designModule") if isinstance(proto.get("designModule"), dict) else {}
            cond_mod = proto.get("conditionsModule") if isinstance(proto.get("conditionsModule"), dict) else {}
            phases = design.get("phases") if isinstance(design.get("phases"), list) else []
            conditions = cond_mod.get("conditions") if isinstance(cond_mod.get("conditions"), list) else []
            results.append(
                {
                    "nctId": nct_id,
                    "title": str(ident.get("briefTitle") or "").strip(),
                    "status": str(status_mod.get("overallStatus") or "").strip(),
                    "phase": ", ".join(str(ph) for ph in phases) if phases else "",
                    "conditions": [str(c) for c in conditions[:3]],
                    "url": f"https://clinicaltrials.gov/study/{quote(nct_id, safe='')}",
                }
            )
        return {"source": "clinicaltrials", "query": query, "count": len(results), "results": results}
