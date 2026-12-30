from ..query_parsing import compare
from .base import QueryValue, VariantQuery, ValidationError


def bracket_filter(qv: QueryValue) -> VariantQuery:
    if not qv.is_numeric() or not (1 <= int(qv.value) <= 5):
        raise ValidationError(f'Value {qv.value} is not supported for bracket search. Choose a value between 1 and 5.')
    return qv.to_filter(compare('bracket', qv.operator, int(qv.value)))
