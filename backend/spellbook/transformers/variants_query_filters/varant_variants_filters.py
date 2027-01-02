from spellbook.models import VariantOfCombo
from ..query_parsing import compare
from .base import QueryValue, VariantQuery, Q, ValidationError


def variants_filter(qv: QueryValue) -> VariantQuery:
    if qv.is_numeric():
        return qv.to_filter(compare('variant_count', qv.operator, int(qv.value)))
    match qv.operator:
        case ':' | '=':
            return qv.to_filter(Q(combo__variants=qv.value), VariantOfCombo)
        case _:
            raise ValidationError(f'Operator {qv.operator} is not supported for variants search with a variant id.')
