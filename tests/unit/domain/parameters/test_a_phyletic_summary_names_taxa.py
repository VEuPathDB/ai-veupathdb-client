"""The short reading of a phyletic expression names taxa, not codes."""

from __future__ import annotations

import pytest

from veupathdb.domain.parameters import (
    PhyleticExpression,
    PhyleticTree,
    TaxonEntry,
    summarize_expression,
)

_GENOMES = [
    ("pfal", "HAEM", "Plasmodium falciparum 3D7"),
    ("pfag", "HAEM", "Plasmodium falciparum 7G8"),
    ("pviv", "HAEM", "Plasmodium vivax P01"),
    ("pber", "HAEM", "Plasmodium berghei ANKA"),
    ("hcol", "HAEM", "Haemoproteus columbae HIU"),
    ("tgon", "COCC", "Toxoplasma gondii ME49"),
    ("tggt", "COCC", "Toxoplasma gondii GT1"),
    ("ncan", "COCC", "Neospora caninum Liverpool"),
]


def _tree() -> PhyleticTree:
    return PhyleticTree.from_taxa(
        [
            TaxonEntry(id="ALL", parent_id=None, code="ALL", label="Root", clade=True),
            TaxonEntry(
                id="HAEM",
                parent_id="ALL",
                code="HAEM",
                label="Haemosporida",
                clade=True,
            ),
            TaxonEntry(
                id="COCC", parent_id="ALL", code="COCC", label="Coccidia", clade=True
            ),
            *(
                TaxonEntry(
                    id=code, parent_id=parent, code=code, label=label, clade=False
                )
                for code, parent, label in _GENOMES
            ),
        ]
    )


@pytest.mark.parametrize(
    ("expression", "summary"),
    [
        (
            "pfal+pfag>=1T AND pviv>=1T AND pber>=1T AND tgon+tggt=0T",
            (
                "at least 1 genome in each Plasmodium species (3 species) and no "
                "genome of Toxoplasma gondii"
            ),
        ),
        (
            "pfal+pfag+pviv+pber>=4T AND tgon+tggt=0T",
            "all 4 genomes of Plasmodium and no genome of Toxoplasma gondii",
        ),
        (
            "pfal+pfag>=1T AND pviv>=1T",
            (
                "at least 1 genome in each of 2 species: Plasmodium falciparum, "
                "Plasmodium vivax"
            ),
        ),
        ("HAEM>=2T", "at least 2 genomes of Haemosporida"),
        ("pfal>=2", "at least 2 proteins of Plasmodium falciparum 3D7"),
        (
            "pfal=0T OR tgon+tggt+ncan<=2T",
            "no genome of Plasmodium falciparum 3D7 or at most 2 genomes of Coccidia",
        ),
        (
            "pfal+pviv+tgon>=2T",
            (
                "at least 2 genomes of these 3: Plasmodium falciparum 3D7, "
                "Plasmodium vivax P01, Toxoplasma gondii ME49"
            ),
        ),
    ],
)
def test_an_expression_reads_in_taxon_names(expression: str, summary: str) -> None:
    assert summarize_expression(PhyleticExpression.parse(expression), _tree()) == (
        summary
    )


def test_a_long_list_of_genomes_names_the_first_few() -> None:
    parsed = PhyleticExpression.parse("pfal+pviv+pber+tgon+ncan>=2T")

    assert summarize_expression(parsed, _tree()) == (
        "at least 2 genomes of these 5: Plasmodium falciparum 3D7, Plasmodium "
        "vivax P01, Plasmodium berghei ANKA and 2 more"
    )
