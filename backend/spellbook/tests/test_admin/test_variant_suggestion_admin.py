from django.urls import reverse
from spellbook.models import Variant, VariantSuggestion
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
