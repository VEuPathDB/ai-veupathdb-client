from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

from veupathdb.json_types import JSONValue


def leaf_key(
    record_type: str,
    search: str,
    parameters: Mapping[str, str],
    filters: Sequence[JSONValue] = (),
    weight: int = 0,
) -> str:
    canonical = json.dumps(
        {
            "recordType": record_type,
            "search": search,
            "parameters": dict(parameters),
            "filters": list(filters),
            "weight": weight,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
