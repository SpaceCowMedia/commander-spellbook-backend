from unittest.mock import patch
from django.db import DataError
from django.urls import reverse
from django.utils.html import escape
from spellbook.models import Card, Template, TemplateMatch
from spellbook.admin.utils import SpellbookAutocompleteJsonView
from spellbook.tasks.template_matches import template_query_filter
from ..testing import SpellbookTestCaseWithSeeding


class TemplateAdminTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def template_payload(self, **overrides) -> dict:
        payload = {
            'name': 'Test Template',
            'scryfall_query': 't:instant',
            'description': '',
            'templatereplacement_set-TOTAL_FORMS': '0',
            'templatereplacement_set-INITIAL_FORMS': '0',
            'templatereplacement_set-MIN_NUM_FORMS': '0',
            'templatereplacement_set-MAX_NUM_FORMS': '1000',
        }
        payload.update(overrides)
        return payload

    def test_a_query_naming_a_card_is_saved(self):
        response = self.client.post(reverse('admin:spellbook_template_add'), data=self.template_payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Template.objects.latest('created').matches.count(), 1)

    def test_a_query_naming_no_card_is_rejected(self):
        template_count = Template.objects.count()
        response = self.client.post(reverse('admin:spellbook_template_add'), data=self.template_payload(scryfall_query='o:"no card says this"'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('matches no card', response.content.decode())
        self.assertEqual(Template.objects.count(), template_count)

    def test_a_query_naming_only_a_card_outside_commander_is_saved(self):
        # the seeded planeswalker is the one card no commander deck may play, and the check ignores that
        response = self.client.post(reverse('admin:spellbook_template_add'), data=self.template_payload(scryfall_query='t:planeswalker'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Template.objects.latest('created').matches.count(), 0)

    def test_an_unreadable_query_is_still_rejected_as_such(self):
        response = self.client.post(reverse('admin:spellbook_template_add'), data=self.template_payload(scryfall_query='t:instant ('))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('matches no card', response.content.decode())

    def test_replacements_facets_count_each_template_once(self):
        template = Template.objects.filter(replacements__isnull=False).first()
        assert template is not None
        template.replacements.add(*Card.objects.exclude(pk__in=template.replacements.values('pk'))[:2])
        with_replacements = Template.objects.filter(replacements__isnull=False).distinct().count()
        without_replacements = Template.objects.filter(replacements__isnull=True).count()
        response = self.client.get(reverse('admin:spellbook_template_changelist'), query_params={'_facets': 'True'})  # type: ignore
        self.assertContains(response, f'Yes ({with_replacements})')
        self.assertContains(response, f'No ({without_replacements})')

    def test_filtering_by_replacements_lists_each_template_once(self):
        template = Template.objects.filter(replacements__isnull=False).first()
        assert template is not None
        template.replacements.add(*Card.objects.exclude(pk__in=template.replacements.values('pk'))[:2])
        response = self.client.get(reverse('admin:spellbook_template_changelist'), query_params={'has_replacements': 'True'})  # type: ignore
        results = list(response.context['cl'].result_list)
        self.assertEqual(len(results), len(set(results)))
        self.assertEqual(set(results), set(Template.objects.filter(replacements__isnull=False)))

    def test_an_unsearched_unfiltered_changelist_is_not_distinct(self):
        response = self.client.get(reverse('admin:spellbook_template_changelist'))
        self.assertFalse(response.context['cl'].queryset.query.distinct)

    def match_cards(self, count: int) -> tuple[Template, list[Card]]:
        self.generate_and_publish_variants()
        template = Template.objects.get(pk=self.t1_id)
        TemplateMatch.objects.filter(template=template).delete()
        cards = list(Card.objects.order_by('pk')[:count])
        cards += [Card.objects.create(name=f'Matched {i}') for i in range(count - len(cards))]
        for i, card in enumerate(cards):
            card.image_uri_front_normal = f'http://localhost/{i}.jpg' if i % 4 else None
        Card.objects.bulk_update(cards, ['image_uri_front_normal'])
        TemplateMatch.objects.bulk_create(TemplateMatch(template=template, card=card) for card in cards)
        self.assertGreater(len({card.variant_count for card in cards}), 1)
        return template, sorted(cards, key=lambda card: (-card.variant_count, card.pk))

    def test_autocomplete_gives_the_most_used_matching_cards_as_examples(self):
        template, cards = self.match_cards(8)
        response = self.client.get(reverse('admin:autocomplete'), query_params={'app_label': 'spellbook', 'model_name': 'template', 'term': template.name})  # type: ignore
        self.assertEqual(response.status_code, 200)
        result = response.json()['results'][0]
        self.assertEqual(result['text'], template.name)
        self.assertEqual([example['text'] for example in result['examples']], [card.name for card in cards[:6]])
        self.assertEqual([example['image_uri_front_normal'] for example in result['examples']], [card.image_uri_front_normal for card in cards[:6]])

    def test_change_form_shows_the_matching_cards(self):
        template, cards = self.match_cards(5)
        response = self.client.get(reverse('admin:spellbook_template_change', args=[template.pk]))
        self.assertContains(response, 'Cards matching this template as last saved: 5')
        content = response.content.decode()
        positions = [content.index(f'title="{escape(card.name)}"') for card in cards]
        self.assertEqual(positions, sorted(positions))
        for card in cards:
            if card.image_uri_front_normal:
                self.assertContains(response, f'src="{card.image_uri_front_normal}"')
            else:
                self.assertContains(response, f'<span class="card-placeholder">{card.name}</span>', html=True)
        self.assertNotContains(response, 'matched_by__pk')

    def test_change_form_links_every_matching_card_past_the_first_ones(self):
        template, cards = self.match_cards(61)
        response = self.client.get(reverse('admin:spellbook_template_change', args=[template.pk]))
        for card in cards[:60]:
            self.assertContains(response, reverse('admin:spellbook_card_change', args=[card.pk]))
        self.assertNotContains(response, reverse('admin:spellbook_card_change', args=[cards[-1].pk]))
        link = f'{reverse("admin:spellbook_card_changelist")}?matched_by__pk={template.pk}'
        self.assertContains(response, link)
        response = self.client.get(link)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context['cl'].result_list), set(cards))

    def autocomplete_query(self, template_query: str, **params):
        return self.client.get(reverse('admin:autocomplete'), query_params={'app_label': 'spellbook', 'model_name': 'card', 'term': '', 'template_query': template_query, **params})  # type: ignore

    def test_autocomplete_gives_the_cards_a_query_would_match_once_saved(self):
        self.generate_and_publish_variants()
        response = self.autocomplete_query('mv>=0')
        self.assertEqual(response.status_code, 200)
        expected = list(Card.objects.filter(template_query_filter('mv>=0')).order_by('-variant_count', 'pk'))
        self.assertGreater(len({card.variant_count for card in expected}), 1)
        self.assertEqual([result['text'] for result in response.json()['results']], [card.name for card in expected[:20]])
        self.assertEqual(response.json()['pagination']['count'], len(expected))
        # the seeded planeswalker is the one card no commander deck may play, which a saved template leaves out
        response = self.autocomplete_query('t:planeswalker')
        self.assertEqual(response.json(), {'results': [], 'pagination': {'more': False, 'count': 0}})

    def test_autocomplete_explains_a_query_it_cannot_read(self):
        for query, message in (('t:creature (', 'something is missing'), ('o:/a++/', 'PostgreSQL does not read'), ('o:"\x00"', 'null characters')):
            with self.subTest(query=query):
                response = self.autocomplete_query(query)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.json()['errors'][0])

    def test_autocomplete_explains_a_query_the_database_cannot_read(self):
        with patch.object(SpellbookAutocompleteJsonView, 'get_context_data', side_effect=DataError('invalid regular expression: invalid escape \\ sequence\nCONTEXT: somewhere')):
            response = self.autocomplete_query('o:/a/')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'errors': ['invalid regular expression: invalid escape \\ sequence']})

    def test_a_query_the_database_cannot_read_is_rejected(self):
        with patch('spellbook.admin.template_admin.scryfall_query_parser', side_effect=DataError('invalid regular expression: invalid escape \\ sequence')):
            response = self.client.post(reverse('admin:spellbook_template_add'), data=self.template_payload())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The database cannot read this query: invalid regular expression')

    def test_the_change_and_add_forms_are_ready_to_show_what_a_query_matches(self):
        card_url = reverse('admin:spellbook_card_change', args=['__pk__'])
        response = self.client.get(reverse('admin:spellbook_template_add'))
        self.assertContains(response, f'<div class="module template-matches" data-card-url="{card_url}" hidden>')
        response = self.client.get(reverse('admin:spellbook_template_change', args=[self.t1_id]))
        self.assertContains(response, f'<div class="module template-matches" data-card-url="{card_url}">')
