import re
from django.core.exceptions import ValidationError

# what a tilde stands for inside a regular expression: the card names itself on the line being matched
NAME_IN_REGEX = r'[^\n]+'

# a regular expression as a Scryfall query writes it: between two slashes, and directly after the
# operator of the term it is the value of, which is the only place the grammar allows one. Asking for
# the operator is what keeps the slashes of a +1/+1 in quoted card text from reading as a pattern.
REGEX_VALUE_PATTERN = re.compile(r'(?<=[:=<>])/((?:\\/|[^/])+)/')

MAX_REGEX_LENGTH = 256
MAX_REPETITION = 64

QUANTIFIERS = '*+?'
LAZY = '?'
POSSESSIVE = '+'
# escapes Python reads and PostgreSQL refuses
UNSHARED_ESCAPES = 'Nz'


def expand_card_name(pattern: str) -> str:
    '''The pattern as it will be run, with the tilde a query writes for the card's own name filled in.'''
    return pattern.replace('~', NAME_IN_REGEX)


def end_of_class(pattern: str, start: int) -> int:
    '''The position just past the character class opening at `start`.'''
    position = start + 1
    if position < len(pattern) and pattern[position] == '^':
        position += 1
    # a class may open with a literal closing bracket
    if position < len(pattern) and pattern[position] == ']':
        position += 1
    while position < len(pattern) and pattern[position] != ']':
        position += 2 if pattern[position] == '\\' else 1
    return min(position + 1, len(pattern))


def exclude_newline(pattern: str) -> str:
    '''The pattern with every negated class told not to match a newline, which PostgreSQL does itself.'''
    read = []
    position = 0
    while position < len(pattern):
        if pattern[position] == '\\':
            read.append(pattern[position:position + 2])
            position += 2
        elif pattern[position] == '[':
            end = end_of_class(pattern, position)
            body = pattern[position:end]
            read.append(f'{body[:-1]}\\n]' if body.startswith('[^') and body.endswith(']') else body)
            position = end
        else:
            read.append(pattern[position])
            position += 1
    return ''.join(read)


def is_ascii_digit(text: str) -> bool:
    return text.isascii() and text.isdigit()


def casefold_atom(character: str) -> str:
    '''Fold the extra Unicode characters Python's case-insensitive engine treats as ASCII letters.'''
    if character in 'Iİı':
        return 'i'
    return character.casefold()


def read_escape(pattern: str, start: int) -> tuple[int, str | None, bool]:
    escape = pattern[start + 1]
    control_escapes = {
        'a': '\a',
        'f': '\f',
        'n': '\n',
        'r': '\r',
        't': '\t',
        'v': '\v',
    }
    if escape in control_escapes:
        return start + 2, casefold_atom(control_escapes[escape]), False
    widths = {'x': 2, 'u': 4, 'U': 8}
    if escape in widths:
        end = start + 2 + widths[escape]
        return end, casefold_atom(chr(int(pattern[start + 2:end], 16))), False
    if escape == 'N':
        end = pattern.find('}', start + 2)
        return ((end + 1, None, False) if end >= 0 else (start + 2, None, False))
    return start + 2, casefold_atom(escape) if escape not in 'AbBdDsSwWzZ' else None, escape in 'AbBzZ'


def skip_lazy(pattern: str, position: int) -> int:
    '''The position past the mark making the quantifier before it lazy, if one is there.'''
    if position < len(pattern) and pattern[position] == POSSESSIVE:
        raise ValidationError('A regular expression may not use possessive quantifiers such as a++, which PostgreSQL does not read.')
    if position < len(pattern) and pattern[position] == LAZY:
        return position + 1
    return position


def validate_shared_syntax(pattern: str):
    '''Refuses what PostgreSQL, which runs the pattern in production, reads differently from Python, which
    checks it here and runs it on SQLite: the escapes only Python knows, and a bracket inside a character
    class, which opens [:alpha:], [.a.] or [=a=] for PostgreSQL and is a plain character for Python.'''
    class_end = -1
    position = 0
    while position < len(pattern):
        character = pattern[position]
        if character == '\\':
            escape = pattern[position + 1:position + 2]
            if escape and escape in UNSHARED_ESCAPES:
                raise ValidationError(f'A regular expression may not use \\{escape}, which PostgreSQL does not read.')
            position += 2
            continue
        if position < class_end:
            if character == '[':
                raise ValidationError('A bracket inside a character class must be written \\[ in a regular expression.')
        elif character == '[':
            class_end = end_of_class(pattern, position) - 1
        position += 1


def read_quantifier(pattern: str, start: int) -> tuple[int, bool, bool, bool, int | None]:
    '''The position past a quantifier at `start`, whether one was there at all, whether its result can vary,
    and whether it can match what it applies to more than once.

    A brace only opens a repetition when a digit follows it. Everything else is a literal, which is how
    a query writes a mana symbol such as {T} without escaping it.'''
    if start >= len(pattern):
        return start, False, False, False, None
    if pattern[start] in QUANTIFIERS:
        position = skip_lazy(pattern, start + 1)
        return position, True, True, pattern[start] != '?', 1 if pattern[start] == '+' else 0
    if pattern[start] == '{' and start + 1 < len(pattern) and is_ascii_digit(pattern[start + 1]):
        end = pattern.find('}', start)
        if end < 0:
            return start, False, False, False, None
        bounds = pattern[start + 1:end].split(',')
        if len(bounds) == 1:
            if not is_ascii_digit(bounds[0]):
                return start, False, False, False, None
            lower = upper = int(bounds[0])
        elif len(bounds) == 2 and is_ascii_digit(bounds[0]) and (not bounds[1] or is_ascii_digit(bounds[1])):
            lower = int(bounds[0])
            upper = int(bounds[1]) if bounds[1] else None
        else:
            return start, False, False, False, None
        for bound in bounds:
            if bound and int(bound) > MAX_REPETITION:
                raise ValidationError(f'A regular expression may not repeat anything more than {MAX_REPETITION} times.')
        position = skip_lazy(pattern, end + 1)
        return position, True, upper != lower, upper is None or upper > 1, lower
    return start, False, False, False, None


def validate_safe_regex(pattern: str):
    '''Refuses a regular expression that could take pathological time to match.

    Catastrophic backtracking needs repetitions able to divide the same text in more than one way. This
    catches both nested ambiguity, such as (a+)+ or (a|a)*, and adjacent overlapping quantifiers, such as
    a*a*a*. A group made optional with ? is matched at most once, so it may contain nested ambiguity by
    itself. Bounded repetitions are capped, and constructs like lookarounds and back references that
    evade this local analysis are refused.'''
    if len(pattern) > MAX_REGEX_LENGTH:
        raise ValidationError(f'A regular expression must be at most {MAX_REGEX_LENGTH} characters long.')
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError, ValueError) as e:
        raise ValidationError(f'Invalid regular expression: {e}') from e
    validate_shared_syntax(pattern)
    enclosing: list[tuple[bool, list[str | None], bool, bool]] = []
    # whether the group being read holds a quantifier or an alternation, its nested groups included
    ambiguous = False
    nullable = True
    alternate_was_nullable = False
    previous_atoms: list[str | None] = []

    def quantify(atom: str | None, minimum: int):
        nonlocal previous_atoms
        if any(previous is None or atom is None or previous == atom for previous in previous_atoms):
            raise ValidationError('A regular expression may not use adjacent, overlapping repetitions.')
        previous_atoms = previous_atoms + [atom] if minimum == 0 else [atom]

    def reset_quantified_atom():
        nonlocal previous_atoms
        previous_atoms = []

    position = 0
    while position < len(pattern):
        character = pattern[position]
        if character == '(':
            if pattern[position:position + 2] == '(?':
                if pattern[position:position + 3] != '(?:':
                    raise ValidationError('Only plain and non-capturing groups are allowed in a regular expression.')
                position += 2
            enclosing.append((ambiguous, previous_atoms, nullable, alternate_was_nullable))
            ambiguous = False
            nullable = True
            alternate_was_nullable = False
            reset_quantified_atom()
            position += 1
            continue
        if character == '|':
            ambiguous = True
            alternate_was_nullable |= nullable
            nullable = True
            reset_quantified_atom()
            position += 1
            continue
        if character == ')':
            inner = ambiguous
            inner_can_be_empty = alternate_was_nullable or nullable
            position, _, variable, repeats, minimum = read_quantifier(pattern, position + 1)
            if repeats and inner:
                raise ValidationError('A regular expression may not repeat a group that repeats or chooses within itself.')
            outer, previous_atoms, nullable, alternate_was_nullable = (
                enclosing.pop() if enclosing else (False, [], True, False)
            )
            if inner_can_be_empty and minimum != 0:
                # a group able to match nothing is optional whatever follows it, the way (a|) is a?
                quantify(None, 0)
            elif variable:
                quantify(None, minimum if minimum is not None else 0)
            elif minimum != 0:
                reset_quantified_atom()
            ambiguous = outer or inner or variable
            nullable &= minimum == 0 or inner_can_be_empty
            continue
        atom = casefold_atom(character) if character not in r'\[.|^$*+?{()' else None
        atom_can_be_empty = character in '^$'
        if character == '\\':
            if position + 1 < len(pattern) and pattern[position + 1].isdigit():
                raise ValidationError('Back references are not allowed in a regular expression.')
            position, atom, atom_can_be_empty = read_escape(pattern, position)
        elif character == '[':
            position = end_of_class(pattern, position)
        else:
            position += 1
        position, _, variable, _, minimum = read_quantifier(pattern, position)
        if variable:
            quantify(atom, minimum if minimum is not None else 0)
        elif minimum != 0 and not atom_can_be_empty:
            reset_quantified_atom()
        if variable:
            ambiguous = True
        nullable &= atom_can_be_empty or minimum == 0


def validate_query_regexes(query: str):
    '''Refuses a Scryfall query holding a regular expression that could take exponential time to match.

    The query is scanned rather than parsed, so that a value only looking like a regular expression is
    checked too: reading a safe one that was never going to run costs nothing, and this way the check
    does not depend on the query parsing in the first place.'''
    for match in REGEX_VALUE_PATTERN.finditer(query):
        validate_safe_regex(expand_card_name(match.group(1)))
