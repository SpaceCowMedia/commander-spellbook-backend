import itertools
from spellbook.models import Card, CardInCombo, CardInVariant, Combo, FeatureProducedInCombo, TemplateInCombo, Variant, ZoneLocation, id_from_cards_and_templates_ids
from spellbook.variants.multiset import FrozenMultiset
from spellbook.views.utils import Deck, find_variants
from ..testing import SpellbookTestCaseWithSeeding

MAX_EXHAUSTIVE_DECK_SIZE = 5


class FindVariantsTests(SpellbookTestCaseWithSeeding):
    cards: list[Card]
    variant_cards: dict[str, dict[int, int]]
    variant_templates: dict[str, dict[int, int]]
    one_card_variant_id: str

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # a variant asking for a single card next to a template, which a deck can be one card away
        # from while holding none of its cards
        combo = Combo.objects.create(mana_needed='', description='j10', status=Combo.Status.GENERATOR)
        CardInCombo.objects.create(card=Card.objects.get(number=cls.c7_id), combo=combo, order=1, zone_locations=ZoneLocation.HAND)
        TemplateInCombo.objects.create(template_id=cls.t2_id, combo=combo, order=1, zone_locations=ZoneLocation.HAND)
        FeatureProducedInCombo.objects.create(feature_id=cls.f4_id, combo=combo)
        cls.generate_and_publish_variants()
        cls.one_card_variant_id = id_from_cards_and_templates_ids([cls.c7_id], [cls.t2_id])
        # saved one by one, so that each variant recounts the copies it asks for
        for card_in_variant in CardInVariant.objects.filter(card_id=cls.c1_id, variant__card_count=2):
            card_in_variant.quantity = 2
            card_in_variant.save()
        cls.cards = list(Card.objects.order_by('number'))
        variants = list(Variant.objects.prefetch_related('cardinvariant_set', 'templateinvariant_set'))
        cls.variant_cards = {v.pk: {c.card_id: c.quantity for c in v.cardinvariant_set.all()} for v in variants}
        cls.variant_templates = {v.pk: {t.template_id: t.quantity for t in v.templateinvariant_set.all()} for v in variants}

    def deck(self, cards: dict[Card, int]) -> Deck:
        return Deck(main=FrozenMultiset(cards), commanders=FrozenMultiset())

    def missing_count(self, variant_id: str, deck: Deck) -> int:
        '''The copies the deck is short of, worked out of every ingredient of the variant.'''
        missing_cards = sum(max(quantity - deck.used_cards.get(card_id, 0), 0) for card_id, quantity in self.variant_cards[variant_id].items())
        missing_templates = sum(max(quantity - deck.templates.get(template_id, 0), 0) for template_id, quantity in self.variant_templates[variant_id].items())
        return missing_cards + missing_templates

    def variants_within(self, deck: Deck, missing: int) -> set[str]:
        return {variant_id for variant_id in self.variant_cards if self.missing_count(variant_id, deck) <= missing}

    def test_seeded_variants(self):
        self.assertIn(self.one_card_variant_id, self.variant_cards)
        self.assertTrue(any(quantity > 1 for cards in self.variant_cards.values() for quantity in cards.values()))
        self.assertTrue(any(sum(templates.values()) > 1 for templates in self.variant_templates.values()))

    def test_agrees_with_counting_every_ingredient(self):
        # every small deck and the deck of every card, so that the seeding can grow without the decks doubling per card
        for size in (*range(MAX_EXHAUSTIVE_DECK_SIZE + 1), len(self.cards)):
            for held in itertools.combinations(self.cards, size):
                for copies in (1, 2):
                    deck = self.deck({card: copies for card in held})
                    for missing in range(4):
                        with self.subTest(cards=[card.number for card in held], copies=copies, missing=missing):
                            found = find_variants(deck, missing=missing)
                            self.assertEqual(len(found), len(set(found)))
                            self.assertSetEqual(set(found), self.variants_within(deck, missing))

    def test_variant_none_of_whose_cards_is_held(self):
        template_holder = self.deck({Card.objects.get(number=self.c3_id): 1})
        self.assertNotIn(self.c3_id, self.variant_cards[self.one_card_variant_id])
        self.assertIn(self.one_card_variant_id, find_variants(template_holder, missing=1))
        self.assertNotIn(self.one_card_variant_id, find_variants(template_holder, missing=0))
        nothing_held = self.deck({})
        self.assertNotIn(self.one_card_variant_id, find_variants(nothing_held, missing=1))
        self.assertIn(self.one_card_variant_id, find_variants(nothing_held, missing=2))

    def test_stored_counts_match_the_ingredients(self):
        for variant in Variant.objects.all():
            with self.subTest(variant=variant.pk):
                templates = sum(self.variant_templates[variant.pk].values())
                self.assertEqual(variant.template_count, templates)
                self.assertEqual(variant.card_count - variant.template_count, sum(self.variant_cards[variant.pk].values()))
