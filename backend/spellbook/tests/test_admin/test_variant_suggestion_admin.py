from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.urls import reverse
from spellbook.models import Variant, VariantSuggestion, CardUsedInVariantSuggestion
from ..testing import SpellbookTestCaseWithSeeding


class VariantSuggestionAdminTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def card_form_count(self, url: str) -> int:
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        formset = next(inline.formset for inline in response.context['inline_admin_formsets'] if inline.formset.prefix == 'uses')
        return formset.total_form_count()

    def test_an_existing_suggestion_shows_only_its_cards(self):
        self.assertEqual(self.card_form_count(reverse('admin:spellbook_variantsuggestion_change', args=[self.s1_id])), 2)

    def test_filter_by_variant_of(self):
        self.generate_variants()
        new = VariantSuggestion.objects.get(id=self.s1_id)
        update = VariantSuggestion.objects.create(description='2', variant_of=Variant.objects.first())
        url = reverse('admin:spellbook_variantsuggestion_changelist')
        for value, expected in [('True', {update.id}), ('False', {new.id}), ('', {new.id, update.id})]:
            with self.subTest(value=value):
                response = self.client.get(url, {'has_variant_of': value} if value else {})
                self.assertEqual(response.status_code, 200)
                self.assertEqual({suggestion.id for suggestion in response.context['cl'].result_list}, expected)

    def test_reject_action_while_searching(self):
        card = CardUsedInVariantSuggestion.objects.filter(suggestion_id=self.s1_id).values_list('card', flat=True).first()
        for query in [{}, {'q': card}, {'q': f'{card} | 1'}, {'q': card, 'o': '2'}]:
            with self.subTest(query=query):
                VariantSuggestion.objects.update(status=VariantSuggestion.Status.NEW)
                response = self.client.post(
                    reverse('admin:spellbook_variantsuggestion_changelist'),
                    data={'action': 'set_rejected', ACTION_CHECKBOX_NAME: [self.s1_id]},
                    query_params=query,
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(VariantSuggestion.objects.get(pk=self.s1_id).status, VariantSuggestion.Status.REJECTED)

    def test_card_names_find_their_cards_through_the_autocomplete_of_the_admin(self):
        response = self.client.get(reverse('admin:spellbook_variantsuggestion_change', args=[self.s1_id]))
        self.assertContains(response, f'data-ajax--url="{reverse("admin:autocomplete")}" data-app-label="spellbook" data-model-name="card" class="admin-text-autocomplete"', count=3)
        self.assertContains(response, f'data-ajax--url="{reverse("admin:autocomplete")}" data-app-label="spellbook" data-model-name="template" class="admin-text-autocomplete"')
        for script in ('admin/js/jqueryui/1.13.2/jquery-ui.min.js', 'admin/js/admin_autocomplete.js'):
            with self.subTest(script=script):
                self.assertContains(response, script, count=1)
        content = response.content.decode()
        self.assertLess(content.index('admin/js/jquery.init.js'), content.index('admin/js/admin_autocomplete.js'))
