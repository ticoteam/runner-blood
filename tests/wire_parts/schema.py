"""Strict, dependency-free subset used by the pinned runner schemas."""
import json
import math
import re


class Mismatch(Exception):
    """Only fixed schema paths and rule names belong in a diagnostic."""


def require(ok, reason):
    if not ok:
        raise Mismatch(reason)


def decode(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON key")
        return result

    def finite(value):
        number = float(value)
        require(math.isfinite(number), "non-finite number")
        return number

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)
    except (ValueError, UnicodeError, RecursionError):
        raise Mismatch("invalid JSON") from None


KEYS = {
    "title", "description", "default", "x-note", "x-open-enum", "$ref", "type", "enum", "const",
    "oneOf", "anyOf", "required", "properties", "additionalProperties", "patternProperties",
    "propertyNames", "maxProperties", "items", "prefixItems", "minItems", "maxItems", "minLength",
    "maxLength", "pattern", "minimum", "maximum",
}
KINDS = {dict: "object", list: "array", str: "string", int: "integer",
         bool: "boolean", float: "number", type(None): "null"}


def validate(defs, rule, value, path):
    if type(rule) is bool:
        require(rule, path + " unexpected field")
        return
    if rule.keys() - KEYS:
        raise RuntimeError("unsupported schema keyword at " + path)
    if "$ref" in rule:
        prefix = "#/$defs/"
        if not rule["$ref"].startswith(prefix):
            raise RuntimeError("unsupported schema reference")
        validate(defs, defs[rule["$ref"][len(prefix):]], value, path)
    for op in ("anyOf", "oneOf"):
        if op in rule:
            matches, errors = 0, []
            for choice in rule[op]:
                try:
                    validate(defs, choice, value, path)
                    matches += 1
                except Mismatch as error:
                    errors.append(str(error))
            if not matches or (op == "oneOf" and matches != 1):
                raise Mismatch(path + " " + op + " " + " | ".join(errors))
    if "type" in rule:
        kinds = rule["type"]
        if isinstance(kinds, str):
            kinds = [kinds]
        kind = KINDS[type(value)]
        require(kind in kinds or (kind == "integer" and "number" in kinds), path + " type")
    if "const" in rule:
        require(type(value) is type(rule["const"]) and value == rule["const"], path + " const")
    if "enum" in rule and not rule.get("x-open-enum"):
        require(any(type(v) is type(value) and v == value for v in rule["enum"]), path + " enum")
    if type(value) is dict:
        for name in rule.get("required", []):
            require(name in value, path + "." + name + " required")
        require(len(value) <= rule.get("maxProperties", math.inf), path + " maxProperties")
        props = rule.get("properties", {})
        for name, child in value.items():
            validate(defs, rule.get("propertyNames", {}), name, path + " key")
            if name in props:
                validate(defs, props[name], child, path + "." + name)
            matched = False
            for pattern, schema in rule.get("patternProperties", {}).items():
                if re.search(pattern, name):
                    matched = True
                    validate(defs, schema, child, path + ".*")
            if name not in props and not matched:
                validate(defs, rule.get("additionalProperties", True), child, path + ".*")
    elif type(value) is list:
        require(rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", math.inf), path + " count")
        prefix = rule.get("prefixItems", [])
        for i, item in enumerate(value):
            schema = prefix[i] if i < len(prefix) else rule.get("items", True)
            validate(defs, schema, item, path + "[]")
    elif type(value) is str:
        require(rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", math.inf), path + " length")
        if "pattern" in rule:
            require(re.search(rule["pattern"], value), path + " pattern")
    elif type(value) in (int, float):
        require(rule.get("minimum", -math.inf) <= value <= rule.get("maximum", math.inf), path + " range")
