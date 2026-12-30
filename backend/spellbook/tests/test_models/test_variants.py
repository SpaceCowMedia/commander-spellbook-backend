from django.test import TestCase
from spellbook.tests.testing import SpellbookTestCaseWithSeeding, card_number, curated_card
from common.inspection import count_methods
from spellbook.models import BracketRule, BracketVerdict, Card, Combo, PreSerializedSerializer, Template, TemplateMatch, Variant, CardInVariant, TemplateInVariant, FeatureProducedByVariant, Feature, ZoneLocation, VariantIncludesCombo, VariantOfCombo, estimate_bracket, id_from_cards_and_templates_ids, refresh_contained_reasons
from spellbook.models.variant import BracketReason
from spellbook.serializers import VariantSerializer
from decimal import Decimal
from urllib.parse import quote_plus


class VariantTests(SpellbookTestCaseWithSeeding):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.generate_variants()
        cls.v1_id = id_from_cards_and_templates_ids([cls.c8_id, cls.c1_id], [cls.t1_id])
        cls.v2_id = id_from_cards_and_templates_ids([cls.c3_id, cls.c1_id, cls.c2_id], [cls.t1_id])
        cls.v3_id = id_from_cards_and_templates_ids([cls.c5_id, cls.c6_id, cls.c2_id, cls.c3_id], [cls.t1_id])
        cls.v4_id = id_from_cards_and_templates_ids([cls.c8_id, cls.c1_id], [])

    def test_variant_fields(self):
        v: Variant = Variant.objects.get(id=self.v1_id)
        self.assertSetEqual(set(v.uses.values_list('number', flat=True)), {self.c8_id, self.c1_id})
        self.assertDictEqual(v.cards(), {Card.objects.get(number=self.c8_id).name: 1, Card.objects.get(number=self.c1_id).name: 1})
        self.assertSetEqual(set(v.requires.values_list('id', flat=True)), {self.t1_id})
        self.assertDictEqual(v.templates(), {Template.objects.get(pk=self.t1_id).name: 1})
        self.assertSetEqual(set(v.produces.values_list('id', flat=True)), {self.f4_id, self.f2_id})
        self.assertSetEqual(set(v.includes.values_list('id', flat=True)), {self.b4_id, self.b2_id})
        self.assertSetEqual(set(v.of.values_list('id', flat=True)), {self.b2_id})
        self.assertEqual(v.mana_value, 8)
        self.assertEqual(v.status, Variant.Status.NEW)
        self.assertIn('{U}{U}', v.mana_needed)
        self.assertIn('{R}{R}', v.mana_needed)
        self.assertIn('Some easy requisites.', v.easy_prerequisites)
        self.assertIn('Some notable requisites.', v.notable_prerequisites)
        self.assertIn('2', v.description)
        self.assertIn('2', v.comment)
        self.assertIn('2', v.notes)
        self.assertIn('4', v.description)
        self.assertIn('4', v.comment)
        self.assertIn('4', v.notes)
        self.assertEqual(v.identity, 'W')
        ids = set(Variant.objects.values_list('generated_by', flat=True))
        self.assertSetEqual(ids, {v.generated_by})
        self.assertEqual(v.legal_commander, True)
        self.assertEqual(v.spoiler, False)
        self.assertEqual(v.description_line_count, v.description.count('\n') + 1)
        self.assertEqual(v.prerequisites_line_count, v.easy_prerequisites.count('\n') + 1 + v.notable_prerequisites.count('\n') + 1)
        self.assertEqual(v.mana_value_needed, 4)
        self.assertEqual(v.popularity, None)
        self.assertIsNone(v.spellbook_link())

    def test_ingredients(self):
        for v in Variant.objects.all():
            civ = sorted(v.cardinvariant_set.all(), key=lambda x: x.order)
            self.assertDictEqual(v.cards(), {ci.card.name: ci.quantity for ci in civ})
            tiv = sorted(v.templateinvariant_set.all(), key=lambda x: x.order)
            self.assertDictEqual(v.templates(), {ti.template.name: ti.quantity for ti in tiv})

    def test_query_string(self):
        v = Variant.objects.get(id=self.v1_id)
        for card in v.uses.all():
            self.assertIn(f'%21%22{quote_plus(card.name)}%22', v.query_string())
        self.assertIn('+or+', v.query_string())
        self.assertTrue(v.query_string().startswith('q='))

    def test_method_count(self):
        self.assertEqual(count_methods(Variant), 12)

    def test_features_produced_uses_the_quantity(self):
        produced = FeatureProducedByVariant.objects.filter(variant_id=self.v1_id, feature__uncountable=False).first()
        assert produced is not None
        produced.quantity = 2
        produced.save()

        v = Variant.recipes_prefetched.get(id=self.v1_id)
        self.assertEqual(v.features_produced()[produced.feature.name], 2)
        self.assertIn(f'2 {produced.feature.name}', v._str())
        # the name built from the recipe and the one built from the related rows must agree
        v.update_variant()
        self.assertEqual(v.name, v._str())

    def test_rename_prefetched_is_enough_to_rebuild_the_name(self):
        '''Pins what a feature rename relies on: the rows rename_prefetched caches are enough to
        recompute a variant name, so narrowing them further would start costing a query per variant.'''
        ids = [self.v1_id, self.v2_id, self.v3_id, self.v4_id]
        expected = {v.pk: v._str() for v in Variant.recipes_prefetched.filter(pk__in=ids)}
        self.assertEqual(len(expected), len(ids))
        for name in expected.values():
            self.assertIn(' ➜ ', name)
        # loaded exactly like replace_feature_references_in_variants does
        variants = list(Variant.rename_prefetched.filter(pk__in=ids).order_by().only('name'))
        with self.assertNumQueries(0):
            rebuilt = {v.pk: v._str() for v in variants}
        self.assertEqual(rebuilt, expected)

    def test_update_variant_from_cards(self):
        v: Variant = Variant.objects.get(id=self.v1_id)
        cards = list(v.uses.all())
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        self.assertTrue(v.update_playable_fields(cards, requires_commander=True))
        non_commander_formats = (
            'vintage',
            'legacy',
            'modern',
            'pioneer',
            'standard',
            'pauper',
        )
        for f in non_commander_formats:
            self.assertFalse(getattr(v, f'legal_{f}'))
        self.assertTrue(v.legal_commander)
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertLess(len(v.identity), 5)
        c = Card(name='Extra card 1', oracle_id='00000000-0000-0000-0000-0000000000ff', identity='C')
        c.save()
        cards.append(c)
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        c.identity = 'WUBRG'
        c.save()
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        c.color = 'WUBRG'
        c.save()
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        c.spoiler = True
        c.save()
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        c.legal_predh = False
        c.save()
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))
        c.price_cardmarket = Decimal(100)
        c.save()
        self.assertTrue(v.update_playable_fields(cards, requires_commander=False))
        self.assertFalse(v.update_playable_fields(cards, requires_commander=False))

    def test_update_variant_from_recipe(self):
        v: Variant = Variant.objects.get(id=self.v1_id)
        recipe = v.get_recipe()
        self.assertFalse(v.update_variant_from_recipe(recipe))
        recipe.cards[0][1].identity = 'WUBRG'
        self.assertTrue(v.update_variant_from_recipe(recipe))
        self.assertFalse(v.update_variant_from_recipe(recipe))

    def test_update_variant(self):
        v: Variant = Variant.objects.get(id=self.v1_id)
        self.assertFalse(v.update_variant())
        c: Card = v.uses.first()  # type: ignore
        c.legal_commander = False
        c.save()
        self.assertTrue(v.update_variant())
        self.assertFalse(v.legal_commander)
        self.assertFalse(v.update_variant())

    def test_serialization(self):
        v = Variant.objects.get(id=self.v1_id)
        v.update_serialized(serializer=VariantSerializer)
        self.assertIsNotNone(v.serialized)
        self.assertIn('id', v.serialized)  # type: ignore
        self.assertFalse(Variant.serialized_objects.filter(id=self.v1_id).exists())
        v.save()
        self.assertTrue(Variant.serialized_objects.filter(id=self.v1_id).exists())
        v = Variant.serialized_objects.get(id=self.v1_id)
        self.assertIsNotNone(v.serialized)
        self.assertIn('id', v.serialized)  # type: ignore
        r = PreSerializedSerializer(v).data
        self.assertEqual(r, v.serialized)


class EstimateBracketTests(TestCase):
    def _make_recipe(self, cards=(), templates=(), notable_prerequisites='', zone_locations=ZoneLocation.BATTLEFIELD, feature_status=Feature.Status.STANDALONE, feature_name='Test Feature'):
        variant = Variant(id='1-2', notable_prerequisites=notable_prerequisites, mana_value_needed=0)
        civs = [
            (CardInVariant(card=card, quantity=quantity, zone_locations=zone_locations, must_be_commander=must_be_commander), card)
            for card, quantity, must_be_commander in cards
        ]
        tivs = [
            (TemplateInVariant(template=template, quantity=quantity, zone_locations=zone_locations, must_be_commander=must_be_commander), template)
            for template, quantity, zone_locations, must_be_commander in templates
        ]
        feature = Feature(name=feature_name, status=feature_status)
        fpbv = FeatureProducedByVariant(feature=feature, quantity=1)
        recipe = Variant.Recipe(cards=civs, templates=tivs, features=[(fpbv, feature)])
        return variant, recipe

    def _card(self, pk: int, **fields) -> Card:
        return Card.objects.create(pk=pk, **{'name': f'Card {pk}', 'mana_value': 1, 'oracle_text': '', 'type_line': 'Creature', 'legal_commander': True} | fields)

    def _rules(self, result) -> list[str]:
        return [reason.rule for reason in result.reasons]

    def _verdicts(self, result) -> list[BracketVerdict]:
        return [result.verdicts[bracket] for bracket in range(1, 6)]

    def test_commander_card_is_classified_as_arguable_not_sure(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        sure2 = Card.objects.create(pk=2, name='Sure Two', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        commander = Card.objects.create(pk=3, name='Commander Card', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        variant, recipe = self._make_recipe(cards=[(sure1, 1, False), (sure2, 1, False), (commander, 1, False)])
        result = estimate_bracket(
            cards={sure1: 1, sure2: 1, commander: 1},
            commanders=None,
            included_variants=[(variant, recipe)],
        )
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER])

    def test_command_zone_template_is_classified_as_arguable_not_sure(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        sure2 = Card.objects.create(pk=2, name='Sure Two', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        template = Template.objects.create(name='Commander Template')
        TemplateMatch.objects.create(template=template, card=Card.objects.create(pk=3, name='Commander Card', mana_value=3, legal_commander=True, type_line='Legendary Creature — Human', oracle_text=''))
        variant, recipe = self._make_recipe(
            cards=[(sure1, 1, False), (sure2, 1, False)],
            templates=[(template, 1, ZoneLocation.COMMAND_ZONE, False)],
        )
        result = estimate_bracket(
            cards={sure1: 1, sure2: 1},
            commanders=None,
            included_variants=[(variant, recipe)],
        )
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER])

    def test_must_be_commander_card_and_template_count_as_arguable_cards(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        sure2 = Card.objects.create(pk=2, name='Sure Two', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        commander = Card.objects.create(pk=3, name='Commander Card', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        template = Template(pk=1, name='Commander Template', scryfall_query='o:test')
        for cards, templates in (
            ([(sure1, 1, False), (sure2, 1, False), (commander, 1, True)], []),
            ([(sure1, 1, False), (sure2, 1, False)], [(template, 1, ZoneLocation.COMMAND_ZONE, True)]),
        ):
            with self.subTest(cards=cards, templates=templates):
                variant, recipe = self._make_recipe(cards=cards, templates=templates)
                result = estimate_bracket(
                    cards={card: quantity for card, quantity, _ in cards},
                    commanders=None,
                    included_variants=[(variant, recipe)],
                )
                self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER])

    def test_plain_template_is_classified_as_sure(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        template = Template(pk=1, name='Regular Template', scryfall_query='o:test')
        variant, recipe = self._make_recipe(
            cards=[(sure1, 1, False)],
            templates=[(template, 1, ZoneLocation.BATTLEFIELD, False)],
        )
        result = estimate_bracket(
            cards={sure1: 1},
            commanders=None,
            included_variants=[(variant, recipe)],
        )
        self.assertEqual(self._rules(result), [BracketRule.TWO_CARD_COMBO])

    def test_commander_in_provided_commanders_set_counts_as_an_arguable_card(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        sure2 = Card.objects.create(pk=2, name='Sure Two', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        commander = Card.objects.create(pk=3, name='Commander Card', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        for cards, rules in (
            ([sure1, commander], [BracketRule.TWO_CARD_COMBO, BracketRule.WIN_FROM_ONE_PERMANENT]),
            ([sure1, sure2, commander], [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER]),
        ):
            with self.subTest(cards=cards):
                variant, recipe = self._make_recipe(cards=[(card, 1, False) for card in cards])
                result = estimate_bracket(
                    cards=dict.fromkeys(cards, 1),
                    commanders={commander},
                    included_variants=[(variant, recipe)],
                )
                self.assertEqual(self._rules(result), rules)

    def test_commander_eligible_card_not_in_commanders_set_is_classified_as_sure(self):
        sure1 = Card.objects.create(pk=1, name='Sure One', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        sure2 = Card.objects.create(pk=2, name='Sure Two', mana_value=1, legal_commander=True, type_line='Creature', oracle_text='')
        real_commander = Card.objects.create(pk=3, name='Real Commander', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        commander_eligible = Card.objects.create(pk=4, name='Commander Eligible', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        variant, recipe = self._make_recipe(cards=[(sure1, 1, False), (sure2, 1, False), (real_commander, 1, False), (commander_eligible, 1, False)])
        result = estimate_bracket(
            cards={sure1: 1, sure2: 1, real_commander: 1, commander_eligible: 1},
            commanders={real_commander},
            included_variants=[(variant, recipe)],
        )
        # With an explicit commanders set, the is_commander heuristic is disabled:
        # commander_eligible (not in the set) counts as a sure card, so the three
        # remaining sure cards make this neither a definite nor an arguable two-card combo.
        self.assertEqual(self._rules(result), [])

    def test_no_cards_are_allowed_everywhere(self):
        result = estimate_bracket(cards={}, commanders=None, included_variants=[])
        self.assertEqual(result.reasons, [])
        self.assertEqual(self._verdicts(result), [BracketVerdict.ALLOWED] * 5)
        self.assertEqual(result.bracket, 1)

    def test_a_banned_card_is_allowed_nowhere(self):
        card = self._card(1, legal_commander=False)
        result = estimate_bracket(cards={card: 1}, commanders=None, included_variants=[])
        self.assertEqual(self._rules(result), [BracketRule.BANNED_CARDS])
        self.assertEqual(result.reasons[0].cards, [card.name])
        self.assertEqual(self._verdicts(result), [BracketVerdict.NOT_ALLOWED] * 5)
        self.assertIsNone(result.bracket)

    def test_game_changer_limits(self):
        other = self._card(1, game_changer=True, game_changer_categories=['tutor'])
        fast_mana = self._card(2, game_changer=True, game_changer_categories=['fastmana'])
        for cards, rules, bracket in (
            ({other: 1}, [BracketRule.GAME_CHANGERS], 3),
            ({other: 3}, [BracketRule.GAME_CHANGERS], 3),
            ({other: 4}, [BracketRule.MANY_GAME_CHANGERS], 4),
            ({other: 6}, [BracketRule.MANY_GAME_CHANGERS], 4),
            ({other: 7}, [BracketRule.TOO_MANY_GAME_CHANGERS], 5),
            ({fast_mana: 1}, [BracketRule.FAST_MANA_GAME_CHANGERS], 4),
            ({fast_mana: 1, other: 2}, [BracketRule.FAST_MANA_GAME_CHANGERS], 4),
            ({fast_mana: 3, other: 1}, [BracketRule.FAST_MANA_GAME_CHANGERS, BracketRule.MANY_GAME_CHANGERS], 4),
            ({fast_mana: 4}, [BracketRule.MANY_GAME_CHANGERS, BracketRule.TOO_MANY_FAST_MANA_GAME_CHANGERS], 5),
        ):
            with self.subTest(cards={card.name: quantity for card, quantity in cards.items()}):
                result = estimate_bracket(cards=cards, commanders=None, included_variants=[])
                self.assertEqual(self._rules(result), rules)
                self.assertEqual(result.bracket, bracket)

    def test_extra_turn_cards(self):
        extra_turn = self._card(1, type_line='Sorcery', extra_turn=True)
        planeswalker = self._card(2, type_line='Legendary Planeswalker — Ral', extra_turn=True)
        for cards, rules, verdicts in (
            ({extra_turn: 1}, [], [BracketVerdict.ALLOWED] * 5),
            ({extra_turn: 2}, [BracketRule.EXTRA_TURN_CARDS], [BracketVerdict.NOT_ALLOWED] * 3 + [BracketVerdict.ALLOWED] * 2),
            ({planeswalker: 1}, [BracketRule.UNLIKELY_EXTRA_TURNS], [BracketVerdict.JUDGEMENT_CALL] * 3 + [BracketVerdict.ALLOWED] * 2),
            ({extra_turn: 1, planeswalker: 1}, [BracketRule.UNLIKELY_EXTRA_TURNS], [BracketVerdict.JUDGEMENT_CALL] * 3 + [BracketVerdict.ALLOWED] * 2),
        ):
            with self.subTest(cards={card.name: quantity for card, quantity in cards.items()}):
                result = estimate_bracket(cards=cards, commanders=None, included_variants=[])
                self.assertEqual(self._rules(result), rules)
                self.assertEqual(self._verdicts(result), verdicts)

    def test_mass_land_denial_cards(self):
        sorcery = self._card(1, type_line='Sorcery', mass_land_denial=True)
        planeswalker = self._card(2, type_line='Legendary Planeswalker — Liliana', mass_land_denial=True)
        result = estimate_bracket(cards={sorcery: 1}, commanders=None, included_variants=[])
        self.assertEqual(self._rules(result), [BracketRule.MASS_LAND_DENIAL])
        self.assertEqual(result.bracket, 5)
        result = estimate_bracket(cards={planeswalker: 1}, commanders=None, included_variants=[])
        self.assertEqual(self._rules(result), [BracketRule.UNLIKELY_MASS_LAND_DENIAL])
        self.assertEqual(self._verdicts(result), [BracketVerdict.JUDGEMENT_CALL] * 4 + [BracketVerdict.ALLOWED])
        self.assertEqual(result.bracket, 1)

    def test_combo_rules(self):
        one, two, three = self._card(1), self._card(2), self._card(3)
        commander = self._card(4, type_line='Legendary Creature — Human')
        for name, recipe_arguments, rules in (
            ('two cards on the battlefield', {'cards': [(one, 1, False), (two, 1, False)]}, [BracketRule.TWO_CARD_COMBO]),
            ('two cards from hand', {'cards': [(one, 1, False), (two, 1, False)], 'zone_locations': ZoneLocation.HAND}, [BracketRule.TWO_CARD_COMBO, BracketRule.WIN_FROM_HAND]),
            ('three cards from hand', {'cards': [(one, 1, False), (two, 1, False), (three, 1, False)], 'zone_locations': ZoneLocation.HAND + ZoneLocation.GRAVEYARD}, [BracketRule.WIN_FROM_HAND]),
            ('three cards from hand with a notable prerequisite', {'cards': [(one, 1, False), (two, 1, False), (three, 1, False)], 'zone_locations': ZoneLocation.HAND, 'notable_prerequisites': 'x'}, [BracketRule.CONTEXTUAL_WIN_FROM_HAND]),
            ('three contextual cards from hand', {'cards': [(one, 1, False), (two, 1, False), (three, 1, False)], 'zone_locations': ZoneLocation.HAND, 'feature_status': Feature.Status.CONTEXTUAL}, [BracketRule.CONTEXTUAL_WIN_FROM_HAND]),
            ('one contextual permanent', {'cards': [(one, 1, False)], 'feature_status': Feature.Status.CONTEXTUAL}, [BracketRule.CONTEXTUAL_TWO_CARD_COMBO, BracketRule.WIN_FROM_ONE_PERMANENT]),
            ('two cards with a notable prerequisite', {'cards': [(one, 1, False), (two, 1, False)], 'notable_prerequisites': 'x'}, [BracketRule.CONTEXTUAL_TWO_CARD_COMBO]),
            ('two contextual cards', {'cards': [(one, 1, False), (two, 1, False)], 'feature_status': Feature.Status.CONTEXTUAL}, [BracketRule.CONTEXTUAL_TWO_CARD_COMBO]),
            ('three cards', {'cards': [(one, 1, False), (two, 1, False), (three, 1, False)]}, []),
            ('two cards and a possible commander', {'cards': [(one, 1, False), (two, 1, False), (commander, 1, False)]}, [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER]),
            ('two cards and a card that must be the commander', {'cards': [(one, 1, False), (two, 1, False), (commander, 1, True)]}, [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER]),
            ('a lock', {'cards': [(one, 1, False), (two, 1, False), (three, 1, False)], 'feature_name': 'Lock'}, [BracketRule.LOCK]),
        ):
            with self.subTest(name):
                variant, recipe = self._make_recipe(**recipe_arguments)
                result = estimate_bracket(
                    cards={card: quantity for card, quantity, _ in recipe_arguments['cards']},
                    commanders=None,
                    included_variants=[(variant, recipe)],
                )
                self.assertEqual(self._rules(result), rules)
                for reason in result.reasons:
                    self.assertEqual(reason.variants, [variant.id])
                    self.assertEqual(reason.cards, [])

    def test_a_possible_commander_has_to_lead_the_other_cards(self):
        blue = self._card(1, identity='U')
        colorless = self._card(2)
        green_legend = self._card(3, type_line='Legendary Creature — Elf', identity='G')
        green_partner = self._card(4, type_line='Legendary Creature — Elf', identity='G', oracle_text='Partner')
        for name, cards, rules in (
            ('a legend lacking a color of the others', [(blue, 1, False), (colorless, 1, False), (green_legend, 1, False)], []),
            ('a partner lacking a color no partner brings', [(blue, 1, False), (colorless, 1, False), (green_partner, 1, False)], []),
        ):
            with self.subTest(name):
                variant, recipe = self._make_recipe(cards=cards)
                result = estimate_bracket(cards={card: 1 for card, _, _ in cards}, commanders=None, included_variants=[(variant, recipe)])
                self.assertEqual(self._rules(result), rules)
        self._card(5, type_line='Legendary Creature — Merfolk', identity='U', oracle_text='Partner')
        variant, recipe = self._make_recipe(cards=[(blue, 1, False), (colorless, 1, False), (green_partner, 1, False)])
        result = estimate_bracket(cards={blue: 1, colorless: 1, green_partner: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER])

    def test_a_companion_counts_as_a_commander_when_the_other_cards_meet_its_restriction(self):
        obosh = self._card(1, name='Obosh, the Preypiercer', type_line='Legendary Creature — Hellion Horror', identity='BR', mana_value=5)
        blue, green = self._card(2, identity='U'), self._card(3, identity='G')
        even = self._card(4, mana_value=2)
        commander = self._card(5, type_line='Legendary Creature — Human', identity='WUBRG')
        off_color_commander = self._card(6, type_line='Legendary Creature — Human', identity='GU')
        for name, combo, others, commanders, rules in (
            ('unknown commanders', [obosh, blue, green], [], None, [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER]),
            ('unknown commanders and a combo card breaking the restriction', [obosh, blue, even], [], None, []),
            ('unknown commanders and another card breaking the restriction', [obosh, blue, green], [even], None, []),
            ('a commander', [obosh, blue, green], [], {commander}, [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER]),
            ('a commander and another card breaking the restriction', [obosh, blue, green], [even], {commander}, []),
            ('a commander lacking the colors of the companion', [obosh, blue, green], [], {off_color_commander}, []),
            ('no commanders', [obosh, blue, green], [], set(), []),
        ):
            with self.subTest(name):
                variant, recipe = self._make_recipe(cards=[(card, 1, False) for card in combo])
                result = estimate_bracket(cards=dict.fromkeys([*combo, *others, *(commanders or ())], 1), commanders=commanders, included_variants=[(variant, recipe)])
                self.assertEqual(self._rules(result), rules)

    def test_a_template_in_the_command_zone_has_to_stand_for_a_commander_leading_the_other_cards(self):
        blue = self._card(1, identity='U')
        colorless = self._card(2)
        green_legend = self._card(3, type_line='Legendary Creature — Elf', identity='G')
        template = Template.objects.create(name='Your Commander')
        TemplateMatch.objects.create(template=template, card=green_legend)
        templates = [(template, 1, ZoneLocation.COMMAND_ZONE, False)]
        variant, recipe = self._make_recipe(cards=[(blue, 1, False), (colorless, 1, False)], templates=templates)
        result = estimate_bracket(cards={blue: 1, colorless: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [])
        blue_legend = self._card(4, type_line='Legendary Creature — Merfolk', identity='U')
        TemplateMatch.objects.create(template=template, card=blue_legend)
        result = estimate_bracket(cards={blue: 1, colorless: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_COMMANDER])

    def test_one_permanent_on_the_battlefield_is_a_win_from_one_permanent(self):
        one, two, three = self._card(1), self._card(2), self._card(3)
        variant, recipe = self._make_recipe(cards=[(one, 1, False), (two, 1, False), (three, 1, False)], zone_locations=ZoneLocation.HAND)
        recipe.cards[0][0].zone_locations = ZoneLocation.BATTLEFIELD
        result = estimate_bracket(cards={one: 1, two: 1, three: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.WIN_FROM_ONE_PERMANENT])
        recipe.cards[1][0].zone_locations = ZoneLocation.BATTLEFIELD
        result = estimate_bracket(cards={one: 1, two: 1, three: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [])

    def test_two_cards_only_by_skipping_the_library_are_a_judgement_call(self):
        one, two, three = self._card(1), self._card(2), self._card(3)
        variant, recipe = self._make_recipe(cards=[(one, 1, False), (two, 1, False), (three, 1, False)])
        recipe.cards[2][0].zone_locations = ZoneLocation.LIBRARY
        result = estimate_bracket(cards={one: 1, two: 1, three: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_LIBRARY_CARD])
        self.assertEqual(result.bracket, 1)
        recipe.cards[1][0].zone_locations = ZoneLocation.LIBRARY
        result = estimate_bracket(cards={one: 1, two: 1, three: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.THREE_CARD_COMBO_WITH_LIBRARY_CARD, BracketRule.WIN_FROM_ONE_PERMANENT])

    def test_any_number_of_library_cards_comes_with_two_cards_but_not_with_a_commander_too(self):
        one, two, legend = self._card(1), self._card(2), self._card(3, type_line='Legendary Creature — Elf')
        library = [self._card(i) for i in range(4, 7)]
        for name, others, rule in (
            ('two cards', [one, two], BracketRule.THREE_CARD_COMBO_WITH_LIBRARY_CARD),
            ('two cards and a possible commander', [one, two, legend], BracketRule.THREE_CARD_COMBO_WITH_COMMANDER),
        ):
            for count in range(1, len(library) + 1):
                with self.subTest(name, library_cards=count):
                    cards = [*others, *library[:count]]
                    variant, recipe = self._make_recipe(cards=[(card, 1, False) for card in cards])
                    for card_in_variant, _ in recipe.cards[len(others):]:
                        card_in_variant.zone_locations = ZoneLocation.LIBRARY
                    result = estimate_bracket(cards=dict.fromkeys(cards, 1), commanders=None, included_variants=[(variant, recipe)])
                    self.assertEqual(self._rules(result), [rule])

    def test_verdicts_take_the_worst_of_their_reasons(self):
        one, two = self._card(1), self._card(2)
        game_changer = self._card(3, game_changer=True, game_changer_categories=['disruption'])
        variant, recipe = self._make_recipe(cards=[(one, 1, False), (two, 1, False)], feature_status=Feature.Status.CONTEXTUAL, feature_name='Lock')
        result = estimate_bracket(cards={one: 1, two: 1, game_changer: 1}, commanders=None, included_variants=[(variant, recipe)])
        self.assertEqual(self._rules(result), [BracketRule.CONTEXTUAL_TWO_CARD_COMBO, BracketRule.GAME_CHANGERS, BracketRule.LOCK])
        self.assertEqual(self._verdicts(result), [BracketVerdict.NOT_ALLOWED, BracketVerdict.NOT_ALLOWED, BracketVerdict.JUDGEMENT_CALL, BracketVerdict.ALLOWED, BracketVerdict.ALLOWED])
        self.assertEqual(result.bracket, 3)


class ContainedBracketTests(TestCase):
    def setUp(self):
        self.one, self.two, self.three, self.four = (curated_card(name=f'Card {i}', oracle_text='', type_line='Creature') for i in range(1, 5))

    def _reason(self, *variants: str, not_allowed=(1, 2, 3)) -> dict:
        return {'rule': BracketRule.TWO_CARD_COMBO.value, 'not_allowed': list(not_allowed), 'judgement_call': [], 'cards': [], 'variants': list(variants)}

    def _variant(self, id: str, cards: dict[Card, int], reasons: list[dict], status=Variant.Status.OK, of: Combo | None = None, includes: tuple[Combo, ...] = ()) -> Variant:
        variant = Variant(id=id, status=status, bracket=1, bracket_reasons=reasons, mana_value_needed=0, description_line_count=0, prerequisites_line_count=0)
        Variant.objects.bulk_create([variant], skip_pre_save=True)
        CardInVariant.objects.bulk_create(CardInVariant(variant=variant, card_id=card_number(card), quantity=quantity, order=i) for i, (card, quantity) in enumerate(cards.items()))
        if of is not None:
            VariantOfCombo.objects.create(variant=variant, combo=of)
        VariantIncludesCombo.objects.bulk_create(VariantIncludesCombo(variant=variant, combo=combo) for combo in includes)
        return variant

    def _brackets(self) -> dict[str, int | None]:
        return dict(Variant.objects.values_list('pk', 'bracket'))

    def _reasons(self, variant_id: str) -> list[dict]:
        return Variant.objects.get(pk=variant_id).bracket_reasons

    def test_a_variant_counts_the_public_variants_made_of_some_of_its_cards(self):
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [])
        self._variant('part', {self.one: 1, self.two: 1}, [self._reason('part')])
        self._variant('draft part', {self.two: 1, self.three: 1}, [self._reason('draft part', not_allowed=(1, 2, 3, 4))], status=Variant.Status.DRAFT)
        self._variant('other', {self.three: 1}, [])
        self.assertEqual(refresh_contained_reasons(), 3)
        self.assertEqual(self._brackets(), {'whole': 4, 'part': 4, 'draft part': 5, 'other': 1})
        self.assertEqual(self._reasons('whole'), [self._reason('part')])
        self.assertEqual(refresh_contained_reasons(), 0)

    def test_a_rule_names_every_combo_triggering_it(self):
        card_reason = {'rule': BracketRule.BANNED_CARDS.value, 'not_allowed': [1, 2, 3, 4], 'judgement_call': [], 'cards': ['Card 3'], 'variants': []}
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [card_reason, self._reason('whole')])
        self._variant('part', {self.one: 1, self.two: 1}, [self._reason('part')])
        refresh_contained_reasons()
        self.assertEqual(self._reasons('whole'), [card_reason, self._reason('part', 'whole')])
        Variant.objects.filter(pk='part').update(bracket_reasons=[])
        refresh_contained_reasons()
        self.assertEqual(self._reasons('whole'), [card_reason, self._reason('whole')])

    def test_a_part_needing_more_copies_is_not_contained(self):
        self._variant('whole', {self.one: 1, self.two: 1}, [])
        self._variant('part', {self.one: 2}, [self._reason('part')])
        refresh_contained_reasons()
        self.assertEqual(self._reasons('whole'), [])
        self.assertEqual(self._brackets()['whole'], 1)

    def test_a_variant_finds_its_parts_through_the_combos_it_includes(self):
        combo = Combo.objects.create(status=Combo.Status.GENERATOR)
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [], includes=(combo,))
        self._variant('part', {self.one: 1, self.two: 1}, [self._reason('part')], of=combo)
        self._variant('other part', {self.two: 1, self.three: 1}, [self._reason('other part')])
        self.assertEqual(refresh_contained_reasons(['whole']), 1)
        self.assertEqual(self._reasons('whole'), [self._reason('part')])
        self.assertEqual(self._brackets(), {'whole': 4, 'part': 1, 'other part': 1})

    def test_a_changed_part_updates_the_variants_containing_it(self):
        combo = Combo.objects.create(status=Combo.Status.GENERATOR)
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [], includes=(combo,))
        self._variant('part', {self.one: 1, self.two: 1}, [self._reason('part')], of=combo, includes=(combo,))
        self._variant('sibling', {self.one: 1, self.two: 1, self.four: 1}, [], status=Variant.Status.EXAMPLE, of=combo, includes=(combo,))
        self.assertEqual(refresh_contained_reasons(['part'], containing=True), 3)
        self.assertEqual(self._brackets(), {'whole': 4, 'part': 4, 'sibling': 4})
        Variant.objects.filter(pk='part').update(bracket_reasons=[])
        self.assertEqual(refresh_contained_reasons(['part'], containing=True), 3)
        self.assertEqual(self._brackets(), {'whole': 1, 'part': 1, 'sibling': 1})

    def test_a_part_leaving_the_public_statuses_leaves_the_variants_containing_it(self):
        combo = Combo.objects.create(status=Combo.Status.GENERATOR)
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [], includes=(combo,))
        self._variant('part', {self.one: 1, self.two: 1}, [self._reason('part')], of=combo, includes=(combo,))
        refresh_contained_reasons()
        self.assertEqual(self._brackets()['whole'], 4)
        part = Variant.objects.get(pk='part')
        part.status = Variant.Status.DRAFT
        part.save()
        self.assertEqual(self._reasons('whole'), [])
        self.assertEqual(self._brackets()['whole'], 1)

    def test_saving_a_card_that_changes_the_combo_reasons_of_a_part_updates_the_variants_containing_it(self):
        combo = Combo.objects.create(status=Combo.Status.GENERATOR)
        whole = self._variant('whole', {self.one: 1, self.two: 1, self.three: 1, self.four: 1}, [], includes=(combo,))
        part = self._variant('part', {self.one: 1, self.two: 1, self.three: 1}, [], of=combo, includes=(combo,))
        feature = Feature.objects.create(name='Infinite Test', status=Feature.Status.STANDALONE)
        FeatureProducedByVariant.objects.bulk_create(FeatureProducedByVariant(variant=variant, feature=feature, quantity=1) for variant in (whole, part))
        self.three.type_line = 'Legendary Creature — Human'
        self.three.save()
        expected = [BracketReason(BracketRule.THREE_CARD_COMBO_WITH_COMMANDER, cards=[], variants=['part']).stored()]
        self.assertEqual(self._reasons('part'), expected)
        self.assertEqual(self._reasons('whole'), expected)

    def test_updating_a_variant_keeps_the_reasons_of_its_parts(self):
        self._variant('whole', {self.one: 1, self.two: 1, self.three: 1}, [self._reason('part')])
        whole = Variant.recipes_prefetched.get(pk='whole')
        whole.update_variant()
        self.assertEqual(whole.bracket_reasons, [self._reason('part')])
        self.assertEqual(whole.bracket, 4)
