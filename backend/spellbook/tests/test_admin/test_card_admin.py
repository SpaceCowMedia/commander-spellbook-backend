import datetime
from django.urls import reverse
from spellbook.models import Card, Variant
from ..testing import SpellbookTestCaseWithSeeding


class CardAdminTests(SpellbookTestCaseWithSeeding):
    def test_changelist_view(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_card_changelist'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'{Card.objects.get(number=self.c1_id).name}</a>', str(response.content))

    def test_changelist_view_with_facets(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_card_changelist'), query_params={'_facets': 'True'})  # type: ignore
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'?_facets=True&amp;identity=C', response.content)

    def test_changelist_filters_by_latest_printing_year(self):
        self.client.force_login(self.admin)
        old = Card.objects.create(name='Old Card', type_line='Instant', latest_printing_date=datetime.date(1993, 8, 5))
        new = Card.objects.create(name='New Card', type_line='Instant', latest_printing_date=datetime.date(2025, 1, 1))
        response = self.client.get(reverse('admin:spellbook_card_changelist'), query_params={'latest_printing_year': '1993', '_facets': 'True'})  # type: ignore
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['cl'].result_list), [old])
        self.assertContains(response, '?_facets=True&amp;latest_printing_year=2025')
        self.assertNotIn(new, response.context['cl'].result_list)

    def test_changelist_filters_by_reprinted(self):
        self.client.force_login(self.admin)
        reprinted = Card.objects.create(name='Reprinted Card', type_line='Instant', reprinted=True)
        for value, expected in (('1', True), ('0', False)):
            with self.subTest(reprinted=expected):
                response = self.client.get(reverse('admin:spellbook_card_changelist'), query_params={'reprinted__exact': value})  # type: ignore
                self.assertEqual(response.status_code, 200)
                results = list(response.context['cl'].result_list)
                self.assertTrue(results)
                self.assertTrue(all(card.reprinted == expected for card in results))
                self.assertEqual(reprinted in results, expected)

    def test_autocomplete_offers_curated_cards_by_number(self):
        self.client.force_login(self.admin)
        curated = Card.objects.get(number=self.c1_id)
        uncurated = Card.objects.create(name='Uncurated Card', type_line='Instant')
        response = self.client.get(reverse('admin:autocomplete'), query_params={  # type: ignore
            'app_label': 'spellbook',
            'model_name': 'cardincombo',
            'field_name': 'card',
            'term': 'a',
        })
        self.assertEqual(response.status_code, 200)
        results = response.json()['results']
        ids = {result['id'] for result in results}
        self.assertIn(str(curated.number), ids)
        self.assertNotIn(str(uncurated.pk), ids)

    def test_change_view_offers_the_curate_button_only_when_uncurated(self):
        self.client.force_login(self.admin)
        uncurated = Card.objects.create(name='Card To Curate', type_line='Instant')
        response = self.client.get(reverse('admin:spellbook_card_change', args=[uncurated.pk]))
        self.assertContains(response, '<span class="button__text">Curate this card, so that combos and templates can use it</span>')
        self.assertNotContains(response, '<div class="actions">')
        curated = Card.objects.get(number=self.c1_id)
        response = self.client.get(reverse('admin:spellbook_card_change', args=[curated.pk]))
        self.assertNotContains(response, '<span class="button__text">Curate this card')

    def test_curate_action_assigns_the_next_number(self):
        self.client.force_login(self.admin)
        last = Card.objects.order_by('-number').first()
        assert last is not None and last.number is not None
        uncurated = Card.objects.create(name='Card To Curate', type_line='Instant')
        response = self.post_object_tool(Card, uncurated.pk, 'curate')
        self.assertRedirects(response, reverse('admin:spellbook_card_change', args=[uncurated.pk]), fetch_redirect_response=False)
        uncurated.refresh_from_db()
        self.assertEqual(uncurated.number, last.number + 1)

    def test_curate_action_ignores_get_requests(self):
        self.client.force_login(self.admin)
        uncurated = Card.objects.create(name='Card To Curate', type_line='Instant')
        response = self.client.get(reverse('admin:spellbook_card_change', args=[uncurated.pk]), {'CHANGE_FORM-action': 'curate', '_selected_action': str(uncurated.pk)})
        self.assertEqual(response.status_code, 200)
        uncurated.refresh_from_db()
        self.assertIsNone(uncurated.number)

    def test_curate_action_curates_the_selected_cards_from_the_changelist(self):
        self.client.force_login(self.admin)
        last = Card.objects.order_by('-number').first()
        assert last is not None and last.number is not None
        first = Card.objects.create(name='A Card To Curate', type_line='Instant')
        second = Card.objects.create(name='B Card To Curate', type_line='Instant')
        curated = Card.objects.get(number=self.c1_id)
        response = self.client.post(reverse('admin:spellbook_card_changelist'), {'action': 'curate', '_selected_action': [first.pk, second.pk, curated.pk]}, follow=True)
        self.assertEqual(response.status_code, 200)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.number, second.number), (last.number + 1, last.number + 2))
        messages = [str(m) for m in response.context['messages']]
        self.assertIn(f'Curated A Card To Curate as card number {first.number}, B Card To Curate as card number {second.number}.', messages)
        self.assertIn(f'Already curated: {curated.name} as card number {curated.number}.', messages)

    def test_change_view_links_to_the_variants_using_the_card(self):
        self.client.force_login(self.admin)
        self.generate_variants()
        card = Card.objects.get(number=self.c1_id)
        variants = set(Variant.objects.filter(uses=card).values_list('id', flat=True))
        self.assertTrue(variants)
        response = self.client.get(reverse('admin:spellbook_card_change', args=[card.pk]))
        self.assertContains(response, f'{reverse("admin:spellbook_variant_changelist")}?uses__id={card.pk}')
        response = self.client.get(reverse('admin:spellbook_variant_changelist'), {'uses__id': card.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({variant.id for variant in response.context['cl'].result_list}, variants)
