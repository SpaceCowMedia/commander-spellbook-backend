import datetime
import json
from uuid import uuid4
from django.urls import reverse
from rest_framework import status
from common.inspection import json_to_python_lambda
from spellbook.models import Card, Template
from ..testing import SpellbookTestCaseWithSeeding


class CardViewsTests(SpellbookTestCaseWithSeeding):
    def card_assertions(self, card_result):
        c = Card.objects.get(number=card_result.id)
        self.assertEqual(card_result.id, c.number)
        self.assertEqual(card_result.name, c.name)
        self.assertEqual(card_result.oracle_id, str(c.oracle_id))
        self.assertEqual(card_result.type_line, c.type_line)
        self.assertEqual(card_result.oracle_text, c.oracle_text)
        self.assertEqual(card_result.identity, c.identity)
        self.assertEqual(card_result.spoiler, c.spoiler)
        self.assertEqual(card_result.keywords, c.keywords)
        self.assertEqual(card_result.mana_value, c.mana_value)
        self.assertEqual(card_result.reserved, c.reserved)
        self.assertEqual(card_result.latest_printing_set, c.latest_printing_set)
        self.assertEqual(card_result.latest_printing_date, c.latest_printing_date.isoformat() if c.latest_printing_date else None)
        self.assertEqual(card_result.variant_count, c.variant_count)
        self.assertEqual(card_result.legalities.commander, c.legal_commander)
        self.assertEqual(card_result.legalities.pauper_commander_main, c.legal_pauper_commander_main)
        self.assertEqual(card_result.legalities.pauper_commander, c.legal_pauper_commander)
        self.assertEqual(card_result.legalities.oathbreaker, c.legal_oathbreaker)
        self.assertEqual(card_result.legalities.predh, c.legal_predh)
        self.assertEqual(card_result.legalities.standard_brawl, c.legal_standard_brawl)
        self.assertEqual(card_result.legalities.brawl, c.legal_brawl)
        self.assertEqual(card_result.legalities.competitive_brawl, c.legal_competitive_brawl)
        self.assertEqual(card_result.legalities.alchemy, c.legal_alchemy)
        self.assertEqual(card_result.legalities.vintage, c.legal_vintage)
        self.assertEqual(card_result.legalities.legacy, c.legal_legacy)
        self.assertEqual(card_result.legalities.premodern, c.legal_premodern)
        self.assertEqual(card_result.legalities.modern, c.legal_modern)
        self.assertEqual(card_result.legalities.pioneer, c.legal_pioneer)
        self.assertEqual(card_result.legalities.standard, c.legal_standard)
        self.assertEqual(card_result.legalities.pauper, c.legal_pauper)
        self.assertEqual(card_result.prices.tcgplayer, str(c.price_tcgplayer))
        self.assertEqual(card_result.prices.cardkingdom, str(c.price_cardkingdom))
        self.assertEqual(card_result.prices.cardmarket, str(c.price_cardmarket))
        self.assertEqual(len(card_result.features), c.features.count())
        self.assertEqual(card_result.game_changer, c.game_changer)
        self.assertEqual(card_result.extra_turn, c.extra_turn)
        self.assertEqual(card_result.image_uri_front_png, c.image_uri_front_png)
        self.assertEqual(card_result.image_uri_front_large, c.image_uri_front_large)
        self.assertEqual(card_result.image_uri_front_normal, c.image_uri_front_normal)
        self.assertEqual(card_result.image_uri_front_small, c.image_uri_front_small)
        self.assertEqual(card_result.image_uri_back_png, c.image_uri_back_png)
        self.assertEqual(card_result.image_uri_back_large, c.image_uri_back_large)
        self.assertEqual(card_result.image_uri_back_normal, c.image_uri_back_normal)
        card_features_dict = {f.id: f for f in c.featureofcard_set.all()}  # type: ignore
        for feature_of_card in card_result.features:
            self.assertIn(feature_of_card.id, card_features_dict)
            feature_through = card_features_dict[feature_of_card.id]
            self.assertEqual(feature_of_card.battlefield_card_state, feature_through.battlefield_card_state)
            self.assertEqual(feature_of_card.exile_card_state, feature_through.exile_card_state)
            self.assertEqual(feature_of_card.library_card_state, feature_through.library_card_state)
            self.assertEqual(feature_of_card.graveyard_card_state, feature_through.graveyard_card_state)
            self.assertEqual(feature_of_card.must_be_commander, feature_through.must_be_commander)
            self.assertEqual(feature_of_card.zone_locations, list(feature_through.zone_locations))
            self.assertEqual(feature_of_card.quantity, feature_through.quantity)

    def test_cards_list_view(self):
        response = self.client.get(reverse('cards-list'), follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.get('Content-Type'), 'application/json')
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        card_count = Card.objects.count()
        self.assertEqual(len(result.results), card_count)
        for i in range(card_count):
            self.card_assertions(result.results[i])

    def test_cards_detail_view(self):
        Card.objects.filter(number=self.c1_id).update(latest_printing_date=datetime.date(2024, 2, 9))
        response = self.client.get(reverse('cards-detail', args=[self.c1_id]), follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.get('Content-Type'), 'application/json')
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        self.assertEqual(result.id, self.c1_id)
        self.assertEqual(result.latest_printing_date, '2024-02-09')
        self.card_assertions(result)

    def test_cards_list_view_includes_the_uncurated_cards(self):
        uncurated = Card.objects.create(name='Uncurated Card', type_line='Instant', oracle_id=uuid4())
        response = self.client.get(reverse('cards-list'), follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        self.assertEqual(len(result.results), Card.objects.count())
        uncurated_results = [c for c in result.results if c.oracle_id == str(uncurated.oracle_id)]
        self.assertEqual(len(uncurated_results), 1)
        self.assertIsNone(uncurated_results[0].id)

    def test_cards_list_view_curated_filter(self):
        uncurated = Card.objects.create(name='Uncurated Card', type_line='Instant', oracle_id=uuid4())
        for curated, expected in [
            ('true', set(Card.objects.filter(number__isnull=False).values_list('oracle_id', flat=True))),
            ('false', {uncurated.oracle_id}),
        ]:
            with self.subTest(curated=curated):
                response = self.client.get(reverse('cards-list'), query_params={'curated': curated}, follow=True)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                self.assertSetEqual({c.oracle_id for c in result.results}, {str(oracle_id) for oracle_id in expected})

    def test_cards_list_view_autocomplete_ignores_accents(self):
        accented = Card.objects.create(name='Séance Test', type_line='Instant', oracle_id=uuid4())
        plain = Card.objects.create(name='Seance Test Board', type_line='Artifact', oracle_id=uuid4())
        for query, expected in [
            ('seance test', [accented.name, plain.name]),
            ('Séance', [accented.name]),
        ]:
            with self.subTest(query=query):
                response = self.client.get(reverse('cards-list'), query_params={'q': query}, follow=True)  # type: ignore
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                result = json.loads(response.content, object_hook=json_to_python_lambda)
                self.assertEqual([c.name for c in result.results], expected)

    def test_cards_detail_view_by_oracle_id(self):
        card = Card.objects.get(number=self.c1_id)
        response = self.client.get(reverse('cards-detail', args=[card.oracle_id]), follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        self.assertEqual(result.id, card.number)
        self.card_assertions(result)

    def test_cards_detail_view_reaches_an_uncurated_card_by_oracle_id(self):
        uncurated = Card.objects.create(name='Uncurated Card', type_line='Instant', oracle_id=uuid4())
        response = self.client.get(reverse('cards-detail', args=[uncurated.oracle_id]), follow=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = json.loads(response.content, object_hook=json_to_python_lambda)
        self.assertIsNone(result.id)
        self.assertEqual(result.name, uncurated.name)

    def test_cards_detail_view_not_found(self):
        for lookup in [Card.objects.count() + 1000, uuid4(), 'not-a-card']:
            response = self.client.get(reverse('cards-detail', args=[lookup]), follow=True)
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cards_list_view_ordering(self):
        self.generate_and_publish_variants()
        for ordering, assertion in [
            ('variant_count', lambda a, b: self.assertGreaterEqual(a.variant_count, b.variant_count)),
            ('-variant_count', lambda a, b: self.assertLessEqual(a.variant_count, b.variant_count)),
            ('name', lambda a, b: self.assertGreaterEqual(a.name, b.name)),
            ('-name', lambda a, b: self.assertLessEqual(a.name, b.name)),
        ]:
            response = self.client.get(reverse('cards-list'), query_params={'ordering': ordering}, follow=True)  # type: ignore
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.get('Content-Type'), 'application/json')
            result = json.loads(response.content, object_hook=json_to_python_lambda)
            card_count = Card.objects.count()
            self.assertEqual(len(result.results), card_count)
            previous_variant = None
            variant_count_values = set[int()]()
            for i in range(card_count):
                self.card_assertions(result.results[i])
                if i > 0:
                    assertion(result.results[i], previous_variant)
                previous_variant = result.results[i]
                variant_count_values.add(result.results[i].variant_count)  # type: ignore
            self.assertGreater(len(variant_count_values), 1)

    def test_cards_list_view_match_filter(self):
        # a query says what a template stands for just as a replacement list does, so both are filtered on
        query_template = Template.objects.create(name='TC', scryfall_query='mv>5')
        self.assertEqual(query_template.matches.count(), 2)
        for template_id in [self.t1_id, self.t2_id, query_template.id]:
            response = self.client.get(reverse('cards-list'), query_params={'matchedBy': template_id}, follow=True)  # type: ignore
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.get('Content-Type'), 'application/json')
            result = json.loads(response.content, object_hook=json_to_python_lambda)
            card_ids = {c.id for c in result.results}
            matches = set(Template.objects.get(id=template_id).matches.values_list('number', flat=True))
            self.assertSetEqual(card_ids, matches)
