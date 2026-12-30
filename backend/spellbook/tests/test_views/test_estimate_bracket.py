import json
from itertools import chain, combinations
from typing import Iterable
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status
from common.inspection import json_to_python_lambda
from spellbook.models import Card, Template, Variant, CardInVariant, Feature, id_from_cards_and_templates_ids
from spellbook.views.estimate_bracket import UnknownCommandersFilter
from ..testing import SpellbookTestCaseWithSeeding


def powerset(iterable):
    "Subsequences of the iterable from shortest to longest."
    # powerset([1,2,3]) → () (1,) (2,) (3,) (1,2) (1,3) (2,3) (1,2,3)
    s = list(iterable)
    return chain.from_iterable(combinations(s, r) for r in range(len(s) + 1))


class EstimateBracketViewTests(SpellbookTestCaseWithSeeding):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.generate_and_publish_variants()
        CardInVariant.objects.filter(card_id=cls.c1_id, variant__card_count=2).update(quantity=2)
        Feature.objects.filter(pk=cls.f4_id).update(name='Infinite Extra Turns')
        cls.update_variants()
        cls.bulk_serialize_variants()

    def _check_result(
            self,
            result,
            cards: Iterable[str],
            commanders: Iterable[str],
    ):
        self.assertEqual([verdict.bracket for verdict in result.verdicts], [1, 2, 3, 4, 5])
        cards_in_db = [Card.objects.get(name=name) for collection in (cards, commanders) for name in collection]
        if any(not c.legal_commander for c in cards_in_db):
            self.assertIsNone(result.bracket)
            self.assertIn('banned_cards', [reason.rule for reason in result.reasons])
        elif any(c.game_changer for c in cards_in_db):
            self.assertEqual(result.verdicts[0].verdict, 'not_allowed')
            self.assertGreaterEqual(result.bracket, 3)
        for variant_id in {variant_id for reason in result.reasons for variant_id in reason.variants}:
            for card_in_variant in CardInVariant.objects.filter(variant_id=variant_id).select_related('card'):
                self.assertIn(card_in_variant.card.name, [*cards, *commanders])
                if card_in_variant.must_be_commander:
                    self.assertIn(card_in_variant.card.name, commanders)

    def test_estimate_bracket_views(self):
        for content_type in ['text/plain', 'application/json']:
            with self.subTest('empty input'):
                response = self.client.post(reverse('estimate-bracket'), follow=True, content_type=content_type)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.get('Content-Type'), 'application/json')
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                self._check_result(result, set(), set())
                self.assertEqual(result.bracket, 1)
                self.assertEqual(result.reasons, [])
            with self.subTest('one card'):
                card = Card.objects.get(number=self.c1_id)
                if 'json' in content_type:
                    data = json.dumps({'main': [{'card': card.name}]})
                else:
                    data = card.name
                response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.get('Content-Type'), 'application/json')
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                self._check_result(result, set([card.name]), set())
            cards: list[str] = sorted(Card.objects.values_list('name', flat=True))
            legal_cards: list[str] = sorted(Card.objects.filter(legal_commander=True).values_list('name', flat=True))
            with self.subTest('all cards'):
                if 'json' in content_type:
                    data = json.dumps({'main': [{'card': card, 'quantity': 2} for card in cards]})
                else:
                    data = '\n'.join(f'2 {card}' for card in cards)
                response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.get('Content-Type'), 'application/json')
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                self.assertIsNone(result.bracket)
                self.assertIn('banned_cards', [reason.rule for reason in result.reasons])
                self._check_result(result, cards, set())
            for card_set in powerset(legal_cards):
                with self.subTest('legal cards', cards=card_set):
                    if 'json' in content_type:
                        data = json.dumps({'main': [{'card': card, 'quantity': 2} for card in card_set]})
                    else:
                        data = '\n'.join(f'2 {card}' for card in card_set)
                    response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type)  # type: ignore
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    self.assertEqual(response.get('Content-Type'), 'application/json')
                    result = json.loads(response.content, object_hook=json_to_python_lambda)
                    self.assertNotIn('banned_cards', [reason.rule for reason in result.reasons])
                    self._check_result(result, card_set, set())
            with self.subTest('cards a template stands for as extra turns'):
                # a template needs no classification of its own: the deck holds every card it was
                # resolved to, so what it stands for reaches the bracket through those cards
                t = Template.objects.get(pk=self.t2_id)
                Card.objects.filter(pk__in=t.matches.values('pk')).update(extra_turn=True)
                if 'json' in content_type:
                    data = json.dumps({'main': [{'card': card, 'quantity': 2} for card in legal_cards]})
                else:
                    data = '\n'.join(f'2 {card}' for card in legal_cards)
                response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.get('Content-Type'), 'application/json')
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                extra_turn_cards = next(reason.cards for reason in result.reasons if reason.rule == 'extra_turn_cards')
                self.assertCountEqual(extra_turn_cards, Card.objects.filter(name__in=legal_cards, extra_turn=True).values_list('name', flat=True))
                self.assertTrue(set(extra_turn_cards) & set(t.matches.values_list('name', flat=True)))
                self.assertGreaterEqual(result.bracket, 4)
                self._check_result(result, legal_cards, set())


class EstimateBracketUnknownCommandersViewTests(SpellbookTestCaseWithSeeding):
    deck_cards = ['A A', 'B B', 'C C']
    commander_card = 'C C'
    variant_id: str

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.generate_and_publish_variants()
        cls.variant_id = id_from_cards_and_templates_ids([cls.c1_id, cls.c2_id, cls.c3_id], [])
        # Make the deck's only commander-eligible card able to lead the others, and
        # drop the notable prerequisites so that the sure/arguable card split is the only
        # thing driving the two-card classification of that variant.
        Card.objects.filter(number=cls.c3_id).update(type_line='Legendary Creature — Human', mana_value=3, identity='WUBRG')
        Variant.objects.update(notable_prerequisites='')
        cls.bulk_serialize_variants()

    def _estimate(self, content_type: str, unknown_commanders: str | None = None, commanders: Iterable[str] = ()):
        commanders = list(commanders)
        main = [card for card in self.deck_cards if card not in commanders]
        if 'json' in content_type:
            data = json.dumps({
                'main': [{'card': card} for card in main],
                'commanders': [{'card': card} for card in commanders],
            })
        else:
            data = '\n'.join(main)
            if commanders:
                data += '\nCommanders\n' + '\n'.join(commanders)
        query_params = {} if unknown_commanders is None else {'unknown_commanders': unknown_commanders}
        response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type, query_params=query_params)  # type: ignore
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.get('Content-Type'), 'application/json')
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        return [reason.rule for reason in result.reasons if self.variant_id in reason.variants]

    def test_unknown_commanders_query_parameter(self):
        for content_type in ['text/plain', 'application/json']:
            with self.subTest('omitted', content_type=content_type):
                self.assertEqual(self._estimate(content_type), [])
            for value in ['false', 'False', 'anything else']:
                with self.subTest('not enabled', content_type=content_type, value=value):
                    self.assertEqual(self._estimate(content_type, unknown_commanders=value), [])
            for value in ['true', 'True', 'TRUE']:
                with self.subTest('enabled', content_type=content_type, value=value):
                    self.assertEqual(self._estimate(content_type, unknown_commanders=value), ['three_card_combo_with_commander'])
            with self.subTest('enabled with commanders in the decklist', content_type=content_type):
                self.assertEqual(self._estimate(content_type, unknown_commanders='true', commanders=[self.commander_card]), ['three_card_combo_with_commander', 'win_from_one_permanent'])
            with self.subTest('omitted with commanders in the decklist', content_type=content_type):
                self.assertEqual(self._estimate(content_type, commanders=[self.commander_card]), ['three_card_combo_with_commander', 'win_from_one_permanent'])

    def test_unknown_commanders_filter_in_browsable_api(self):
        param = UnknownCommandersFilter.query_param
        response = self.client.get(reverse('estimate-bracket'), headers={'accept': 'text/html'}, follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.get('Content-Type'), 'text/html; charset=utf-8')
        content = response.content.decode()
        self.assertIn('Unknown commanders', content)
        self.assertIn(f'{param}=true', content)
        self.assertIn(f'{param}=false', content)
        self.assertNotIn('list-group-item active', content)
        response = self.client.get(reverse('estimate-bracket'), headers={'accept': 'text/html'}, follow=True, query_params={param: 'true'})  # type: ignore
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('list-group-item active', response.content.decode())


class EstimateBracketMustBeCommanderViewTests(SpellbookTestCaseWithSeeding):
    deck_cards = ['A A', 'B B', 'C C', 'D\' D', 'E É', 'F "F"']
    commander_card = 'E É'
    variant_id: str

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.generate_and_publish_variants()
        cls.variant_id = id_from_cards_and_templates_ids([cls.c1_id, cls.c2_id, cls.c3_id, cls.c4_id, cls.c5_id, cls.c6_id], [])
        # a combo shows up in the estimate only through the reasons it triggers
        Variant.objects.filter(pk=cls.variant_id).update(extra_turn=True)
        cls.bulk_serialize_variants()

    def _combo_ids(self, content_type: str, commanders: Iterable[str] = (), unknown_commanders: str | None = None) -> list[str]:
        commanders = list(commanders)
        main = [card for card in self.deck_cards if card not in commanders]
        if 'json' in content_type:
            data = json.dumps({
                'main': [{'card': card} for card in main],
                'commanders': [{'card': card} for card in commanders],
            })
        else:
            data = '\n'.join(main)
            if commanders:
                data += '\nCommanders\n' + '\n'.join(commanders)
        query_params = {} if unknown_commanders is None else {'unknown_commanders': unknown_commanders}
        response = self.client.post(reverse('estimate-bracket'), data, follow=True, content_type=content_type, query_params=query_params)  # type: ignore
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        return [variant_id for reason in result.reasons for variant_id in reason.variants]

    def test_combo_needing_another_commander_is_not_included(self):
        for content_type in ['text/plain', 'application/json']:
            with self.subTest('its commander', content_type=content_type):
                self.assertIn(self.variant_id, self._combo_ids(content_type, commanders=[self.commander_card]))
            with self.subTest('another commander', content_type=content_type):
                self.assertNotIn(self.variant_id, self._combo_ids(content_type, commanders=['A A']))
            with self.subTest('no commanders', content_type=content_type):
                self.assertNotIn(self.variant_id, self._combo_ids(content_type))
            with self.subTest('unknown commanders', content_type=content_type):
                self.assertIn(self.variant_id, self._combo_ids(content_type, unknown_commanders='true'))


class EstimateBracketCompanionViewTests(SpellbookTestCaseWithSeeding):
    companion = 'Zirda, the Dawnwaker'
    commander = 'Commander'
    variant_id: str

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.generate_and_publish_variants()
        cls.variant_id = id_from_cards_and_templates_ids([cls.c1_id, cls.c2_id, cls.c3_id], [])
        # the other two cards of the combo are an instant and a sorcery, which Zirda asks nothing of
        Card.objects.filter(number=cls.c3_id).update(name=cls.companion, name_unaccented=cls.companion, type_line='Legendary Creature — Elemental Fox', identity='RW')
        Card.objects.create(name=cls.commander, identity='WUBRG', legal_commander=True, type_line='Legendary Creature — Human', oracle_text='{T}: Draw a card.')
        for i in range(10):
            Card.objects.create(name=f'Active {i}', identity='C', legal_commander=True, type_line='Artifact', oracle_text='{T}: Add {C}.')
        Card.objects.create(name='Passive', identity='C', legal_commander=True, type_line='Artifact')
        Variant.objects.update(notable_prerequisites='')

    def _rules(self, *others: str, commanders: Iterable[str] = (), unknown_commanders: bool = False) -> list[str]:
        response = self.client.post(
            reverse('estimate-bracket'),
            json.dumps({
                'main': [{'card': card} for card in ('A A', 'B B', self.companion, *others)],
                'commanders': [{'card': card} for card in commanders],
            }),
            content_type='application/json',
            query_params={'unknown_commanders': str(unknown_commanders)},
        )  # type: ignore
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        return [reason.rule for reason in result.reasons if self.variant_id in reason.variants]

    def test_the_whole_deck_has_to_meet_the_restriction_of_the_companion(self):
        self.assertIn('three_card_combo_with_commander', self._rules('Active 0', commanders=[self.commander]))
        self.assertIn('three_card_combo_with_commander', self._rules('Active 0', unknown_commanders=True))
        self.assertEqual(self._rules('Passive', commanders=[self.commander]), [])
        self.assertEqual(self._rules('Passive', unknown_commanders=True), [])
        self.assertEqual(self._rules('Active 0'), [])

    def test_the_restriction_is_checked_without_a_query_per_card(self):
        with CaptureQueriesContext(connection) as small_deck:
            self._rules('Active 0', commanders=[self.commander])
        with self.assertNumQueries(len(small_deck)):
            self._rules(*(f'Active {i}' for i in range(10)), commanders=[self.commander])
