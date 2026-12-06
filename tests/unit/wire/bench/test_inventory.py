import os
from pathlib import Path

import pytest

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.inventory import (
    CLASSES,
    Shape,
    class_of,
    shape_of,
    tally,
)

E2E_WIRE = Path(os.environ.get("E2E_WIRE", ""))
NEEDS_E2E_WIRE = "E2E_WIRE names no e2e recording directory"
needs_recordings = pytest.mark.skipif(
    "E2E_WIRE" not in os.environ, reason=NEEDS_E2E_WIRE
)


def test_a_step_report_path_has_one_shape() -> None:
    assert shape_of(
        "POST", "/plasmo.qa/service/users/123/steps/456/reports/standard"
    ) == Shape(method="POST", template="/users/{u}/steps/{id}/reports/standard")


def test_a_search_path_names_its_record_type_and_search() -> None:
    assert shape_of(
        "GET", "/toxo.qa/service/record-types/transcript/searches/GenesByText"
    ) == Shape(method="GET", template="/record-types/{rt}/searches/{s}")


def test_a_column_report_names_its_column() -> None:
    assert shape_of(
        "POST", "/plasmo.qa/service/users/7/steps/8/columns/tm_count/reports/byValue"
    ) == Shape(
        method="POST", template="/users/{u}/steps/{id}/columns/{c}/reports/byValue"
    )


def test_a_histogram_names_its_column() -> None:
    assert shape_of(
        "POST", "/plasmo.qa/service/users/7/steps/8/reports/chip_score-histogram"
    ) == Shape(method="POST", template="/users/{u}/steps/{id}/reports/{c}-histogram")


def test_the_site_page_of_every_project_is_one_shape() -> None:
    assert shape_of("GET", "/plasmo.qa/app") == shape_of("GET", "/veupathdb.qa/app")


def test_the_service_root_is_its_own_shape() -> None:
    assert shape_of("GET", "/veupathdb.qa/service") == Shape(method="GET", template="/")


def test_the_current_user_keeps_its_name() -> None:
    assert shape_of("GET", "/plasmo.qa/service/users/current") == Shape(
        method="GET", template="/users/current"
    )


def test_an_eda_path_keeps_its_prefix() -> None:
    assert shape_of(
        "POST", "/eda/studies/DS_1a2b/entities/EUPATH_0000096/count"
    ) == Shape(method="POST", template="/eda/studies/{id}/entities/{e}/count")


def test_an_eda_analysis_names_its_project() -> None:
    assert shape_of("PATCH", "/eda/users/900000001/analyses/PlasmoDB/kbEpVzU") == Shape(
        method="PATCH", template="/eda/users/{u}/analyses/{p}/{id}"
    )


def test_a_vdi_dataset_keeps_its_prefix() -> None:
    assert shape_of("GET", "/vdi/datasets/Fd88I49xhR09J") == Shape(
        method="GET", template="/vdi/datasets/{id}"
    )


def test_a_step_analysis_result_names_both_ids() -> None:
    assert shape_of(
        "GET", "/plasmo.qa/service/users/1/steps/2/analyses/3/result/status"
    ) == Shape(
        method="GET", template="/users/{u}/steps/{id}/analyses/{a}/result/status"
    )


@needs_recordings
def test_the_recordings_tally_matches_the_spec() -> None:
    counts = tally(WireStore(E2E_WIRE))
    standard = "/record-types/{rt}/searches/{s}/reports/standard"
    assert counts[Shape(method="POST", template=standard)] == 628
    step = "/users/{u}/steps/{id}/reports/standard"
    assert counts[Shape(method="POST", template=step)] == 606


@needs_recordings
def test_every_recorded_shape_has_a_class() -> None:
    recorded = {f"{s.method} {s.template}" for s in tally(WireStore(E2E_WIRE))}
    assert recorded <= CLASSES.keys()


def test_an_eda_distribution_names_its_variable() -> None:
    path = "/eda/studies/DS_1/entities/EUPATH_1/variables/EUPATH_2/distribution"
    assert shape_of("POST", path) == Shape(
        method="POST",
        template="/eda/studies/{id}/entities/{e}/variables/{v}/distribution",
    )


def test_a_word_cloud_names_its_column() -> None:
    assert shape_of(
        "POST", "/plasmo.qa/service/users/7/steps/8/reports/organism-wordCloud"
    ) == Shape(method="POST", template="/users/{u}/steps/{id}/reports/{c}-wordCloud")


def test_a_filter_summary_names_its_parameter() -> None:
    path = "/plasmo.qa/service/record-types/transcript/searches/S/org/summary-counts"
    assert shape_of("POST", path) == Shape(
        method="POST", template="/record-types/{rt}/searches/{s}/{param}/summary-counts"
    )


def test_an_eda_job_names_its_id() -> None:
    assert shape_of("GET", "/eda/jobs/abc123") == Shape(
        method="GET", template="/eda/jobs/{id}"
    )


def test_a_service_path_ending_in_app_is_not_the_site_page() -> None:
    assert shape_of("GET", "/plasmo.qa/service/record-types/app") == Shape(
        method="GET", template="/record-types/{rt}"
    )


def test_every_step_analysis_shape_is_state() -> None:
    analyses = [
        shape for shape in CLASSES if "/analys" in shape and "/eda/" not in shape
    ]
    assert len(analyses) == 5
    assert {CLASSES[shape] for shape in analyses} == {"state"}


@pytest.mark.parametrize(
    "path",
    [
        (
            "/plasmo.qa/service/record-types/transcript/searches/GenesByTaxon"
            "/reports/attributesTabular"
        ),
        "/plasmo.qa/service/users/7/steps/8/reports/attributesTabular",
    ],
)
def test_a_tabular_report_is_computed(path: str) -> None:
    shape = shape_of("POST", path)
    assert CLASSES[f"{shape.method} {shape.template}"] == "computed"


def test_a_shape_takes_its_class_and_an_unknown_shape_is_a_miss() -> None:
    assert class_of("GET", "/plasmo.qa/service/record-types/transcript") == "keyed"
    assert class_of("POST", "/plasmo.qa/service/users/7/steps") == "state"
    assert class_of("POST", "/plasmo.qa/service/users/7/baskets") == "miss"
