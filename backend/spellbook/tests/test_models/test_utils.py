from unittest import TestCase
from spellbook.models.utils import merge_color_identities, auto_fix_missing_braces_to_oracle_symbols, merge_mana_costs, \
    upper_oracle_symbols, sanitize_mana, sanitize_scryfall_query, auto_fix_missing_slashes_in_hybrid_mana, join_with_conjunction, produced_mana_kinds


class TestAutoFixMissingBracesToOracleSymbols(TestCase):
    def test_empty_string(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(''), '')

    def test_no_oracle_symbols(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'? *'), r'? *')

    def test_one_oracle_symbol(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'W'), r'{W}')
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'w'), r'{w}')

    def test_one_oracle_symbol_with_curly_brackets(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'{W}'), r'{W}')
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'{w}'), r'{w}')

    def test_multiple_oracle_symbols(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'WUBRG'), r'{W}{U}{B}{R}{G}')
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'wubrg'), r'{w}{u}{b}{r}{g}')

    def test_multiple_oracle_symbols_with_curly_brackets(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'{W}{U}{B}{R}{G}'), r'{W}{U}{B}{R}{G}')

    def test_hybrid_manas(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'2/W'), r'{2/W}')

    def test_hybrid_manas_with_curly_brackets(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'{2/W}'), r'{2/W}')

    def test_hybrid_mana_with_multiple_symbols(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'2/W/PU12BR/PG'), r'{2/W/P}{U}{12}{B}{R/P}{G}')

    def test_hybrid_mana_with_multiple_symbols_with_curly_brackets(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'11}2/W/PU{12}{B}{1}2R/P{G}'), r'11}2/W/PU{12}{B}{1}2R/P{G}')

    def test_with_following_text(self):
        self.assertEqual(auto_fix_missing_braces_to_oracle_symbols(r'WUBRG mana'), r'WUBRG mana')


class TestAutoFixMissingSlashesInHybridMana(TestCase):
    def test_empty_string(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(''), '')

    def test_no_oracle_symbols(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'? *'), r'? *')

    def test_one_oracle_symbol(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{WP}'), r'{W/P}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{wp}'), r'{w/p}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{CW}'), r'{C/W}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{cw}'), r'{c/w}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{CP}'), r'{C/P}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{cp}'), r'{c/p}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{RB}'), r'{R/B}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{rb}'), r'{r/b}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{2G}'), r'{2/G}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{2g}'), r'{2/g}')

    def test_multiple_oracle_symbols(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{WP}{RB}{2G}'), r'{W/P}{R/B}{2/G}')
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{wp}{rb}{2g}'), r'{w/p}{r/b}{2/g}')

    def test_mixed_case_oracle_symbols(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{Wp}{R/b}{2g}'), r'{W/p}{R/b}{2/g}')

    def test_with_following_text(self):
        self.assertEqual(auto_fix_missing_slashes_in_hybrid_mana(r'{WP}{RB}{2G} mana'), r'{W/P}{R/B}{2/G} mana')


class TestUpperOracleSymbols(TestCase):
    def test_empty_string(self):
        self.assertEqual(upper_oracle_symbols(''), '')

    def test_no_oracle_symbols(self):
        self.assertEqual(upper_oracle_symbols(r'aaa eee oo u ? *'), r'aaa eee oo u ? *')

    def test_one_oracle_symbol(self):
        self.assertEqual(upper_oracle_symbols(r'{w}'), r'{W}')

    def test_multiple_oracle_symbols(self):
        self.assertEqual(upper_oracle_symbols(r'{w}{u}{b}{r}{g}'), r'{W}{U}{B}{R}{G}')

    def test_mixed_case_oracle_symbols(self):
        self.assertEqual(upper_oracle_symbols(r'{W}{u}{b}{R}{g}'), r'{W}{U}{B}{R}{G}')

    def test_hybrid_mana(self):
        self.assertEqual(upper_oracle_symbols(r'{2/w}'), r'{2/W}')

    def test_free_text(self):
        self.assertEqual(upper_oracle_symbols(r'ahm {w} yes u {2/w} r bg {2} {b/p} b/p'), r'ahm {W} yes u {2/W} r bg {2} {B/P} b/p')


class TestSanitizeMana(TestCase):
    def test_empty_string(self):
        self.assertEqual(sanitize_mana(''), '')

    def test_no_mana(self):
        self.assertEqual(sanitize_mana('aaa eee oo ? *'), 'aaa eee oo ? *')

    def test_one_mana(self):
        self.assertEqual(sanitize_mana('{w}'), '{W}')
        self.assertEqual(sanitize_mana('w'), '{W}')
        self.assertEqual(sanitize_mana('c'), '{C}')

    def test_multiple_mana(self):
        self.assertEqual(sanitize_mana('{w}{u}{b}{r}{g}{b/p}'), '{W}{U}{B}{R}{G}{B/P}')
        self.assertEqual(sanitize_mana('wubrgb/p'), '{W}{U}{B}{R}{G}{B/P}')

    def test_add_braces(self):
        self.assertEqual(sanitize_mana('W'), '{W}')
        self.assertEqual(sanitize_mana('WU'), '{W}{U}')
        self.assertEqual(sanitize_mana('w'), '{W}')
        self.assertEqual(sanitize_mana('wu'), '{W}{U}')

    def test_fix_phyrexian(self):
        self.assertEqual(sanitize_mana('WP'), '{W}{P}')
        self.assertEqual(sanitize_mana('W/P'), '{W/P}')
        self.assertEqual(sanitize_mana('{WP}'), '{W/P}')
        self.assertEqual(sanitize_mana('{wp}'), '{W/P}')
        self.assertEqual(sanitize_mana('{WC}'), '{C/W}')
        self.assertEqual(sanitize_mana('{W2}'), '{2/W}')

    def test_fix_hybrid(self):
        self.assertEqual(sanitize_mana('2/W'), '{2/W}')
        self.assertEqual(sanitize_mana('2/W/PU12BR/PG'), '{2/W/P}{U}{12}{B}{R/P}{G}')
        self.assertEqual(sanitize_mana('{W/G}'), '{G/W}')
        self.assertEqual(sanitize_mana('{W/G}{U}'), '{G/W}{U}')
        self.assertEqual(sanitize_mana('{R/B}'), '{B/R}')
        self.assertEqual(sanitize_mana('W/G'), '{G/W}')
        self.assertEqual(sanitize_mana('W/GU'), '{G/W}{U}')
        self.assertEqual(sanitize_mana('{W/2}'), '{2/W}')
        self.assertEqual(sanitize_mana('W/2'), '{2/W}')
        self.assertEqual(sanitize_mana('P/R'), '{R/P}')


class TestSanitizeScryfallQuery(TestCase):
    def test_empty_string(self):
        self.assertEqual(sanitize_scryfall_query(''), '')

    def test_no_parameters(self):
        self.assertEqual(sanitize_scryfall_query('aaa eee oo ? *'), 'aaa eee oo ? *')

    def test_mana_parameters(self):
        self.assertEqual(sanitize_scryfall_query('mana={w}'), 'mana={W}')
        self.assertEqual(sanitize_scryfall_query('tou:5   mana={w}   pow:2'), 'tou:5   mana={W}   pow:2')
        self.assertEqual(sanitize_scryfall_query('mana=w'), 'mana={W}')
        self.assertEqual(sanitize_scryfall_query('mana=c'), 'mana={C}')
        self.assertEqual(sanitize_scryfall_query('mana={w}{u}{b}{r}{g}{b/p}'), 'mana={W}{U}{B}{R}{G}{B/P}')
        self.assertEqual(sanitize_scryfall_query('mana=wubrgb/p'), 'mana={W}{U}{B}{R}{G}{B/P}')
        self.assertEqual(sanitize_scryfall_query('mana=WU'), 'mana={W}{U}')
        self.assertEqual(sanitize_scryfall_query('mana=wu'), 'mana={W}{U}')
        self.assertEqual(sanitize_scryfall_query('mana={WP}'), 'mana={W/P}')
        self.assertEqual(sanitize_scryfall_query('mana={wp}'), 'mana={W/P}')
        self.assertEqual(sanitize_scryfall_query('mana=WP'), 'mana={W}{P}')
        self.assertEqual(sanitize_scryfall_query('mana=W/P'), 'mana={W/P}')
        self.assertEqual(sanitize_scryfall_query('a mana={WP}'), 'a mana={W/P}')
        self.assertEqual(sanitize_scryfall_query('mana={WP} b'), 'mana={W/P} b')
        self.assertEqual(sanitize_scryfall_query('mana={WP} b mana={WP}'), 'mana={W/P} b mana={W/P}')
        self.assertEqual(sanitize_scryfall_query('mana={WP} b mana={WP} c'), 'mana={W/P} b mana={W/P} c')
        self.assertEqual(sanitize_scryfall_query('-mana:{w} -mana:{u} -mana:{b} -mana:{r} -mana:{g} -mana:{b/p}'), '-mana:{W} -mana:{U} -mana:{B} -mana:{R} -mana:{G} -mana:{B/P}')

    def test_removal_of_format(self):
        self.assertEqual(sanitize_scryfall_query('format:standard'), '')
        self.assertEqual(sanitize_scryfall_query('format:modern'), '')
        self.assertEqual(sanitize_scryfall_query('tou>5 format:edh format:commander'), 'tou>5')
        self.assertEqual(sanitize_scryfall_query('legal:standard f:modern'), '')
        self.assertEqual(sanitize_scryfall_query('-legal:edh tou=3 format:commander'), 'tou=3')
        self.assertEqual(sanitize_scryfall_query('pow:2   format:standard      tou:5'), 'pow:2      tou:5')
        self.assertEqual(sanitize_scryfall_query('f:brawl   format:standard      tou:5'), 'tou:5')
        self.assertEqual(sanitize_scryfall_query('pow:2   format:standard      f:edh'), 'pow:2')
        self.assertEqual(sanitize_scryfall_query('format:vintage   format:standard      legal:brawl'), '')

    def test_combined_transform(self):
        self.assertEqual(sanitize_scryfall_query('mana={WP} b mana={WP} c format:modern'), 'mana={W/P} b mana={W/P} c')
        self.assertEqual(sanitize_scryfall_query('mana={WP} b mana={WP} c format:modern f:edh'), 'mana={W/P} b mana={W/P} c')


class TestJoinWithConjunction(TestCase):
    def test_empty(self):
        self.assertEqual(join_with_conjunction([]), '')

    def test_one(self):
        self.assertEqual(join_with_conjunction(['a']), 'a')

    def test_two(self):
        self.assertEqual(join_with_conjunction(['a', 'b']), 'a and b')

    def test_three(self):
        self.assertEqual(join_with_conjunction(['a', 'b', 'c']), 'a, b and c')

    def test_four(self):
        self.assertEqual(join_with_conjunction(['a', 'b', 'c', 'd']), 'a, b, c and d')

    def test_custom_conjunction(self):
        self.assertEqual(join_with_conjunction(['a', 'b'], conjunction='plus'), 'a plus b')
        self.assertEqual(join_with_conjunction(['a', 'b', 'c'], conjunction='plus'), 'a, b plus c')

    def test_empty_strings_are_filtered_out(self):
        self.assertEqual(join_with_conjunction(['', '']), '')
        self.assertEqual(join_with_conjunction(['a', '']), 'a')
        self.assertEqual(join_with_conjunction(['', 'a', '']), 'a')
        self.assertEqual(join_with_conjunction(['a', '', 'b']), 'a and b')
        self.assertEqual(join_with_conjunction(['a', '', 'b', '', 'c']), 'a, b and c')

    def test_accepts_generator(self):
        self.assertEqual(join_with_conjunction(s for s in ['a', 'b', 'c']), 'a, b and c')


class TestMergeManaCosts(TestCase):
    def test_empty(self):
        self.assertEqual(merge_mana_costs([]), '')

    def test_no_mana(self):
        self.assertEqual(merge_mana_costs(['aaa eee oo ? *', 'bbb rrr yy ? *', 'asd']), 'aaa eee oo ? *, bbb rrr yy ? *, asd')

    def test_one_mana(self):
        self.assertEqual(merge_mana_costs(['{w}']), '{W}')
        self.assertEqual(merge_mana_costs(['{13}']), '{13}')
        self.assertEqual(merge_mana_costs(['{U/P}']), '{U/P}')

    def test_multiple_mana(self):
        self.assertEqual(merge_mana_costs(['{w}{u}{b}{r}{g}{b/p}']), '{W}{U}{B}{B/P}{R}{G}')
        self.assertEqual(merge_mana_costs(['{C}{S}{10}']), '{10}{C}{S}')

    def test_zero_mana(self):
        self.assertEqual(merge_mana_costs(['{0}']), '')
        self.assertEqual(merge_mana_costs(['{0}', '{0}']), '')
        self.assertEqual(merge_mana_costs(['{0}', '{W}']), '{W}')
        self.assertEqual(merge_mana_costs(['{0}', '{2}']), '{2}')
        self.assertEqual(merge_mana_costs(['{0}', '{2}', '{W}']), '{2}{W}')
        self.assertEqual(merge_mana_costs(['{0}', '{1}', '{1}']), '{2}')

    def test_multiple_costs(self):
        self.assertEqual(merge_mana_costs(['{w}', '{u}', '{b}', '{r}', '{g}', '{b/p}']), '{W}{U}{B}{B/P}{R}{G}')
        self.assertEqual(merge_mana_costs(['{b}{r}', '{w}{u}', '{b/p}{g}']), '{W}{U}{B}{B/P}{R}{G}')
        self.assertEqual(merge_mana_costs(['{u}', '{r}{g}', '{C}', '{6}']), '{6}{C}{G}{U}{R}')

    def test_multiple_costs_with_repetitions(self):
        self.assertEqual(merge_mana_costs(['{1}', '{w}{u}', '{u}{b}', '{b}{r}', '{r}{g}', '{g}{w}', '{C}', '{C}', '{1}']), '{2}{C}{C}{W}{W}{U}{U}{B}{B}{R}{R}{G}{G}')

    def test_extreme_example(self):
        self.assertEqual(merge_mana_costs([
            '{R/P}',
            '{X}',
            '{C/U}',
            '{2/B}',
            '{W}',
            '{W/U}',
            '{B}',
            '{B/R/P}',
            '{2/R}',
            '{G}',
            '{C}',
            '{C}',
            '{G/W/P}',
            '{S}',
            '{2}',
            '{1}',
            '{1}',
            '{Y}',
            '{R/W}',
        ]), '{X}{Y}{4}{2/B}{2/R}{C}{C}{C/U}{B}{B/R/P}{R/P}{R/W}{G}{G/W/P}{W}{W/U}{S}')

    def test_multiple_costs_with_non_mana(self):
        self.assertEqual(merge_mana_costs(['{w}', 'aaa eee oo ? *', '{u}', 'bbb rrr yy ? *', '{b}', '{r/p}', '{b}', '{g/p}']), '{W}{U}{B}{B}{R/P}{G/P}, aaa eee oo ? *, bbb rrr yy ? *')

    def test_plus_syntax(self):
        self.assertEqual(merge_mana_costs(['{1} each turn', '{w}']), '{W} plus {1} each turn')
        self.assertEqual(merge_mana_costs(['{1} and three mana of any color', '{w}']), '{W} plus {1} and three mana of any color')

    def test_and_syntax(self):
        self.assertEqual(merge_mana_costs(['{1} each turn', '{w} plus {u}']), '{1} each turn and {W} plus {U}')
        self.assertEqual(merge_mana_costs(['{1} plus {2} each turn', '{P}']), '{P} and {1} plus {2} each turn')

    def test_comma_syntax(self):
        self.assertEqual(merge_mana_costs(['{1} plus {2} each turn and each upkeep', '{P}']), '{P}, {1} plus {2} each turn and each upkeep')

    def test_trailing_characters(self):
        self.assertEqual(merge_mana_costs(['{1} each turn.', '{w}']), '{W} plus {1} each turn')
        self.assertEqual(merge_mana_costs([' {1} each turn. ', '{w} ']), '{W} plus {1} each turn')
        self.assertEqual(merge_mana_costs(['{1} each turn . ', '{w}.']), '{W} plus {1} each turn')

    def test_costs_followed_by_the_same_text_are_summed(self):
        self.assertEqual(merge_mana_costs(['{2}{R} each turn', '{1}{R}{W} each turn', '{1} each turn']), '{4}{R}{R}{W} each turn')
        self.assertEqual(merge_mana_costs(['{2}{U} each turn', '{R}', '{1} each turn']), '{R} plus {3}{U} each turn')

    def test_the_text_after_a_cost_is_compared_ignoring_case_spacing_and_a_final_period(self):
        self.assertEqual(merge_mana_costs(['{1} Each  turn', '{U} each turn.']), '{1}{U} Each turn')

    def test_texts_keep_the_order_they_first_appear_in(self):
        self.assertEqual(merge_mana_costs(['{1} at most', '{2} each turn', '{U} at most']), '{1}{U} at most plus {2} each turn')

    def test_a_text_keeps_the_spacing_after_its_cost(self):
        self.assertEqual(merge_mana_costs(['{10}{U}, reduced by delve', '{W}']), '{W} plus {10}{U}, reduced by delve')
        self.assertEqual(merge_mana_costs(['each turn', '{1} each turn']), '{1} each turn')

    def test_a_zero_cost_adds_nothing(self):
        self.assertEqual(merge_mana_costs(['{0}', '{1} each turn']), '{1} each turn')
        self.assertEqual(merge_mana_costs(['{0} each turn', '{1} each turn']), '{1} each turn')

    def test_a_text_whose_costs_sum_to_nothing_keeps_its_zero(self):
        self.assertEqual(merge_mana_costs(['{0} each turn', '{0} each turn']), '{0} each turn')

    def test_the_same_text_without_a_cost_is_written_once(self):
        self.assertEqual(merge_mana_costs(['commander tax', '{W}', 'Commander tax.']), '{W} plus commander tax')


class TestMergeIdentities(TestCase):
    def test_merge_color_identities(self):
        self.assertEqual(merge_color_identities(['', '']), 'C')
        for c in 'CWUBRG':
            self.assertEqual(merge_color_identities([c, '']), c)
            self.assertEqual(merge_color_identities(['', c]), c)
            self.assertEqual(merge_color_identities([c, c]), c)
        self.assertSetEqual(set(merge_color_identities(['W', 'U'])), set('WU'))
        self.assertSetEqual(set(merge_color_identities(['W', 'U', 'B'])), set('WUB'))
        self.assertSetEqual(set(merge_color_identities(['W', 'U', 'B', 'R'])), set('WUBR'))
        self.assertSetEqual(set(merge_color_identities(['W', 'U', 'B', 'R', 'G'])), set('WUBRG'))
        self.assertSetEqual(set(merge_color_identities(sorted(['W', 'U', 'B', 'R', 'G']))), set('WUBRG'))
        self.assertSetEqual(set(merge_color_identities(['W', 'U', 'B', 'R', 'G', 'W'])), set('WUBRG'))


class TestProducedManaKinds(TestCase):
    def test_colors_come_in_canonical_order_and_colorless_last(self):
        self.assertEqual(produced_mana_kinds([]), '')
        self.assertEqual(produced_mana_kinds(['C']), 'C')
        self.assertEqual(produced_mana_kinds(['G', 'C']), 'GC')
        self.assertEqual(produced_mana_kinds(['W', 'R']), 'RW')
        self.assertEqual(produced_mana_kinds(['B', 'C', 'G', 'R', 'U', 'W']), 'WUBRGC')

    def test_a_symbol_that_is_no_kind_of_mana_is_left_out(self):
        self.assertEqual(produced_mana_kinds(['T', 'G']), 'G')
        self.assertSetEqual(set(merge_color_identities(['WU', 'BR', 'G', 'WG'])), set('WUBRG'))
        self.assertSetEqual(set(merge_color_identities(['S'])), set('C'))
        self.assertSetEqual(set(merge_color_identities(['S', 'R'])), set('R'))
        self.assertSetEqual(set(merge_color_identities(['r', 'g'])), set('RG'))
        self.assertSetEqual(set(merge_color_identities(['g', 'r'])), set('RG'))
