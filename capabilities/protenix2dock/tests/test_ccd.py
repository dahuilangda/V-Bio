"""CPU tests for the chemical component dictionary access."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import core.ccd as ccd


@pytest.fixture(autouse=True)
def _clear_caches():
    ccd._component.cache_clear()
    ccd._document.cache_clear()
    ccd.ccd_templates.cache_clear()
    yield
    ccd._component.cache_clear()
    ccd._document.cache_clear()
    ccd.ccd_templates.cache_clear()


def test_a_component_is_parsed_once_and_exposes_its_three_views():
    ala = ccd.component("ala")
    assert ala.name == "ALA"
    assert set(ala.coords) >= {"N", "CA", "C", "O", "CB"}
    assert ("N", "CA") in ala.bonds or ("CA", "N") in ala.bonds
    assert ccd.component("ALA") is ala
    assert ccd.ideal_coordinates("ALA") is ala.coords
    assert ccd.bond_graph("ALA") == (ala.coords, ala.bonds)
    assert ccd.template("ALA") is not None


def test_rotatable_bonds_are_the_single_bonds_outside_every_ring():
    ala, trp, pro = ccd.component("ALA"), ccd.component("TRP"), ccd.component("PRO")
    heavy = {name for name in trp.coords if not name.startswith("H")}
    assert {bond for bond in ala.rotatable_bonds} >= {("CA", "CB")}
    assert {("CA", "CB"), ("CB", "CG")} <= trp.rotatable_bonds
    assert not {("CG", "CD1"), ("CD1", "NE1"), ("NE1", "CE2"), ("C", "O")} & trp.rotatable_bonds
    assert not {("CA", "CB"), ("CB", "CG"), ("CG", "CD"), ("CD", "N")} & pro.rotatable_bonds
    assert {first for first, _ in trp.rotatable_bonds} <= heavy


def test_a_component_without_an_entry_is_empty_but_not_an_error():
    assert ccd.component("VBIO_NOT_A_RESIDUE") is None
    assert ccd.ideal_coordinates("VBIO_NOT_A_RESIDUE") == {}
    assert ccd.bond_graph("VBIO_NOT_A_RESIDUE") is None
    assert ccd.template("VBIO_NOT_A_RESIDUE") is None


def test_the_reference_molecules_load_lazily():
    ccd.component("ALA")
    assert ccd.ccd_templates.cache_info().currsize == 0
    ccd.template("ALA")
    assert ccd.ccd_templates.cache_info().currsize == 1


def test_the_root_is_required_and_has_no_fallback(monkeypatch):
    monkeypatch.delenv("PROTENIX_ROOT_DIR")
    with pytest.raises(RuntimeError, match="PROTENIX_ROOT_DIR is not set"):
        ccd._root()
