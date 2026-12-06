import gzip
import json
from pathlib import Path

from tests.unit.wire.bench._wire import SIGNALP, SIGNALP_VALUES, TM, TM_VALUES

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.fill_plan import LeafSpec
from veupathdb.testing.wire.bench.plan import load_plan
from veupathdb.testing.wire.bench.search_catalog import SearchCatalog
from veupathdb.testing.wire.models import Cassette

PF = '["Plasmodium falciparum 3D7"]'
EXPORT = "GenesByExportPrediction"
RECORDED = [
    LeafSpec(search=SIGNALP, parameters=SIGNALP_VALUES),
    LeafSpec(search=TM, parameters=TM_VALUES),
    LeafSpec(search=EXPORT, parameters={"min_exportpred_score": "1.5", "organism": PF}),
]
CATALOG = SearchCatalog(
    parameters={
        SIGNALP: ["organism", "signalp_version"],
        TM: ["organism", "min_tm", "max_tm"],
        EXPORT: ["organism", "min_exportpred_score"],
        "GenesByTaxon": ["organism"],
        "GenesByExonCount": ["organism", "scope", "num_exons_gte", "num_exons_lte"],
        "GenesByOrthologs": ["gene_result", "organism", "isSyntenic"],
        "GenesByNgsSnps": ["organism"],
    }
)


def plan_cassettes(store: WireStore) -> list[Cassette]:
    return load_plan(store).cassettes


def write_catalog(path: Path, catalog: SearchCatalog) -> None:
    searches = [
        {"urlSegment": search, "paramNames": names}
        for search, names in catalog.parameters.items()
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"searches": {"transcript": searches}}).encode()
    path.write_bytes(gzip.compress(body))
