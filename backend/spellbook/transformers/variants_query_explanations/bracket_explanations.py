from .base import QueryValue, Explanation, Predicate, BE, ValidationError


def bracket_explanation(qv: QueryValue) -> Explanation:
    if not qv.is_numeric() or not (1 <= int(qv.value) <= 5):
        raise ValidationError(f'Value {qv.value} is not supported for bracket search. Choose a value between 1 and 5.')
    match qv.operator:
        case ':' | '=':
            complement = f'in bracket {qv.value}'
        case '<':
            complement = f'in a bracket lower than {qv.value}'
        case '<=':
            complement = f'in bracket {qv.value} or lower'
        case '>':
            complement = f'in a bracket higher than {qv.value}'
        case '>=':
            complement = f'in bracket {qv.value} or higher'
        case _:
            raise ValidationError(f'Operator {qv.operator} is not supported for bracket search.')
    return Predicate(BE, complement)
