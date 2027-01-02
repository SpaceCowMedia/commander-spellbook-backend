from spellbook.models import Variant
from .base import QueryValue, Explanation, Predicate, BE, HAVE, ValidationError, count, entity_names, quoted


def variants_explanation(qv: QueryValue) -> Explanation:
    match qv.operator:
        case ':' | '=' | '<' | '<=' | '>' | '>=' if qv.is_numeric():
            return Predicate(HAVE, count(qv.operator, qv.value, *entity_names(Variant)))
        case ':' | '=':
            return Predicate(BE, f'a variant of {quoted(qv.value)}')
        case _:
            raise ValidationError(f'Operator {qv.operator} is not supported for variants search with a variant id.')
