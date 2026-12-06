"""One analysis instance reads back its name, its parameters and its run status.

WDK ``StepAnalysisInstanceService.getStepAnalysisInstance`` answers
``StepAnalysisFormatter.getStepAnalysisInstanceJson``, the body the create call
answers, with the status the factory calculates for the instance.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from veupathdb.wdk import WDKStepAnalysisConfig
from veupathdb.wdk.client import VEuPathDBClient
from veupathdb.wdk.strategy_api.api import StrategyAPI

_RECORDED = json.loads(
    (
        Path(__file__).parent / "fixtures" / "step_analysis_instance_go_enrichment.json"
    ).read_text()
)["body"]


def _api(asked: list[str]) -> StrategyAPI:
    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json=_RECORDED)

    client = VEuPathDBClient(
        base_url="https://plasmodb.invalid/service",
        transport=httpx.MockTransport(answer),
    )
    return StrategyAPI(client, user_id="1000001")


@pytest.mark.usefixtures("wdk_request_token")
async def test_an_instance_is_read_with_its_stable_parameter_values() -> None:
    asked: list[str] = []

    instance: WDKStepAnalysisConfig = await _api(asked).get_step_analysis(
        227274500, 200111380
    )

    assert [a for a in asked if "/service/" in a] == [
        "GET /service/users/1000001/steps/227274500/analyses/200111380"
    ]
    assert (
        instance.analysis_id,
        instance.analysis_name,
        instance.status,
        instance.parameters,
    ) == (
        200111380,
        "go-enrichment",
        "CREATED",
        {
            "goAssociationsOntologies": "Molecular Function",
            "organism": "Plasmodium falciparum 3D7",
            "goSubset": "No",
            "pValueCutoff": "0.05",
            "goEvidenceCodes": '["Computed","Curated"]',
        },
    )
