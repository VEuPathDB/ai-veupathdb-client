"""VEuPathDB /temporary-results helpers for downloads."""

from collections.abc import Sequence
from typing import Final, Literal

from veupathdb.logging import get_logger
from veupathdb.wdk.strategy_api.steps import StepsMixin
from veupathdb.wdk.wdk_models import (
    WDKAnswer,
    WDKFilterValue,
    WDKTemporaryResult,
)

logger = get_logger(__name__)

DownloadFormat = Literal["csv", "tab", "json"]
TABULAR_REPORTER: Final = "attributesTabular"
_ATTACHMENTS: Final[dict[DownloadFormat, str]] = {"csv": "csv", "tab": "text"}
ONE_TRANSCRIPT_PER_GENE: Final = "representativeTranscriptOnly"


def _reporter_filter(
    output_format: DownloadFormat, view_filters: Sequence[WDKFilterValue]
) -> dict[str, object]:
    names = [view.name for view in view_filters]
    carried = output_format != "json" and set(names) <= {ONE_TRANSCRIPT_PER_GENE}
    if not carried:
        msg = f"A {output_format} file of a step cannot apply the view filters {names}"
        raise ValueError(msg)
    return {"applyFilter": True}


class TemporaryResultsAPI(StepsMixin):
    """API for creating and managing temporary result downloads."""

    async def create_temporary_result(
        self,
        step_id: int,
        reporter: str = "standard",
        format_config: dict[str, object] | None = None,
        user_id: str | None = None,
    ) -> WDKTemporaryResult:
        """Create a temporary result for download.

        :param step_id: Step ID to export.
        :param reporter: WDK reporter name (standard, fullRecord, etc.).
        :param format_config: Reporter-specific configuration.
        :param user_id: Explicit user ID override, or ``None`` to use resolved.
        :returns: Validated temporary result with ID.
        """
        payload: dict[str, object] = {
            "stepId": step_id,
            # WDK expects "reportName" here; using "reporterName" triggers
            # 400: JSONObject["reportName"] not found.
            "reportName": reporter,
            # WDK requires reportConfig even when empty — omitting it triggers
            # 400: JSONObject["reportConfig"] not found.
            "reportConfig": format_config or {},
        }

        logger.info(
            "Creating temporary result",
            step_id=step_id,
            reporter=reporter,
        )

        await self._get_user_id(user_id)
        raw = await self.client.post("/temporary-results", json=payload)
        return WDKTemporaryResult.model_validate(raw)

    async def _shown_columns(self, step_id: int, user_id: str | None) -> list[str]:
        step = await self.find_step(step_id, user_id)
        chosen = step.display_preferences.column_selection
        if chosen:
            return list(chosen)
        search = await self.client.get_search_details(
            step.record_class_name or "", step.search_name, expand_params=False
        )
        return list(search.search_data.default_attributes)

    async def get_download_url(
        self,
        step_id: int,
        output_format: DownloadFormat = "csv",
        attributes: list[str] | None = None,
        user_id: str | None = None,
        *,
        view_filters: Sequence[WDKFilterValue] | None = None,
    ) -> str:
        """Make a file of a step's records and return where the site serves it.

        csv and tab are the site's tabular report, with the step's shown
        columns when no attributes are named; json is the standard report.
        A temporary result of a step carries no view filters, so the one
        transcript per gene filter goes as the transcript reporter's
        ``applyFilter``, and any other view filter is refused.
        """
        applied = _reporter_filter(output_format, view_filters) if view_filters else {}
        if output_format == "json":
            reporter = "standard"
            config: dict[str, object] = {"attributes": attributes} if attributes else {}
        else:
            reporter = TABULAR_REPORTER
            config = {
                "attributes": attributes or await self._shown_columns(step_id, user_id),
                "includeHeader": True,
                "attachmentType": _ATTACHMENTS[output_format],
                **applied,
            }
        result = await self.create_temporary_result(
            step_id=step_id, reporter=reporter, format_config=config, user_id=user_id
        )
        base = self.client.base_url.rstrip("/")
        return f"{base}/temporary-results/{result.id}"

    async def get_step_preview(
        self,
        step_id: int,
        limit: int = 100,
        attributes: list[str] | None = None,
        user_id: str | None = None,
    ) -> WDKAnswer:
        """Get preview of step results.

        :param step_id: Step ID.
        :param limit: Max records to return.
        :param attributes: Attributes to include.
        :param user_id: Explicit user ID override, or ``None`` to use resolved.
        :returns: Validated WDK answer with records.
        """
        report_config: dict[str, object] = {
            "pagination": {
                "offset": 0,
                "numRecords": limit,
            }
        }
        if attributes:
            report_config["attributes"] = attributes

        uid = await self._get_user_id(user_id)
        return await self._standard_report(step_id, report_config, user_id=uid)
