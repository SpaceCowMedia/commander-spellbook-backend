from django.db.models import Model
from spellbook.models import VariantIncludesCombo, VariantOfCombo
from .base import QueryValue, VariantQuery, Q, ValidationError


def related_combo_filter(qv: QueryValue, relation: type[Model], search: str) -> VariantQuery:
    match qv.operator:
        case ':' | '=' if qv.is_numeric():
            return qv.to_filter(Q(combo__pk=int(qv.value)), relation)
        case _:
            raise ValidationError(f'Value {qv.value} is not supported for {search} search.')


def combo_filter(qv: QueryValue) -> VariantQuery:
    return related_combo_filter(qv, VariantIncludesCombo, 'combo')


def combo_id_filter(qv: QueryValue) -> VariantQuery:
    return related_combo_filter(qv, VariantOfCombo, 'combo id')
