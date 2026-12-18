from __future__ import annotations

from unittest import mock

import gemmi

from backend.runtime import peptide_design_backend as pdb_mod


def _write_two_chain_cif(path, *, receptor_b: float, peptide_b: float, n_rec: int = 8, n_pep: int = 4) -> None:
    st = gemmi.Structure()
    model = gemmi.Model("1")
    for chain_name, count, b_iso in (("A", n_rec, receptor_b), ("B", n_pep, peptide_b)):
        ch = gemmi.Chain(chain_name)
        for i in range(1, count + 1):
            res = gemmi.Residue()
            res.name = "ALA"
            res.seqid = gemmi.SeqId(str(i))
            atom = gemmi.Atom()
            atom.name = "CA"
            atom.element = gemmi.Element("C")
            atom.pos = gemmi.Position(float(i), 0.0, 0.0)
            atom.b_iso = b_iso
            res.add_atom(atom)
            ch.add_residue(res)
        model.add_chain(ch)
    st.add_model(model)
    st.make_mmcif_document().write_file(str(path))


def test_extract_peptide_plddts_picks_shortest_chain_not_receptor(tmp_path):
    cif = tmp_path / "complex.cif"
    _write_two_chain_cif(cif, receptor_b=95.0, peptide_b=72.0, n_rec=10, n_pep=4)

    plddts = pdb_mod._extract_peptide_plddts(cif)
    assert len(plddts) == 4
    assert all(abs(v - 0.72) < 1e-4 for v in plddts)


def test_extract_peptide_plddts_zero_bfactor_does_not_recurse_and_uses_sibling(tmp_path):
    zero_cif = tmp_path / "zero.cif"
    _write_two_chain_cif(zero_cif, receptor_b=0.0, peptide_b=0.0, n_rec=10, n_pep=4)
    assert pdb_mod._extract_peptide_plddts(zero_cif) == [0.0, 0.0, 0.0, 0.0]

    sibling = tmp_path / "scored.cif"
    _write_two_chain_cif(sibling, receptor_b=90.0, peptide_b=81.0, n_rec=10, n_pep=4)
    plddts = pdb_mod._extract_peptide_plddts(zero_cif)
    assert len(plddts) == 4
    assert all(abs(v - 0.81) < 1e-4 for v in plddts)


def test_execute_peptide_generation_jobs_forwards_pocket_sequence_contacts(monkeypatch):
    dispatched = []

    class FakeApp:
        def send_task(self, name, args=None, kwargs=None, task_id=None, queue=None, headers=None):
            dispatched.append((name, args[0], queue, headers))
            return mock.Mock(id="sub-1")

    def fake_drain(items, submit, parent_id, collect, policy, **kwargs):
        for item in items:
            submit(item)
            collect(item, {"archive_path": item["archive_path"]}, "SUCCESS")

    monkeypatch.setattr("backend.core.celery_app.celery_app", FakeApp())
    monkeypatch.setattr(pdb_mod.candidate_pool, "drain", fake_drain)

    contacts = [("A", 12), ("A", 15)]
    jobs = [{
        "generation": 1,
        "candidate_index": 0,
        "sequence": "ACDEFGHIK",
        "candidate_yaml": "sequences: []",
        "candidate_dir": "/tmp/c0",
        "archive_path": "/tmp/c0/r.zip",
        "predict_args": {},
        "pocket_sequence_contacts": contacts,
        "backend": "mol1",
        "worker_args_path": "/tmp/c0/args.json",
    }]
    pdb_mod._execute_peptide_generation_jobs(jobs, "cap.mol1.default", "parent-1")
    assert len(dispatched) == 1
    name, payload, queue, headers = dispatched[0]
    assert name == "tasks.peptide_candidate_worker_task" and queue == "cap.mol1.default"
    assert payload["pocket_sequence_contacts"] == contacts
    assert (headers["vbio_class"], headers["vbio_owner"]) == ("design", "")
