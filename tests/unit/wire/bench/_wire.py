import json
from datetime import UTC, datetime

from veupathdb.testing.wire import Cassette, CassetteHeader, Exchange, WireStore

PLASMO = "qa.plasmodb.org"
TOXO = "qa.toxodb.org"
SERVICE = "/plasmo.qa/service"
USER = f"{SERVICE}/users/900000001"
RECORDED_AT = datetime(2026, 12, 1, 11, 30, tzinfo=UTC)
SIGNALP = "GenesWithSignalPeptide"
SIGNALP_VALUES = {
    "organism": '["Plasmodium falciparum 3D7"]',
    "signalp_version": "SignalP-6.0",
}
TM = "GenesByTransmembraneDomains"
TM_VALUES = {
    "max_tm": "99",
    "min_tm": "2",
    "organism": '["Plasmodium falciparum 3D7"]',
}
GO = "GenesByGoTerm"
GO_VALUES = {
    "go_term": "N/A",
    "go_term_evidence": '["Curated", "Computed"]',
    "go_term_slim": "No",
    "go_typeahead": '["GO:0003735"]',
    "organism": '["Plasmodium falciparum 3D7"]',
}
WHOLE = {
    "attributes": ["primary_key"],
    "pagination": {"offset": 0, "numRecords": 10000},
}
REPRESENTATIVE = [
    {"name": "representativeTranscriptOnly", "value": {}, "disabled": False}
]
BOOLEAN = "boolean_question_TranscriptRecordClasses_TranscriptRecordClass"
TREE = {
    "name": "s",
    "isPublic": False,
    "isSaved": False,
    "stepTree": {
        "stepId": 3,
        "primaryInput": {"stepId": 1},
        "secondaryInput": {"stepId": 2},
    },
}


class Recorder:
    def __init__(self, store: WireStore, host: str = PLASMO) -> None:
        self.store = store
        self.host = host
        self.exchanges: list[Exchange] = []

    def add(
        self,
        method: str,
        path: str,
        body: object = None,
        response: object = None,
        status: int = 200,
    ) -> Exchange:
        return self.add_raw(
            method,
            path,
            body,
            None if response is None else json.dumps(response).encode(),
            status,
        )

    def add_raw(
        self,
        method: str,
        path: str,
        body: object,
        response: bytes | None,
        status: int = 200,
    ) -> Exchange:
        exchange = Exchange.model_validate(
            {
                "seq": len(self.exchanges),
                "host": self.host,
                "method": method,
                "path": path,
                "body": None if body is None else json.dumps(body),
                "credential": "registered",
                "epoch": 0,
                "status": status,
                "response": None if response is None else self.store.put_body(response),
                "ms": 12.0,
            }
        )
        self.exchanges.append(exchange)
        return exchange

    def step(self, step_id: int, search: str, parameters: dict[str, str]) -> None:
        self.add(
            "POST",
            f"{USER}/steps",
            {"searchName": search, "searchConfig": {"parameters": parameters}},
            {"id": step_id},
        )

    def searched(self, search: str) -> None:
        self.add(
            "GET",
            f"{SERVICE}/record-types/transcript/searches/{search}",
            response={"searchData": {"urlSegment": search}},
        )

    def cassette(self, name: str = "t/one") -> Cassette:
        cassette = Cassette(
            header=CassetteHeader(cassette=name, recorded_at=RECORDED_AT),
            exchanges=self.exchanges,
        )
        self.store.write_cassette(cassette)
        return cassette


def report(
    records: list[tuple[str, str]], total: int, display: int, view: int | None = None
) -> dict[str, object]:
    return {
        "records": [
            {
                "id": [
                    {"name": "gene_source_id", "value": gene},
                    {"name": "source_id", "value": transcript},
                    {"name": "project_id", "value": "PlasmoDB"},
                ],
                "attributes": {"primary_key": gene},
                "tables": {},
                "tableErrors": [],
                "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            }
            for gene, transcript in records
        ],
        "meta": {
            "totalCount": total,
            "displayTotalCount": display,
            "viewTotalCount": total if view is None else view,
            "responseCount": len(records),
            "recordClassName": "transcript",
        },
    }


def transcripts(genes: int, extra: int) -> list[tuple[str, str]]:
    records = [(f"PF3D7_{i:07d}", f"PF3D7_{i:07d}.1") for i in range(genes)]
    records += [(f"PF3D7_{i:07d}", f"PF3D7_{i:07d}.2") for i in range(extra)]
    return records


def combine_cassette(store: WireStore, operator: str) -> Recorder:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.searched(GO)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.step(2, GO, GO_VALUES)
    wire.step(
        3,
        BOOLEAN,
        {
            "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_right_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_operator": operator,
        },
    )
    return wire
