from django.contrib import admin
from django.db.models import CharField
from django.forms import Textarea, TextInput
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from spellbook.admin.utils import AutocompleteTextInput, limit_nested_list
from spellbook.admin.variant_suggestion_admin import CardUsedInVariantSuggestionAdminInline
from spellbook.models import CardInCombo, CardInVariant, CardUsedInVariantSuggestion, Combo, Variant, VariantIncludesCombo, VariantSuggestion
from ..testing import SpellbookTestCaseWithSeeding


class LimitNestedListTests(SimpleTestCase):
    def test_keeps_every_top_level_object_beyond_the_limit(self):
        nested = [(Combo, 'a'), [(CardInCombo, 'a1')], (Combo, 'b'), (Combo, 'c')]
        self.assertEqual(limit_nested_list(nested, 2), ['a', ['…and 1 more card in combo.'], 'b', 'c'])

    def test_shares_the_limit_evenly_among_parents_and_models(self):
        nested = [
            (Combo, 'a'), [
                (CardInCombo, 'a1'), (CardInCombo, 'a2'), (CardInCombo, 'a3'),
                *[(VariantIncludesCombo, f'av{i}') for i in range(1, 6)],
            ],
            (Combo, 'b'), [(CardInCombo, 'b1')],
        ]
        self.assertEqual(limit_nested_list(nested, 7), [
            'a', ['a1', 'a2', '…and 1 more card in combo.', 'av1', 'av2', '…and 3 more variant includes combos.'],
            'b', ['b1'],
        ])

    def test_shares_the_limit_among_parents_before_their_models(self):
        nested = [
            (Combo, 'a'), [(CardInCombo, 'a1'), (VariantIncludesCombo, 'av1'), (Variant, 'ax1')],
            (Combo, 'b'), [(CardInCombo, 'b1')],
            (Combo, 'c'), [(CardInCombo, 'c1')],
        ]
        self.assertEqual(limit_nested_list(nested, 6), [
            'a', ['a1', '…and 1 more variant includes combo.', '…and 1 more variant.'],
            'b', ['b1'],
            'c', ['c1'],
        ])

    def test_groups_the_objects_of_a_model_even_when_collected_apart(self):
        nested = [(Combo, 'a'), [(CardInCombo, 'a1'), (VariantIncludesCombo, 'av1'), (CardInCombo, 'a2'), (VariantIncludesCombo, 'av2')]]
        self.assertEqual(limit_nested_list(nested, 3), ['a', ['a1', '…and 1 more card in combo.', 'av1', '…and 1 more variant includes combo.']])

    def test_shows_no_deeper_level_once_a_level_does_not_fit(self):
        nested = [(Combo, 'a'), [(CardInCombo, 'a1'), [(Variant, 'x1'), (Variant, 'x2')], (CardInCombo, 'a2'), (CardInCombo, 'a3')]]
        self.assertEqual(limit_nested_list(nested, 3), ['a', ['a1', ['…and 2 more variants.'], 'a2', '…and 1 more card in combo.']])

    def test_spends_what_is_left_on_the_next_level(self):
        nested = [(Combo, 'a'), [(CardInCombo, 'a1'), [(Variant, 'x1'), (Variant, 'x2'), (Variant, 'x3')], (CardInCombo, 'a2')]]
        self.assertEqual(limit_nested_list(nested, 5), ['a', ['a1', ['x1', 'x2', '…and 1 more variant.'], 'a2']])

    def test_leaves_a_tree_within_the_limit_whole(self):
        nested = [(Combo, 'a'), [(CardInCombo, 'a1'), [(Variant, 'x1')], (VariantIncludesCombo, 'av1')], (Combo, 'b')]
        expected = ['a', ['a1', ['x1'], 'av1'], 'b']
        self.assertEqual(limit_nested_list(nested, 5), expected)
        self.assertEqual(limit_nested_list(nested, None), expected)


class FormfieldNameOverridesTests(SimpleTestCase):
    class Inline(CardUsedInVariantSuggestionAdminInline):
        formfield_overrides = {CharField: {'widget': Textarea}}

    def widget(self, field_name: str, **kwargs):
        inline = self.Inline(VariantSuggestion, admin.site)
        field = CardUsedInVariantSuggestion._meta.get_field(field_name)
        return inline.formfield_for_dbfield(field, RequestFactory().get('/'), **kwargs).widget  # type: ignore[union-attr]

    def test_a_name_override_wins_over_the_override_of_its_class(self):
        self.assertIsInstance(self.widget('card'), AutocompleteTextInput)
        self.assertIsInstance(self.widget('battlefield_card_state'), Textarea)

    def test_a_widget_the_form_names_wins_over_the_name_override(self):
        self.assertIs(type(self.widget('card', widget=TextInput)), TextInput)

    def test_a_name_that_is_no_field_fails_the_checks(self):
        class Misspelt(CardUsedInVariantSuggestionAdminInline):
            formfield_name_overrides = {'crad': {'widget': TextInput}}
        errors = Misspelt(VariantSuggestion, admin.site).check()
        self.assertEqual([error.id for error in errors], ['spellbook.E002'])
        self.assertEqual([error.id for error in CardUsedInVariantSuggestionAdminInline(VariantSuggestion, admin.site).check()], [])


class RecipePreviewTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def preview(self, model_name: str, pk) -> list[dict]:
        response = self.client.get(reverse('admin:autocomplete'), query_params={'app_label': 'spellbook', 'model_name': model_name, 'pk': pk})  # type: ignore
        self.assertEqual(response.status_code, 200)
        return response.json()['results']

    def test_a_combo_is_previewed_by_its_key_with_what_it_needs_and_produces(self):
        combo = Combo.objects.filter(uses__isnull=False, needs__isnull=False).distinct().first()
        assert combo is not None
        [result] = self.preview('combo', combo.pk)
        self.assertEqual(result['id'], str(combo.pk))
        self.assertEqual(result['text'], str(combo))
        self.assertEqual(result['status'], combo.get_status_display())
        rows = list(combo.cardincombo_set.order_by('order', 'pk'))
        self.assertEqual([(card['text'], card['quantity'], card['image_uri_front_normal']) for card in result['cards']], [(row.card.name, row.quantity, row.card.image_uri_front_normal) for row in rows])
        self.assertEqual([template['text'] for template in result['templates']], [row.template.name for row in combo.templateincombo_set.order_by('order', 'pk')])
        self.assertEqual([feature['text'] for feature in result['needs']], [row.feature.name for row in combo.featureneededincombo_set.order_by('order', 'pk')])
        self.assertEqual([feature['text'] for feature in result['produces']], [row.feature.name for row in combo.featureproducedincombo_set.order_by('pk')])

    def test_a_variant_is_previewed_by_its_key_with_what_it_uses_and_produces(self):
        self.generate_variants()
        variant = Variant.objects.filter(requires__isnull=False).first()
        assert variant is not None
        [result] = self.preview('variant', variant.pk)
        self.assertEqual(result['id'], variant.pk)
        self.assertEqual(result['status'], variant.get_status_display())
        self.assertEqual([(card['text'], card['quantity']) for card in result['cards']], [(row.card.name, row.quantity) for row in variant.cardinvariant_set.order_by('order', 'pk')])
        self.assertEqual([template['text'] for template in result['templates']], [row.template.name for row in variant.templateinvariant_set.order_by('order', 'pk')])
        self.assertEqual(result['needs'], [])
        self.assertEqual([(feature['text'], feature['quantity']) for feature in result['produces']], [(row.feature.name, row.quantity) for row in variant.featureproducedbyvariant_set.order_by('pk')])

    def test_a_card_is_previewed_with_the_face_used(self):
        self.generate_variants()
        for model_name, row in (('combo', CardInCombo.objects.earliest('pk')), ('variant', CardInVariant.objects.earliest('pk'))):
            for used_face in (None, 2):
                with self.subTest(model_name=model_name, used_face=used_face):
                    type(row).objects.filter(pk=row.pk).update(used_face=used_face)
                    [result] = self.preview(model_name, getattr(row, f'{model_name}_id'))
                    self.assertEqual([card['used_face'] for card in result['cards'] if card['text'] == row.card.name], [used_face])

    def test_a_key_naming_nothing_previews_nothing(self):
        for model_name, pk in (('combo', 'not a number'), ('combo', '999999'), ('variant', 'no-such-variant')):
            with self.subTest(model_name=model_name, pk=pk):
                self.assertEqual(self.preview(model_name, pk), [])

    def test_links_to_combos_and_variants_get_previews_wherever_they_are_listed(self):
        links = '{"combo": "%s", "variant": "%s"}' % (reverse('admin:spellbook_combo_change', args=['__pk__']), reverse('admin:spellbook_variant_change', args=['__pk__']))
        pages = [
            reverse('admin:spellbook_combo_changelist'),
            reverse('admin:spellbook_variant_changelist'),
            reverse('admin:spellbook_featureattribute_add'),
            reverse('admin:spellbook_variantupdatesuggestion_add'),
            reverse('admin:spellbook_combo_change', args=[self.b1_id]),
        ]
        for page in pages:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertContains(response, f"data-preview-links='{links}'", count=1)
        response = self.client.get(reverse('admin:spellbook_variantupdatesuggestion_add'))
        self.assertContains(response, "select2Preview('variant')")
