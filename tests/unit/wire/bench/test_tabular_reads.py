from pathlib import Path

import pytest
from pyroaring import FrozenBitMap
from tests.unit.wire.bench._wire import (
    PLASMO,
    SERVICE,
    USER,
    Recorder,
    report,
)

from veupathdb.testing.wire import Exchange, WireStore
from veupathdb.testing.wire.bench.facts import FactStore, Missing, OrthologRead
from veupathdb.testing.wire.bench.from_recordings import facts_from_wire
from veupathdb.testing.wire.bench.reproduce import Verdict, reproduce

PF = "Plasmodium falciparum 3D7"
PV = "Plasmodium vivax P01"
TAXON = "GenesByTaxon"
UNIVERSE_COLUMNS = [
    "gene_source_id",
    "source_id",
    "project_id",
    "organism",
    "tm_count",
    "exon_count",
]
PAIR_COLUMNS = ["gene_source_id", "source_id", "project_id", "orthologs"]
ORTHOLOGS = "GenesByOrthologs"


def _text(header: list[str], rows: list[list[str]]) -> bytes:
    lines = ["\t".join(header), *("\t".join(row) for row in rows)]
    return ("\n".join(lines) + "\n").encode()


def _organisms(*organisms: str) -> str:
    return "[" + ",".join(f'"{organism}"' for organism in organisms) + "]"


def _tabular_config(columns: list[str]) -> dict[str, object]:
    return {"attributes": columns, "includeHeader": True, "attachmentType": "text"}


def _universe(
    wire: Recorder,
    organisms: list[str],
    rows: list[list[str]],
    columns: list[str] = UNIVERSE_COLUMNS,
    search: str = TAXON,
) -> Exchange:
    header = ["Gene ID", "", "", "Organism", "# TM Domains", "# Exons"]
    return wire.add_raw(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{search}/reports/attributesTabular",
        {
            "searchConfig": {"parameters": {"organism": _organisms(*organisms)}},
            "reportConfig": _tabular_config(columns),
        },
        _text(header[: len(columns)], rows),
    )


PF_ROWS = [
    ["PF3D7_0000001", "PF3D7_0000001.1", "PlasmoDB", PF, "2", "3"],
    ["PF3D7_0000001", "PF3D7_0000001.2", "PlasmoDB", PF, "N/A", "1"],
    ["PF3D7_0000002", "PF3D7_0000002.1", "PlasmoDB", PF, "0", "N/A"],
]
PV_ROWS = [
    ["PVP01_0000001", "PVP01_0000001.1", "PlasmoDB", PV, "1", "1"],
    ["PVP01_0000002", "PVP01_0000002.1", "PlasmoDB", PV, "4", "2"],
]


@pytest.fixture
def store(tmp_path: Path) -> WireStore:
    return WireStore(tmp_path / "wire")


def _facts(tmp_path: Path, store: WireStore) -> FactStore:
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)
    return FactStore.open(out)


def test_a_universe_read_places_every_transcript_and_its_columns(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], PF_ROWS)
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.transcripts_in(PF) == FrozenBitMap([0, 1, 2])
        assert facts.index.record(1).transcript == "PF3D7_0000001.2"
        assert [facts.organism(i) for i in range(3)] == [PF, PF, PF]
        assert facts.attribute(0, "tm_count") == "2"
        assert facts.attribute(1, "tm_count") is None
        assert facts.attribute(2, "exon_count") is None
        assert facts.attribute(0, "organism") == PF
        assert facts.attribute(0, "source_id") == Missing(
            what="attribute source_id of 0"
        )
        assert facts.transcripts_in(PV) == Missing(what=f"record universe of {PV}")


def test_a_universe_of_two_organisms_marks_both(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF, PV], PF_ROWS + PV_ROWS)
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.transcripts_in(PF) == FrozenBitMap([0, 1, 2])
        assert facts.transcripts_in(PV) == FrozenBitMap([3, 4])


def test_an_empty_universe_is_read_and_empty(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    _universe(wire, [PV], [])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.transcripts_in(PV) == FrozenBitMap()


def test_a_universe_row_of_an_organism_not_asked_for_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], PF_ROWS + PV_ROWS)
    wire.cassette()

    with pytest.raises(ValueError, match=PV):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


@pytest.mark.parametrize(
    "rows",
    [
        [PF_ROWS[0][:-1]],
        [[*PF_ROWS[0], "7"]],
    ],
)
def test_a_row_of_another_width_is_refused(
    tmp_path: Path, store: WireStore, rows: list[list[str]]
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], rows)
    wire.cassette()

    with pytest.raises(ValueError, match="columns"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


def test_a_universe_read_without_the_organism_column_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], [row[:3] for row in PF_ROWS], UNIVERSE_COLUMNS[:3])
    wire.cassette()

    with pytest.raises(ValueError, match="organism"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


def test_a_tabular_report_of_another_search_is_ignored(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], PF_ROWS, search="GenesByTransmembraneDomains")
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.index.index_of("PF3D7_0000001.1") is None
        assert facts.transcripts_in(PF) == Missing(what=f"record universe of {PF}")


def _pair_strategy(
    wire: Recorder,
    source: list[str],
    target: list[str],
    syntenic: str = "no",
    leaf: str = TAXON,
) -> None:
    wire.step(1, leaf, {"organism": _organisms(*source)})
    wire.step(
        2,
        ORTHOLOGS,
        {"gene_result": "", "organism": _organisms(*target), "isSyntenic": syntenic},
    )
    wire.add(
        "POST",
        f"{USER}/strategies",
        {
            "name": "pair",
            "isSaved": False,
            "stepTree": {"stepId": 2, "primaryInput": {"stepId": 1}},
        },
        {"id": 50},
    )


def _pair_read(wire: Recorder, rows: list[list[str]]) -> Exchange:
    return wire.add_raw(
        "POST",
        f"{USER}/steps/2/reports/attributesTabular",
        {"reportConfig": _tabular_config(PAIR_COLUMNS)},
        _text(["Gene ID", "", "", "Input Ortholog(s)"], rows),
    )


PAIR_ROWS = [
    ["PVP01_0000001", "PVP01_0000001.1", "PlasmoDB", "PF3D7_0000001,PF3D7_0000002"],
    ["PVP01_0000002", "PVP01_0000002.1", "PlasmoDB", "PF3D7_0000001"],
]
PF_PV = OrthologRead(source=PF, target=PV, syntenic=False)


def test_a_pair_read_stores_the_input_genes_behind_each_target(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _pair_strategy(wire, [PF], [PV])
    _pair_read(wire, PAIR_ROWS)
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert not facts.cut(PF_PV)
        first = facts.index.index_of("PVP01_0000001.1")
        second = facts.index.index_of("PVP01_0000002.1")
        assert (first, second) == (0, 1)
        assert facts.organism(0) == PV
        assert facts.organism(1) == PV
        assert facts.relation(PF_PV, "PF3D7_0000001") == [0, 1]
        assert facts.relation(PF_PV, "PF3D7_0000002") == [0]
        assert facts.relation(PF_PV, "PF3D7_0000003") == []
        syntenic = OrthologRead(source=PF, target=PV, syntenic=True)
        assert facts.relation(syntenic, "PF3D7_0000001") is None


def test_a_syntenic_pair_read_is_its_own_read(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    _pair_strategy(wire, [PF], [PV], syntenic="yes")
    _pair_read(wire, PAIR_ROWS[1:])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        syntenic = OrthologRead(source=PF, target=PV, syntenic=True)
        assert facts.relation(syntenic, "PF3D7_0000001") == [0]
        assert facts.relation(PF_PV, "PF3D7_0000001") is None


def test_a_cut_orthologs_value_leaves_the_pair_unread(
    tmp_path: Path, store: WireStore
) -> None:
    cut = ",".join(f"PF3D7_{i:07d}" for i in range(300))[:4000]
    wire = Recorder(store)
    _pair_strategy(wire, [PF], [PV])
    _pair_read(wire, [PAIR_ROWS[0], [*PAIR_ROWS[1][:3], cut]])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert len(cut) == 4000
        assert facts.cut(PF_PV)
        assert facts.relation(PF_PV, "PF3D7_0000001") is None
        assert facts.index.index_of("PVP01_0000001.1") is None


def test_a_value_just_under_the_cut_is_stored(tmp_path: Path, store: WireStore) -> None:
    genes = ",".join(f"PF3D7_{i:07d}" for i in range(300))[:3999]
    wire = Recorder(store)
    _pair_strategy(wire, [PF], [PV])
    _pair_read(wire, [[*PAIR_ROWS[1][:3], genes]])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.relation(PF_PV, "PF3D7_0000000") == [0]


@pytest.mark.parametrize(
    ("source", "target", "leaf"),
    [
        ([PF, PV], [PV], TAXON),
        ([PF], [PF, PV], TAXON),
        ([PF], [PV], "GenesByTaxonGene"),
    ],
)
def test_a_tabular_report_on_another_tree_is_ignored(
    tmp_path: Path,
    store: WireStore,
    source: list[str],
    target: list[str],
    leaf: str,
) -> None:
    wire = Recorder(store)
    _pair_strategy(wire, source, target, leaf=leaf)
    _pair_read(wire, PAIR_ROWS)
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.index.index_of("PVP01_0000001.1") is None


def test_a_pair_read_without_the_orthologs_column_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _pair_strategy(wire, [PF], [PV])
    wire.add_raw(
        "POST",
        f"{USER}/steps/2/reports/attributesTabular",
        {"reportConfig": _tabular_config(PAIR_COLUMNS[:3])},
        _text(["Gene ID", "", ""], [row[:3] for row in PAIR_ROWS]),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="orthologs"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


def test_a_tree_over_read_universes_and_a_read_pair_reproduces(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(TAXON)
    _universe(wire, [PF], PF_ROWS)
    _universe(wire, [PV], PV_ROWS)
    _pair_strategy(wire, [PF], [PV])
    wire.add(
        "POST",
        f"{USER}/steps/1/reports/standard",
        {"reportConfig": {"attributes": ["primary_key"]}},
        report([(row[0], row[1]) for row in PF_ROWS], 3, 2),
    )
    _pair_read(wire, PAIR_ROWS)
    wire.add(
        "POST",
        f"{USER}/steps/2/reports/standard",
        {"reportConfig": {"attributes": ["primary_key"]}},
        report([(row[0], row[1]) for row in PV_ROWS], 2, 2),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        verdicts = reproduce(store, PLASMO, facts)
    assert verdicts == [
        Verdict(
            cassette="t/one",
            seq=6,
            kind="leaf_count",
            outcome="equal",
            detail="transcripts 3, genes 2",
        ),
        Verdict(
            cassette="t/one",
            seq=8,
            kind="orthologs",
            outcome="equal",
            detail="transcripts 2, genes 2",
        ),
        Verdict(
            cassette="t/one",
            seq=8,
            kind="step_ids",
            outcome="equal",
            detail="2 transcripts",
        ),
    ]


def test_a_universe_read_twice_with_another_value_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PF], PF_ROWS)
    _universe(wire, [PF], [*PF_ROWS[:2], [*PF_ROWS[2][:4], "1", "N/A"]])
    wire.cassette()

    with pytest.raises(ValueError, match=r"tm_count of PF3D7_0000002\.1"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


@pytest.mark.parametrize(
    ("column", "value"),
    [(4, ""), (4, "two"), (5, "NaN"), (5, "1,2")],
)
def test_a_threshold_column_that_is_not_a_number_is_refused_at_read(
    tmp_path: Path, store: WireStore, column: int, value: str
) -> None:
    row = list(PF_ROWS[2])
    row[column] = value
    wire = Recorder(store)
    read = _universe(wire, [PF], [*PF_ROWS[:2], row])
    wire.cassette()

    with pytest.raises(ValueError, match=rf"{read.key()}.*PF3D7_0000002\.1"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


def test_a_pair_read_placing_a_transcript_outside_a_read_universe_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _universe(wire, [PV], PV_ROWS)
    _pair_strategy(wire, [PF], [PV])
    _pair_read(
        wire,
        [
            [*PAIR_ROWS[0][:3], "PF3D7_0000001"],
            ["PVP01_0000003", "PVP01_0000003.1", "PlasmoDB", "PF3D7_0000001"],
        ],
    )
    wire.cassette()

    with pytest.raises(
        ValueError,
        match=rf"universe of {PV} and ortholog read {PF} -> {PV} syntenic=no.*PVP01_0000003\.1",
    ):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


ALIAS_HEADER = ["Gene ID", "Name/ID/Alias", "Type", "Source"]


def _aliases(
    wire: Recorder,
    organisms: list[str],
    rows: list[list[str]],
    header: list[str] = ALIAS_HEADER,
    tables: list[str] | None = None,
) -> Exchange:
    return wire.add_raw(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{TAXON}/reports/tableTabular",
        {
            "searchConfig": {"parameters": {"organism": _organisms(*organisms)}},
            "reportConfig": {
                "tables": ["Alias"] if tables is None else tables,
                "includeHeader": True,
                "attachmentType": "text",
            },
        },
        _text(header, rows),
    )


def test_an_alias_read_stores_each_alias_and_marks_the_organism_read(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _aliases(
        wire,
        [PF],
        [
            ["PF3D7_0000001", "PFA0001w", "previous ID", "PlasmoDB"],
            ["PF3D7_0000002", "MSP1", "name", "PlasmoDB"],
            ["PF3D7_0000001", "MSP1", "synonym", "PlasmoDB"],
        ],
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.alias_genes("pfa0001W") == ["PF3D7_0000001"]
        assert facts.alias_genes("MSP1") == ["PF3D7_0000001", "PF3D7_0000002"]
        assert (facts.alias_read(PF), facts.alias_read(PV)) == (True, False)


def test_an_alias_read_of_two_organisms_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _aliases(wire, [PF, PV], [["PF3D7_0000001", "MSP1", "name", "PlasmoDB"]])
    wire.cassette()

    with pytest.raises(ValueError, match="an alias read names 2 organisms"):
        _facts(tmp_path, store)


def test_an_alias_row_without_an_alias_is_refused_alone(
    tmp_path: Path, store: WireStore, caplog: pytest.LogCaptureFixture
) -> None:
    wire = Recorder(store)
    read = _aliases(
        wire,
        [PF],
        [
            ["PF3D7_0000001", "N/A", "name", "PlasmoDB"],
            ["PF3D7_0000002", "", "name", "PlasmoDB"],
            ["PF3D7_0000002", "MSP2", "name", "PlasmoDB"],
        ],
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.alias_genes("MSP2") == ["PF3D7_0000002"]
        assert facts.alias_read(PF)
    assert [record.getMessage() for record in caplog.records] == [
        f"exchange {read.key()} row 1 of the alias table is refused: no alias",
        f"exchange {read.key()} row 2 of the alias table is refused: no alias",
    ]


def test_an_alias_row_without_a_gene_is_refused_with_its_exchange(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    read = _aliases(wire, [PF], [["N/A", "MSP1", "name", "PlasmoDB"]])
    wire.cassette()

    with pytest.raises(ValueError, match=f"exchange {read.key()} row 1"):
        _facts(tmp_path, store)


def test_an_alias_read_of_another_header_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _aliases(wire, [PF], [["PF3D7_0000001", "x"]], header=["Gene ID", "Alias"])
    wire.cassette()

    with pytest.raises(ValueError, match="alias table"):
        _facts(tmp_path, store)


def test_a_table_read_of_another_table_is_not_a_fact(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _aliases(wire, [PF], [], header=["Gene ID", "Product"], tables=["Products"])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert not facts.alias_read(PF)


def _taxon_definition(wire: Recorder, vocabulary: object) -> None:
    wire.add(
        "GET",
        f"{SERVICE}/record-types/transcript/searches/{TAXON}",
        response={
            "searchData": {
                "urlSegment": TAXON,
                "parameters": [
                    {
                        "name": "organism",
                        "type": "multi-pick-vocabulary",
                        "vocabulary": vocabulary,
                    }
                ],
            }
        },
    )
    wire.exchanges[-1] = wire.exchanges[-1].model_copy(
        update={"query": [("expandParams", "true")]}
    )


def _term(term: str, *children: object) -> object:
    return {"data": {"term": term, "display": term}, "children": list(children)}


def test_the_taxon_definition_names_the_site_organisms(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _taxon_definition(
        wire,
        _term(
            "root", _term("Plasmodium", _term(PF), _term(PV)), _term("Hepatocystis sp.")
        ),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.site_organisms() == frozenset({PF, PV, "Hepatocystis sp."})
