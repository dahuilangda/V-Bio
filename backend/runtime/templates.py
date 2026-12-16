from __future__ import annotations

import logging
import base64
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import gemmi
import yaml

from backend.services.common_utils import normalize_chain_id_list, template_chain_id_list
from backend.runtime.constraints_pipeline import (
    build_alignment_indices,
    build_chain_sequence_map,
)
from backend.runtime.design_constants import AMINO_ACID_MAPPING, ONE_TO_THREE_AMINO_ACID


DEFAULT_TEMPLATE_RELEASE_DATE = "1987-11-16"
_RELEASE_DATE_PAIR_TAGS = (
    "_pdbx_database_status.recvd_initial_deposition_date",
    "_pdbx_database_status.date_of_initial_deposition",
    "_pdbx_database_status.date_of_release",
)
_REVISION_DATE_TAG = "_pdbx_audit_revision_history.revision_date"
_CIF_RELEASE_DATE_TAGS = _RELEASE_DATE_PAIR_TAGS + (
    "_pdbx_audit_revision_history.revision_date",
    "_database_PDB_rev.date_original",
    "_database_PDB_rev.date",
)
_RELEASE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_valid_release_date(value: Optional[str]) -> bool:
    if not value:
        return False
    return _RELEASE_DATE_RE.match(str(value).strip()) is not None


def _sanitize_date_tags(block: gemmi.cif.Block, date_value: str) -> None:
    date_value = date_value if _is_valid_release_date(date_value) else DEFAULT_TEMPLATE_RELEASE_DATE
    for item in block:
        try:
            tag, val = item.pair
        except Exception:
            tag = None
            val = None
        if tag and "date" in str(tag).lower():
            if not _is_valid_release_date(val):
                block.set_pair(tag, date_value)
        loop = getattr(item, "loop", None)
        if not loop:
            continue
        date_cols = [idx for idx, tag_name in enumerate(loop.tags) if "date" in tag_name.lower()]
        if not date_cols:
            continue
        for row_idx in range(loop.length()):
            for col_idx in date_cols:
                current = loop[row_idx, col_idx]
                if not _is_valid_release_date(current):
                    loop[row_idx, col_idx] = date_value


def _remove_loops_with_prefix(block: gemmi.cif.Block, prefixes: Tuple[str, ...]) -> None:
    items = list(block)
    for item in items:
        loop = getattr(item, "loop", None)
        if not loop:
            continue
        tags = [tag.lower() for tag in loop.tags]
        for prefix in prefixes:
            if any(tag.startswith(prefix.lower()) for tag in tags):
                try:
                    item.erase()
                except Exception as exc:
                    logging.getLogger(__name__).debug('template loop could not be removed: %s', exc)
                break


def _extract_release_date_from_cif(path: Path) -> Optional[str]:
    try:
        doc = gemmi.cif.read(str(path))
    except Exception:
        return None
    if len(doc) == 0:
        return None
    block = doc.sole_block()
    for tag in _CIF_RELEASE_DATE_TAGS:
        try:
            value = block.find_value(tag)
        except Exception:
            value = ""
        if value and value not in (".", "?"):
            text = str(value).strip()
            if _is_valid_release_date(text):
                return text
    return None


def _ensure_release_date(
    block: gemmi.cif.Block,
    release_date: Optional[str],
    include_loops: bool = False,
) -> None:
    date_value = release_date if _is_valid_release_date(release_date) else DEFAULT_TEMPLATE_RELEASE_DATE

    for tag in _RELEASE_DATE_PAIR_TAGS:
        block.set_pair(tag, date_value)

    if include_loops:
        _remove_loops_with_prefix(block, ("_pdbx_audit_revision_history.", "_database_PDB_rev."))
        audit_loop = block.init_loop(
            "_pdbx_audit_revision_history.",
            [
                "revision_ordinal",
                "data_content_type",
                "major_revision",
                "minor_revision",
                "revision_date",
            ],
        )
        audit_loop.add_row(["1", "Structure model", "1", "0", date_value])

        db_loop = block.init_loop(
            "_database_PDB_rev.",
            [
                "num",
                "date",
                "date_original",
            ],
        )
        db_loop.add_row(["1", date_value, date_value])
    else:
        _remove_loops_with_prefix(block, ("_pdbx_audit_revision_history.", "_database_PDB_rev."))
        block.set_pair(_REVISION_DATE_TAG, date_value)


def _inject_release_date_text(
    cif_text: str,
    release_date: Optional[str],
    include_loops: bool = False,
) -> str:
    date_value = release_date if _is_valid_release_date(release_date) else DEFAULT_TEMPLATE_RELEASE_DATE
    lines = cif_text.splitlines()
    updated_lines: List[str] = []
    saw_valid_pair = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            updated_lines.append(line)
            continue
        replaced = False
        for tag in _RELEASE_DATE_PAIR_TAGS:
            if stripped.startswith(tag):
                parts = stripped.split()
                if len(parts) >= 2 and _is_valid_release_date(parts[1]):
                    saw_valid_pair = True
                else:
                    line = f"{tag} {date_value}"
                    replaced = True
                break
        updated_lines.append(line)
    if saw_valid_pair:
        return "\n".join(updated_lines) + ("\n" if updated_lines else "")

    out_lines = updated_lines
    insert_at = 1 if out_lines and out_lines[0].lower().startswith("data_") else 0
    injection = [
        f"_pdbx_database_status.recvd_initial_deposition_date {date_value}",
        f"_pdbx_database_status.date_of_initial_deposition {date_value}",
        f"_pdbx_database_status.date_of_release {date_value}",
        f"{_REVISION_DATE_TAG} {date_value}",
        "",
    ]
    if include_loops:
        injection = [
            f"_pdbx_database_status.recvd_initial_deposition_date {date_value}",
            f"_pdbx_database_status.date_of_initial_deposition {date_value}",
            f"_pdbx_database_status.date_of_release {date_value}",
            "loop_",
            "_pdbx_audit_revision_history.revision_ordinal",
            "_pdbx_audit_revision_history.data_content_type",
            "_pdbx_audit_revision_history.major_revision",
            "_pdbx_audit_revision_history.minor_revision",
            "_pdbx_audit_revision_history.revision_date",
            f"1 'Structure model' 1 0 {date_value}",
            "loop_",
            "_database_PDB_rev.num",
            "_database_PDB_rev.date",
            "_database_PDB_rev.date_original",
            f"1 {date_value} {date_value}",
            "",
        ]
    merged = out_lines[:insert_at] + injection + out_lines[insert_at:]
    return "\n".join(merged) + ("\n" if merged and not merged[-1].endswith("\n") else "")


def _force_af3_release_date_text(cif_text: str, release_date: Optional[str] = None) -> str:
    date_value = release_date if _is_valid_release_date(release_date) else DEFAULT_TEMPLATE_RELEASE_DATE
    stripped = _strip_problem_loops_text(
        cif_text,
        ("_pdbx_audit_revision_history.", "_database_PDB_rev."),
    )
    lines = stripped.splitlines()
    cleaned: List[str] = []
    for line in lines:
        stripped_line = line.strip()
        if stripped_line.startswith(_REVISION_DATE_TAG):
            continue
        cleaned.append(line)

    for tag in _RELEASE_DATE_PAIR_TAGS:
        replaced = False
        for idx, line in enumerate(cleaned):
            if line.strip().startswith(tag):
                cleaned[idx] = f"{tag} {date_value}"
                replaced = True
                break
        if not replaced:
            insert_at = 1 if cleaned and cleaned[0].lower().startswith("data_") else 0
            cleaned.insert(insert_at, f"{tag} {date_value}")

    insert_at = 1 if cleaned and cleaned[0].lower().startswith("data_") else 0
    audit_loop = [
        "loop_",
        "_pdbx_audit_revision_history.revision_ordinal",
        "_pdbx_audit_revision_history.data_content_type",
        "_pdbx_audit_revision_history.major_revision",
        "_pdbx_audit_revision_history.minor_revision",
        "_pdbx_audit_revision_history.revision_date",
        f"1 'Structure model' 1 0 {date_value}",
        "",
    ]
    merged = cleaned[:insert_at] + audit_loop + cleaned[insert_at:]
    return "\n".join(merged) + ("\n" if merged else "")


def _strip_problem_loops_text(cif_text: str, prefixes: Tuple[str, ...]) -> str:
    lines = cif_text.splitlines()
    out_lines: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.lower() == "loop_":
            tag_lines = []
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith("_"):
                tag_lines.append(lines[j].strip())
                j += 1
            if tag_lines and any(
                any(tag.lower().startswith(prefix.lower()) for tag in tag_lines)
                for prefix in prefixes
            ):
                k = j
                while k < len(lines):
                    row_stripped = lines[k].strip()
                    if not row_stripped:
                        k += 1
                        continue
                    if row_stripped.startswith("_") or row_stripped.lower() == "loop_" or row_stripped.lower().startswith("data_"):
                        break
                    k += 1
                i = k
                continue
            out_lines.append(line)
            i += 1
            continue
        out_lines.append(line)
        i += 1
    return "\n".join(out_lines) + ("\n" if out_lines else "")


def _sanitize_release_date_text_with_gemmi(
    cif_text: str,
    release_date: Optional[str],
    include_loops: bool = False,
) -> str:
    try:
        doc = gemmi.cif.read_string(cif_text)
        if len(doc) == 0:
            return _inject_release_date_text(cif_text, release_date, include_loops=include_loops)
        block = doc.sole_block()
        _ensure_release_date(block, release_date, include_loops=include_loops)
        date_value = release_date if _is_valid_release_date(release_date) else DEFAULT_TEMPLATE_RELEASE_DATE
        _sanitize_date_tags(block, date_value)
        return doc.as_string()
    except Exception:
        stripped = _strip_problem_loops_text(
            cif_text,
            ("_pdbx_audit_revision_history.", "_database_PDB_rev."),
        )
        return _inject_release_date_text(stripped, release_date, include_loops=include_loops)


def extract_chain_sequences_from_structure(content: str, fmt: str) -> Dict[str, str]:
    fmt = (fmt or "").lower()
    if fmt == "pdb":
        structure = gemmi.read_pdb_string(content)
    elif fmt in {"cif", "mmcif"}:
        document = gemmi.cif.read_string(content)
        if len(document) == 0:
            return {}
        structure = gemmi.make_structure_from_block(document.sole_block())
    else:
        raise ValueError(f"Unsupported structure format: {fmt}")

    sequences: Dict[str, str] = {}
    if len(structure) == 0:
        return sequences

    for chain in structure[0]:
        seq_chars: List[str] = []
        for residue in chain:
            aa = _pdb_resname_to_one_letter(residue.name)
            if aa is None:
                continue
            seq_chars.append(aa)
        if seq_chars:
            sequences[chain.name] = "".join(seq_chars)
    return sequences


def _pdb_resname_to_one_letter(resname: str) -> Optional[str]:
    resname = resname.strip().upper()
    if not resname:
        return None
    if resname in AMINO_ACID_MAPPING:
        return AMINO_ACID_MAPPING[resname]
    return _tabulated_amino_acid_code(resname)


def _tabulated_amino_acid_code(resname: str) -> Optional[str]:
    info = gemmi.find_tabulated_residue(resname)
    if not (info and info.found() and info.is_amino_acid()):
        return None
    code = info.one_letter_code.strip().upper()
    return code if len(code) == 1 else "X"


def _extract_chain_sequences_from_pdb_text(pdb_text: str) -> Tuple[Dict[str, str], Optional[str]]:
    sequences: Dict[str, List[str]] = {}
    last_res_id: Dict[str, Tuple[str, str]] = {}
    first_chain: Optional[str] = None
    for line in pdb_text.splitlines():
        if not (line.startswith("ATOM  ") or line.startswith("HETATM")):
            continue
        if len(line) < 26:
            continue
        chain_id = line[21].strip() or "_"
        if first_chain is None:
            first_chain = chain_id
        resname = line[17:20].strip().upper()
        resseq = line[22:26].strip()
        icode = line[26].strip() if len(line) > 26 else ""
        res_id = (resseq, icode)
        if last_res_id.get(chain_id) == res_id:
            continue
        last_res_id[chain_id] = res_id
        aa = _pdb_resname_to_one_letter(resname)
        if aa is None:
            continue
        sequences.setdefault(chain_id, []).append(aa)
    seq_map = {cid: "".join(seq) for cid, seq in sequences.items() if seq}
    return seq_map, first_chain


def _write_filtered_pdb_by_chain(pdb_text: str, chain_id: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    selected = chain_id or "_"
    out_lines: List[str] = []
    in_model = False
    saw_model = False
    for line in pdb_text.splitlines():
        if line.startswith("MODEL"):
            if saw_model:
                break
            in_model = True
            saw_model = True
            out_lines.append(line)
            continue
        if line.startswith("ENDMDL"):
            if in_model:
                out_lines.append(line)
            break
        if line.startswith(("ATOM  ", "HETATM", "TER")):
            if len(line) < 22:
                continue
            line_chain = line[21].strip() or "_"
            if line_chain != selected:
                continue
            if line.startswith("HETATM"):
                resname = line[17:20].strip().upper() if len(line) >= 20 else ""
                if _pdb_resname_to_one_letter(resname) is None:
                    continue
            out_lines.append(line)
            continue
        if not saw_model and line.startswith((
            "HEADER", "TITLE ", "COMPND", "SOURCE", "KEYWDS", "EXPDTA",
            "AUTHOR", "REVDAT", "JRNL  ", "REMARK", "DBREF ", "SEQRES",
        )):
            out_lines.append(line)
    if not out_lines:
        out_lines = pdb_text.splitlines()
    output_path.write_text("\n".join(out_lines) + "\n")


def _canonicalize_template_residue_name(resname: str) -> Optional[str]:
    name = (resname or "").strip().upper()
    if not name:
        return None
    if name in AMINO_ACID_MAPPING:
        return name
    if name == "MSE":
        return "MET"
    return ONE_TO_THREE_AMINO_ACID.get(_tabulated_amino_acid_code(name) or "")


def _sanitize_template_chain_residues(chain: gemmi.Chain) -> Tuple[int, int]:
    removed = 0
    renamed = 0
    for idx in range(len(chain) - 1, -1, -1):
        residue = chain[idx]
        normalized_name = _canonicalize_template_residue_name(residue.name)
        if normalized_name is None:
            del chain[idx]
            removed += 1
            continue
        if residue.name != normalized_name:
            chain[idx].name = normalized_name
            renamed += 1
    return removed, renamed


def _build_single_chain_structure(
    source_path: Path,
    chain_id: str,
) -> Tuple[gemmi.Structure, str]:
    structure = gemmi.read_structure(str(source_path))
    if len(structure) == 0:
        raise ValueError("No model found in template structure.")

    while len(structure) > 1:
        del structure[1]

    model = structure[0]
    chain_ids = [c.name for c in model]
    selected_chain = chain_id if chain_id in chain_ids else (chain_ids[0] if chain_ids else None)
    if not selected_chain:
        raise ValueError("No chain found in template structure.")

    for chain in list(model):
        if chain.name != selected_chain:
            model.remove_chain(chain.name)

    structure.remove_waters()
    structure.remove_hydrogens()
    structure.remove_alternative_conformations()
    structure.remove_empty_chains()

    chain = model[selected_chain]
    removed_count, renamed_count = _sanitize_template_chain_residues(chain)
    if removed_count or renamed_count:
        print(
            f"[WARN] 模板链 {selected_chain} 已清理残基：移除 {removed_count} 个，标准化 {renamed_count} 个。",
            file=sys.stderr,
        )
    if len(chain) == 0:
        raise ValueError(
            f"Template chain '{selected_chain}' has no supported amino-acid residues after cleanup."
        )

    for residue_index, residue in enumerate(chain, start=1):
        residue.seqid = gemmi.SeqId(residue_index, ' ')
        residue.label_seq = residue_index

    structure.clear_sequences()
    structure.setup_entities()
    residue_names = [gemmi.Entity.first_mon(res.name) for res in chain]
    subchains = {res.subchain for res in chain}
    for entity in structure.entities:
        if any(sc in entity.subchains for sc in subchains):
            entity.full_sequence = list(residue_names)

    try:
        structure.assign_label_seq_id()
    except Exception as exc:
        logging.getLogger(__name__).debug('label_seq_id of the template could not be assigned: %s', exc)

    return structure, selected_chain


def _extract_sequence_from_mmcif_text(cif_text: str, chain_id: Optional[str]) -> str:
    try:
        sequences = extract_chain_sequences_from_structure(cif_text, "cif")
    except Exception:
        return ""
    if not sequences:
        return ""
    if chain_id and chain_id in sequences:
        return sequences[chain_id]
    return next(iter(sequences.values()))


def convert_structure_to_single_chain_mmcif(
    source_path: Path,
    chain_id: str,
    output_path: Path,
) -> Tuple[Path, str, str, str]:
    structure, selected_chain = _build_single_chain_structure(source_path, chain_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    release_date: Optional[str] = None
    if source_path.suffix.lower() in {".cif", ".mmcif"}:
        release_date = _extract_release_date_from_cif(source_path)
    doc = structure.make_mmcif_document()
    try:
        block = doc.sole_block()
        _ensure_release_date(block, release_date)
    except Exception as exc:
        logging.getLogger(__name__).warning('template release date could not be recorded: %s', exc)
    cif_text = doc.as_string()
    cif_text = _ensure_af3_required_fields(cif_text)
    cif_text = _sanitize_release_date_text_with_gemmi(
        cif_text,
        release_date,
        include_loops=False,
    )
    cif_text = _with_chem_comp_types(cif_text)
    output_path.write_text(cif_text)
    template_seq = _extract_sequence_from_mmcif_text(cif_text, selected_chain)
    return output_path, cif_text, selected_chain, template_seq


def _with_chem_comp_types(cif_text: str) -> str:
    doc = gemmi.cif.read_string(cif_text)
    block = doc.sole_block()
    type_col = block.find_loop("_chem_comp.type")
    if type_col is None:
        raise ValueError("模板 mmCIF 缺少 _chem_comp.type 列。")
    for row, component in enumerate(block.find_loop("_chem_comp.id")):
        if type_col[row] in (".", "?"):
            canonical = _CANONICAL_CHEM_COMP_TYPES.get(str(component).strip("'\"").upper())
            if canonical:
                type_col[row] = gemmi.cif.quote(canonical)
    return doc.as_string()


_CANONICAL_CHEM_COMP_TYPES = {
    **{residue: "L-peptide linking" for residue in ONE_TO_THREE_AMINO_ACID.values()},
    "GLY": "peptide linking",
    "MSE": "L-peptide derivative",
}


def _ensure_af3_required_fields(cif_text: str) -> str:
    try:
        doc = gemmi.cif.read_string(cif_text)
        if len(doc) == 0:
            return cif_text
        block = doc.sole_block()

        atom_site_loop = block.find_loop("_atom_site")
        if not atom_site_loop:
            return cif_text

        tags = atom_site_loop.tags
        has_model_num = "_atom_site.pdbx_PDB_model_num" in tags

        if not has_model_num:
            lines = cif_text.splitlines()
            result_lines = []
            in_atom_site_loop = False
            atom_site_tags_found = False
            model_num_idx = -1

            for i, line in enumerate(lines):
                stripped = line.strip()

                if stripped.startswith("loop_"):
                    j = i + 1
                    atom_site_tags = []
                    while j < len(lines) and lines[j].strip().startswith("_"):
                        atom_site_tags.append(lines[j].strip())
                        j += 1

                    if atom_site_tags and any(t.startswith("_atom_site.") for t in atom_site_tags):
                        in_atom_site_loop = True
                        atom_site_tags_found = True

                        insert_idx = -1
                        for idx, tag in enumerate(atom_site_tags):
                            if tag == "_atom_site.group_PDB":
                                insert_idx = idx + 1
                                break
                            elif tag == "_atom_site.id" and insert_idx == -1:
                                insert_idx = idx
                                break

                        result_lines.append(line)
                        for k, tag in enumerate(atom_site_tags):
                            if k == insert_idx:
                                result_lines.append("_atom_site.pdbx_PDB_model_num")
                                model_num_idx = insert_idx
                            result_lines.append(lines[i + 1 + k])

                        if insert_idx == -1:
                            result_lines.append("_atom_site.pdbx_PDB_model_num")
                            model_num_idx = len(atom_site_tags)

                        continue

                if in_atom_site_loop and atom_site_tags_found:
                    if not stripped.startswith("_") and stripped and not stripped.startswith("loop_") and not stripped.startswith("data_"):
                        parts = stripped.split()
                        if model_num_idx >= 0 and model_num_idx < len(parts) + 1:
                            parts.insert(model_num_idx, "1")
                            result_lines.append(" ".join(parts))
                        else:
                            result_lines.append(line)
                        continue
                    elif stripped.startswith("_") or stripped.startswith("loop_") or stripped.startswith("data_"):
                        in_atom_site_loop = False
                        atom_site_tags_found = False
                        model_num_idx = -1

                result_lines.append(line)

            return "\n".join(result_lines) + ("\n" if result_lines else "")

        return cif_text
    except Exception:
        return cif_text


@dataclass
class TemplateBundle:
    payloads: List[dict] = field(default_factory=list)
    document: List[dict] = field(default_factory=list)


def _dump(yaml_data: dict) -> str:
    return yaml.safe_dump(yaml_data, sort_keys=False, default_flow_style=False, allow_unicode=True)


def _protein_chain_ids(protein: dict) -> List[str]:
    ids = protein.get("id") or protein.get("chain_id") or []
    return [str(item) for item in (ids if isinstance(ids, list) else [ids])]


def _template_sources(declared: List[dict], uploads: List[dict], work_dir: str) -> List[dict]:
    uploads_by_name = {str(item.get("file_name") or item.get("filename") or ""): item for item in uploads}
    sources = []
    for entry in declared:
        path_key = next((key for key in ("cif", "mmcif", "pdb") if entry.get(key)), None)
        if not path_key:
            raise ValueError(f"templates 条目缺少 cif/mmcif/pdb 路径: {entry}")
        path = Path(str(entry[path_key]))
        upload = uploads_by_name.get(path.name)
        if upload is not None:
            if not upload.get("target_chain_ids"):
                upload["target_chain_ids"] = normalize_chain_id_list(entry.get("chain_id"))
            continue
        resolved = path if path.is_absolute() else next(
            (candidate for candidate in (path, Path(work_dir) / path) if candidate.is_file()), path)
        if not resolved.is_file():
            raise FileNotFoundError(f"模板文件不存在: {path}")
        sources.append({
            "name": path.name,
            "format": "pdb" if path_key == "pdb" else "cif",
            "text": resolved.read_text(),
            "template_chain_ids": template_chain_id_list(entry.get("template_id") or entry.get("template_chain_id")),
            "target_chain_ids": normalize_chain_id_list(entry.get("chain_id")),
            "author_path": str(resolved.resolve()),
            "document": {**entry, path_key: str(resolved.resolve())},
        })
    for upload in uploads:
        raw = base64.b64decode(upload.get("content_base64") or "")
        if not raw:
            raise ValueError(f"模板 {upload.get('file_name')} 内容为空。")
        name = str(upload.get("file_name") or upload.get("filename") or "template")
        suffix = Path(name).suffix.lower()
        sources.append({
            "name": name,
            "format": str(upload.get("format") or ("pdb" if suffix == ".pdb" else "cif")).lower(),
            "text": raw.decode("utf-8", errors="replace"),
            "template_chain_ids": template_chain_id_list(upload.get("template_chain_id")),
            "target_chain_ids": normalize_chain_id_list(upload.get("target_chain_ids")),
            "content": raw,
        })
    return sources


def _template_chain_for(index: int, chain_id: str, declared: List[str], chain_sequences: Dict[str, str]) -> str:
    named = [item for item in declared if item in chain_sequences]
    if named:
        return named[index % len(named)]
    if chain_id in chain_sequences:
        return chain_id
    return next(iter(chain_sequences))


def build_templates(yaml_content: str, template_inputs: Optional[List[dict]], work_dir: str) -> Tuple[str, TemplateBundle]:
    yaml_data = yaml.safe_load(yaml_content) or {}
    declared = [entry for entry in yaml_data.get("templates") or [] if isinstance(entry, dict)]
    yaml_data.pop("templates", None)
    sources = _template_sources(declared, list(template_inputs or []), work_dir)
    bundle = TemplateBundle(document=[source["document"] for source in sources if source.get("document")])
    templates_dir = Path(work_dir) / "templates"
    templates_dir.mkdir(parents=True, exist_ok=True)

    for index, source in enumerate(sources):
        name, fmt = source["name"], source["format"]
        target_chain_ids = source["target_chain_ids"]
        chain_sequences = (
            _extract_chain_sequences_from_pdb_text(source["text"])[0] if fmt == "pdb"
            else extract_chain_sequences_from_structure(source["text"], fmt))
        if not chain_sequences:
            raise ValueError(f"模板 {name} 未解析出蛋白链。")
        if not target_chain_ids:
            raise ValueError(f"模板 {name} 未指定目标链。")
        chain_seq_map = build_chain_sequence_map(yaml_data)
        targets = [chain_id for chain_id in target_chain_ids if chain_id in chain_seq_map]
        if not targets:
            raise ValueError(f"模板 {name} 的目标链 {target_chain_ids} 不在输入的蛋白序列中。")

        stem = f"{index:02d}_{Path(name).stem}"
        raw_path = templates_dir / f"{stem}{Path(name).suffix or '.cif'}"
        if source.get("content") is not None:
            raw_path.write_bytes(source["content"])
        elif source.get("text") and not raw_path.exists():
            raw_path.write_text(source["text"], encoding="utf-8")
        author_path = source.get("author_path") or str(raw_path)

        template_chains = {
            chain_id: _template_chain_for(index, chain_id, source["template_chain_ids"], chain_sequences)
            for index, chain_id in enumerate(targets)}
        chains: Dict[str, Tuple[Path, str, str]] = {}
        for template_chain_id in dict.fromkeys(template_chains.values()):
            structure_path = raw_path
            if fmt == "pdb":
                structure_path = templates_dir / f"{stem}_chain{template_chain_id}.pdb"
                _write_filtered_pdb_by_chain(source["text"], template_chain_id, structure_path)
            cif_path, cif_text, _, template_seq = convert_structure_to_single_chain_mmcif(
                structure_path, template_chain_id, templates_dir / f"{stem}_chain{template_chain_id}.cif")
            chains[template_chain_id] = (cif_path, cif_text, template_seq)

        for item in yaml_data.get("sequences", []):
            protein = item.get("protein") if isinstance(item, dict) else None
            if not isinstance(protein, dict) or protein.get("sequence"):
                continue
            for chain_id in _protein_chain_ids(protein):
                if chain_id in template_chains:
                    protein["sequence"] = chains[template_chains[chain_id]][2]
                    break
        chain_seq_map = build_chain_sequence_map(yaml_data)
        groups: Dict[str, List[str]] = {}
        for chain_id in targets:
            groups.setdefault(chain_seq_map[chain_id], []).append(chain_id)
        for sequence, group in groups.items():
            template_chain_id = template_chains[group[0]]
            cif_path, cif_text, template_seq = chains[template_chain_id]
            query_indices, template_indices = build_alignment_indices(sequence, template_seq)
            if not query_indices:
                raise ValueError(f"模板 {name} 与目标链 {group[0]} 无法比对。")
            bundle.payloads.append({
                "source_name": name,
                "target_chain_ids": group,
                "template_chain_id": template_chain_id,
                "mmcif": _force_af3_release_date_text(
                    _sanitize_release_date_text_with_gemmi(cif_text, None, include_loops=True), None),
                "queryIndices": query_indices,
                "templateIndices": template_indices,
                "templateSequence": template_seq,
                "cif_path": str(cif_path),
                "author_path": author_path,
            })
        if source.get("content") is not None:
            bundle.document.append({
                "cif": str(chains[template_chains[targets[0]]][0]),
                "author_pdb": author_path,
                "chain_id": target_chain_ids,
            })

    return _dump(yaml_data), bundle


def write_template_payloads(payloads: List[dict], work_dir) -> Path | None:
    if not payloads:
        return None
    templates_dir = Path(work_dir) / "templates"
    templates_dir.mkdir(parents=True, exist_ok=True)
    groups: Dict[tuple, List[dict]] = {}
    for payload in payloads:
        groups.setdefault(tuple(payload["target_chain_ids"]), []).append(payload)
    manifest = []
    for index, (targets, group) in enumerate(groups.items()):
        name = f"entity_{index:02d}.json"
        (templates_dir / name).write_text(json.dumps(
            [{key: payload[key] for key in ("mmcif", "queryIndices", "templateIndices")}
             for payload in group]), encoding="utf-8")
        manifest.append({"target_chain_ids": list(targets), "path": name})
    manifest_path = templates_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path


def payload_path_for_chains(manifest: List[dict], chain_ids) -> Optional[str]:
    paths = {group["path"] for group in manifest if set(map(str, chain_ids)) & set(group["target_chain_ids"])}
    if len(paths) > 1:
        raise ValueError(f"templates match {len(paths)} groups for chains {sorted(map(str, chain_ids))}")
    return next(iter(paths), None)


def with_document_templates(yaml_content: str, document: List[dict]) -> str:
    if not document:
        return yaml_content
    yaml_data = yaml.safe_load(yaml_content) or {}
    yaml_data["templates"] = document
    return _dump(yaml_data)
