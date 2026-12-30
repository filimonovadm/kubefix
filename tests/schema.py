"""A validator for the part of JSON Schema that our schema uses."""

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent
SCHEMA = json.loads((ROOT / 'docs' / 'result.schema.json').read_text())
TYPES = {'object': dict, 'array': list, 'string': str, 'integer': int}
KNOWN_KEYWORDS = {
    '$defs',
    '$ref',
    '$schema',
    'additionalProperties',
    'description',
    'enum',
    'items',
    'maximum',
    'minItems',
    'minimum',
    'pattern',
    'properties',
    'required',
    'title',
    'type',
}


def schema_errors(
        value: Any,
        schema: dict[str, Any] = SCHEMA,
        path: str = 'result',
) -> list[str]:
    unknown = schema.keys() - KNOWN_KEYWORDS
    assert not unknown, f'the validator does not know {unknown}'
    if '$ref' in schema:
        name = schema['$ref'].removeprefix('#/$defs/')
        return schema_errors(value, SCHEMA['$defs'][name], path)
    if type(value) is not TYPES[schema['type']]:
        return [f'{path}: not {schema['type']}']
    errors = []
    if 'enum' in schema and value not in schema['enum']:
        errors.append(f'{path}: {value!r} is not allowed')
    if 'pattern' in schema and not re.search(schema['pattern'], value):
        errors.append(f'{path}: {value!r} has the wrong form')
    if value_outside(value, schema):
        errors.append(f'{path}: {value} is out of range')
    if isinstance(value, dict):
        errors += object_errors(value, schema, path)
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            errors.append(f'{path}: too few items')
        for index, item in enumerate(value):
            errors += schema_errors(item, schema['items'], f'{path}[{index}]')
    return errors


def value_outside(value: Any, schema: dict[str, Any]) -> bool:
    return (
        ('minimum' in schema and value < schema['minimum'])
        or ('maximum' in schema and value > schema['maximum']))


def object_errors(
        value: dict[str, Any], schema: dict[str, Any], path: str) -> list[str]:
    known = schema['properties']
    errors = [
        f'{path}: {name} is missing'
        for name in schema['required']
        if name not in value
    ]
    for name, item in value.items():
        if name in known:
            errors += schema_errors(item, known[name], f'{path}.{name}')
        elif schema['additionalProperties'] is False:
            errors.append(f'{path}: {name} is unknown')
    return errors
