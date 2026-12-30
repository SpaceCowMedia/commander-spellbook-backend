import os
from datetime import timedelta
from itertools import chain
from unittest import mock, skipUnless
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Count, F
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from spellbook.models.combo import CardInCombo, FeatureNeededInCombo, FeatureProducedInCombo
from spellbook.models.feature_attribute import FeatureAttribute
from spellbook.tests.testing import SpellbookTestCase, SpellbookTestCaseWithSeeding, card_number, curated_card, save_dictionary
from spellbook.models import Variant, Card, OrderedIngredient, CardInVariant, TemplateInVariant, Template, Combo, Feature, VariantAlias, FeatureOfCard, ZoneLocation, recompute_all_counts
from spellbook.models import VariantGenerationFingerprints, VariantOfCombo, FeatureProducedByVariant, id_from_cards_and_templates_ids
from spellbook.models.references import format_alias_reference, format_feature_reference, format_line_reference
from spellbook.variants.combo_graph import FeatureWithAttributes
from spellbook.variants.multiset import FrozenMultiset
from spellbook.variants.variant_data import Data
from spellbook.variants import variants_generator
from spellbook.variants.variants_generator import get_variants_from_graph
from spellbook.variants.replacements import IngredientPositions, InitialStates, NeededFeatureOverrides, SourcedState, UsedFaces, VariantContext, VariantSources
from spellbook.variants.replacements import get_default_zone_location_for_card, merge_used_faces
from spellbook.variants.variants_generator import generate_variants, subtract_features
from spellbook.variants.generation_tracking import GenerationScope, compute_fingerprints, load_stored_fingerprints, plan_incremental_generation
from spellbook.variants.variants_generator import sync_variant_aliases, restore_variants
from spellbook.variants.variants_generator import VariantDefinition, _restore_variant, _update_variant, _create_variant, _perform_bulk_saves
from multiprocessing_utils import WORKERS_ENV_VAR, parallelism_is_available, resolve_workers


class VariantsGeneratorTests(SpellbookTestCaseWithSeeding):
    def test_get_variants_from_graph(self):
        result = get_variants_from_graph(data=Data())
        self.assertIsInstance(result, dict)
        self.assertEqual(len(result), self.expected_variant_count)
        self.generate_variants()
        self.assertEqual(len(result), Variant.objects.count())
        self.assertEqual(set(result.keys()), set(Variant.objects.values_list('id', flat=True)))
        for variant_definition in result.values():
            card_set = set(variant_definition.card_ids.distinct_elements())
            template_set = set(variant_definition.template_ids.distinct_elements())
            for feature_replacement_list in variant_definition.feature_replacements.values():
                self.assertGreater(len(feature_replacement_list), 0)
                for feature_replacement in feature_replacement_list:
                    self.assertTrue(card_set.issuperset(feature_replacement.card_ids.distinct_elements()))
                    self.assertTrue(template_set.issuperset(feature_replacement.template_ids.distinct_elements()))

    def test_subtract_features(self):
        c = Combo.objects.create(mana_needed='{W}', status=Combo.Status.UTILITY)
        c.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        c.removes.add(self.f1_id)
        c.removes.add(self.f2_id)
        data = Data()
        features = subtract_features(
            data,
            includes={c.id},
            features=FrozenMultiset({self.f1_id: 3, self.f2_id: 2, self.f3_id: 5}),
        )
        self.assertEqual(features, FrozenMultiset({self.f3_id: 5}))
        c.status = Combo.Status.GENERATOR
        c.save()
        c2 = Combo.objects.create(mana_needed='{W}', status=Combo.Status.UTILITY)
        c2.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        c2.removes.add(self.f3_id)
        data = Data()
        features = subtract_features(
            data,
            includes={c.id, c2.id},
            features=FrozenMultiset({self.f1_id: 3, self.f2_id: 2, self.f3_id: 5}),
        )
        self.assertEqual(features, FrozenMultiset())
        f = Feature.objects.get(pk=self.f1_id)
        f.status = Feature.Status.HIDDEN_UTILITY
        f.save()
        data = Data()
        features = subtract_features(
            data,
            includes=set(),
            features=FrozenMultiset({self.f1_id: 3, self.f2_id: 2, self.f3_id: 5}),
        )
        self.assertEqual(features, FrozenMultiset({self.f2_id: 2, self.f3_id: 5}))

    def test_default_zone_location_for_a_card_with_more_faces_follows_the_front_one(self):
        for type_line, location in (
            ('Creature — Giant // Instant — Adventure', ZoneLocation.BATTLEFIELD),
            ('Sorcery // Land', ZoneLocation.HAND),
        ):
            with self.subTest(type_line=type_line):
                self.assertEqual(get_default_zone_location_for_card(Card(type_line=type_line)), location)

    def test_default_zone_location_for_card(self):
        for card in Card.objects.all():
            location = get_default_zone_location_for_card(card)
            self.assertIsInstance(location, str)
            self.assertGreater(len(location), 0)
            if any(ct in card.type_line for ct in ('Instant', 'Sorcery')):
                self.assertEqual(location, ZoneLocation.HAND)
            else:
                self.assertEqual(location, ZoneLocation.BATTLEFIELD)

    def make_bare_context(self, initial_states: InitialStates) -> VariantContext:
        '''A context with nothing to resolve, to render an ingredient against rows given by hand.'''
        return VariantContext(
            data=Data(),
            index={},
            sources=[Combo(id=1), Combo(id=2), Combo(id=3)],
            written_by_default={},
            used_faces=UsedFaces(of_cards={}, of_producers={}),
            initial_states=initial_states,
            overrides=NeededFeatureOverrides(cards={}, templates={}),
        )

    def test_render_ingredient_falls_back_to_the_defaults(self):
        context = self.make_bare_context(InitialStates(cards={}, templates={}))
        civs = (CardInVariant(card=c) for c in Card.objects.all())
        tivs = (TemplateInVariant(template=t) for t in Template.objects.all())
        for sut in chain(civs, tivs):
            context.render_ingredient(sut)
            self.assertEqual(sut.battlefield_card_state, '')
            self.assertEqual(sut.exile_card_state, '')
            self.assertEqual(sut.graveyard_card_state, '')
            self.assertEqual(sut.library_card_state, '')
            if isinstance(sut, CardInVariant):
                self.assertEqual(sut.zone_locations, get_default_zone_location_for_card(sut.card))
                self.assertIsNone(sut.used_face)
            else:
                self.assertEqual(sut.zone_locations, OrderedIngredient._meta.get_field('zone_locations').get_default())  # pyright: ignore[reportAttributeAccessIssue]

    def test_render_ingredient_merges_the_rows_of_every_source(self):
        rows = [
            CardInCombo(zone_locations=ZoneLocation.COMMAND_ZONE + ZoneLocation.BATTLEFIELD, must_be_commander=True, battlefield_card_state='battlefield_card_state'),
            CardInCombo(zone_locations=ZoneLocation.BATTLEFIELD + ZoneLocation.EXILE, battlefield_card_state='battlefield_card_state2', exile_card_state='exile_card_state2'),
            CardInCombo(zone_locations=ZoneLocation.HAND, battlefield_card_state='battlefield_card_state3'),
        ]
        context = self.make_bare_context(InitialStates(
            cards={self.c1_id: [SourcedState(index, row) for index, row in enumerate(rows)]},
            templates={},
        ))
        sut = CardInVariant(card_id=self.c1_id)
        context.render_ingredient(sut)
        # the locations left are the ones the rows agree on, ignoring the row that agrees on none
        self.assertEqual(sut.zone_locations, ZoneLocation.BATTLEFIELD)
        self.assertEqual(sut.battlefield_card_state, 'battlefield_card_state, battlefield_card_state2 and battlefield_card_state3')
        # a location the ingredient does not start in keeps no state at all
        self.assertEqual(sut.exile_card_state, '')

    def test_merge_used_faces(self):
        # No contributor specifies a face -> blank
        self.assertIsNone(merge_used_faces([CardInVariant(), CardInVariant()]))
        # A single specified face among blanks is kept (blanks are ignored)
        self.assertEqual(merge_used_faces([CardInVariant(used_face=2), CardInVariant()]), 2)
        # All specified faces agree -> that face
        self.assertEqual(merge_used_faces([CardInVariant(used_face=1), CardInVariant(used_face=1)]), 1)
        # Conflicting specified faces -> blank
        self.assertIsNone(merge_used_faces([CardInVariant(used_face=1), CardInVariant(used_face=2)]))

    def test_apply_replacements(self):
        legendary_card = curated_card(
            name='The Name, the Title',
            type_line='Legendary Creature - Human',
        )
        non_legendary_card = curated_card(
            name='The Name, different Title',
            type_line='Creature - Human',
        )
        legendary_modal_card = curated_card(
            name='The Name, the Title  // Another Name, Another Title',
            type_line='Legendary Creature - Human // Legendary Enchantment',
        )
        normal_card = curated_card(
            name='Normal Card',
            type_line='Instant',
        )
        dfc_card = curated_card(
            name='Front Face // Back Face',
            type_line='Creature - Human // Creature - Zombie',
            faces=2,
        )
        legendary_face_card = curated_card(
            name='Enchanted Front, with Words // The Lord, the Legend',
            type_line='Enchantment - Aura // Legendary Creature - Avatar',
            faces=2,
        )
        fx = Feature.objects.create(name='FX')
        fy = Feature.objects.create(name='FY')
        fz = Feature.objects.create(name='FZ')
        fw = Feature.objects.create(name='FW')
        fd = Feature.objects.create(name='FDFC')
        fl = Feature.objects.create(name='FLDFC')
        fattr = FeatureAttribute.objects.create(name='FAttr')
        spaced_attr = FeatureAttribute.objects.create(name='Spaced Attr')
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        fn = FeatureNeededInCombo.objects.create(combo=combo, feature=fx)
        fn.none_of_attributes.add(fattr)
        for feature_id in (self.f1_id, self.f2_id, self.f3_id, fy.id, fz.id, fw.id, fd.id, fl.id):
            FeatureNeededInCombo.objects.create(combo=combo, feature_id=feature_id)
        # the face a card is used by is taken from the rows contributing it, so the two below are what
        # the face tests at the end of this test read, once the ingredients are given a position
        CardInCombo.objects.create(combo=combo, card=dfc_card, order=1, zone_locations=ZoneLocation.BATTLEFIELD, used_face=2)
        CardInCombo.objects.create(combo=combo, card=legendary_face_card, order=2, zone_locations=ZoneLocation.BATTLEFIELD, used_face=2)
        replacements = {
            FeatureWithAttributes(Feature.objects.get(id=self.f1_id), frozenset()): [([Card.objects.get(number=self.c1_id)], []), ([Card.objects.get(number=self.c2_id)], [])],
            FeatureWithAttributes(Feature.objects.get(id=self.f2_id), frozenset()): [([], [Template.objects.get(id=self.t1_id)]), ([], [Template.objects.get(id=self.t2_id)])],
            FeatureWithAttributes(Feature.objects.get(id=self.f3_id), frozenset()): [([Card.objects.get(number=self.c1_id), Card.objects.get(number=self.c2_id)], [Template.objects.get(id=self.t1_id), Template.objects.get(id=self.t2_id)])],
            FeatureWithAttributes(fx, frozenset({fattr.id})): [([normal_card], [])],  # Test invalid entries due to attributes
            FeatureWithAttributes(fx, frozenset()): [([legendary_card], [])],
            FeatureWithAttributes(fy, frozenset()): [([non_legendary_card], [])],
            FeatureWithAttributes(fy, frozenset({fattr.id})): [([normal_card], [])],  # Test for multiple valid entries with different attributes
            FeatureWithAttributes(fz, frozenset()): [([legendary_modal_card], [])],
            FeatureWithAttributes(fz, frozenset({spaced_attr.id})): [([normal_card], [])],  # Test for an attribute name with spaces
            FeatureWithAttributes(fw, frozenset()): [([legendary_card, non_legendary_card, legendary_modal_card, normal_card], [])],
            FeatureWithAttributes(fd, frozenset()): [([dfc_card], [])],
            FeatureWithAttributes(fl, frozenset()): [([legendary_face_card], [])],
        }
        tests = [
            ('', ''),
            ('no replacements\n ok?', 'no replacements\n ok?'),
            ('a sentence with one [[FA]] replacement.', 'a sentence with one A A replacement.'),
            ('two replacements: [[FA]] and [[FB]].', 'two replacements: A A and TA.'),
            ('repeated replacements: [[FA]][[FA]][FA].', 'repeated replacements: A AA A[FA].'),
            ('combined replacement with [[FC]]', 'combined replacement with A A, B B, TA and TB'),
            ('not found [[XYZ]] replacement.', 'not found [[XYZ]] replacement.'),
            ('replacement with alias: [[FA|XYZ]]', 'replacement with alias: A A'),
            (f'alias [[FA|XYZ]] invocation in {format_alias_reference("XYZ")}', 'alias A A invocation in A A'),
            (f'alias [[FA|asd ok]] invocation in {format_alias_reference("asd ok")}', 'alias A A invocation in A A'),
            (f'invocation in {format_alias_reference("XYZ")} before alias [[FA|XYZ]]', 'invocation in A A before alias A A'),
            (f'alias named like a feature [[FA|FB]] in {format_alias_reference("FB")} next to [[FB]]', 'alias named like a feature A A in A A next to TA'),
            ('Legendary name cut before comma: [[FX]]', 'Legendary name cut before comma: The Name'),
            ('Non-legendary name not cut before comma: [[FY]]', 'Non-legendary name not cut before comma: The Name, different Title'),
            ('Test replacement selector: [[FY$1]] - [[FY$2]]', 'Test replacement selector: The Name, different Title - Normal Card'),
            ('Test replacement attribute selector: [[FY$FAttr]]', 'Test replacement attribute selector: Normal Card'),
            ('Test replacement attribute selector case insensitivity: [[FY$fattr]]', 'Test replacement attribute selector case insensitivity: Normal Card'),
            ('Test unknown attribute selector: [[FY$Unknown]]', 'Test unknown attribute selector: '),
            ('Test attribute selector with spaces: [[FZ$Spaced Attr]]', 'Test attribute selector with spaces: Normal Card'),
            (f'Test attribute selector with spaces and alias: [[FZ$Spaced Attr|Y]] - {format_alias_reference("Y")}', 'Test attribute selector with spaces and alias: Normal Card - Normal Card'),
            (f'Test replacement selector alias: [[FY$1|X]] - [[FY$2|Y]] - {format_alias_reference("X")} - {format_alias_reference("Y")}', 'Test replacement selector alias: The Name, different Title - Normal Card - The Name, different Title - Normal Card'),
            (f'Test an alias use takes no selector: [[FY|X]] - {format_alias_reference("X$2")}', f'Test an alias use takes no selector: The Name, different Title - {format_alias_reference("X$2")}'),
            ('Legendary modal name never cut: [[FZ]]', 'Legendary modal name never cut: The Name, the Title  // Another Name, Another Title'),
            ('Multiple replacements: [[FW]]', 'Multiple replacements: The Name, The Name, different Title, The Name, the Title  // Another Name, Another Title and Normal Card'),
            # Face selector in the text: whole name by default, a specific half when a valid face is given
            ('Whole multi-faced card by default: [[FDFC]]', 'Whole multi-faced card by default: Front Face // Back Face'),
            ('Face selector front: [[FDFC#1]]', 'Face selector front: Front Face'),
            ('Face selector back: [[FDFC#2]]', 'Face selector back: Back Face'),
            ('Out of range face falls back to default: [[FDFC#3]]', 'Out of range face falls back to default: Front Face // Back Face'),
            (f'Face selector alias saves the face name: [[FDFC#1|f]] then {format_alias_reference("f")}', 'Face selector alias saves the face name: Front Face then Front Face'),
            ('Face selector ignored on single-faced card: [[FA#2]]', 'Face selector ignored on single-faced card: A A'),
            ('Whole modal name never cut: [[FLDFC]]', 'Whole modal name never cut: Enchanted Front, with Words // The Lord, the Legend'),
            ('Legendary creature face cut before comma: [[FLDFC#2]]', 'Legendary creature face cut before comma: The Lord'),
            ('Non-legendary face not cut before comma: [[FLDFC#1]]', 'Non-legendary face not cut before comma: Enchanted Front, with Words'),
        ]
        data = Data()
        context = VariantContext.build(replacements, VariantSources(data, [combo], [], []))
        for test in tests:
            self.assertEqual(context.apply(test[0], combo.id), test[1])
        # When the used_face field is specified, the placeholder defaults to that half of the name,
        # while a face selector in the text still overrides it
        face_tests = [
            ('Used face defaults to that half: [[FDFC]]', 'Used face defaults to that half: Back Face'),
            ('Text face still overrides the used face: [[FDFC#1]]', 'Text face still overrides the used face: Front Face'),
            ('Used face is cut before comma as well: [[FLDFC]]', 'Used face is cut before comma as well: The Lord'),
        ]
        for test in face_tests:
            context = VariantContext.build(replacements, VariantSources(data, [combo], [], []), IngredientPositions(cards={dfc_card.number: 1, legendary_face_card.number: 2}))
            self.assertEqual(context.apply(test[0], combo.id), test[1])
        # an alias is known only to the text defining it
        self.assertEqual(context.apply('alias defined here: [[FA|XYZ]]', combo.id), 'alias defined here: A A')
        self.assertEqual(context.apply(f'unknown in another text: {format_alias_reference("XYZ")}', combo.id), f'unknown in another text: {format_alias_reference("XYZ")}')

    def test_replacement_order_follows_needed_features(self):
        landfall = FeatureAttribute.objects.create(name='Landfall')
        untapper = FeatureAttribute.objects.create(name='Untapper Effect')
        token_maker = Feature.objects.create(name='FToken')
        landfall_card = curated_card(name='Landfall Card', type_line='Creature - Elf')
        untapper_card = curated_card(name='Untapper Card', type_line='Creature - Elf')
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        needs_landfall_first = FeatureNeededInCombo.objects.create(combo=combo, feature=token_maker, order=1)
        needs_landfall_first.any_of_attributes.add(landfall)
        needs_untapper_second = FeatureNeededInCombo.objects.create(combo=combo, feature=token_maker, order=2)
        needs_untapper_second.any_of_attributes.add(untapper)
        other_combo = Combo.objects.create(status=Combo.Status.UTILITY)
        needs_untapper_first = FeatureNeededInCombo.objects.create(combo=other_combo, feature=token_maker, order=1)
        needs_untapper_first.any_of_attributes.add(untapper)
        needs_landfall_second = FeatureNeededInCombo.objects.create(combo=other_combo, feature=token_maker, order=2)
        needs_landfall_second.any_of_attributes.add(landfall)
        landfall_replacement = (FeatureWithAttributes(token_maker, frozenset({landfall.id})), [([landfall_card], [])])
        untapper_replacement = (FeatureWithAttributes(token_maker, frozenset({untapper.id})), [([untapper_card], [])])
        text = '[[FToken$1]] then [[FToken$2]]'
        data = Data()
        # The order the replacements are discovered in is not stable across variants, so it must not matter
        for replacements in (
            dict([landfall_replacement, untapper_replacement]),
            dict([untapper_replacement, landfall_replacement]),
        ):
            with self.subTest(replacements=list(replacements)):
                context = VariantContext.build(replacements, VariantSources(data, [combo, other_combo], [], []))
                self.assertEqual(context.apply(text, combo.id), 'Landfall Card then Untapper Card')
                # The same text renders against the needed features of the combo it belongs to
                self.assertEqual(context.apply(text, other_combo.id), 'Untapper Card then Landfall Card')
                # The attribute selector does not depend on any ordering
                self.assertEqual(context.apply('[[FToken$Landfall]]', other_combo.id), 'Landfall Card')
                self.assertEqual(context.apply('[[FToken$Untapper Effect]]', combo.id), 'Untapper Card')

    def test_replacement_from_a_transitive_feature_dependency(self):
        card1 = curated_card(name='Transitive Card One', type_line='Creature - Elf')
        card2 = curated_card(name='Transitive Card Two', type_line='Creature - Elf')
        feature_a = Feature.objects.create(name='TFA', status=Feature.Status.HIDDEN_UTILITY)
        feature_b = Feature.objects.create(name='TFB', status=Feature.Status.STANDALONE)
        feature_c = Feature.objects.create(name='TFC', status=Feature.Status.HIDDEN_UTILITY)
        FeatureOfCard.objects.create(card=card2, feature=feature_c, zone_locations=ZoneLocation.BATTLEFIELD)
        producing_a = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureNeededInCombo.objects.create(combo=producing_a, feature=feature_c, order=1)
        producing_a.produces.add(feature_a)
        # TFA is replaced with the card producing TFC, which the combo producing TFA needs
        main = Combo.objects.create(status=Combo.Status.GENERATOR, description='a mention of [[TFA]] here')
        CardInCombo.objects.create(combo=main, card=card1, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        FeatureNeededInCombo.objects.create(combo=main, feature=feature_a, order=1)
        main.produces.add(feature_b)

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        self.assertSetEqual({c.name for c in variant.uses.all()}, {'Transitive Card One', 'Transitive Card Two'})
        self.assertEqual(variant.description, 'a mention of Transitive Card Two here')

    def test_a_card_used_by_two_faces_names_each_feature_by_its_face(self):
        '''The shape of the Pious Evangel // Wayward Disciple report: the faces of the card disagree, so the
        variant uses the whole card, but each feature is still named by the face producing it.'''
        dfc = curated_card(name='Day Face // Night Face', type_line='Creature - Human // Creature - Vampire', faces=2)
        day_feature = Feature.objects.create(name='DayF', status=Feature.Status.HIDDEN_UTILITY)
        night_feature = Feature.objects.create(name='NightF', status=Feature.Status.HIDDEN_UTILITY)
        produced_feature = Feature.objects.create(name='BothF', status=Feature.Status.STANDALONE)
        FeatureOfCard.objects.create(card=dfc, feature=day_feature, used_face=1, zone_locations=ZoneLocation.BATTLEFIELD)
        FeatureOfCard.objects.create(card=dfc, feature=night_feature, used_face=2, zone_locations=ZoneLocation.BATTLEFIELD)
        main = Combo.objects.create(status=Combo.Status.GENERATOR, description='[[DayF]] then [[NightF]] trigger')
        FeatureNeededInCombo.objects.create(combo=main, feature=day_feature, order=1)
        FeatureNeededInCombo.objects.create(combo=main, feature=night_feature, order=2)
        main.produces.add(produced_feature)

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        self.assertEqual(variant.description, 'Day Face then Night Face trigger')
        self.assertIsNone(variant.cardinvariant_set.get().used_face)

    def test_replacement_leaves_out_an_ingredient_not_in_replacements(self):
        '''The shape of issue #1213: a utility combo needs two cards to produce its feature, but only
        one of them is worth naming in the texts referencing that feature.'''
        named_card = curated_card(name='Named Card', type_line='Instant')
        unnamed_card = curated_card(name='Unnamed Card', type_line='Creature - Elf')
        utility_feature = Feature.objects.create(name='UF', status=Feature.Status.HIDDEN_UTILITY)
        produced_feature = Feature.objects.create(name='PF', status=Feature.Status.STANDALONE)
        utility = Combo.objects.create(status=Combo.Status.UTILITY)
        CardInCombo.objects.create(combo=utility, card=named_card, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(combo=utility, card=unnamed_card, order=2, zone_locations=ZoneLocation.BATTLEFIELD, in_replacements=False)
        utility.produces.add(utility_feature)
        main = Combo.objects.create(status=Combo.Status.GENERATOR, description='Cast [[UF]] by paying its mana cost')
        FeatureNeededInCombo.objects.create(combo=main, feature=utility_feature, order=1)
        main.produces.add(produced_feature)

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        # the opted out card is still required by the variant, it is only left out of the text
        self.assertSetEqual({c.name for c in variant.uses.all()}, {'Named Card', 'Unnamed Card'})
        self.assertEqual(variant.description, 'Cast Named Card by paying its mana cost')

    def test_a_needed_feature_override_skips_an_ingredient_not_in_replacements(self):
        '''Applying the restricted replacements everywhere means the zone override of a needed feature
        row reaches only the cards that replace it in the texts.'''
        named_card = curated_card(name='Overridden Card', type_line='Instant')
        unnamed_card = curated_card(name='Untouched Card', type_line='Creature - Elf')
        utility_feature = Feature.objects.create(name='UOF', status=Feature.Status.HIDDEN_UTILITY)
        produced_feature = Feature.objects.create(name='POF', status=Feature.Status.STANDALONE)
        utility = Combo.objects.create(status=Combo.Status.UTILITY)
        CardInCombo.objects.create(combo=utility, card=named_card, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(combo=utility, card=unnamed_card, order=2, zone_locations=ZoneLocation.BATTLEFIELD, in_replacements=False)
        utility.produces.add(utility_feature)
        main = Combo.objects.create(status=Combo.Status.GENERATOR)
        FeatureNeededInCombo.objects.create(combo=main, feature=utility_feature, order=1, zone_locations=ZoneLocation.GRAVEYARD)
        main.produces.add(produced_feature)

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        zone_locations = {c.card.name: c.zone_locations for c in variant.cardinvariant_set.all()}
        self.assertEqual(zone_locations['Overridden Card'], ZoneLocation.GRAVEYARD)
        self.assertEqual(zone_locations['Untouched Card'], ZoneLocation.BATTLEFIELD)

    def test_rows_needing_the_same_feature_start_their_own_producers(self):
        '''The shape of issue #1250: a combo needs a feature twice, asking one copy to start exiled and the
        other in hand, so each card producing it starts where the row it satisfies asks.'''
        exiler = curated_card(name='Exiler', type_line='Creature - Human')
        banishers = [curated_card(name=f'Banisher {i}', type_line='Creature - Elf') for i in (1, 2)]
        banish = Feature.objects.create(name='Banish', status=Feature.Status.HIDDEN_UTILITY)
        produced_feature = Feature.objects.create(name='Banish Loop', status=Feature.Status.STANDALONE)
        for banisher in banishers:
            FeatureOfCard.objects.create(card=banisher, feature=banish, zone_locations=ZoneLocation.BATTLEFIELD)
        main = Combo.objects.create(status=Combo.Status.GENERATOR, description='[[Banish$1]] is exiled, [[Banish$2]] is cast')
        CardInCombo.objects.create(combo=main, card=exiler, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        FeatureNeededInCombo.objects.create(combo=main, feature=banish, order=1, zone_locations=ZoneLocation.EXILE, exile_card_state='exiled by Exiler')
        FeatureNeededInCombo.objects.create(combo=main, feature=banish, order=2, zone_locations=ZoneLocation.HAND)
        main.produces.add(produced_feature)

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        starts = {c.zone_locations: c for c in variant.cardinvariant_set.exclude(card=exiler)}
        self.assertSetEqual(set(starts), {ZoneLocation.EXILE, ZoneLocation.HAND})
        exiled, cast = starts[ZoneLocation.EXILE], starts[ZoneLocation.HAND]
        self.assertEqual(exiled.exile_card_state, 'exiled by Exiler')
        self.assertEqual(cast.exile_card_state, '')
        self.assertEqual(variant.description, f'{exiled.card.name} is exiled, {cast.card.name} is cast')

    def render_zone_locations(self, context: VariantContext, cards: list[Card]) -> list[str]:
        result = []
        for card in cards:
            ingredient = CardInVariant(card=card)
            context.render_ingredient(ingredient)
            result.append(ingredient.zone_locations)
        return result

    def test_rows_needing_the_same_feature_are_dealt_producers_they_accept(self):
        '''The first row accepts any copy, so it is dealt the one the second row does not accept, even
        though the other one comes first.'''
        landfall = FeatureAttribute.objects.create(name='Landfall')
        untapper = FeatureAttribute.objects.create(name='Untapper Effect')
        feature = Feature.objects.create(name='FDealt')
        landfall_card = curated_card(name='Landfall Card', type_line='Creature - Elf')
        untapper_card = curated_card(name='Untapper Card', type_line='Creature - Elf')
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.GRAVEYARD)
        picky = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=2, zone_locations=ZoneLocation.HAND)
        picky.any_of_attributes.add(landfall)
        replacements = {
            FeatureWithAttributes(feature, frozenset({landfall.id})): [([landfall_card], [])],
            FeatureWithAttributes(feature, frozenset({untapper.id})): [([untapper_card], [])],
        }

        context = VariantContext.build(replacements, VariantSources(Data(), [combo], [], []))

        self.assertEqual(context.apply('[[FDealt$1]] then [[FDealt$2]]', combo.id), 'Untapper Card then Landfall Card')
        self.assertEqual(self.render_zone_locations(context, [untapper_card, landfall_card]), [ZoneLocation.GRAVEYARD, ZoneLocation.HAND])

    def test_rows_are_dealt_producers_in_the_order_their_cards_are_listed(self):
        '''Whatever attributes the producers hold, they are dealt in the order the variant lists their
        cards, so that every combo of the variant deals them alike.'''
        alpha = FeatureAttribute.objects.create(name='Alpha')
        zeta = FeatureAttribute.objects.create(name='Zeta')
        banish = Feature.objects.create(name='FBanish')
        pick = Feature.objects.create(name='FPick')
        first = curated_card(name='Listed First', type_line='Creature - Elf')
        second = curated_card(name='Listed Second', type_line='Creature - Elf')
        banishing, picking = (Combo.objects.create(status=Combo.Status.UTILITY) for _ in range(2))
        for combo, feature in ((banishing, banish), (picking, pick)):
            for order in (1, 2):
                FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=order)
        replacements = {
            FeatureWithAttributes(banish, frozenset({alpha.id})): [([second], [])],
            FeatureWithAttributes(banish, frozenset({zeta.id})): [([first], [])],
            FeatureWithAttributes(pick, frozenset()): [([second], []), ([first], [])],
        }
        positions = IngredientPositions(cards={card_number(first): 1, card_number(second): 2})

        context = VariantContext.build(replacements, VariantSources(Data(), [banishing, picking], [], []), positions)

        self.assertEqual(context.apply('[[FBanish$1]] then [[FBanish$2]]', banishing.id), 'Listed First then Listed Second')
        self.assertEqual(context.apply('[[FPick$1]] then [[FPick$2]]', picking.id), 'Listed First then Listed Second')

    def test_a_producer_dealt_to_no_row_or_to_every_row_starts_where_they_all_ask(self):
        feature = Feature.objects.create(name='FShared')
        cards = [curated_card(name=f'Shared Card {i}', type_line='Creature - Elf') for i in (1, 2, 3)]
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.GRAVEYARD)
        FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=2, zone_locations=ZoneLocation.HAND)
        both = ZoneLocation.GRAVEYARD + ZoneLocation.HAND
        for producers, expected in ((cards, [ZoneLocation.GRAVEYARD, ZoneLocation.HAND, both]), (cards[:1], [both])):
            with self.subTest(producers=len(producers)):
                replacements = {FeatureWithAttributes(feature, frozenset()): [([card], []) for card in producers]}
                context = VariantContext.build(replacements, VariantSources(Data(), [combo], [], []))
                self.assertEqual(self.render_zone_locations(context, producers), expected)

    def test_a_combo_text_sees_only_the_producers_its_own_rows_accept(self):
        '''The shape of issue #548: the variant holds a card producing the feature with an attribute this
        combo rules out, because another combo asks for it, so the texts of this combo never name it.'''
        landfall = FeatureAttribute.objects.create(name='Landfall')
        afterlife = FeatureAttribute.objects.create(name='Afterlife')
        feature = Feature.objects.create(name='FAsked')
        landfall_card = curated_card(name='Landfall Card', type_line='Creature - Elf')
        afterlife_card = curated_card(name='Afterlife Card', type_line='Creature - Elf')
        combo, other_combo = (Combo.objects.create(status=Combo.Status.UTILITY) for _ in range(2))
        for needing, attribute in ((combo, landfall), (other_combo, afterlife)):
            FeatureNeededInCombo.objects.create(combo=needing, feature=feature, order=1).any_of_attributes.add(attribute)
        replacements = {
            FeatureWithAttributes(feature, frozenset({afterlife.id})): [([afterlife_card], [])],
            FeatureWithAttributes(feature, frozenset({landfall.id})): [([landfall_card], [])],
        }

        context = VariantContext.build(replacements, VariantSources(Data(), [combo, other_combo], [], []))

        text = '[[FAsked]], [[FAsked$2]], [[FAsked$Afterlife]]'
        self.assertEqual(context.apply(text, combo.id), 'Landfall Card, , ')
        self.assertEqual(context.apply(text, other_combo.id), 'Afterlife Card, , Afterlife Card')

    def test_restore_variant(self):
        data = Data()
        variants = get_variants_from_graph(data)
        for id, variant_def in variants.items():
            with self.subTest(variant=id):
                variant = Variant(id=id)
                save_item = _restore_variant(data=data, variant=variant, variant_def=variant_def, restore_fields=True)
                assert save_item is not None
                self.assertEqual(variant.status, Variant.Status.NEW)
                self.assertGreater(len(variant.name), 0)
                self.assertGreater(len(variant.description), 0)
                self.assertSetEqual(save_item.of, variant_def.generator_combos)
                self.assertSetEqual(save_item.includes, variant_def.needed_combos)
                self.assertSetEqual({c.card_id for c in save_item.uses}, set(variant_def.card_ids.distinct_elements()))
                self.assertSetEqual({t.template_id for t in save_item.requires}, set(variant_def.template_ids.distinct_elements()))
                self.assertSetEqual(save_item.produces_ids, set(subtract_features(data, variant_def.needed_combos, variant_def.features).distinct_elements()))
                self.assertEqual([c.order for c in save_item.uses], list(range(1, len(save_item.uses) + 1)))
                self.assertEqual([t.order for t in save_item.requires], list(range(1, len(save_item.requires) + 1)))
                self.assertEqual(save_item.uses_to_create, save_item.uses)
                self.assertEqual(save_item.requires_to_create, save_item.requires)
                self.assertEqual(save_item.produces_to_create, save_item.produces)
                self.assertFalse(save_item.uses_to_update)
                self.assertFalse(save_item.requires_to_update)
                self.assertFalse(save_item.produces_to_update)
        self.assertEqual(Variant.objects.count(), 0)
        # An included combo may contain cards that the variant does not use
        variant_def = VariantDefinition(
            card_ids=FrozenMultiset({self.c4_id: 1}),
            template_ids=FrozenMultiset(),
            generator_combos={self.b3_id},
            features=FrozenMultiset(),
            feature_replacements={},
            needed_combos={self.b3_id},
            needed_features_of_cards=set(),
        )
        variant = Variant(id=id_from_cards_and_templates_ids([self.c4_id], []))
        save_item = _restore_variant(data=data, variant=variant, variant_def=variant_def, restore_fields=True)
        assert save_item is not None
        self.assertEqual([c.card_id for c in save_item.uses], [self.c4_id])
        self.assertEqual(save_item.uses[0].zone_locations, ZoneLocation.HAND)
        self.assertEqual(variant.description, Combo.objects.get(pk=self.b3_id).description)

        self.generate_variants()
        Variant.objects.update(status=Variant.Status.OK, generated_by=None)
        recompute_all_counts()
        data = Data()
        variants = get_variants_from_graph(data)
        id = next(iter(variants))
        variant = data.fetch_variants([id])[id]
        variant.description = 'not restored'
        save_item = _restore_variant(data=data, variant=variant, variant_def=variants[id], restore_fields=False)
        assert save_item is not None
        self.assertEqual(variant.description, 'not restored')
        self.assertEqual(variant.status, Variant.Status.OK)
        self.assertFalse(save_item.uses_to_create)
        self.assertFalse(save_item.uses_to_update)
        self.assertFalse(save_item.requires_to_create)
        self.assertFalse(save_item.requires_to_update)
        self.assertFalse(save_item.produces_to_create)
        self.assertFalse(save_item.produces_to_update)
        to_update, to_create, _ = restore_variants(
            data=data,
            variants=variants,
            variant_instances=data.fetch_variants(variants.keys()),
            to_restore={id},
            job='a-job',
        )
        self.assertFalse(to_create)
        for item in to_update:
            if item.variant.id == id:
                self.assertEqual(item.variant.generated_by, 'a-job')
                self.assertEqual(item.variant.status, Variant.Status.NEW)
            else:
                self.assertIsNone(item.variant.generated_by)
                self.assertEqual(item.variant.status, Variant.Status.OK)

    def test_update_variant(self):
        self.generate_variants()
        Variant.objects.update(status=Variant.Status.OK, generated_by=None)
        recompute_all_counts()
        data = Data()
        variants = get_variants_from_graph(data)
        id = next(iter(variants))
        variant_def = variants[id]
        variant = data.fetch_variants([id])[id]
        save_item = _update_variant(data=data, id=id, variant_def=variant_def, variant=variant, restore=False, job='a-job')
        assert save_item is not None
        self.assertFalse(save_item.variant_changed)
        self.assertFalse(save_item.restored)
        self.assertEqual(variant.status, Variant.Status.OK)
        self.assertIsNone(variant.generated_by)
        Variant.objects.filter(pk=id).update(description_line_count=F('description_line_count') + 5)
        variant = data.fetch_variants([id])[id]
        save_item = _update_variant(data=data, id=id, variant_def=variant_def, variant=variant, restore=False, job='a-job')
        assert save_item is not None
        self.assertTrue(save_item.variant_changed)
        self.assertEqual(variant.description_line_count, variant.description.count('\n') + 1 if variant.description else 0)
        self.assertFalse(save_item.restored)
        variant = data.fetch_variants([id])[id]
        description = variant.description
        variant.description = 'stale description'
        save_item = _update_variant(data=data, id=id, variant_def=variant_def, variant=variant, restore=True, job='a-job')
        assert save_item is not None
        self.assertTrue(save_item.variant_changed)
        self.assertEqual(variant.description, description)
        self.assertEqual(variant.status, Variant.Status.NEW)
        self.assertEqual(variant.generated_by, 'a-job')
        self.assertTrue(save_item.restored)
        # Nothing is written to the database before the bulk save
        self.assertEqual(Variant.objects.get(pk=id).status, Variant.Status.OK)

    def test_create_variant(self):
        data = Data()
        variants = get_variants_from_graph(data)
        for id, variant_def in variants.items():
            with self.subTest(variant=id):
                save_item = _create_variant(data=data, id=id, variant_def=variant_def, job='a-job')
                assert save_item is not None
                variant = save_item.variant
                self.assertEqual(variant.id, id)
                self.assertEqual(variant.generated_by, 'a-job')
                self.assertEqual(variant.status, Variant.Status.NEW)
                self.assertTrue(save_item.variant_changed)
                self.assertEqual(save_item.uses_to_create, save_item.uses)
                self.assertEqual(save_item.requires_to_create, save_item.requires)
                self.assertEqual(save_item.produces_to_create, save_item.produces)
                self.assertFalse(save_item.uses_to_update)
                self.assertFalse(save_item.requires_to_update)
                self.assertFalse(save_item.produces_to_update)
                # pre_save already ran, so the computed fields are consistent with the text ones
                self.assertEqual(variant.description_line_count, variant.description.count('\n') + 1 if variant.description else 0)
        self.assertEqual(Variant.objects.count(), 0)

    def test_perform_bulk_save(self):
        data = Data()
        variants = get_variants_from_graph(data)
        to_update, to_create, _ = restore_variants(data=data, variants=variants, variant_instances={}, to_restore=set(), job='a-job')
        self.assertFalse(to_update)
        _perform_bulk_saves(data, to_create, [], set())
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        for item in to_create:
            variant = Variant.objects.get(pk=item.variant.id)
            self.assertEqual(variant.generated_by, 'a-job')
            self.assertSetEqual(set(variant.uses.values_list('number', flat=True)), {c.card_id for c in item.uses})
            self.assertSetEqual(set(variant.requires.values_list('id', flat=True)), {t.template_id for t in item.requires})
            self.assertSetEqual(set(variant.produces.values_list('id', flat=True)), item.produces_ids)
            self.assertSetEqual(set(variant.of.values_list('id', flat=True)), item.of)
            self.assertSetEqual(set(variant.includes.values_list('id', flat=True)), item.includes)
        v: Variant = Variant.objects.first()  # type: ignore
        stale_of = VariantOfCombo.objects.create(variant=v, combo_id=self.b7_id)
        stale_produces = FeatureProducedByVariant.objects.create(variant=v, feature_id=self.f5_id, quantity=1)
        stale_use: CardInVariant = v.cardinvariant_set.first()  # type: ignore
        CardInVariant.objects.filter(pk=stale_use.pk).update(battlefield_card_state='stale state', order=99)
        stale = timezone.now() - timedelta(days=1)
        Variant.objects.update(updated=stale)
        restored_ids = {v.id, *Variant.objects.exclude(pk=v.pk).values_list('pk', flat=True)[:2]}
        data = Data()
        variants = get_variants_from_graph(data)
        to_update, to_create, _ = restore_variants(
            data=data,
            variants=variants,
            variant_instances=data.fetch_variants(variants.keys()),
            to_restore=restored_ids,
            job='another-job',
        )
        self.assertFalse(to_create)
        _perform_bulk_saves(data, [], to_update, set())
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        self.assertFalse(VariantOfCombo.objects.filter(pk=stale_of.pk).exists())
        self.assertFalse(FeatureProducedByVariant.objects.filter(pk=stale_produces.pk).exists())
        stale_use.refresh_from_db()
        self.assertNotEqual(stale_use.battlefield_card_state, 'stale state')
        self.assertNotEqual(stale_use.order, 99)
        v.refresh_from_db()
        self.assertEqual(v.generated_by, 'another-job')
        self.assertEqual(v.status, Variant.Status.NEW)
        restored_instants = set(Variant.objects.filter(pk__in=restored_ids).values_list('updated', flat=True))
        self.assertEqual(len(restored_instants), 1)
        self.assertGreater(restored_instants.pop(), stale)
        self.assertFalse(Variant.objects.exclude(pk__in=restored_ids).exclude(updated=stale).exists())

    def test_generate_variants(self):
        for _ in range(20):
            Variant.objects.all().delete()
            with self.subTest():
                added, restored, deleted = generate_variants()
                self.assertEqual(Variant.objects.count(), self.expected_variant_count)
                self.assertEqual(added, self.expected_variant_count)
                self.assertEqual(restored, 0)
                self.assertEqual(deleted, 0)
                variant: Variant
                for variant in Variant.objects.all():
                    self.assertEqual(variant.status, Variant.Status.NEW)
                    self.assertEqual(variant.mana_value, sum(variant.uses.values_list('mana_value', flat=True)))
                    self.assertGreater(len(variant.name), 0)
                    self.assertGreater(len(variant.description), 0)
                    self.assertGreater(len(variant.comment), 0)
                    self.assertGreater(len(variant.notes), 0)
                    if variant.cards():
                        self.assertTrue(any(
                            len(text_field) > 0
                            for card_in_variant in variant.cardinvariant_set.all()
                            for text_field in (
                                card_in_variant.battlefield_card_state,
                                card_in_variant.exile_card_state,
                                card_in_variant.graveyard_card_state,
                                card_in_variant.library_card_state
                            )
                        ))
                    if variant.templates():
                        self.assertTrue(any(
                            len(text_field) > 0
                            for template_in_variant in variant.templateinvariant_set.all()
                            for text_field in (
                                template_in_variant.battlefield_card_state,
                                template_in_variant.exile_card_state,
                                template_in_variant.graveyard_card_state,
                                template_in_variant.library_card_state
                            )
                        ))
                Variant.objects.update(status=Variant.Status.OK)
                recompute_all_counts()
                added, restored, deleted = generate_variants()
                self.assertEqual(added, 0)
                self.assertEqual(restored, 0)
                self.assertEqual(deleted, 0)
                self.assertTrue(all(variant.status == Variant.Status.OK for variant in Variant.objects.all()))
                Variant.objects.update(status=Variant.Status.RESTORE)
                recompute_all_counts()
                added, restored, deleted = generate_variants()
                self.assertEqual(added, 0)
                self.assertEqual(restored, self.expected_variant_count)
                self.assertEqual(deleted, 0)
                self.assertTrue(all(variant.status == Variant.Status.NEW for variant in Variant.objects.all()))
        Combo.objects.filter(status=Combo.Status.GENERATOR).update(status=Combo.Status.DRAFT)
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 0)
        self.assertEqual(deleted, self.expected_variant_count)
        self.assertEqual(Variant.objects.count(), 0)

    def test_generate_variants_deletion(self):
        for status in Variant.Status.values:
            Combo.objects.filter(status=Combo.Status.DRAFT).update(status=Combo.Status.GENERATOR, allow_many_cards=True)
            generate_variants()
            self.assertEqual(Variant.objects.count(), self.expected_variant_count)
            Variant.objects.update(status=status)
            recompute_all_counts()
            Combo.objects.filter(status=Combo.Status.GENERATOR).update(status=Combo.Status.DRAFT)
            generate_variants()
            self.assertEqual(Variant.objects.count(), 0)

    def test_restore_zombie_variants(self):
        Combo.objects.filter(status=Combo.Status.DRAFT).update(status=Combo.Status.GENERATOR)
        generate_variants()
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        Variant.objects.update(status=Variant.Status.OK)
        recompute_all_counts()
        v: Variant = Variant.objects.alias(of_count=Count('of')).filter(of_count=1).first()  # type: ignore
        c: Combo = v.of.first()  # type: ignore
        c.status = Combo.Status.DRAFT
        c.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 0)
        self.assertGreaterEqual(deleted, 1)
        c.status = Combo.Status.GENERATOR
        c.save()
        added, restored, deleted = generate_variants()
        self.assertGreaterEqual(added, 1)
        self.assertEqual(restored, 0)
        self.assertEqual(deleted, 0)
        Variant.objects.update(status=Variant.Status.OK)
        recompute_all_counts()
        to_restore: list[str] = list(c.variants.values_list('id', flat=True))  # type: ignore
        c.variantofcombo_set.all().delete()  # type: ignore
        c.description = 'New description'
        c.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, len(to_restore))
        self.assertEqual(deleted, 0)
        for v_id in to_restore:
            v: Variant = Variant.objects.get(pk=v_id)  # type: ignore
            self.assertEqual(v.status, Variant.Status.NEW)
            self.assertIn(c.description, v.description)
            self.assertIn(c.comment, v.comment)
            self.assertIn(c.notes, v.notes)

    def test_deleting_a_redundant_generator_of_new_variants_restores_them(self):
        generate_variants()
        kept: Combo = Combo.objects.alias(generated_count=Count('variants')).filter(generated_count__gt=1).first()  # type: ignore
        redundant = Combo.objects.get(id=kept.id)
        redundant.id = None
        redundant.description = '<<<Redundant>>>'
        redundant.save()
        for rows in (kept.cardincombo_set, kept.templateincombo_set, kept.featureneededincombo_set, kept.featureproducedincombo_set, kept.featureremovedincombo_set):
            for row in rows.all():
                row.id = None
                row.combo = redundant
                row.save()
        generate_variants()
        new_ids, reviewed_id = list(kept.variants.values_list('id', flat=True)[1:]), kept.variants.values_list('id', flat=True)[0]
        for variant in Variant.objects.filter(of=kept):
            self.assertIn(redundant, variant.of.all())
            self.assertIn(redundant.description, variant.description)
        Variant.objects.filter(id=reviewed_id).update(status=Variant.Status.OK)
        recompute_all_counts()
        including = set(Variant.objects.filter(includes=redundant).exclude(id=reviewed_id).values_list('id', flat=True))
        self.assertTrue(including.issuperset(new_ids))
        redundant.delete()
        self.assertEqual(Variant.objects.get(id=reviewed_id).status, Variant.Status.OK)
        self.assertEqual(set(Variant.objects.filter(id__in=including).values_list('status', flat=True)), {Variant.Status.RESTORE})
        added, restored, deleted = generate_variants()
        self.assertEqual((added, restored, deleted), (0, len(including), 0))
        for variant in Variant.objects.filter(id__in=including):
            self.assertEqual(variant.status, Variant.Status.NEW)
            self.assertNotIn(redundant.description, variant.description)
        for variant in Variant.objects.filter(id__in=new_ids):
            self.assertIn(kept.description, variant.description)
        self.assertIn(redundant.description, Variant.objects.get(id=reviewed_id).description)

    def test_a_new_combo_generating_a_new_variant_restores_it(self):
        generate_variants()
        variant: Variant = Variant.objects.first()  # type: ignore
        combo = Combo.objects.create(mana_needed='{W}', status=Combo.Status.GENERATOR, allow_multiple_copies=True, allow_many_cards=True, description='<<<New combo>>>')
        for i, used in enumerate(variant.cardinvariant_set.all(), start=1):
            combo.cardincombo_set.create(card_id=used.card_id, order=i, quantity=used.quantity, zone_locations=ZoneLocation.BATTLEFIELD)
        for i, required in enumerate(variant.templateinvariant_set.all(), start=1):
            combo.templateincombo_set.create(template_id=required.template_id, order=i, quantity=required.quantity, zone_locations=ZoneLocation.BATTLEFIELD)
        combo.produces.add(self.f1_id)
        added, restored, deleted = generate_variants()
        self.assertEqual((added, restored, deleted), (0, 1, 0))
        variant.refresh_from_db()
        self.assertIn(combo, variant.of.all())
        self.assertIn(combo.description, variant.description)
        self.assertEqual(generate_variants(), (0, 0, 0))

    def test_unwanted_text_with_combo(self):
        generate_variants()
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        v: Variant = Variant.objects.first()  # type: ignore
        useless_combo = Combo.objects.create(mana_needed='{W}', status=Combo.Status.UTILITY, description='<<<Unwanted text>>>')
        for i, card in enumerate(v.uses.all(), start=1):
            useless_combo.cardincombo_set.create(card=card, order=i, zone_locations=ZoneLocation.BATTLEFIELD)
        useless_feature = Feature.objects.create(name='Useless', status=Feature.Status.PUBLIC_UTILITY)
        useless_combo.produces.add(useless_feature)
        v.status = Variant.Status.RESTORE
        v.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 1)
        self.assertEqual(deleted, 0)
        v.refresh_from_db()
        self.assertNotIn(useless_combo.description, v.description)
        useless_feature.status = Feature.Status.CONTEXTUAL
        useless_feature.save()
        v.status = Variant.Status.RESTORE
        v.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 1)
        self.assertEqual(deleted, 0)
        v.refresh_from_db()
        self.assertIn(useless_combo.description, v.description)
        useless_feature.status = Feature.Status.HIDDEN_UTILITY
        useless_feature.save()
        enabler = Combo.objects.create(mana_needed='{W}', status=Combo.Status.UTILITY)
        result = Feature.objects.create(name='Result', status=Feature.Status.CONTEXTUAL)
        enabler.produces.add(result)
        enabler.needs.add(useless_feature)
        v.status = Variant.Status.RESTORE
        v.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 1)
        self.assertEqual(deleted, 0)
        v.refresh_from_db()
        self.assertIn(useless_combo.description, v.description)

    def test_unwanted_text_with_card(self):
        generate_variants()
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        v: Variant = Variant.objects.first()  # type: ignore
        useless_feature = Feature.objects.create(name='Useless', status=Feature.Status.HIDDEN_UTILITY)
        foc = FeatureOfCard.objects.create(
            card=v.uses.first(),
            feature=useless_feature,
            zone_locations=ZoneLocation.BATTLEFIELD,
            battlefield_card_state='<<<Unwanted text>>>'
        )
        v.status = Variant.Status.RESTORE
        v.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 1)
        self.assertEqual(deleted, 0)
        v.refresh_from_db()
        self.assertNotIn(foc.battlefield_card_state, v.cardinvariant_set.filter(card=foc.card).first().battlefield_card_state)  # type: ignore
        for status in [Feature.Status.CONTEXTUAL, Feature.Status.STANDALONE, Feature.Status.HELPER]:
            useless_feature.status = status
            useless_feature.save()
            v.status = Variant.Status.RESTORE
            v.save()
            added, restored, deleted = generate_variants()
            self.assertEqual(added, 0)
            self.assertEqual(restored, 1)
            self.assertEqual(deleted, 0)
            v.refresh_from_db()
            self.assertIn(foc.battlefield_card_state, v.cardinvariant_set.filter(card=foc.card).first().battlefield_card_state)  # type: ignore
        useless_feature.status = Feature.Status.PUBLIC_UTILITY
        useless_feature.save()
        enabler = Combo.objects.create(mana_needed='{W}', status=Combo.Status.UTILITY)
        result = Feature.objects.create(name='Result', status=Feature.Status.CONTEXTUAL)
        enabler.produces.add(result)
        enabler.needs.add(useless_feature)
        v.status = Variant.Status.RESTORE
        v.save()
        added, restored, deleted = generate_variants()
        self.assertEqual(added, 0)
        self.assertEqual(restored, 1)
        self.assertEqual(deleted, 0)
        v.refresh_from_db()
        self.assertIn(foc.battlefield_card_state, v.cardinvariant_set.filter(card=foc.card).first().battlefield_card_state)  # type: ignore

    def test_sync_variant_aliases(self):
        VariantAlias.objects.all().delete()
        self.generate_variants()
        [v1, v2, v3, v4] = list[Variant](Variant.objects.all()[:4])
        data = Data()
        added, deleted = sync_variant_aliases(
            data,
            {v1.id, v2.id},
            {v3.id, v4.id},
        )
        self.assertEqual(added, 0)
        self.assertEqual(deleted, 0)
        self.assertEqual(VariantAlias.objects.count(), 0)
        for v in [v1, v2, v3, v4]:
            v.status = Variant.Status.OK
            v.published = True
            v.save()
        data = Data()
        added, deleted = sync_variant_aliases(
            data,
            {v1.id, v2.id},
            {v3.id, v4.id},
        )
        self.assertEqual(added, 2)
        self.assertEqual(deleted, 0)
        self.assertEqual(VariantAlias.objects.count(), 2)
        self.assertEqual(set(VariantAlias.objects.values_list('id', flat=True)), {v3.id, v4.id})
        data = Data()
        added, deleted = sync_variant_aliases(
            data,
            {v3.id, v4.id},
            {v1.id, v2.id},
        )
        self.assertEqual(added, 2)
        self.assertEqual(deleted, 2)
        self.assertEqual(VariantAlias.objects.count(), 2)
        self.assertEqual(set(VariantAlias.objects.values_list('id', flat=True)), {v1.id, v2.id})
        data = Data()
        added, deleted = sync_variant_aliases(
            data,
            {v1.id, v2.id},
            set(),
        )
        self.assertEqual(added, 0)
        self.assertEqual(deleted, 2)
        self.assertEqual(VariantAlias.objects.count(), 0)
        data = Data()
        added, deleted = sync_variant_aliases(
            data,
            set(),
            set()
        )
        self.assertEqual(added, 0)
        self.assertEqual(deleted, 0)
        self.assertEqual(VariantAlias.objects.count(), 0)

    def test_sync_variant_aliases_for_once_public_variants(self):
        self.generate_variants()
        v: Variant = Variant.objects.first()  # type: ignore
        for status in Variant.Status:
            for published in (False, True):
                with self.subTest(status=status, published=published):
                    VariantAlias.objects.all().delete()
                    Variant.objects.filter(pk=v.pk).update(status=status, published=published)
                    added, _ = sync_variant_aliases(Data(), set(), {v.pk})
                    self.assertEqual(added, int(published))
                    self.assertEqual(VariantAlias.objects.filter(pk=v.pk).exists(), published)

    def test_combo_deletion_leaves_aliases_for_once_public_variants(self):
        for published in (False, True):
            with self.subTest(published=published):
                combo = Combo.objects.create(status=Combo.Status.GENERATOR)
                combo.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
                combo.produces.add(Feature.objects.create(name=f'Payoff {published}', status=Feature.Status.STANDALONE))
                generate_variants()
                v: Variant = Variant.objects.get(of=combo)
                self.assertSequenceEqual(v.of.all(), [combo])
                Variant.objects.filter(pk=v.pk).update(status=Variant.Status.OK, published=published)
                combo.delete()
                generate_variants()
                self.assertFalse(Variant.objects.filter(pk=v.pk).exists())
                self.assertEqual(VariantAlias.objects.filter(pk=v.pk).exists(), published)

    def test_text_field_composition(self):
        c = Combo.objects.create(mana_needed='{1}{U}', status=Combo.Status.GENERATOR, easy_prerequisites='A', notable_prerequisites='A')
        c.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        c.produces.add(self.f1_id)
        c.produces.add(self.f2_id)
        c2 = Combo.objects.create(mana_needed='{2}{U}{U}', status=Combo.Status.UTILITY, easy_prerequisites='B', notable_prerequisites='B')
        c2.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        c2.removes.add(self.f1_id)
        c2.produces.add(self.f3_id)
        card = Card.objects.get(number=self.c1_id)
        card.featureofcard_set.create(feature_id=self.f2_id, zone_locations=ZoneLocation.HAND, mana_needed='{X}{U}{1}', easy_prerequisites='C', notable_prerequisites='C')
        generate_variants([c.id])
        v: Variant = Variant.objects.get(of=c)
        self.assertEqual(v.mana_value_needed, 8)
        self.assertEqual(v.mana_needed, '{X}{4}{U}{U}{U}{U}')
        # the features of the cards write before the combos, generator first among them
        self.assertEqual(v.easy_prerequisites, 'C\nA\nB')
        self.assertEqual(v.notable_prerequisites, 'C\nA\nB')

    def generator_needing_a_card_feature(self, **texts) -> Combo:
        """A generator combo using the card whose feature carries the given texts and attributes, and
        needing that feature, so that its texts can name it. FB is contextual, so the row producing it is
        kept in the variant, and the combo produces a standalone feature of its own."""
        card = Card.objects.get(number=self.c1_id)
        save_dictionary(card.featureofcard_set.create(feature_id=self.f2_id, zone_locations=ZoneLocation.BATTLEFIELD), texts)
        combo = Combo.objects.create(status=Combo.Status.GENERATOR, **self.combo_fields)
        combo.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        combo.featureneededincombo_set.create(feature_id=self.f2_id, order=1)
        combo.produces.add(self.f4_id)
        generate_variants([combo.id])
        return combo

    def test_an_inclusion_writes_the_description_of_a_card_feature(self):
        self.combo_fields = {'description': 'then [[FB@description]], and win'}
        combo = self.generator_needing_a_card_feature(description='sacrifice a creature')
        v: Variant = Variant.objects.get(of=combo)
        # written where it was named, and not appended a second time
        self.assertEqual(v.description, 'then sacrifice a creature, and win')

    def test_the_description_of_a_card_feature_is_appended_when_nothing_names_it(self):
        self.combo_fields = {'description': 'and win'}
        combo = self.generator_needing_a_card_feature(description='sacrifice a creature')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.description, 'sacrifice a creature\nand win')

    def test_the_effect_of_a_card_feature_is_written_where_named(self):
        self.combo_fields = {'description': 'Sacrifice a creature[[FB@effect]].\nWin.'}
        combo = self.generator_needing_a_card_feature(effect=', adding {C}')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.description, 'Sacrifice a creature, adding {C}.\nWin.')

    def test_the_effect_of_a_card_feature_is_not_appended(self):
        self.combo_fields = {'description': 'Win.'}
        combo = self.generator_needing_a_card_feature(effect=', adding {C}')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.description, 'Win.')

    def test_the_other_fields_of_a_card_feature_are_still_appended(self):
        self.combo_fields = {'easy_prerequisites': 'A', 'notable_prerequisites': 'A', 'notes': 'A'}
        combo = self.generator_needing_a_card_feature(easy_prerequisites='C', notable_prerequisites='C', notes='C')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.easy_prerequisites, 'C\nA')
        self.assertEqual(v.notable_prerequisites, 'C\nA')
        self.assertEqual(v.notes, 'C\nA')

    def test_the_mana_of_a_card_feature_is_added(self):
        self.combo_fields = {'mana_needed': '{U}'}
        combo = self.generator_needing_a_card_feature(mana_needed='{U}')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.mana_needed, '{U}{U}')

    def test_a_mana_cost_followed_by_another_text_keeps_a_cost_of_its_own(self):
        self.combo_fields = {'mana_needed': '{U}'}
        combo = self.generator_needing_a_card_feature(mana_needed='{4}{B} at most')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.mana_needed, '{U} plus {4}{B} at most')

    def test_mana_costs_followed_by_the_same_text_are_summed(self):
        self.combo_fields = {'mana_needed': '{U} each turn'}
        combo = self.generator_needing_a_card_feature(mana_needed='{1} Each turn.')
        v: Variant = Variant.objects.get(of=combo)
        self.assertEqual(v.mana_needed, '{1}{U} Each turn')

    def test_a_combo_that_only_removes_a_feature_is_included(self):
        c = Combo.objects.create(mana_needed='{U}', status=Combo.Status.GENERATOR)
        c.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        c.produces.add(self.f4_id)
        c.produces.add(self.f2_id)
        remover = Combo.objects.create(mana_needed='{U}', status=Combo.Status.UTILITY)
        remover.cardincombo_set.create(card_id=self.c1_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        remover.removes.add(self.f4_id)
        generate_variants([c.id])
        v: Variant = Variant.objects.get(of=c)
        self.assertSetEqual(set(v.includes.values_list('id', flat=True)), {c.id, remover.id})
        produced = set(v.produces.values_list('id', flat=True))
        self.assertNotIn(self.f4_id, produced)
        self.assertIn(self.f2_id, produced)


class DeltaWritesTests(SpellbookTestCaseWithSeeding):
    def test_unchanged_variants_produce_no_writes(self):
        generate_variants()
        data = Data()
        variants = get_variants_from_graph(data)
        variant_instances = data.fetch_variants(variants.keys())
        to_update, to_create, _ = restore_variants(
            data=data,
            variants=variants,
            variant_instances=variant_instances,
            to_restore=set(),
            job=None,
        )
        self.assertEqual(len(to_create), 0)
        self.assertEqual(len(to_update), self.expected_variant_count)
        for item in to_update:
            self.assertFalse(item.variant_changed, f'variant {item.variant.id} was detected as changed')
            self.assertFalse(item.uses_to_create)
            self.assertFalse(item.uses_to_update)
            self.assertFalse(item.requires_to_create)
            self.assertFalse(item.requires_to_update)
            self.assertFalse(item.produces_to_create)
            self.assertFalse(item.produces_to_update)

    def test_stale_line_counts_are_healed(self):
        generate_variants()
        v: Variant = Variant.objects.exclude(description='').first()  # type: ignore
        correct_count = v.description_line_count
        Variant.objects.filter(pk=v.pk).update(description_line_count=correct_count + 5, prerequisites_line_count=42)
        generate_variants()
        v.refresh_from_db()
        self.assertEqual(v.description_line_count, correct_count)
        self.assertEqual(
            v.prerequisites_line_count,
            (v.easy_prerequisites.count('\n') + 1 if v.easy_prerequisites else 0) + (v.notable_prerequisites.count('\n') + 1 if v.notable_prerequisites else 0),
        )

    def test_only_the_changed_fields_are_written(self):
        generate_variants()
        card = Card.objects.filter(cardinvariant__isnull=False).first()
        assert card is not None
        Card.objects.filter(pk=card.pk).update(price_tcgplayer=F('price_tcgplayer') + 1)
        with CaptureQueriesContext(connection) as queries:
            generate_variants()
        variant_updates = [query['sql'] for query in queries if query['sql'].startswith('UPDATE "spellbook_variant" SET')]
        self.assertTrue(variant_updates)
        for sql in variant_updates:
            self.assertTrue(sql.startswith('UPDATE "spellbook_variant" SET "price_tcgplayer" = '))
            self.assertNotRegex(sql, r'END\)*, "')
        self.assertEqual(
            sum(sql.count(' WHEN ') for sql in variant_updates),
            Variant.objects.filter(cardinvariant__card=card).distinct().count(),
        )

    def test_restored_variants_are_detected_as_changed(self):
        generate_variants()
        Variant.objects.update(status=Variant.Status.OK)
        recompute_all_counts()
        data = Data()
        variants = get_variants_from_graph(data)
        variant_instances = data.fetch_variants(variants.keys())
        to_update, _, _ = restore_variants(
            data=data,
            variants=variants,
            variant_instances=variant_instances,
            to_restore=set(variants.keys()),
            job='test-job',
        )
        for item in to_update:
            self.assertTrue(item.variant_changed, f'variant {item.variant.id} was not detected as changed')


class IncrementalGenerationTests(SpellbookTestCaseWithSeeding):
    def assert_full_generation_is_noop(self):
        added, restored, deleted = generate_variants()
        self.assertEqual((added, restored, deleted), (0, 0, 0), 'incremental generation left the database in a state that differs from a full generation')

    def test_first_incremental_run_falls_back_to_full(self):
        added, restored, deleted = generate_variants(incremental=True)
        self.assertEqual(added, self.expected_variant_count)
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        self.assertGreater(VariantGenerationFingerprints.objects.count(), 0)

    def test_incremental_run_without_changes_is_noop(self):
        generate_variants()
        added, restored, deleted = generate_variants(incremental=True)
        self.assertEqual((added, restored, deleted), (0, 0, 0))
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)

    def test_incremental_after_combo_text_edit(self):
        generate_variants()
        Variant.objects.update(status=Variant.Status.OK)
        recompute_all_counts()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        combo.description += ' edited'
        combo.save()
        added, restored, deleted = generate_variants(incremental=True)
        self.assertEqual((added, restored, deleted), (0, 0, 0))
        self.assert_full_generation_is_noop()

    def test_incremental_restores_flagged_variants(self):
        generate_variants()
        Variant.objects.update(status=Variant.Status.OK)
        recompute_all_counts()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        combo.description = 'A new description'
        combo.save()
        flagged = list(combo.variants.values_list('id', flat=True))  # pyright: ignore[reportAttributeAccessIssue]
        Variant.objects.filter(id__in=flagged).update(status=Variant.Status.RESTORE)
        recompute_all_counts()
        added, restored, deleted = generate_variants(incremental=True)
        self.assertEqual(added, 0)
        self.assertEqual(restored, len(flagged))
        self.assertEqual(deleted, 0)
        for variant in Variant.objects.filter(id__in=flagged):
            self.assertEqual(variant.status, Variant.Status.NEW)
            self.assertIn(combo.description, variant.description)
        self.assert_full_generation_is_noop()

    def test_incremental_after_generator_demotion(self):
        generate_variants()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        combo.status = Combo.Status.DRAFT
        combo.save()
        generate_variants(incremental=True)
        self.assertFalse(Variant.objects.filter(of=combo).exists())
        self.assert_full_generation_is_noop()
        combo.status = Combo.Status.GENERATOR
        combo.save()
        added, restored, deleted = generate_variants(incremental=True)
        self.assertGreaterEqual(added, 1)
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        self.assert_full_generation_is_noop()

    def test_incremental_after_new_combo(self):
        generate_variants()
        new_combo = Combo.objects.create(mana_needed='{W}', description='new combo', status=Combo.Status.GENERATOR)
        new_combo.cardincombo_set.create(card_id=self.c7_id, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        new_combo.produces.add(self.f4_id)
        added, restored, deleted = generate_variants(incremental=True)
        self.assertEqual(added, 1)
        self.assertEqual(deleted, 0)
        self.assertTrue(Variant.objects.filter(of=new_combo).exists())
        self.assert_full_generation_is_noop()

    def test_incremental_after_feature_status_change(self):
        generate_variants()
        feature = Feature.objects.get(pk=self.f3_id)
        feature.status = Feature.Status.HIDDEN_UTILITY
        feature.save()
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()
        feature.status = Feature.Status.STANDALONE
        feature.save()
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()

    def test_incremental_after_card_feature_change(self):
        generate_variants()
        feature_of_card = FeatureOfCard.objects.create(card_id=self.c2_id, feature_id=self.f1_id, zone_locations=ZoneLocation.BATTLEFIELD)
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()
        feature_of_card.delete()
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()

    def test_incremental_after_combo_requirement_change(self):
        generate_variants()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR, cardincombo__isnull=False).first()  # type: ignore
        card_in_combo: CardInCombo = combo.cardincombo_set.first()  # type: ignore
        card_in_combo.quantity += 1
        card_in_combo.save()
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()

    def test_incremental_after_combo_deletion_falls_back_to_full(self):
        generate_variants()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        combo.delete()
        generate_variants(incremental=True)
        self.assert_full_generation_is_noop()

    def test_single_combo_generation_does_not_store_fingerprints(self):
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        generate_variants([combo.id])
        self.assertEqual(VariantGenerationFingerprints.objects.count(), 0)

    def _generate_capturing_metadata(self, **kwargs) -> dict[str, object]:
        captured = dict[str, object]()
        generate_variants(metadata=lambda key, value: captured.__setitem__(key, value), **kwargs)
        return captured

    def test_metadata_reports_not_incremental_on_fallback_to_full(self):
        captured = self._generate_capturing_metadata(incremental=True)
        self.assertIs(captured['incremental'], False)

    def test_metadata_reports_incremental_when_nothing_changed(self):
        generate_variants()
        captured = self._generate_capturing_metadata(incremental=True)
        self.assertIs(captured['incremental'], True)

    def test_metadata_reports_incremental_on_partial_regeneration(self):
        generate_variants()
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        combo.description += ' edited'
        combo.save()
        captured = self._generate_capturing_metadata(incremental=True)
        self.assertIs(captured['incremental'], True)

    def test_metadata_reports_not_incremental_on_full_generation(self):
        captured = self._generate_capturing_metadata()
        self.assertIs(captured['incremental'], False)

    def test_metadata_reports_not_incremental_on_selected_combos(self):
        combo: Combo = Combo.objects.filter(status=Combo.Status.GENERATOR).first()  # type: ignore
        captured = self._generate_capturing_metadata(combos=[combo.id])
        self.assertIs(captured['incremental'], False)


class ParallelGenerationTests(SpellbookTestCaseWithSeeding):
    def workers(self, count: int):
        '''Sizes the pools the way the deployment does, through the environment.'''
        resolve_workers.cache_clear()
        self.addCleanup(resolve_workers.cache_clear)
        return mock.patch.dict(os.environ, {WORKERS_ENV_VAR: str(count)})

    @skipUnless(parallelism_is_available(), 'parallel generation requires the fork start method and a non-daemonic process')
    def test_parallel_generation_matches_serial(self):
        with mock.patch.object(variants_generator, 'MIN_COMBOS_FOR_PARALLELISM', 1), self.workers(2):
            added, restored, deleted = generate_variants()
        self.assertEqual(added, self.expected_variant_count)
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        # A serial full generation over the parallel result must be a no-op
        with self.workers(1):
            added, restored, deleted = generate_variants()
        self.assertEqual((added, restored, deleted), (0, 0, 0))


class ParallelGenerationOverACycleTests(SpellbookTestCase):
    '''One graph is shared by every generator combo of a group, and the two paths take its combos in a
    different order: the workers chunk them, while the serial path walks them in sequence. Guards the two
    from drifting apart over a graph with a cycle, which is where they would drift first.

    It does not pin the cycle caching bug: merging the definitions of every combo recovers what an
    individual walk loses, so this passes with that bug present. ComboGraphCycleCachingTest is what pins
    it, one level down, where a walk's own result is visible.'''

    def setUp(self):
        super().setUp()
        self.setup_combo_graph({
            'A': ('f',),
            'B': ('g',),
            ('h', 'C'): ('f',),      # combo 1: needs h, produces f
            ('f', 'D'): ('h',),      # combo 2: needs f, produces h
            ('f', 'E'): ('k',),      # combo 3: needs f, produces k
            ('g', 'h'): ('m',),      # combo 4: reaches combo 2 through h
        })

    @skipUnless(parallelism_is_available(), 'parallel generation requires the fork start method and a non-daemonic process')
    def test_parallel_generation_matches_serial_over_a_cycle(self):
        data = Data()
        serial = get_variants_from_graph(data=data, workers=1)
        with mock.patch.object(variants_generator, 'MIN_COMBOS_FOR_PARALLELISM', 1):
            parallel = get_variants_from_graph(data=data, workers=2)
        self.assertEqual(serial, parallel)


class TextSourcesTestCase(SpellbookTestCase):
    '''A generator combo needing a feature, and the combos producing it, each writing its own texts.'''

    def setUp(self):
        super().setUp()
        self.mana = Feature.objects.create(name='IFMana', status=Feature.Status.HIDDEN_UTILITY)
        self.win = Feature.objects.create(name='IFWin', status=Feature.Status.STANDALONE)
        self.main_card = curated_card(name='Inclusion Main Card', type_line='Instant')

    def make_producer(self, card_name: str, feature: Feature, **texts) -> Combo:
        combo = Combo.objects.create(status=Combo.Status.UTILITY, **texts)
        card = curated_card(name=card_name, type_line='Creature - Elf')
        CardInCombo.objects.create(combo=combo, card=card, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        combo.produces.add(feature)
        return combo

    def make_main(self, feature: Feature, in_replacements: bool = True, **texts) -> Combo:
        combo = Combo.objects.create(status=Combo.Status.GENERATOR, **texts)
        CardInCombo.objects.create(combo=combo, card=self.main_card, order=1, zone_locations=ZoneLocation.HAND)
        FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, in_replacements=in_replacements)
        combo.produces.add(self.win)
        return combo


class FeatureInclusionTests(TextSourcesTestCase):
    '''End to end coverage of references to the key of the field they are in, which write that field, taken from
    the sources producing the mentioned feature, instead of leaving it to be appended.'''

    def make_sharing_main(self, producer_state: str, main_state: str) -> tuple[Combo, Card]:
        '''A card asked for by both a producer of IFMana and the main combo, so that a starting state of
        the main combo can name the state the producer asks the same card for.'''
        shared = curated_card(name='Inclusion Shared Card', type_line='Creature - Elf')
        producer = Combo.objects.create(status=Combo.Status.UTILITY)
        CardInCombo.objects.create(combo=producer, card=shared, order=1, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state=producer_state)
        producer.produces.add(self.mana)
        main = Combo.objects.create(status=Combo.Status.GENERATOR)
        CardInCombo.objects.create(combo=main, card=self.main_card, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(combo=main, card=shared, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state=main_state)
        FeatureNeededInCombo.objects.create(combo=main, feature=self.mana, order=1)
        main.produces.add(self.win)
        return main, shared

    def test_inclusion_writes_the_producer_text_in_place_of_appending_it(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana', notes='a note of the producer')
        main = self.make_main(self.mana, description='First, [[IFMana@description]], then win.', notes='a note of the main combo')

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        self.assertEqual(variant.description, 'First, make infinite mana, then win.')
        # the notes hold no inclusion, so they are appended the way they always were
        self.assertEqual(variant.notes, 'a note of the main combo\na note of the producer')

    def test_a_copy_dealt_to_no_row_is_written_in_place_too(self):
        '''The same card makes IFMana in two combos, with different attributes, so the variant holds two
        copies of it and the row needing one is dealt the first: the other, dealt to no row, is written
        where the reference of the row writes its copy instead of being appended, while names stay with
        the copy dealt.'''
        card = curated_card(name='Inclusion Mana Card', type_line='Creature - Elf')
        for attribute, description in (('Sorcery', 'make mana'), ('Nontoken', 'make mana with nontoken creatures')):
            producer = Combo.objects.create(status=Combo.Status.UTILITY, description=description)
            CardInCombo.objects.create(combo=producer, card=card, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
            FeatureProducedInCombo.objects.create(combo=producer, feature=self.mana).attributes.add(FeatureAttribute.objects.create(name=attribute))
        main = self.make_main(self.mana, description='Use [[IFMana]]: [[IFMana@description]].\nWin.')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'Use Inclusion Mana Card: make mana\nmake mana with nontoken creatures.\nWin.')

    def test_a_repeated_inclusion_repeats_the_text_and_consumes_the_producer_once(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        main = self.make_main(self.mana, description='[[IFMana@description]], and again [[IFMana@description]].')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'make infinite mana, and again make infinite mana.')

    def test_a_reference_writes_the_whole_subtree_and_the_references_inside_it(self):
        top = Feature.objects.create(name='IFTop', status=Feature.Status.HIDDEN_UTILITY)
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        middle = Combo.objects.create(status=Combo.Status.UTILITY, description='to get there, [[IFMana@description]]')
        FeatureNeededInCombo.objects.create(combo=middle, feature=self.mana, order=1)
        middle.produces.add(top)
        main = self.make_main(top, description='First, [[IFTop@description]], then win.')

        self.generate_variants()

        # the subtree of IFTop holds the producer of IFMana too, which the middle text references again:
        # an explicit reference writes what it names, duplicates included, and none of it is appended
        self.assertEqual(Variant.objects.get(of=main).description, 'First, make infinite mana\nto get there, make infinite mana, then win.')

    def test_a_text_never_includes_itself(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana, description='a loop over [[IFMana@description]]')
        main = self.make_main(self.mana, description='First, win.')

        self.generate_variants()

        # the producer does not need what it produces, so its own reference is not one it can resolve
        variant = Variant.objects.get(of=main)
        self.assertEqual(variant.description, 'First, win.\na loop over [[IFMana@description]]')
        self.assertEqual(Combo.objects.get(id=producer.id).description, 'a loop over [[IFMana@description]]')

    def test_a_reference_to_a_feature_not_needed_stays_as_written(self):
        '''The admin refuses it, so it is a text written before that, which an editor has to see to fix.'''
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        main = self.make_main(self.mana, description='First [[IFUnknown@description]], then [[IFUnknown]] and [[IFUnknown@sac step]].')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'First [[IFUnknown@description]], then [[IFUnknown]] and [[IFUnknown@sac step]].\nmake infinite mana')

    def test_an_unresolvable_inclusion_is_deleted_alone(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        main = self.make_main(self.mana, description='First[[IFMana$Unknown@description]], then win[[IFMana$Unknown@description]].\nGain 3 life.')

        self.generate_variants()

        # nothing was selected, so each inclusion goes away leaving the separators after it, while the
        # producer text, which none of them consumed, is appended
        self.assertEqual(Variant.objects.get(of=main).description, 'First, then win.\nGain 3 life.\nmake infinite mana')

    def test_an_inclusion_of_producers_writing_nothing_is_deleted_alone(self):
        outlet_mana = Feature.objects.create(name='IFOutletMana', status=Feature.Status.CONTEXTUAL)
        outlet_step = Feature.objects.create(name='IFOutletStep', status=Feature.Status.CONTEXTUAL)
        main = self.make_main(outlet_mana, description='Sacrifice it[[IFOutletMana@description]].\nGain 3 life.\n[[IFOutletStep@description]]')
        FeatureNeededInCombo.objects.create(combo=main, feature=outlet_step, order=2)
        for card_name, mana_description, step_description in (
            ('Inclusion Mana Outlet', ', adding one mana', ''),
            ('Inclusion Step Outlet', '', 'Resolve its ability.'),
        ):
            card = curated_card(name=card_name, type_line='Creature - Bird')
            card.featureofcard_set.create(feature=outlet_mana, zone_locations=ZoneLocation.BATTLEFIELD, description=mana_description)
            card.featureofcard_set.create(feature=outlet_step, zone_locations=ZoneLocation.BATTLEFIELD, description=step_description)

        self.generate_variants()

        variants = Variant.objects.filter(of=main)
        self.assertEqual(variants.get(uses__name='Inclusion Mana Outlet').description, 'Sacrifice it, adding one mana.\nGain 3 life.')
        self.assertEqual(variants.get(uses__name='Inclusion Step Outlet').description, 'Sacrifice it.\nGain 3 life.\nResolve its ability.')

    def test_a_deleted_inclusion_takes_the_line_it_was_alone_on(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        main = self.make_main(self.mana, description='First.\n[[IFMana$9@description]]\nThen win.')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'First.\nThen win.\nmake infinite mana')

    def test_only_a_line_left_empty_by_a_deletion_is_dropped(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description='First.\n\n [[IFMana$Unknown@description]] \nThen win.', notes='A note.\n\nAnother note.')

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        self.assertEqual(variant.description, 'First.\n\nThen win.')
        self.assertEqual(variant.notes, 'A note.\n\nAnother note.')

    def test_an_inclusion_resolves_the_replacements_of_the_text_it_comes_from(self):
        untapper = Feature.objects.create(name='IFUntapper', status=Feature.Status.HIDDEN_UTILITY)
        untapper_card = curated_card(name='Inclusion Untapper Card', type_line='Creature - Elf')
        untapper_card.featureofcard_set.create(feature=untapper, zone_locations=ZoneLocation.BATTLEFIELD)
        producer = self.make_producer('Inclusion Mana Card', self.mana, description='untap it with [[IFUntapper]] for infinite mana')
        FeatureNeededInCombo.objects.create(combo=producer, feature=untapper, order=1, in_replacements=False)
        main = self.make_main(self.mana, description='First, [[IFMana@description]], then win with [[IFMana]].')

        self.generate_variants()

        self.assertEqual(
            Variant.objects.get(of=main).description,
            'First, untap it with Inclusion Untapper Card for infinite mana, then win with Inclusion Mana Card.',
        )

    def test_a_card_feature_is_a_producer_of_its_own(self):
        card = curated_card(name='Inclusion Feature Card', type_line='Creature - Elf')
        FeatureOfCard.objects.create(card=card, feature=self.mana, zone_locations=ZoneLocation.BATTLEFIELD, easy_prerequisites='untap it first')
        main = self.make_main(self.mana, easy_prerequisites='To start, [[IFMana@easy_prerequisites]].')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).easy_prerequisites, 'To start, untap it first.')

    def make_attributed_main(self, description: str) -> Combo:
        '''A main combo needing IFMana twice, first with Landfall, then with Untapper Effect, each
        produced by a combo of its own.'''
        landfall = FeatureAttribute.objects.create(name='Landfall')
        untapper = FeatureAttribute.objects.create(name='Untapper Effect')
        for card_name, attribute, producer_description in (
            ('Inclusion Landfall Card', landfall, 'play a land'),
            ('Inclusion Untapper Card', untapper, 'untap it'),
        ):
            producer = self.make_producer(card_name, self.mana, description=producer_description)
            produced = producer.featureproducedincombo_set.get(feature=self.mana)
            produced.attributes.add(attribute)
        main = Combo.objects.create(status=Combo.Status.GENERATOR, description=description)
        CardInCombo.objects.create(combo=main, card=self.main_card, order=1, zone_locations=ZoneLocation.HAND)
        needs_landfall = FeatureNeededInCombo.objects.create(combo=main, feature=self.mana, order=1)
        needs_landfall.any_of_attributes.add(landfall)
        needs_untapper = FeatureNeededInCombo.objects.create(combo=main, feature=self.mana, order=2)
        needs_untapper.any_of_attributes.add(untapper)
        main.produces.add(self.win)
        return main

    def test_a_selector_leaves_the_producers_it_does_not_pick_appended(self):
        main = self.make_attributed_main('First, [[IFMana$Landfall@description]], then win.')

        self.generate_variants()

        variant = Variant.objects.get(of=main)
        # the picked producer is written in place, the other one is still appended
        self.assertEqual(variant.description, 'First, play a land, then win.\nuntap it')
        # and the positional selector points at the same producer the replacement one does
        main.description = 'First, [[IFMana$1@description]], then win.'
        main.save()
        self.generate_variants()
        self.assertEqual(Variant.objects.get(of=main).description, 'First, play a land, then win.\nuntap it')

    def test_an_alias_includes_the_feature_it_was_given_to(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='Tap it for infinite mana.')
        main = self.make_main(self.mana, description=f'Cast [[IFMana|mana]].\n{format_alias_reference("mana", "description")}\nWin.')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'Cast Inclusion Mana Card.\nTap it for infinite mana.\nWin.')

    def test_an_alias_includes_what_its_selector_picked(self):
        main = self.make_attributed_main(f'With [[IFMana$Landfall|land]], {format_alias_reference("land", "description")}, then [[IFMana$2@description]].')

        self.generate_variants()

        self.assertEqual(Variant.objects.get(of=main).description, 'With Inclusion Landfall Card, play a land, then untap it.')

    def test_an_inclusion_in_a_starting_card_state_writes_the_state_of_its_producer(self):
        main, shared = self.make_sharing_main('tapped', 'untapped, [[IFMana@battlefield_card_state]]')

        self.generate_variants()

        card_in_variant = Variant.objects.get(of=main).cardinvariant_set.get(card=shared)
        # the state of the producer is written where it is mentioned, instead of being merged after it
        self.assertEqual(card_in_variant.battlefield_card_state, 'untapped, tapped')

    def test_an_unresolvable_inclusion_in_a_starting_card_state_is_deleted(self):
        main, shared = self.make_sharing_main('tapped', 'in play[[IFMana$Unknown@battlefield_card_state]], untapped')

        self.generate_variants()

        card_in_variant = Variant.objects.get(of=main).cardinvariant_set.get(card=shared)
        self.assertEqual(card_in_variant.battlefield_card_state, 'in play, untapped and tapped')


class DictionaryTests(TextSourcesTestCase):
    '''What a needed feature brings to a variant follows the rows on the way: a needed row out of
    replacements keeps the texts of whatever the variant holds only to satisfy it out of the variant,
    unless a text references them, a produced row replaces what its producer writes for its feature with
    the texts it fills and the attributes it holds, and the texts of the combo owning a row still
    reference the feature whole.'''

    def setUp(self):
        super().setUp()
        self.spell = Feature.objects.create(name='IFSpell', status=Feature.Status.PUBLIC_UTILITY)
        self.untapper = Feature.objects.create(name='IFUntapper', status=Feature.Status.HIDDEN_UTILITY)

    def make_card_producer(self, card_name: str, feature: Feature, attributes: dict | None = None, **texts) -> Card:
        '''A card producing the feature with the given texts, and the given attributes holding their text, if any.'''
        card = curated_card(name=card_name, type_line='Sorcery')
        save_dictionary(FeatureOfCard.objects.create(card=card, feature=feature, zone_locations=ZoneLocation.HAND, **texts), attributes or {})
        return card

    def variant_of(self, main: Combo) -> Variant:
        self.generate_variants()
        return Variant.objects.get(of=main)

    def test_an_attribute_holds_the_text_a_combo_writes_as_its_key(self):
        '''A producer gives an attribute a text or none, and a combo writes it where it references the
        attribute as a key, whether or not its row requires the attribute: requiring it only keeps out the
        producers without it.'''
        self.make_card_producer('Valued Spell Card', self.spell, {'effect': ', adding {C}'})
        self.make_card_producer('Tagged Spell Card', self.spell, {'effect': None})
        self.make_card_producer('Untagged Spell Card', self.spell)
        main = self.make_main(self.spell, description='Cast [[IFSpell]][[IFSpell@effect]].')

        def descriptions() -> dict[str, str]:
            self.generate_variants()
            return {variant.uses.exclude(id=self.main_card.id).get().name: variant.description for variant in Variant.objects.filter(of=main)}

        tagged = {'Valued Spell Card': 'Cast Valued Spell Card, adding {C}.', 'Tagged Spell Card': 'Cast Tagged Spell Card.'}
        self.assertEqual(descriptions(), {**tagged, 'Untagged Spell Card': 'Cast Untagged Spell Card.'})
        main.featureneededincombo_set.get().all_of_attributes.add(FeatureAttribute.objects.get(name='effect'))
        self.assertEqual(descriptions(), tagged)

    def test_a_card_cast_for_free_writes_none_of_its_texts(self):
        self.make_card_producer('Free Spell Card', self.spell, mana_needed='{5}{U}{U}', easy_prerequisites='Free Spell Card in hand', notes='a note of the spell')
        main = self.make_main(self.spell, in_replacements=False, mana_needed='{1}', description='Cast [[IFSpell]] for free.')

        variant = self.variant_of(main)

        self.assertEqual(variant.mana_needed, '{1}')
        self.assertEqual(variant.easy_prerequisites, '')
        self.assertEqual(variant.notes, '')
        self.assertEqual(variant.description, 'Cast Free Spell Card for free.')

    def test_a_text_left_out_is_written_where_referenced(self):
        self.make_card_producer('Free Spell Card', self.spell, mana_needed='{5}{U}{U}', easy_prerequisites=', with Free Spell Card in hand')
        main = self.make_main(self.spell, in_replacements=False, easy_prerequisites='Start[[IFSpell@easy_prerequisites]].')

        variant = self.variant_of(main)

        self.assertEqual(variant.easy_prerequisites, 'Start, with Free Spell Card in hand.')
        self.assertEqual(variant.mana_needed, '')

    def test_what_a_producer_left_out_needs_writes_nothing_either(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana, notes='a note of the producer')
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.untapper, order=1, in_replacements=False)
        untapper = self.make_producer('Inclusion Untapper Card', self.untapper, notes='a note of the untapper')
        FeatureNeededInCombo.objects.create(combo=untapper, feature=self.spell, order=1)
        self.make_card_producer('Free Spell Card', self.spell, notes='a note of the spell')
        main = self.make_main(self.mana, notes='a note of the main combo', description='Win with [[IFMana]].')

        variant = self.variant_of(main)

        self.assertEqual(variant.notes, 'a note of the main combo\na note of the producer')
        self.assertEqual(variant.description, 'Win with Inclusion Mana Card.')

    def test_a_producer_needed_elsewhere_writes_by_default(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana, notes='a note of the producer')
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.spell, order=1, in_replacements=False)
        self.make_card_producer('Free Spell Card', self.spell, notes='a note of the spell')
        main = self.make_main(self.mana, notes='a note of the main combo')
        FeatureNeededInCombo.objects.create(combo=main, feature=self.spell, order=2)

        self.assertEqual(self.variant_of(main).notes, 'a note of the spell\na note of the main combo\na note of the producer')

    def test_a_producer_of_a_result_writes_by_default(self):
        '''The variant displays what the producer makes, so it explains how, whatever the row asks.'''
        infinite = Feature.objects.create(name='IFInfinite', status=Feature.Status.STANDALONE)
        self.make_producer('Inclusion Infinite Card', infinite, notes='a note of the producer')
        main = self.make_main(infinite, in_replacements=False, notes='a note of the main combo')

        self.assertEqual(self.variant_of(main).notes, 'a note of the main combo\na note of the producer')

    def make_result_main(self, *rows_texts: dict) -> Combo:
        '''A generator needing IFInfinite from a producer paying {2} besides the {B} of the spell it needs,
        which also makes a result of its own for each texts after the first, each produced row taking
        its texts in turn.'''
        infinite = Feature.objects.create(name='IFInfinite', status=Feature.Status.STANDALONE)
        producer = self.make_producer('Inclusion Infinite Card', infinite, mana_needed='{2}', notes='a note of the producer')
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.spell, order=1)
        self.make_card_producer('Free Spell Card', self.spell, mana_needed='{B}')
        for position in range(1, len(rows_texts)):
            producer.produces.add(Feature.objects.create(name=f'IFResult {position}', status=Feature.Status.STANDALONE))
        for row, texts in zip(producer.featureproducedincombo_set.order_by('id'), rows_texts):
            save_dictionary(row, texts)
        return self.make_main(infinite, mana_needed='{U}', notes='a note of the main combo', description='Pay [[IFInfinite@mana_needed]].')

    def test_a_result_row_text_replaces_what_its_producer_writes(self):
        '''The variant writes what the producer provides for the result, as a combo needing it reads.'''
        variant = self.variant_of(self.make_result_main({'mana_needed': '{1}'}))

        self.assertEqual((variant.mana_needed, variant.description), ('{1}{U}', 'Pay {1}.'))
        self.assertEqual(variant.notes, 'a note of the main combo\na note of the producer')

    def test_results_writing_a_text_differently_write_each_text(self):
        variant = self.variant_of(self.make_result_main({'notes': 'how it loops'}, {'notes': 'how it ends'}))

        self.assertEqual(variant.notes, 'a note of the main combo\nhow it loops\nhow it ends')

    def test_a_result_row_text_keeps_the_producer_for_its_other_results(self):
        variant = self.variant_of(self.make_result_main({'notes': 'how it loops'}, {}))

        self.assertEqual(variant.notes, 'a note of the main combo\na note of the producer\nhow it loops')

    def test_a_generator_row_text_replaces_what_the_generator_writes(self):
        self.make_producer('Inclusion Mana Card', self.mana, notes='a note of the producer')
        main = self.make_main(self.mana, notes='a note of the main combo')
        main.featureproducedincombo_set.update(notes='how it wins')

        self.assertEqual(self.variant_of(main).notes, 'how it wins')

    def test_the_mana_left_out_is_not_merged(self):
        self.make_producer('Inclusion Mana Card', self.spell, mana_needed='{X}{U} for each copy')
        main = self.make_main(self.spell, in_replacements=False, mana_needed='{1}')

        variant = self.variant_of(main)

        self.assertEqual(variant.mana_needed, '{1}')

    def test_the_mana_of_a_card_feature_left_out_is_not_merged(self):
        self.make_card_producer('Free Spell Card', self.spell, mana_needed='{X}{U} for each copy')
        main = self.make_main(self.spell, in_replacements=False, mana_needed='{1}')

        variant = self.variant_of(main)

        self.assertEqual(variant.mana_needed, '{1}')

    def each_turn_main(self, mana_needed: str) -> Combo:
        '''A token maker paying {2}{R} each turn, and a generator paying the costs of an extra turn spell
        and of a card ending the turn, which give one cost for each turn and one for a single time.'''
        extra_turn = Feature.objects.create(name='Extra Turn Spells with "Lose the Game" Clauses', status=Feature.Status.PUBLIC_UTILITY)
        end_turn = Feature.objects.create(name='Card with "End the turn"', status=Feature.Status.PUBLIC_UTILITY)
        self.make_card_producer('Extra Turn Card', extra_turn, {'each-turn-cost': '{1}{R}{W} each turn', 'one-time-cost': '{1}{R}{W}'})
        self.make_card_producer('End Turn Card', end_turn, {'each-turn-cost': '{1} each turn', 'one-time-cost': '{1}'})
        self.make_producer('Token Maker Card', self.mana, mana_needed='{2}{R} each turn')
        main = self.make_main(self.mana, mana_needed=mana_needed)
        FeatureNeededInCombo.objects.create(combo=main, feature=extra_turn, order=2)
        FeatureNeededInCombo.objects.create(combo=main, feature=end_turn, order=3)
        return main

    def test_costs_paid_each_turn_sum_into_one(self):
        main = self.each_turn_main('[[Extra Turn Spells with "Lose the Game" Clauses@each-turn-cost]][[Card with "End the turn"@each-turn-cost]]')

        self.assertEqual(self.variant_of(main).mana_needed, '{4}{R}{R}{W} each turn')

    def test_one_time_costs_stay_apart_from_the_costs_paid_each_turn(self):
        main = self.each_turn_main('[[Extra Turn Spells with "Lose the Game" Clauses@one-time-cost]][[Card with "End the turn"@one-time-cost]]')

        self.assertEqual(self.variant_of(main).mana_needed, '{2}{R}{W} plus {2}{R} each turn')

    def test_a_mana_text_can_start_with_a_reference(self):
        self.make_card_producer('Copy Spell Card', self.spell, mana_needed='{2}{U}')
        main = self.make_main(self.spell, in_replacements=False, mana_needed='[[IFSpell@mana_needed]] each turn')

        self.assertEqual(self.variant_of(main).mana_needed, '{2}{U} each turn')

    def test_a_cost_written_before_a_reference_adds_to_it(self):
        self.make_card_producer('Copy Spell Card', self.spell, mana_needed='{2}{U}')
        main = self.make_main(self.spell, in_replacements=False, mana_needed='{1}[[IFSpell@mana_needed]] each turn')

        self.assertEqual(self.variant_of(main).mana_needed, '{3}{U} each turn')

    def test_a_reference_to_mana_needed_elsewhere_writes_no_marks(self):
        self.make_card_producer('Copy Spell Card', self.spell, mana_needed='{2}{U}')
        main = self.make_main(self.spell, in_replacements=False, description='Pay [[IFSpell@mana_needed]][[IFSpell@mana_needed]].')

        self.assertEqual(self.variant_of(main).description, 'Pay {2}{U}{2}{U}.')

    def test_a_reference_in_a_text_left_out_takes_nothing(self):
        '''The producer of IFMana is left out, so the untapper text it references is appended instead.'''
        producer = self.make_producer('Inclusion Mana Card', self.mana, notes='untap it: [[IFUntapper@notes]]')
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.untapper, order=1)
        self.make_card_producer('Inclusion Untapper Card', self.untapper, notes='a note of the untapper')
        main = self.make_main(self.mana, in_replacements=False, notes='a note of the main combo')
        FeatureNeededInCombo.objects.create(combo=main, feature=self.untapper, order=2)

        self.assertEqual(self.variant_of(main).notes, 'a note of the untapper\na note of the main combo')

    def test_a_card_left_out_still_starts_where_its_feature_asks(self):
        card = curated_card(name='Milled Spell Card', type_line='Creature - Elf')
        FeatureOfCard.objects.create(card=card, feature=self.spell, zone_locations=ZoneLocation.GRAVEYARD, graveyard_card_state='milled', notes='a note of the spell')
        main = self.make_main(self.spell, in_replacements=False)

        variant = self.variant_of(main)

        card_in_variant = variant.cardinvariant_set.get(card=card)
        self.assertEqual((card_in_variant.zone_locations, card_in_variant.graveyard_card_state), (ZoneLocation.GRAVEYARD, 'milled'))
        self.assertEqual(variant.notes, '')

    def test_a_custom_key_of_a_card_feature(self):
        self.make_card_producer('Free Spell Card', self.spell, {'sac activation': 'Activate it by sacrificing'})
        main = self.make_main(self.spell, description='[[IFSpell@sac activation]] a creature.')

        self.assertEqual(self.variant_of(main).description, 'Activate it by sacrificing a creature.')

    def test_a_missing_key_is_deleted_with_the_line_it_leaves_empty(self):
        self.make_card_producer('Free Spell Card', self.spell, {'sac activation': 'Activate it'})
        main = self.make_main(self.spell, description='First.\n[[IFSpell@sac step]]\nThen[[IFSpell@mana resolution]] win.')

        self.assertEqual(self.variant_of(main).description, 'First.\nThen win.')

    def test_a_key_of_another_field_is_written_inline_and_still_appended(self):
        self.make_card_producer('Free Spell Card', self.spell, mana_needed='{5}{U}{U}')
        main = self.make_main(self.spell, description='Pay [[IFSpell@mana_needed]] to cast it.')

        variant = self.variant_of(main)

        self.assertEqual(variant.description, 'Pay {5}{U}{U} to cast it.')
        self.assertEqual(variant.mana_needed, '{5}{U}{U}')

    def test_custom_keys_merge_through_the_combos_on_the_way(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana)
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.untapper, order=1)
        self.make_card_producer('Inclusion Untapper Card', self.untapper, {'untap step': 'untap it', 'extras': 'twice'})
        main = self.make_main(self.mana, description='[[IFMana@untap step]] [[IFMana@extras]].')

        self.assertEqual(self.variant_of(main).description, 'untap it twice.')

    def test_a_produced_row_replaces_an_attribute_of_what_its_producer_brings(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana)
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.untapper, order=1)
        save_dictionary(producer.featureproducedincombo_set.get(), {'untap step': 'untap it with [[IFUntapper]]'})
        self.make_card_producer('Inclusion Untapper Card', self.untapper, {'untap step': 'untap it', 'extras': 'twice'})
        main = self.make_main(self.mana, description='[[IFMana@untap step]] [[IFMana@extras]].')

        self.assertEqual(self.variant_of(main).description, 'untap it with Inclusion Untapper Card twice.')

    def test_a_produced_row_gives_its_feature_attributes(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana)
        FeatureNeededInCombo.objects.create(combo=producer, feature=self.untapper, order=1)
        save_dictionary(producer.featureproducedincombo_set.get(), {'step': 'tap [[IFUntapper]]'})
        self.make_card_producer('Inclusion Untapper Card', self.untapper)
        main = self.make_main(self.mana, description='Use [[IFMana]]: [[IFMana@step]].')

        self.assertEqual(self.variant_of(main).description, 'Use Inclusion Mana Card and Inclusion Untapper Card: tap Inclusion Untapper Card.')

    def test_names_join_as_a_sentence(self):
        producer = self.make_producer('Inclusion Mana Card', self.mana)
        CardInCombo.objects.create(combo=producer, card=curated_card(name='Inclusion Second Card', type_line='Artifact'), order=2, zone_locations=ZoneLocation.BATTLEFIELD)
        main = self.make_main(self.mana, description='Combine [[IFMana]].')

        self.assertEqual(self.variant_of(main).description, 'Combine Inclusion Mana Card and Inclusion Second Card.')

    def test_each_source_is_walked_once_per_way(self):
        '''The shape of the infinite mana conversions: every level is produced by two combos needing the
        level below, so a way to the top holds two to the power of the levels paths, which only a walk
        visiting each combo once gets through, as this one does at once.'''
        levels = [self.mana, *(Feature.objects.create(name=f'IFLevel {level}', status=Feature.Status.HIDDEN_UTILITY) for level in range(1, 21))]
        self.make_producer('Inclusion Mana Card', self.mana, description='make infinite mana')
        for below, above in zip(levels, levels[1:]):
            for side in ('left', 'right'):
                converter = Combo.objects.create(status=Combo.Status.UTILITY, description=f'convert {below.name} on the {side}')
                FeatureNeededInCombo.objects.create(combo=converter, feature=below, order=1)
                converter.produces.add(above)
        main = self.make_main(levels[-1], description='Use [[IFLevel 20@description]].')

        description = self.variant_of(main).description

        self.assertIn('make infinite mana', description)
        self.assertIn('convert IFLevel 19 on the right', description)
        self.assertEqual(description.count('convert IFMana on the left'), 1)


class LineReferenceTests(TextSourcesTestCase):
    '''End to end coverage of line references, which point at a line of the text they are written in
    and are replaced with the number that line ends up at in the variant.'''

    def description_of(self, main: Combo) -> str:
        self.generate_variants()
        return Variant.objects.get(of=main).description

    def test_a_reference_follows_its_line_past_the_inclusions_around_it(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='X')
        text = f'A\n[[IFMana$Unknown@description]]\n[[IFMana@description]]\n[[IFMana$Other@description]]\nRepeat from step {format_line_reference(3)}.'
        main = self.make_main(self.mana, description=text)

        self.assertEqual(self.description_of(main), 'A\nX\nRepeat from step 2.')
        self.assertEqual(Combo.objects.get(id=main.id).description, text)

    def test_a_deletion_inside_a_line_keeps_its_line(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'Cast it[[IFMana$Unknown@description]].\nTap it.\nRepeat from step {format_line_reference(2)}.')

        self.assertEqual(self.description_of(main), 'Cast it.\nTap it.\nRepeat from step 2.')

    def test_relative_references_count_from_their_own_line(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'[[IFMana$Unknown@description]]\nIf needed, jump to step {format_line_reference(2, "+")}.\nTap it.\nUntap it.\nRepeat from step {format_line_reference(2, "-")}.')

        self.assertEqual(self.description_of(main), 'If needed, jump to step 3.\nTap it.\nUntap it.\nRepeat from step 2.')

    def test_a_line_expanding_into_several_is_referenced_by_its_first(self):
        self.make_producer('Inclusion Mana Card', self.mana, description='Tap it.\nUntap it.')
        main = self.make_main(self.mana, description=f'Cast it.\n[[IFMana@description]]\nRepeat from step {format_line_reference(2)}.\nStop at step {format_line_reference(1, "-")}.')

        self.assertEqual(self.description_of(main), 'Cast it.\nTap it.\nUntap it.\nRepeat from step 2.\nStop at step 4.')

    def test_an_appended_text_counts_the_lines_before_it(self):
        self.make_producer('Inclusion Mana Card', self.mana, description=f'Tap it.\nUntap it.\nRepeat from step {format_line_reference(1)}.')
        main = self.make_main(self.mana, description='Cast it.\nWin.')

        self.assertEqual(self.description_of(main), 'Cast it.\nWin.\nTap it.\nUntap it.\nRepeat from step 3.')

    def test_a_reference_in_an_included_text_follows_it_where_it_is_included(self):
        self.make_producer('Inclusion Mana Card', self.mana, description=f'Tap it.\nUntap it, then go back to step {format_line_reference(1, "-")}.')
        main = self.make_main(self.mana, description='Cast it.\n[[IFMana@description]]\nWin.')

        self.assertEqual(self.description_of(main), 'Cast it.\nTap it.\nUntap it, then go back to step 2.\nWin.')

    def test_a_deleted_line_is_referenced_by_the_one_taking_its_place(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'Cast it.\n[[IFMana$Unknown@description]]\nTap it.\nRepeat from step {format_line_reference(2)}.')

        self.assertEqual(self.description_of(main), 'Cast it.\nTap it.\nRepeat from step 2.')

    def test_a_text_included_twice_resolves_each_copy_on_its_own(self):
        self.make_producer('Inclusion Mana Card', self.mana, description=f'Tap it.\nRepeat from step {format_line_reference(1, "-")}.')
        main = self.make_main(self.mana, description='[[IFMana@description]]\n[[IFMana@description]]')

        self.assertEqual(self.description_of(main), 'Tap it.\nRepeat from step 1.\nTap it.\nRepeat from step 3.')

    def test_a_reference_outside_of_its_text_is_left_as_written(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'Tap it.\nRepeat from step {format_line_reference(5)} or {format_line_reference(2, "-")}.')

        self.assertEqual(self.description_of(main), f'Tap it.\nRepeat from step {format_line_reference(5)} or {format_line_reference(2, "-")}.')

    def test_a_trimmed_text_moves_its_references_up(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'\n[[IFMana$Unknown@description]]\nTap it.\nRepeat from step {format_line_reference(3)}.')

        self.assertEqual(self.description_of(main), 'Tap it.\nRepeat from step 1.')

    def test_a_line_vanishing_at_the_end_of_its_text_is_referenced_by_its_last_line(self):
        self.make_producer('Inclusion Mana Card', self.mana)
        main = self.make_main(self.mana, description=f'Tap it.\nRepeat until step {format_line_reference(1, "+")}.\n[[IFMana$Unknown@description]]')

        self.assertEqual(self.description_of(main), 'Tap it.\nRepeat until step 2.')

    def test_a_feature_named_like_a_number_is_no_line_reference(self):
        number = Feature.objects.create(name='3', status=Feature.Status.HIDDEN_UTILITY)
        self.make_producer('Inclusion Number Card', number, description='make three mana')
        main = self.make_main(number, description=f'Cast it.\n{format_feature_reference("3", key="description")}\nRepeat from step {format_line_reference(2)}.')

        self.assertEqual(self.description_of(main), 'Cast it.\nmake three mana\nRepeat from step 2.')


class IngredientOrderTests(SpellbookTestCase):
    '''A variant lists its least replaceable ingredients first: the ones of its generator combos, then the
    ones satisfying their needed rows, depth by depth, in the order the combos list them. The cards are
    created in an order their numbers alone would list differently.'''

    def setUp(self):
        super().setUp()
        self.result = Feature.objects.create(name='Order Result', status=Feature.Status.STANDALONE)

    def cards(self, *names: str) -> dict[str, Card]:
        return {name: curated_card(name=name, type_line='Creature') for name in names}

    def feature(self, name: str) -> Feature:
        return Feature.objects.create(name=name, status=Feature.Status.HIDDEN_UTILITY)

    def combo(self, status: str, cards: list[Card], needs: tuple[Feature, ...], produces: tuple[Feature, ...], templates: tuple[Template, ...]) -> Combo:
        combo = Combo.objects.create(status=status)
        for order, card in enumerate(cards, start=1):
            CardInCombo.objects.create(combo=combo, card=card, order=order, zone_locations=ZoneLocation.BATTLEFIELD)
        for order, template in enumerate(templates, start=1):
            combo.templateincombo_set.create(template=template, order=order, zone_locations=ZoneLocation.BATTLEFIELD)
        for order, feature in enumerate(needs, start=1):
            FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=order)
        combo.produces.add(*produces)
        return combo

    def generator(self, cards: list[Card], *needs: Feature, templates: tuple[Template, ...] = ()) -> Combo:
        return self.combo(Combo.Status.GENERATOR, cards, needs, (self.result,), templates)

    def utility(self, cards: list[Card], *produces: Feature, needs: tuple[Feature, ...] = (), templates: tuple[Template, ...] = ()) -> Combo:
        return self.combo(Combo.Status.UTILITY, cards, needs, produces, templates)

    def variant_of(self, generator: Combo) -> Variant:
        self.generate_variants()
        return Variant.objects.get(of=generator)

    def card_names(self, generator: Combo) -> list[str]:
        return [use.card.name for use in self.variant_of(generator).cardinvariant_set.order_by('order')]

    def test_a_generator_keeps_its_own_order(self):
        c = self.cards('B', 'A')
        generator = self.generator([c['A'], c['B']])
        self.assertEqual(self.card_names(generator), ['A', 'B'])

    def test_utility_combos_follow_the_rows_needing_them(self):
        c = self.cards('E', 'F', 'A', 'B', 'C')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        self.utility([c['B'], c['C']], first)
        self.utility([c['E'], c['F']], second)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'B', 'C', 'E', 'F'])

    def test_a_combo_needed_by_a_utility_combo_comes_after_it(self):
        c = self.cards('C', 'D', 'A', 'B')
        outer, inner = self.feature('Order Outer'), self.feature('Order Inner')
        self.utility([c['C'], c['D']], inner)
        self.utility([c['B']], outer, needs=(inner,))
        generator = self.generator([c['A']], outer)
        self.assertEqual(self.card_names(generator), ['A', 'B', 'C', 'D'])

    def test_features_of_cards_follow_the_rows_needing_them(self):
        c = self.cards('Z', 'Y', 'A')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        FeatureOfCard.objects.create(card=c['Y'], feature=first, zone_locations=ZoneLocation.BATTLEFIELD)
        FeatureOfCard.objects.create(card=c['Z'], feature=second, zone_locations=ZoneLocation.BATTLEFIELD)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'Y', 'Z'])

    def test_a_feature_of_a_card_is_met_like_a_one_card_combo(self):
        c = self.cards('B', 'Y', 'A')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        FeatureOfCard.objects.create(card=c['Y'], feature=first, zone_locations=ZoneLocation.BATTLEFIELD)
        self.utility([c['B']], second)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'Y', 'B'])

    def test_a_card_shared_by_two_combos_keeps_its_place(self):
        c = self.cards('X', 'C', 'A', 'B')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        self.utility([c['B'], c['X']], first)
        self.utility([c['X'], c['C']], second)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'B', 'X', 'C'])

    def test_deeper_requirements_come_after_shallower_ones(self):
        c = self.cards('X', 'C', 'A', 'B')
        first, second, deeper = self.feature('Order F1'), self.feature('Order F2'), self.feature('Order F3')
        self.utility([c['X']], deeper)
        self.utility([c['B']], first, needs=(deeper,))
        self.utility([c['C']], second)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'B', 'C', 'X'])

    def test_a_combo_adding_results_does_not_move_its_cards(self):
        c = self.cards('C', 'A', 'B')
        needed = self.feature('Order F1')
        extra = Feature.objects.create(name='Order Extra Result', status=Feature.Status.STANDALONE)
        self.utility([c['B'], c['C']], needed)
        self.utility([c['C']], extra)
        generator = self.generator([c['A']], needed)
        self.assertEqual(self.card_names(generator), ['A', 'B', 'C'])

    def test_the_most_compact_producer_of_a_row_comes_first(self):
        c = self.cards('B', 'C', 'Y', 'A')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        FeatureOfCard.objects.create(card=c['Y'], feature=first, zone_locations=ZoneLocation.BATTLEFIELD)
        self.utility([c['B'], c['C']], first)
        self.utility([c['Y'], c['B'], c['C']], second)
        generator = self.generator([c['A']], first, second)
        self.assertEqual(self.card_names(generator), ['A', 'Y', 'B', 'C'])

    def test_templates_follow_the_same_walk(self):
        c = self.cards('C', 'B', 'A')
        first_template = Template.objects.create(name='Order Template One')
        second_template = Template.objects.create(name='Order Template Two')
        first, second = self.feature('Order F1'), self.feature('Order F2')
        self.utility([c['B']], first, templates=(first_template,))
        self.utility([c['C']], second, templates=(second_template,))
        generator = self.generator([c['A']], first, second)
        variant = self.variant_of(generator)
        self.assertEqual([requirement.template.name for requirement in variant.templateinvariant_set.order_by('order')], ['Order Template One', 'Order Template Two'])
        self.assertEqual([use.card.name for use in variant.cardinvariant_set.order_by('order')], ['A', 'B', 'C'])


class CommanderTests(SpellbookTestCase):
    def setUp(self):
        super().setUp()
        self.legend = curated_card(name='Legend', identity='W', type_line='Legendary Creature — Human', mana_value=3)
        self.other = curated_card(name='Other', identity='B', type_line='Creature — Human', mana_value=2)
        self.result = Feature.objects.create(name='Result', status=Feature.Status.STANDALONE)
        self.combo = Combo.objects.create(status=Combo.Status.GENERATOR)
        self.combo.produces.add(self.result)
        self.commander_row = CardInCombo.objects.create(card=self.legend, combo=self.combo, order=1, zone_locations=ZoneLocation.COMMAND_ZONE, must_be_commander=True)
        CardInCombo.objects.create(card=self.other, combo=self.combo, order=2, zone_locations=ZoneLocation.BATTLEFIELD)
        self.variant_id = id_from_cards_and_templates_ids([card_number(self.legend), card_number(self.other)], [])

    def test_a_variant_its_commander_cannot_lead_is_discarded(self):
        self.generate_variants()
        self.assertFalse(Variant.objects.exists())
        Card.objects.filter(pk=self.legend.pk).update(identity='WB')
        self.generate_variants()
        self.assertTrue(Variant.objects.filter(pk=self.variant_id).exists())
        Card.objects.filter(pk=self.legend.pk).update(identity='W')
        self.generate_variants()
        self.assertFalse(Variant.objects.exists())

    def test_a_partner_from_the_whole_card_pool_can_complete_the_identity(self):
        Card.objects.filter(pk=self.legend.pk).update(oracle_text='Partner (You can have two commanders if both have partner.)')
        Card.objects.create(name='Uncurated Partner', identity='B', type_line='Legendary Creature — Human', oracle_text='Partner', mana_value=2)
        self.generate_variants()
        self.assertTrue(Variant.objects.filter(pk=self.variant_id).exists())

    def test_must_be_commander_follows_the_combos_without_a_restore(self):
        Card.objects.filter(pk=self.legend.pk).update(identity='WB')
        self.generate_variants()
        CardInVariant.objects.filter(variant_id=self.variant_id).update(must_be_commander=False)
        CardInVariant.objects.filter(variant_id=self.variant_id, card_id=card_number(self.other)).update(must_be_commander=True)
        self.generate_variants()
        self.assertEqual(Variant.objects.get(pk=self.variant_id).status, Variant.Status.NEW)
        self.assertEqual(
            dict(CardInVariant.objects.filter(variant_id=self.variant_id).values_list('card_id', 'must_be_commander')),
            {card_number(self.legend): True, card_number(self.other): False},
        )

    def test_a_needed_feature_row_asking_for_a_commander_makes_its_replacement_one(self):
        Card.objects.filter(pk=self.legend.pk).update(identity='WB')
        self.commander_row.delete()
        needed = Feature.objects.create(name='Needed', status=Feature.Status.HELPER)
        FeatureOfCard.objects.create(card=self.legend, feature=needed, zone_locations=ZoneLocation.BATTLEFIELD)
        row = FeatureNeededInCombo.objects.create(feature=needed, combo=self.combo, order=1)
        self.generate_variants()
        self.assertFalse(CardInVariant.objects.get(variant_id=self.variant_id, card_id=card_number(self.legend)).must_be_commander)
        row.must_be_commander = True
        row.save()
        self.generate_variants()
        self.assertTrue(CardInVariant.objects.get(variant_id=self.variant_id, card_id=card_number(self.legend)).must_be_commander)
        Card.objects.filter(pk=self.legend.pk).update(identity='W')
        self.generate_variants()
        self.assertFalse(Variant.objects.exists())

    def test_a_card_that_cannot_be_a_commander_is_refused(self):
        self.commander_row.full_clean()
        row = CardInCombo(card=self.other, combo=self.combo, order=3, zone_locations=ZoneLocation.COMMAND_ZONE, must_be_commander=True)
        with self.assertRaisesMessage(ValidationError, 'Other cannot be a commander.'):
            row.full_clean()
        feature_of_card = FeatureOfCard(card=self.other, feature=self.result, zone_locations=ZoneLocation.COMMAND_ZONE, must_be_commander=True)
        with self.assertRaisesMessage(ValidationError, 'Other cannot be a commander.'):
            feature_of_card.full_clean()
        row.clean_fields(exclude={'must_be_commander'})

    def test_a_new_partner_regenerates_the_combos_of_the_commanders_it_pairs_with(self):
        Card.objects.filter(pk=self.legend.pk).update(oracle_text='Partner (You can have two commanders if both have partner.)')
        unrelated = Combo.objects.create(status=Combo.Status.GENERATOR)
        CardInCombo.objects.create(card=self.other, combo=unrelated, order=1, zone_locations=ZoneLocation.HAND)
        FeatureProducedInCombo.objects.create(feature=self.result, combo=unrelated)
        generate_variants(incremental=True)
        self.assertFalse(Variant.objects.filter(pk=self.variant_id).exists())
        Card.objects.create(name='Uncurated Partner', identity='B', type_line='Legendary Creature — Human', oracle_text='Partner', mana_value=2)
        data = Data()
        plan = plan_incremental_generation(data, compute_fingerprints(data), load_stored_fingerprints())
        self.assertEqual(plan.scope, GenerationScope.INCREMENTAL)
        self.assertEqual(plan.regenerated_combo_ids, {self.combo.pk})
        generate_variants(incremental=True)
        self.assertTrue(Variant.objects.filter(pk=self.variant_id).exists())
