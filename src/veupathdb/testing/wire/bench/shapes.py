import json

from veupathdb.json_types import JSONValue


def field_shape(value: JSONValue) -> JSONValue:
    match value:
        case dict() if value and all(key.isdigit() for key in value):
            texts = {json.dumps(field_shape(i), sort_keys=True) for i in value.values()}
            kinds: list[JSONValue] = []
            kinds.extend(sorted(texts))
            return kinds
        case dict():
            return {key: field_shape(item) for key, item in value.items()}
        case list():
            return [field_shape(item) for item in value[:1]]
        case None:
            return "null"
        case _:
            return type(value).__name__
