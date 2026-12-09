"""
R4: the answer's form (a JSON Schema) for the AIs other than Claude. Claude Code takes the app's schemas as they are.
OpenAI's structured answers (ChatGPT, through Codex CLI) want a "strict" schema: every property in `required`,
`additionalProperties: false` on every object and no `default`; a property that was not required may then be null,
and `without_nulls()` takes those nulls out of the answer again, so the app reads it with its usual defaults.
`inlined()` puts each `$ref` in its place, for a service that does not follow references.
"""
import copy

NULL = {"type": "null"}


def strict(schema: dict) -> dict:
    """A copy of `schema` in the strict form (the app's own schema is not changed)."""
    schema = copy.deepcopy(schema)
    _strict(schema)
    return schema


def _strict(node) -> None:
    if isinstance(node, list):
        for item in node:
            _strict(item)
        return
    if not isinstance(node, dict):
        return
    node.pop("default", None)
    properties = node.get("properties")
    if isinstance(properties, dict):
        # A property may be called "required" (an activity's): only the names in "properties" are fields.
        required = set(node.get("required") or [])
        for name in list(properties):
            _strict(properties[name])
            if name not in required:
                properties[name] = _nullable(properties[name])
        node["required"] = list(properties)
        node["additionalProperties"] = False
    for key, value in node.items():
        if key != "properties":
            _strict(value)


def _nullable(schema: dict) -> dict:
    if NULL in schema.get("anyOf", []) or schema.get("type") == "null":
        return schema
    return {"anyOf": [schema, dict(NULL)]}


def without_nulls(value):
    """The answer without the keys whose value is null (a strict schema's way of saying "not given")."""
    if isinstance(value, dict):
        return {key: without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [without_nulls(item) for item in value]
    return value


def inlined(schema: dict) -> dict:
    """A copy of `schema` with every `$ref` replaced by its definition, and no `$defs`."""
    definitions = schema.get("$defs") or {}

    def resolve(node, depth: int = 0):
        if depth > 20:   # the app's schemas never refer to themselves: a safety stop
            return {}
        if isinstance(node, list):
            return [resolve(item, depth) for item in node]
        if not isinstance(node, dict):
            return node
        reference = node.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/$defs/"):
            found = resolve(definitions.get(reference.split("/")[-1], {}), depth + 1)
            return {**found, **{key: resolve(item, depth) for key, item in node.items() if key != "$ref"}}
        return {key: resolve(item, depth) for key, item in node.items() if key != "$defs"}

    return resolve(copy.deepcopy(schema))
