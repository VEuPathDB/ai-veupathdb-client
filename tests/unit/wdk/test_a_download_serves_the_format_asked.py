from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from veupathdb.auth_context import veupathdb_auth_token_ctx
from veupathdb.wdk.client import VEuPathDBClient
from veupathdb.wdk.temporary_results import DownloadFormat, TemporaryResultsAPI
from veupathdb.wdk.wdk_models import WDKFilterValue

_STEP = 4401
_SEARCH = "GenesByText"
_BASE = "https://plasmodb.invalid/service"


@dataclass
class _Site:
    column_selection: list[str] | None = None
    created: list[dict[str, Any]] = field(default_factory=list)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/service")
        if path == f"/users/1/steps/{_STEP}":
            preferences = (
                {}
                if self.column_selection is None
                else {"columnSelection": self.column_selection}
            )
            return httpx.Response(
                200,
                json={
                    "id": _STEP,
                    "searchName": _SEARCH,
                    "searchConfig": {"parameters": {}},
                    "recordClassName": "transcript",
                    "displayPreferences": preferences,
                },
            )
        if path == f"/record-types/transcript/searches/{_SEARCH}":
            return httpx.Response(
                200,
                json={
                    "searchData": {
                        "urlSegment": _SEARCH,
                        "defaultAttributes": ["primary_key", "gene_product"],
                    },
                    "validation": {"level": "NONE", "isValid": False},
                },
            )
        if path == "/temporary-results":
            self.created.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "abc"})
        return httpx.Response(404)


@pytest.fixture
def site() -> Iterator[_Site]:
    reset = veupathdb_auth_token_ctx.set("a-registered-token")
    yield _Site()
    veupathdb_auth_token_ctx.reset(reset)


def _api(site: _Site) -> TemporaryResultsAPI:
    client = VEuPathDBClient(
        base_url=_BASE, site_id="plasmodb", transport=httpx.MockTransport(site.answer)
    )
    return TemporaryResultsAPI(client, user_id="1")


@pytest.mark.parametrize(
    ("output_format", "attachment"), [("csv", "csv"), ("tab", "text")]
)
async def test_a_table_download_is_the_sites_tabular_report(
    site: _Site, output_format: DownloadFormat, attachment: str
) -> None:
    url = await _api(site).get_download_url(
        _STEP, output_format=output_format, attributes=["primary_key", "organism"]
    )

    assert (url, site.created) == (
        f"{_BASE}/temporary-results/abc",
        [
            {
                "stepId": _STEP,
                "reportName": "attributesTabular",
                "reportConfig": {
                    "attributes": ["primary_key", "organism"],
                    "includeHeader": True,
                    "attachmentType": attachment,
                },
            }
        ],
    )


async def test_a_table_with_no_attributes_named_has_the_columns_the_step_shows(
    site: _Site,
) -> None:
    site.column_selection = ["primary_key", "exon_count"]

    await _api(site).get_download_url(_STEP)

    assert site.created[0]["reportConfig"]["attributes"] == [
        "primary_key",
        "exon_count",
    ]


async def test_a_table_with_no_columns_chosen_has_the_searchs_default_columns(
    site: _Site,
) -> None:
    await _api(site).get_download_url(_STEP, output_format="tab")

    assert site.created[0]["reportConfig"]["attributes"] == [
        "primary_key",
        "gene_product",
    ]


async def test_a_json_download_is_the_standard_report(site: _Site) -> None:
    await _api(site).get_download_url(
        _STEP, output_format="json", attributes=["gene_product"]
    )

    assert site.created == [
        {
            "stepId": _STEP,
            "reportName": "standard",
            "reportConfig": {"attributes": ["gene_product"]},
        }
    ]


_ONE_PER_GENE = WDKFilterValue(name="representativeTranscriptOnly", value={})


async def test_a_table_of_one_transcript_per_gene_asks_the_reporter_to_filter(
    site: _Site,
) -> None:
    await _api(site).get_download_url(
        _STEP, attributes=["primary_key"], view_filters=[_ONE_PER_GENE]
    )

    assert site.created[0]["reportConfig"] == {
        "attributes": ["primary_key"],
        "includeHeader": True,
        "attachmentType": "csv",
        "applyFilter": True,
    }


async def test_a_view_filter_a_temporary_result_cannot_carry_is_refused(
    site: _Site,
) -> None:
    basket = WDKFilterValue(name="in_basket_filter", value={})

    with pytest.raises(ValueError, match="in_basket_filter"):
        await _api(site).get_download_url(_STEP, view_filters=[basket])
    with pytest.raises(ValueError, match="representativeTranscriptOnly"):
        await _api(site).get_download_url(
            _STEP, output_format="json", view_filters=[_ONE_PER_GENE]
        )
    assert site.created == []
