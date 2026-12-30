import re
from dataclasses import dataclass
from itertools import product
from typing import Callable, Collection, Iterable, Mapping, Sequence
from django.db.models import Q
from constants import COLORS
from .card import Card
from .utils import CardSupertype, CardType, MANA_SEARCH_PATTERN


CardPredicate = Callable[[Card], bool]
DeckRestriction = Callable[[Mapping[Card, int]], bool]

RULEBREAKER_KEYWORD = 'Rulebreaker'


def front_types(card: Card) -> list[str]:
    return card.card_types[0]


def of_types(*types: str) -> CardPredicate:
    return lambda card: set(types).issubset(front_types(card))


def any_of(*predicates: CardPredicate) -> CardPredicate:
    return lambda card: any(predicate(card) for predicate in predicates)


def always(card: Card) -> bool:
    return True


def each(predicate: CardPredicate) -> DeckRestriction:
    return lambda cards: all(predicate(card) for card in cards)


def text_in_deck(card: Card, text: str, separator: str) -> str:
    '''The part of a text joining the faces of a card that the card has in a deck: its front face, or both halves of a split card.'''
    return text if card.layout == 'split' else text.split(separator)[0]


def has_activated_ability(card: Card) -> bool:
    '''Whether the card has an activated ability itself, rather than giving one in quotes or explaining one in a reminder text.'''
    return not {'Forest', 'Island', 'Mountain', 'Plains', 'Swamp'}.isdisjoint(front_types(card)) or re.search(
        r':|^(?:Aura swap|(?:Basic )?\w*cycling|(?:Commander )?ninjutsu|Craft|Crew|Embalm|Encore|Equip|Eternalize|Fortify|Level up|Outlast|Reconfigure|Reinforce|Saddle|Scavenge|Station|Transfigure|Transmute|Unearth)\b',
        re.sub(r'"[^"]*"|\([^)]*\)', '', text_in_deck(card, card.oracle_text, '\n\n')),
        re.IGNORECASE | re.MULTILINE,
    ) is not None


land = of_types(CardType.LAND)
basic_land = of_types(CardSupertype.BASIC, CardType.LAND)


@dataclass(frozen=True)
class CommanderRule:
    '''How a commander widens what its deck may hold beyond its color identity: the cards it lets in
    whatever their colors, and the cards a color chosen before the game begins applies to.'''
    exempts: CardPredicate = lambda card: False
    extra_color_for: CardPredicate | None = None


RULEBREAKERS = {
    'Grizzlegom, Hurloon Hero': CommanderRule(exempts=land),
    'Maular, the Next Evolution': CommanderRule(exempts=any_of(basic_land, lambda card: CardType.CREATURE in front_types(card) and card.mana_value >= 7)),
    'Seluma, Light of Aysen': CommanderRule(exempts=any_of(basic_land, of_types('Angel'))),
    'The Everforger': CommanderRule(exempts=any_of(basic_land, of_types(CardType.ARTIFACT, CardType.CREATURE), of_types('Equipment'))),
    'The Unluckiest Planeswalker': CommanderRule(exempts=any_of(basic_land, of_types('Aura'))),
    'Tolabow, Loch Rascal': CommanderRule(exempts=basic_land, extra_color_for=lambda card: not card.is_permanent),
    'Valko Indorian': CommanderRule(exempts=any_of(basic_land, of_types('Phyrexian'))),
    'Whtz, the Bibliophile': CommanderRule(),
}
CHOSEN_COLOR = 'chosen color'
UNKNOWN_RULEBREAKER = 'unknown rulebreaker'
RULES = {
    '': CommanderRule(),
    CHOSEN_COLOR: CommanderRule(extra_color_for=always),
    UNKNOWN_RULEBREAKER: CommanderRule(exempts=always),
    **RULEBREAKERS,
}
COMPANIONS: dict[str, DeckRestriction] = {
    'Gyruda, Doom of Depths': each(lambda card: card.mana_value % 2 == 0),
    # the generic mana of the halves of a split card adds up to a single symbol
    'Jegantha, the Wellspring': each(lambda card: len(symbols := [symbol for symbol in MANA_SEARCH_PATTERN.findall(text_in_deck(card, card.mana_cost, ' // ')) if not symbol.isdigit()]) == len(set(symbols))),
    'Kaheera, the Orphanguard': each(lambda card: CardType.CREATURE not in front_types(card) or 'Changeling' in card.keywords or not {'Beast', 'Cat', 'Dinosaur', 'Elemental', 'Nightmare'}.isdisjoint(front_types(card))),
    'Keruga, the Macrosage': each(any_of(land, lambda card: card.mana_value >= 3)),
    'Lurrus of the Dream-Den': each(lambda card: not card.is_permanent or card.mana_value <= 2),
    'Lutri, the Spellchaser': lambda cards: all(quantity == 1 or land(card) for card, quantity in cards.items()),
    'Obosh, the Preypiercer': each(any_of(land, lambda card: card.mana_value % 2 == 1)),
    'Umori, the Collector': lambda cards: bool(set(CardType).intersection(*(text_in_deck(card, card.type_line, ' // ').split() for card in cards if not land(card)))),
    'Yorion, Sky Nomad': lambda cards: False,
    'Zirda, the Dawnwaker': each(lambda card: not card.is_permanent or has_activated_ability(card)),
}


def colors_of(card: Card) -> frozenset[str]:
    return COLORS.intersection(card.identity)


@dataclass(frozen=True)
class Commander:
    '''What a card brings to a deck as one of its commanders: its colors, the rule it plays by, and
    the tags it pairs with a second commander by. Two commanders pair when the tags one pairs with
    meet the tags the other pairs as.'''
    name: str
    colors: frozenset[str]
    pairs_as: frozenset[str]
    pairs_with: frozenset[str]
    rule: str

    @classmethod
    def of(cls, card: Card) -> 'Commander':
        text = card.oracle_text
        types = front_types(card)
        symmetric = {f'partner:{(match["group"] or "").casefold()}' for match in re.finditer(r'^Partner(?:—(?P<group>[^(\n]+?))?(?: \(|$)', text, re.MULTILINE)}
        symmetric.update('partner with:' + '|'.join(sorted((card.name, match['name']))) for match in re.finditer(r'^Partner with (?P<name>[^(\n]+?)(?: \(|$)', text, re.MULTILINE))
        pairs_as = set(symmetric)
        pairs_with = set(symmetric)
        if re.search(r'^Choose a Background\b', text, re.MULTILINE):
            pairs_with.add('background')
        if 'Background' in types:
            pairs_as.add('background')
        if re.search(r"^Doctor's companion\b", text, re.MULTILINE):
            pairs_with.add('doctor')
        if CardSupertype.LEGENDARY in types and CardType.CREATURE in types and '—' in types and types[types.index('—') + 1:] == ['TimeLord', 'Doctor']:
            pairs_as.add('doctor')
        if card.name in RULEBREAKERS:
            rule = card.name
        elif RULEBREAKER_KEYWORD in card.keywords:
            rule = UNKNOWN_RULEBREAKER
        elif 'is your commander, choose a color before the game begins' in text:
            rule = CHOSEN_COLOR
        else:
            rule = ''
        return cls(name=card.name, colors=colors_of(card), pairs_as=frozenset(pairs_as), pairs_with=frozenset(pairs_with), rule=rule)

    def pairs(self, other: 'Commander') -> bool:
        return self.name != other.name and not (self.pairs_with.isdisjoint(other.pairs_as) and other.pairs_with.isdisjoint(self.pairs_as))

    def key(self) -> tuple:
        return self.name, ''.join(sorted(self.colors)), tuple(sorted(self.pairs_as)), tuple(sorted(self.pairs_with)), self.rule


def leads(commanders: Sequence[Commander], cards: Iterable[Card]) -> bool:
    '''Whether a deck led by the given commanders can hold every card: each card not let in by a
    commander's rule lies within their colors, plus the colors chosen for it before the game begins.'''
    colors = frozenset[str]().union(*(commander.colors for commander in commanders))
    rules = [RULES[commander.rule] for commander in commanders]
    lacking = [
        (card, missing)
        for card in cards
        if (missing := colors_of(card) - colors) and not any(rule.exempts(card) for rule in rules)
    ]
    if not lacking:
        return True
    choices = [rule.extra_color_for for rule in rules if rule.extra_color_for is not None]
    return any(
        all(missing <= {color for color, applies in zip(chosen, choices) if applies(card)} for card, missing in lacking)
        for chosen in product(COLORS, repeat=len(choices))
    )


def companions_of(cards: Mapping[Card, int], commanders: Collection[Card] | None) -> set[Card]:
    '''The cards able to start outside the game as the companion of a deck holding all the others, out of the quantity of each.
    The commanders have to hold its colors, unless they are unknown.'''
    return {
        card
        for card in cards
        if card.name in COMPANIONS
        if commanders is None or card not in commanders and leads([Commander.of(commander) for commander in commanders], [card])
        if COMPANIONS[card.name]({other: quantity for other, quantity in cards.items() if other != card})
    }


class CommanderPool:
    '''Every commander able to pair with another, out of the whole card pool, and the commanders each
    template asked to be a commander stands for.'''

    def __init__(self, commanders: Iterable[Commander], template_candidates: Mapping[int, frozenset[Commander]], unknown_rulebreakers: Sequence[str] = ()) -> None:
        self.commanders = list(commanders)
        self.template_candidates = template_candidates
        self.unknown_rulebreakers = unknown_rulebreakers
        self.by_pairs_as = dict[str, list[Commander]]()
        self.by_pairs_with = dict[str, list[Commander]]()
        for commander in self.commanders:
            for tag in commander.pairs_as:
                self.by_pairs_as.setdefault(tag, []).append(commander)
            for tag in commander.pairs_with:
                self.by_pairs_with.setdefault(tag, []).append(commander)
        self.partners = dict[Commander, frozenset[Commander]]()

    @classmethod
    def load(cls, cards: Iterable[Card], template_matches: Mapping[int, Collection[int]]) -> 'CommanderPool':
        '''The pool for the given cards and the primary keys of the cards each template asked to be a
        commander matches, fetching in one query the cards able to pair and the matches missing from the
        given cards.'''
        known = {card.pk: card for card in cards}
        fetched = list(Card.objects.filter(
            Q(oracle_text__contains='Partner') | Q(oracle_text__contains='Choose a Background') | Q(oracle_text__contains="Doctor's companion") | Q(type_line__contains='Background') | Q(type_line__contains='Time Lord Doctor') | Q(pk__in={pk for pks in template_matches.values() for pk in pks} - known.keys())
        ).order_by())
        known.update((card.pk, card) for card in fetched)
        return cls(
            commanders=(commander for commander in (Commander.of(card) for card in fetched if card.is_commander) if commander.pairs_as or commander.pairs_with),
            template_candidates={template_id: frozenset(Commander.of(known[pk]) for pk in pks if known[pk].is_commander) for template_id, pks in template_matches.items()},
            unknown_rulebreakers=sorted({card.name for card in known.values() if RULEBREAKER_KEYWORD in card.keywords and card.name not in RULEBREAKERS}),
        )

    def partners_of(self, commander: Commander) -> frozenset[Commander]:
        partners = self.partners.get(commander)
        if partners is None:
            found = {partner for tag in commander.pairs_with for partner in self.by_pairs_as.get(tag, ())}
            found.update(partner for tag in commander.pairs_as for partner in self.by_pairs_with.get(tag, ()))
            partners = self.partners[commander] = frozenset(partner for partner in found if partner.pairs(commander))
        return partners

    def can_lead(self, commander_cards: Sequence[tuple[Card, int]], commander_templates: Sequence[tuple[int, int]], cards: Collection[Card]) -> bool:
        '''Whether the given cards and templates, with their quantities, can all be commanders of a deck
        holding every card: at most two commanders, each a card able to be one, pairing with each other,
        with a second one from the pool when only one is asked for. A template matching no commander
        cannot be one, since its matches are kept up to date whenever a template or a card changes.'''
        if sum(quantity for _, quantity in (*commander_cards, *commander_templates)) > 2:
            return False
        if any(quantity > 1 or not card.is_commander for card, quantity in commander_cards):
            return False
        slots = [frozenset((Commander.of(card),)) for card, _ in commander_cards]
        for template_id, quantity in commander_templates:
            slots.extend([self.template_candidates.get(template_id, frozenset())] * quantity)
        if not slots:
            return True
        first, *others = slots
        for commander in first:
            if not others and leads((commander,), cards):
                return True
            partners = self.partners_of(commander)
            if any(leads((commander, partner), cards) for partner in (partners & others[0] if others else partners)):
                return True
        return False
