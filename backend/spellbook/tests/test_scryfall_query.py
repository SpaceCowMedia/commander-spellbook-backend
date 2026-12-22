from django.core.exceptions import ValidationError
from spellbook.models import Card, OracleTag, OracleTagName, CardOracleTag, oracle_tag_key
from spellbook.transformers.query_parsing import MAX_QUERY_PARAMETERS
from spellbook.transformers.scryfall_query_transformer import scryfall_query_parser
from .testing import SpellbookTestCaseWithSeeding, curated_card


def matching(query: str) -> set[str]:
    '''The cards of this module's own fixture that the query names, so that the seeded ones stay out of it.'''
    return set(
        Card.objects
        .filter(scryfall_query_parser(query), name__startswith='Test ')
        .values_list('name', flat=True)
    )


class ScryfallQueryTests(SpellbookTestCaseWithSeeding):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.bear = curated_card(name='Test Bear', type_line='Creature — Bear', oracle_text='Test Bear is big.', mana_cost='{1}{G}', mana_value=2, power='2', toughness='2', power_value=2, toughness_value=2, color='G', identity='G', layout='normal', keywords=['Trample'], produced_mana='')
        cls.dork = curated_card(name='Test Dork', type_line='Creature — Elf', oracle_text='{T}: Add {G}.', mana_cost='{G}', mana_value=1, power='1', toughness='1', power_value=1, toughness_value=1, color='G', identity='G', layout='normal', produced_mana='G')
        cls.land = curated_card(name='Test Land', type_line='Land', oracle_text='{T}: Add {U}.', mana_cost='', mana_value=0, color='C', identity='U', layout='normal', produced_mana='U')
        # the only card here whose power and toughness differ, which is what comparing the two turns on
        cls.ogre = curated_card(name='Test Ogre', type_line='Creature — Ogre', oracle_text='Test Ogre attacks each combat if able.', mana_cost='{2}{R}', mana_value=3, power='4', toughness='1', power_value=4, toughness_value=1, color='R', identity='R', layout='normal', produced_mana='')
        cls.goyf = curated_card(name='Test Goyf', type_line='Creature — Lhurgoyf', oracle_text='Star power.', mana_cost='{1}{G}', mana_value=2, power='*', toughness='1+*', color='G', identity='G', layout='normal')
        # the only card here whose text runs to a second line, which is what a regular expression anchors to
        cls.rock = curated_card(name='Test Rock', type_line='Artifact', oracle_text='Test Rock enters tapped.\n{T}: Add {C}.', mana_cost='{2}', mana_value=2, color='C', identity='C', layout='normal', produced_mana='C')

    def test_a_type_and_a_number_narrow_each_other(self):
        self.assertEqual(matching('t:creature mv<=1'), {'Test Dork'})

    def test_juxtaposition_and_the_and_keyword_mean_the_same(self):
        self.assertEqual(matching('t:creature mv=2'), matching('t:creature and mv=2'))

    def test_or_widens(self):
        self.assertEqual(matching('t:land or t:bear'), {'Test Land', 'Test Bear'})

    def test_de_morgan_holds_over_a_group(self):
        self.assertEqual(matching('-(t:land or t:bear)'), matching('-t:land -t:bear'))

    def test_negation_of_a_conjunction_is_the_disjunction_of_the_negations(self):
        self.assertEqual(matching('-(t:creature mv=2)'), matching('-t:creature or -mv=2'))

    def test_a_group_binds_tighter_than_juxtaposition(self):
        self.assertEqual(matching('(t:land or t:elf) t:creature'), {'Test Dork'})
        self.assertNotEqual(matching('(t:land or t:elf) t:creature'), matching('t:land or t:elf t:creature'))

    def test_three_levels_of_nesting(self):
        self.assertEqual(
            matching('(t:creature (mv=1 or (mv=2 -t:lhurgoyf))) -o:"star power"'),
            {'Test Dork', 'Test Bear'},
        )

    def test_a_characteristic_that_is_not_a_number_matches_nothing_numeric(self):
        self.assertEqual(matching('pow>=0 t:lhurgoyf'), set())
        self.assertEqual(matching('pow!=0 t:lhurgoyf'), set())
        self.assertEqual(matching('t:lhurgoyf'), {'Test Goyf'})

    def test_a_characteristic_compares_to_another_characteristic(self):
        self.assertEqual(matching('pow>tou'), {'Test Ogre'})
        self.assertEqual(matching('pow=tou'), {'Test Bear', 'Test Dork'})
        self.assertEqual(matching('pow<tou'), set())
        self.assertEqual(matching('mv>=pow'), {'Test Bear', 'Test Dork'})

    def test_comparing_two_characteristics_needs_a_number_on_both_sides(self):
        # the Lhurgoyf prints * and 1+*, so neither side of the comparison is a number
        self.assertEqual(matching('pow=tou t:lhurgoyf'), set())
        self.assertEqual(matching('pow!=tou t:lhurgoyf'), set())

    def test_total_power_and_toughness_adds_the_two(self):
        self.assertEqual(matching('pt=4'), {'Test Bear'})
        self.assertEqual(matching('powtou<=2'), {'Test Dork'})
        self.assertEqual(matching('pt>mv'), {'Test Bear', 'Test Dork', 'Test Ogre'})

    def test_an_exact_name_matches_the_whole_name(self):
        self.assertEqual(matching('!"Test Bear"'), {'Test Bear'})
        self.assertEqual(matching('!"Test"'), set())

    def test_mana_cost_containment_equality_and_subset(self):
        self.assertEqual(matching('mana:{G}'), {'Test Bear', 'Test Dork', 'Test Goyf'})
        self.assertEqual(matching('mana={G}'), {'Test Dork'})
        self.assertEqual(matching('mana={1}{G}'), {'Test Bear', 'Test Goyf'})
        # a card printing no cost at all is below every cost, which is how -m<{0} keeps lands out
        self.assertEqual(matching('m<{0}'), {'Test Land'})
        self.assertEqual(matching('t:land -m<{0}'), set())

    def test_produces_reads_the_mana_the_card_makes(self):
        self.assertEqual(matching('produces:G'), {'Test Dork'})
        self.assertEqual(matching('produces:U'), {'Test Land'})

    def test_produces_counts_colorless_as_a_kind_of_mana(self):
        self.assertEqual(matching('produces:C'), {'Test Rock'})
        self.assertEqual(matching('produces=c'), {'Test Rock'})
        self.assertEqual(matching('produces<=gc'), {'Test Dork', 'Test Rock'})

    def test_produces_compares_kinds_of_mana_as_sets(self):
        curated_card(name='Test Signet', type_line='Artifact', oracle_text='Test Signet makes two.', mana_cost='{2}', mana_value=2, color='C', identity='WU', layout='normal', produced_mana='WU')
        self.assertEqual(matching('produces:wu'), {'Test Signet'})
        self.assertEqual(matching('produces:azorius'), {'Test Signet'})
        self.assertEqual(matching('produces>u'), {'Test Signet'})
        self.assertEqual(matching('produces<wu'), {'Test Land'})
        # a card making no mana is within no set of kinds, but still differs from every one
        self.assertEqual(matching('produces<=wu'), {'Test Land', 'Test Signet'})
        self.assertEqual(matching('produces!=u'), {'Test Bear', 'Test Dork', 'Test Ogre', 'Test Goyf', 'Test Rock', 'Test Signet'})

    def test_produces_compares_how_many_kinds_of_mana(self):
        curated_card(name='Test Signet', type_line='Artifact', oracle_text='Test Signet makes two.', mana_cost='{2}', mana_value=2, color='C', identity='WU', layout='normal', produced_mana='WU')
        makes_none = {'Test Bear', 'Test Ogre', 'Test Goyf'}
        makes_one = {'Test Dork', 'Test Land', 'Test Rock'}
        self.assertEqual(matching('produces=0'), makes_none)
        self.assertEqual(matching('produces:1'), makes_one)
        self.assertEqual(matching('produces>=2'), {'Test Signet'})
        self.assertEqual(matching('produces:m'), {'Test Signet'})
        self.assertEqual(matching('produces<m'), makes_one)
        self.assertEqual(matching('produces<=m'), makes_one | {'Test Signet'})
        self.assertEqual(matching('produces:any'), makes_one | {'Test Signet'})
        self.assertEqual(matching('produces<=any'), makes_none | makes_one)
        # what Scryfall answers, though the operators ask for the opposite
        self.assertEqual(matching('produces!=0'), makes_none)
        self.assertEqual(matching('produces<0'), makes_none)

    def test_produces_refuses_a_value_naming_no_mana(self):
        for query in ('produces:mono', 'produces:wm', 'produces=7', 'produces:xyz'):
            with self.subTest(query), self.assertRaises(ValidationError):
                scryfall_query_parser(query)

    def test_colors_compare_as_sets(self):
        self.assertEqual(matching('c:G t:creature'), {'Test Bear', 'Test Dork', 'Test Goyf'})
        self.assertEqual(matching('c=0 t:land'), {'Test Land'})

    def test_a_colon_asks_colors_to_include_the_named_ones_but_an_identity_to_fit_within_them(self):
        self.assertEqual(matching('c:g'), {'Test Bear', 'Test Dork', 'Test Goyf'})
        self.assertEqual(matching('id:g'), {'Test Bear', 'Test Dork', 'Test Goyf', 'Test Rock'})
        self.assertEqual(matching('id:ug'), {'Test Bear', 'Test Dork', 'Test Goyf', 'Test Land', 'Test Rock'})
        self.assertEqual(matching('id>=g'), {'Test Bear', 'Test Dork', 'Test Goyf'})

    def test_colorless_names_no_color_at_all(self):
        self.assertEqual(matching('c:c'), {'Test Land', 'Test Rock'})
        self.assertEqual(matching('c:colorless'), {'Test Land', 'Test Rock'})
        self.assertEqual(matching('id:c'), {'Test Rock'})
        self.assertEqual(matching('c>c'), {'Test Bear', 'Test Dork', 'Test Ogre', 'Test Goyf'})
        self.assertEqual(matching('c<c'), set())

    def test_a_number_counts_colors_and_a_colon_asks_for_it_exactly(self):
        curated_card(name='Test Charm', type_line='Instant', oracle_text='Choose one.', mana_cost='{G}{U}', mana_value=2, color='GU', identity='GU', layout='normal')
        colored_once = {'Test Bear', 'Test Dork', 'Test Ogre', 'Test Goyf'}
        colorless = {'Test Land', 'Test Rock'}
        self.assertEqual(matching('c:1'), colored_once)
        self.assertEqual(matching('id:1'), colored_once | {'Test Land'})
        self.assertEqual(matching('id:2'), {'Test Charm'})
        self.assertEqual(matching('c:m'), {'Test Charm'})
        self.assertEqual(matching('c<m'), colored_once | colorless)
        self.assertEqual(matching('c<=m'), colored_once | colorless | {'Test Charm'})
        self.assertEqual(matching('c:rainbow'), set())
        with self.assertRaises(ValidationError):
            scryfall_query_parser('c:6')

    def test_colors_answer_to_the_names_scryfall_gives_them_and_to_ours(self):
        self.assertEqual(matching('c=colourless t:land'), {'Test Land'})
        self.assertEqual(matching('id<=quandrix'), {'Test Bear', 'Test Dork', 'Test Goyf', 'Test Land', 'Test Rock'})
        self.assertEqual(matching('id<=monogreen'), {'Test Bear', 'Test Dork', 'Test Goyf', 'Test Rock'})
        self.assertEqual(matching('produces:colorless'), {'Test Rock'})
        self.assertEqual(matching('produces<=glint-eye'), {'Test Dork', 'Test Land'})

    def test_a_regex_reads_one_line_of_the_oracle_text(self):
        # the ability is on the second line, so anchoring to the start of the whole text would miss it
        self.assertEqual(matching('o:/^{T}: Add/'), {'Test Rock', 'Test Dork', 'Test Land'})
        self.assertEqual(matching('o:/^Test Rock enters/'), {'Test Rock'})

    def test_a_regex_does_not_run_a_negated_class_past_the_end_of_a_line(self):
        # PostgreSQL stops one there itself, and Python, which is what SQLite runs, has to be told to
        self.assertEqual(matching('o:/^Test Rock[^Z]+tapped/'), {'Test Rock'})
        self.assertEqual(matching('o:/^Test Rock[^Z]+Add/'), set())

    def test_a_tilde_in_a_regex_stands_for_the_name_of_the_card(self):
        self.assertEqual(matching('o:/^~ enters tapped/'), {'Test Rock'})

    def test_a_regex_that_could_take_exponential_time_is_refused(self):
        with self.assertRaises(ValidationError):
            scryfall_query_parser('o:/(a+)+b/')

    def test_an_oracle_tag_resolves_through_every_name_it_answers_to(self):
        tag = OracleTag.objects.create(id='00000000-0000-0000-0000-0000000000aa', slug='creatureland', label='creatureland')
        # the shape Scryfall publishes: a slug and an alias carrying a space, each under the key it reduces to
        for name in ('creatureland', 'man land'):
            OracleTagName.objects.create(tag=tag, name=name, normalized_name=oracle_tag_key(name))
        CardOracleTag.objects.create(card=self.land, tag=tag)
        self.assertEqual(matching('otag:creatureland'), {'Test Land'})
        self.assertEqual(matching('otag:manland'), {'Test Land'})
        self.assertEqual(matching('otag:man-land'), {'Test Land'})
        self.assertEqual(matching('otag:Man-Land'), {'Test Land'})

    def test_a_game_changer_category_names_the_game_changers_in_it(self):
        Card.objects.filter(pk=self.rock.pk).update(game_changer=True, game_changer_categories=['fastmana'])
        Card.objects.filter(pk=self.dork.pk).update(game_changer=True, game_changer_categories=['advantage'])
        self.assertEqual(matching('gc:fastmana'), {'Test Rock'})
        self.assertEqual(matching('gamechanger:advantage'), {'Test Dork'})
        self.assertEqual(matching('gc:fast'), set())
        self.assertEqual(matching('-gc:fastmana is:gamechanger'), {'Test Dork'})

    def test_an_unknown_oracle_tag_names_no_card(self):
        self.assertEqual(matching('otag:no-such-tag'), set())

    def test_reading_a_query_asks_the_database_nothing(self):
        with self.assertNumQueries(0):
            scryfall_query_parser('otag:creatureland otag:man-land t:creature')

    def test_a_query_is_read_whole_unless_its_caller_caps_its_terms(self):
        query = 't:creature ' + ' '.join(f'-!"Test Card {i}"' for i in range(MAX_QUERY_PARAMETERS))
        self.assertEqual(matching(query), {'Test Bear', 'Test Dork', 'Test Ogre', 'Test Goyf'})
        with self.assertRaisesMessage(ValidationError, 'Too many search parameters.'):
            scryfall_query_parser(query, max_terms=MAX_QUERY_PARAMETERS)

    def test_an_unreadable_query_is_rejected(self):
        with self.assertRaises(ValidationError):
            scryfall_query_parser('t:creature (')

    def test_a_null_character_is_rejected_before_it_reaches_the_database(self):
        for query in ('o:"a\x00"', 'o:/a\x00/'):
            with self.subTest(query=query), self.assertRaisesMessage(ValidationError, 'Search query may not contain null characters.'):
                scryfall_query_parser(query)
