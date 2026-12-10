from django.test import SimpleTestCase
from spellbook.admin.utils import limit_nested_list
from spellbook.models import CardInCombo, Combo, Variant, VariantIncludesCombo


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
