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

    def test_changelist_filters_by_type_and_supertype(self):
        self.client.force_login(self.admin)
        card = Card.objects.create(name='Snow Kindred Card', type_line='Snow Kindred Instant - Elf')
        for value, expected in (('Kindred', True), ('Snow', True), ('Instant', True), ('Legendary', False), ('Creature', False)):
            with self.subTest(type=value):
                response = self.client.get(reverse('admin:spellbook_card_changelist'), query_params={'type': value})  # type: ignore
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'?type={value}')
                self.assertEqual(card in response.context['cl'].result_list, expected)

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
        self.assertIn({'id': str(curated.number), 'text': curated.name} | self.stored_images(curated), results)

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

    def card_form_data(self, page: str, **feature_row: object) -> dict[str, object]:
        response = self.client.get(page)
        form = response.context['adminform'].form
        formset = response.context['inline_admin_formsets'][0].formset
        row = formset.empty_form
        data = {field.html_name: field.value() for field in form} | {
            f'{formset.prefix}-{name}': value for name, value in formset.management_form.initial.items()
        }
        if feature_row:
            data |= {field.html_name.replace('__prefix__', '0'): field.value() for field in row}
            data |= {f'{formset.prefix}-0-{name}': value for name, value in feature_row.items()}
            data[f'{formset.prefix}-TOTAL_FORMS'] = 1
        return {name: value for name, value in data.items() if value is not None}

    def test_adding_a_feature_curates_the_card(self):
        self.client.force_login(self.admin)
        uncurated = Card.objects.create(name='Card To Curate', type_line='Instant')
        for name, page in (
            (uncurated.name, reverse('admin:spellbook_card_change', args=[uncurated.pk])),
            ('New Card', reverse('admin:spellbook_card_add')),
        ):
            with self.subTest(page=page):
                last = Card.objects.filter(number__isnull=False).order_by('-number').first()
                assert last is not None and last.number is not None
                data = self.card_form_data(page, feature=self.f1_id, zone_locations=['H']) | {'name': name}
                response = self.client.post(page, data, follow=True)
                self.assertRedirects(response, reverse('admin:spellbook_card_changelist'))
                card = Card.objects.get(name=name)
                self.assertEqual(card.number, last.number + 1)
                self.assertEqual([feature.feature_id for feature in card.featureofcard_set.all()], [self.f1_id])
                self.assertIn(f'Curated {name} as card number {card.number}.', [str(m) for m in response.context['messages']])

    def test_saving_without_adding_a_feature_does_not_curate_the_card(self):
        self.client.force_login(self.admin)
        uncurated = Card.objects.create(name='Uncurated Card', type_line='Instant')
        page = reverse('admin:spellbook_card_change', args=[uncurated.pk])
        for feature_row in ({}, {'feature': self.f1_id, 'zone_locations': ['H'], 'DELETE': 'on'}):
            with self.subTest(feature_row=feature_row):
                response = self.client.post(page, self.card_form_data(page, **feature_row))
                self.assertRedirects(response, reverse('admin:spellbook_card_changelist'), fetch_redirect_response=False)
                uncurated.refresh_from_db()
                self.assertIsNone(uncurated.number)

    def test_adding_a_feature_keeps_the_number_of_a_curated_card(self):
        self.client.force_login(self.admin)
        curated = Card.objects.get(number=self.c8_id)
        self.assertFalse(curated.featureofcard_set.exists())
        page = reverse('admin:spellbook_card_change', args=[curated.pk])
        response = self.client.post(page, self.card_form_data(page, feature=self.f1_id, zone_locations=['H']))
        self.assertRedirects(response, reverse('admin:spellbook_card_changelist'), fetch_redirect_response=False)
        curated.refresh_from_db()
        self.assertEqual(curated.number, self.c8_id)
        self.assertEqual(curated.featureofcard_set.count(), 1)

    def test_change_view_links_to_the_variants_using_the_card(self):
        self.client.force_login(self.admin)
        self.generate_variants()
        card = Card.objects.get(number=self.c1_id)
        variants = set(Variant.objects.filter(uses=card).values_list('id', flat=True))
        self.assertTrue(variants)
        response = self.client.get(reverse('admin:spellbook_card_change', args=[card.pk]))
        self.assertContains(response, f'{reverse("admin:spellbook_variant_changelist")}?uses__pk={card.pk}')
        response = self.client.get(reverse('admin:spellbook_variant_changelist'), {'uses__pk': card.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({variant.id for variant in response.context['cl'].result_list}, variants)

    def test_autocomplete_without_a_field_searches_every_card(self):
        self.client.force_login(self.admin)
        uncurated = Card.objects.create(name='Uncurated A A')
        url = reverse('admin:autocomplete')
        response = self.client.get(url, query_params={'app_label': 'spellbook', 'model_name': 'card', 'term': 'a a'})  # type: ignore
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'][:2], [
            {'id': str(card.pk), 'text': card.name} | self.stored_images(card)
            for card in (Card.objects.get(number=self.c1_id), uncurated)
        ])
        for query in ({'app_label': 'spellbook'}, {'app_label': 'spellbook', 'model_name': 'nosuchmodel'}, {'app_label': 'spellbook', 'model_name': 'templatematch'}):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(url, query_params=query).status_code, 403)  # type: ignore

    def test_autocomplete_answers_other_fields_as_django_does(self):
        self.client.force_login(self.admin)
        url = reverse('admin:autocomplete')
        response = self.client.get(url, query_params={  # type: ignore
            'app_label': 'spellbook',
            'model_name': 'featureneededincombo',
            'field_name': 'feature',
            'term': '',
        })
        self.assertEqual(response.status_code, 200)
        results = response.json()['results']
        self.assertTrue(results)
        self.assertEqual({key for result in results for key in result}, {'id', 'text'})
        response = self.client.get(url, query_params={  # type: ignore
            'app_label': 'spellbook',
            'model_name': 'cardusedinvariantsuggestion',
            'field_name': 'battlefield_card_state',
            'term': 'a',
        })
        self.assertEqual(response.status_code, 403)

    def stored_images(self, card: Card) -> dict[str, str | None]:
        fields = [field for field in Card.scryfall_fields() if field.startswith('image_uri_')]
        self.assertIn('image_uri_front_normal', fields)
        return {field: getattr(card, field) for field in fields}

    def test_change_view_shows_the_stored_images(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_card_change', args=[Card.objects.get(number=self.c1_id).pk]))
        self.assertContains(response, '<img class="card-image" src="http://localhost/x.jpg" alt="A A">', html=True)
        self.assertNotContains(response, 'card-back.png')
        response = self.client.get(reverse('admin:spellbook_card_change', args=[Card.objects.get(number=self.c2_id).pk]))
        self.assertContains(response, 'card-back.png')

    def test_previews_read_the_stored_images(self):
        self.client.force_login(self.admin)
        self.generate_variants()
        pages = [
            reverse('admin:spellbook_card_changelist'),
            reverse('admin:spellbook_combo_change', args=[self.b1_id]),
            reverse('admin:spellbook_variant_change', args=[Variant.objects.first().pk]),  # type: ignore[union-attr]
            reverse('admin:spellbook_variantsuggestion_change', args=[self.s1_id]),
        ]
        for page in pages:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertContains(response, f'card_info.js" data-ajax--url="{reverse("admin:autocomplete")}" data-app-label="spellbook" data-preview-links=')
                self.assertContains(response, 'admin/js/admin_autocomplete.js', count=1)
