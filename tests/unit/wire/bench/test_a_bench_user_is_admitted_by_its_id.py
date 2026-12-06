from veupathdb.testing.wire import FAKE_USER_ID
from veupathdb.testing.wire.bench.answer.admission import admitted
from veupathdb.testing.wire.bench.answer.model import AnswerRequest, Miss

_REPORT = "steps/200000001/reports/standard"


def _request(user: str) -> AnswerRequest:
    return AnswerRequest(
        host="qa.plasmodb.org",
        method="POST",
        path=f"/plasmo.qa/service/users/{user}/{_REPORT}",
        query=(),
        body=b"",
    )


def test_the_bench_user_written_with_a_leading_zero_is_admitted() -> None:
    assert admitted(_request(f"0{FAKE_USER_ID}"), "computed") is None


def test_another_user_is_refused_by_name() -> None:
    assert admitted(_request("12345"), "computed") == Miss(
        reason="user 12345 is not the bench user"
    )
