from django.test import TestCase
from spellbook.tests.testing import SpellbookTestCaseWithSeeding, curated_card
from django.core.exceptions import ValidationError
from common.inspection import count_methods
from spellbook.models import Card, CardType, Combo, FeatureOfCard, Variant, ZoneLocation
from spellbook.models.references import format_feature_reference, format_line_reference
from spellbook.models.scryfall import SCRYFALL_WEBSITE_CARD_SEARCH
from urllib.parse import quote_plus


class CardTests(SpellbookTestCaseWithSeeding):
    def test_card_fields(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertEqual(c.name, 'A A')
        self.assertEqual(str(c.oracle_id), '00000000-0000-0000-0000-000000000001')
        self.assertEqual(c.features.count(), 2)
        self.assertEqual(c.features.distinct().count(), 1)
        self.assertEqual(c.identity, 'W')
        self.assertEqual(c.identity_count, 1)
        self.assertEqual(c.color, 'W')
        self.assertEqual(c.color_count, 1)
        self.assertTrue(c.legal_commander)
        self.assertFalse(c.spoiler)
        self.assertEqual(c.oracle_text, 'x1')
        self.assertEqual(c.keywords, ['keyword1', 'keyword2'])
        self.assertEqual(c.mana_value, 0)
        self.assertFalse(c.reserved)
        self.assertEqual(c.latest_printing_set, '')
        self.assertFalse(c.reprinted)
        self.assertEqual(c.image_uri_front_png, 'http://localhost/x.png')
        self.assertEqual(c.image_uri_back_normal, 'http://localhost/x.jpg')

    def test_query_string(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertEqual(f'q=%21%22{quote_plus(c.name)}%22', c.query_string())

    def test_scryfall_link(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertIn(SCRYFALL_WEBSITE_CARD_SEARCH, c.scryfall_link())  # type: ignore
        self.assertIn(c.query_string(), c.scryfall_link())  # type: ignore
        self.assertIn('<a', c.scryfall_link())  # type: ignore
        self.assertTrue(c.scryfall_link().startswith('<a'))  # type: ignore
        self.assertTrue(c.scryfall_link(raw=True).startswith('http'))  # type: ignore
        self.assertIn(c.scryfall_link(raw=True), c.scryfall_link(raw=False))  # type: ignore

    def test_is_legendary(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertFalse(c.is_of_type(CardType.LEGENDARY))
        c.type_line = 'Legendary Creature - Human'
        c.save()
        self.assertTrue(c.is_of_type(CardType.LEGENDARY))
        c.type_line = 'Legendary Sorcery'
        self.assertTrue(c.is_of_type(CardType.LEGENDARY))
        c.type_line = 'Creature - Human'
        self.assertFalse(c.is_of_type(CardType.LEGENDARY))

    def test_is_creature(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertFalse(c.is_of_type(CardType.CREATURE))
        c.type_line = 'Creature - Human'
        c.save()
        self.assertTrue(c.is_of_type(CardType.CREATURE))
        c.type_line = 'Legendary Creature - Human'
        self.assertTrue(c.is_of_type(CardType.CREATURE))
        c.type_line = 'Legendary Sorcery'
        self.assertFalse(c.is_of_type(CardType.CREATURE))

    def test_is_instant(self):
        c = Card.objects.get(number=self.c2_id)
        self.assertFalse(c.is_of_type(CardType.INSTANT))
        c.type_line = 'Legendary Instant'
        c.save()
        self.assertTrue(c.is_of_type(CardType.INSTANT))
        c.type_line = 'Instant'
        self.assertTrue(c.is_of_type(CardType.INSTANT))
        c.type_line = 'Sorcery'
        self.assertFalse(c.is_of_type(CardType.INSTANT))

    def test_is_sorcery(self):
        c = Card.objects.get(number=self.c1_id)
        self.assertFalse(c.is_of_type(CardType.SORCERY))
        c.type_line = 'Legendary Sorcery'
        c.save()
        self.assertTrue(c.is_of_type(CardType.SORCERY))
        c.type_line = 'Sorcery'
        self.assertTrue(c.is_of_type(CardType.SORCERY))
        c.type_line = 'Instant'
        self.assertFalse(c.is_of_type(CardType.SORCERY))

    def test_method_count(self):
        self.assertEqual(count_methods(Card), 7)

    def test_saving_a_card_without_renaming_it_leaves_combo_names_alone(self):
        card = Card.objects.get(number=self.c1_id)
        combo = Combo.objects.filter(uses=card).first()
        assert combo is not None
        Combo.objects.filter(pk=combo.pk).update(name='stale name')

        card.oracle_text = 'Another oracle text'
        card.save()
        combo.refresh_from_db()
        self.assertEqual(combo.name, 'stale name')

        card.name = 'Renamed Card'
        card.save()
        combo.refresh_from_db()
        self.assertIn('Renamed Card', combo.name)

    def test_saving_a_card_without_renaming_it_still_updates_variants(self):
        self.generate_variants()
        card = Card.objects.get(number=self.c1_id)
        variant = Variant.objects.filter(uses=card).first()
        assert variant is not None
        hulkline = variant.hulkline
        # a stale playable field and a stale computed one, both to be restored by the save
        Variant.objects.filter(pk=variant.pk).update(mana_value=999, hulkline=not hulkline)

        card.oracle_text = 'Another oracle text'
        card.save()

        variant.refresh_from_db()
        self.assertNotEqual(variant.mana_value, 999)
        self.assertEqual(variant.hulkline, hulkline)

    def test_face_name(self):
        single = curated_card(name='Single Card', type_line='Instant')
        self.assertEqual(single.face_name(None), 'Single Card')
        self.assertEqual(single.face_name(1), 'Single Card')
        self.assertEqual(single.face_name(2), 'Single Card')  # out of range falls back to the whole name
        dfc = curated_card(name='Front Face // Back Face', type_line='Creature // Creature', faces=2)
        self.assertEqual(dfc.face_name(None), 'Front Face // Back Face')
        self.assertEqual(dfc.face_name(1), 'Front Face')
        self.assertEqual(dfc.face_name(2), 'Back Face')
        self.assertEqual(dfc.face_name(3), 'Front Face // Back Face')  # out of range falls back to the whole name

    def test_short_face_name(self):
        legendary = curated_card(name='The Name, the Title', type_line='Legendary Creature - Human')
        self.assertEqual(legendary.face_name(None), 'The Name, the Title')
        self.assertEqual(legendary.face_name(None, short=True), 'The Name')
        self.assertEqual(legendary.face_name(1, short=True), 'The Name')
        non_legendary = curated_card(name='The Name, different Title', type_line='Creature - Human')
        self.assertEqual(non_legendary.face_name(None, short=True), 'The Name, different Title')
        legendary_dfc = curated_card(
            name='Enchanted Front, with Words // The Lord, the Legend',
            type_line='Enchantment - Aura // Legendary Creature - Avatar',
            faces=2,
        )
        # The whole name of a multi-faced card is never cut, while each face follows its own type line
        self.assertEqual(legendary_dfc.face_name(None, short=True), 'Enchanted Front, with Words // The Lord, the Legend')
        self.assertEqual(legendary_dfc.face_name(1, short=True), 'Enchanted Front, with Words')
        self.assertEqual(legendary_dfc.face_name(2, short=True), 'The Lord')
        self.assertEqual(legendary_dfc.face_name(2), 'The Lord, the Legend')
        self.assertEqual(legendary_dfc.face_name(3, short=True), 'Enchanted Front, with Words // The Lord, the Legend')

    def test_name_unaccented(self):
        c = curated_card(name='à, è, ì, ò, ù, y, À, È, Ì, Ò, Ù, Y, á, é, í, ó, ú, ý, Á, É, Í, Ó, Ú, Ý, â, ê, î, ô, û, y, Â, Ê, Î, Ô, Û, Y, ä, ë, ï, ö, ü, ÿ, Ä, Ë, Ï, Ö, Ü, Ÿ', oracle_id='47d6f04b-a6fe-4274-bd27-888475158e82')
        self.assertEqual(c.name_unaccented, ', '.join('aeiouyAEIOUY' * 4))
        c.name = 'àààèèèìììòòòùùù'
        c.save()
        self.assertEqual(c.name_unaccented, 'aaaeeeiiiooouuu')
        c.name = 'ààèèììòòùù'
        Card.objects.bulk_update([c], ['name', 'name_unaccented'])
        c.refresh_from_db()
        self.assertEqual(c.name_unaccented, 'aaeeiioouu')
        c.delete()
        Card.objects.bulk_create([Card(name='àààèèèìììòòòùùù', oracle_id='47d6f04b-a6fe-4274-bd27-888475158e82')])
        c = Card.objects.get(name='àààèèèìììòòòùùù')
        self.assertEqual(c.name_unaccented, 'aaaeeeiiiooouuu')


class FeatureOfCardTests(SpellbookTestCaseWithSeeding):
    '''A feature of a card needs no feature, so none of its texts can reference one.'''

    def feature_of_card(self, **texts) -> FeatureOfCard:
        return FeatureOfCard(card_id=self.c1_id, feature_id=self.f2_id, zone_locations=''.join(ZoneLocation.values), **texts)

    def test_texts_without_feature_references_are_valid(self):
        self.feature_of_card(description=f'Tap it.\nRepeat from {format_line_reference(1)}.').full_clean()

    def test_a_feature_reference_in_any_text_is_rejected(self):
        for field in FeatureOfCard.text_fields_with_references():
            for reference in (format_feature_reference('FA'), format_feature_reference('FA', key='description')):
                with self.subTest(field=field, reference=reference):
                    with self.assertRaises(ValidationError) as raised:
                        self.feature_of_card(**{field: f'Use {reference}.'}).full_clean()
                    self.assertIn(f'A card feature cannot reference features, since it needs none: {reference}.', raised.exception.message_dict[field])

    def test_an_inaccurate_minimum_needs_mana(self):
        with self.assertRaises(ValidationError):
            self.feature_of_card(notes='{1}', is_mana_needed_an_accurate_minimum=False).full_clean()
        self.feature_of_card(mana_needed='{4}{B} at most', is_mana_needed_an_accurate_minimum=False).full_clean()


class IsCommanderTests(TestCase):
    def test_special_named_cards_are_always_commanders(self):
        for name in (
            'Asmoranomardicadaistinaculdacar',
            'Enolc, Perfect Clone',
            'Grist, the Hunger Tide',
            'The Eternity Elevator',
            'The Faction Dragon',
            'The Goblin Sparring Grounds',
            'The Grand Calcutron',
            'The Magical City, New',
            'The Mystery Raceway',
            'The Waffle Restaurant',
        ):
            c = Card.objects.create(name=name, mana_value=0, legal_commander=False, type_line='Instant', oracle_text='')
            self.assertTrue(c.is_commander)

    def test_card_without_mana_value_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=0, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        self.assertTrue(c.is_commander)

    def test_card_not_legal_in_commander_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=False, type_line='Legendary Creature - Human', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_legendary_creature_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human', oracle_text='')
        self.assertTrue(c.is_commander)

    def test_legendary_non_creature_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Sorcery', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_legendary_spacecraft_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Spacecraft', oracle_text='', power='3')
        self.assertTrue(c.is_commander)

    def test_legendary_vehicle_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Vehicle', oracle_text='', power='3')
        self.assertTrue(c.is_commander)

    def test_legendary_spacecraft_without_power_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Artifact - Spacecraft', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_non_legendary_vehicle_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Vehicle', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_background_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Enchantment - Background', oracle_text='')
        self.assertTrue(c.is_commander)

    def test_second_face_legendary_creature_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Enchantment // Legendary Creature - Human', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_first_face_legendary_creature_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Creature - Human // Sorcery - Adventure', oracle_text='')
        self.assertTrue(c.is_commander)

    def test_meld_result_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=0, legal_commander=True, layout='meld', type_line='Legendary Creature - Eldrazi Angel', oracle_text='Flying')
        self.assertFalse(c.is_commander)

    def test_meld_part_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, layout='meld', type_line='Legendary Creature - Angel Horror', oracle_text='(Melds with Another Card.)')
        self.assertTrue(c.is_commander)

    def test_legendary_planeswalker_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Legendary Planeswalker - Random', oracle_text='+1: Draw a card.')
        self.assertFalse(c.is_commander)

    def test_oracle_text_granting_commander_status_is_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Creature - Human', oracle_text='This creature can be your commander.')
        self.assertTrue(c.is_commander)

    def test_plain_creature_is_not_a_commander(self):
        c = Card.objects.create(name='Random Card', mana_value=3, legal_commander=True, type_line='Creature - Human', oracle_text='')
        self.assertFalse(c.is_commander)

    def test_the_front_face_decides_across_types_and_layouts(self):
        cards = [
            Card.objects.create(name=name, type_line=type_line, oracle_text=oracle_text, layout=layout, power=power, legal_commander=legal)
            for name, type_line, oracle_text, layout, power, legal in (
                ('Artifact Legend', 'Legendary Artifact Creature — Golem', '', 'normal', '1', True),
                ('Back Face Legend', 'Creature — Human // Legendary Creature — Spirit', '', 'transform', '1', True),
                ('Background', 'Legendary Enchantment — Background', '', 'normal', '', True),
                ('Enchantment Legend', 'Legendary Enchantment Creature — God', '', 'normal', '1', True),
                ('Front Face Legend', 'Legendary Creature — Human // Legendary Planeswalker — Jace', '', 'transform', '1', True),
                ('Grist, the Hunger Tide', 'Legendary Planeswalker — Grist', '', 'normal', '', True),
                ('Illegal Legend', 'Legendary Creature — Human', '', 'normal', '1', False),
                ('Legend', 'Legendary Creature — Human', '', 'normal', '1', True),
                ('Meld Part', 'Legendary Creature — Angel', '(Melds with Another Card.)', 'meld', '1', True),
                ('Meld Result', 'Legendary Creature — Eldrazi', '', 'meld', '9', True),
                ('Plain Creature', 'Creature — Human', '', 'normal', '1', True),
                ('Plain Walker', 'Legendary Planeswalker — Ajani', '+1: Draw a card.', 'normal', '', True),
                ('Snow Legend', 'Legendary Snow Creature — Yeti', '', 'normal', '1', True),
                ('Spacecraft', 'Legendary Artifact — Spacecraft', '', 'normal', '', True),
                ('The Eternity Elevator', 'Artifact', '', 'normal', '', False),
                ('Vehicle', 'Legendary Artifact — Vehicle', '', 'normal', '3', True),
                ('Walker Commander', 'Legendary Planeswalker — Teferi', 'Walker Commander can be your commander.', 'normal', '', True),
            )
        ]
        self.assertEqual({card.name for card in cards if card.is_commander}, {'Artifact Legend', 'Background', 'Enchantment Legend', 'Front Face Legend', 'Grist, the Hunger Tide', 'Legend', 'Meld Part', 'Snow Legend', 'The Eternity Elevator', 'Vehicle', 'Walker Commander'})


class KeywordsFieldTests(TestCase):
    def test_new_card_with_empty_keywords(self):
        c = Card(name='A', oracle_id='00000000-0000-0000-0000-000000000001')
        c.save()

    def test_new_card_with_some_keywords(self):
        c = Card(name='A', oracle_id='00000000-0000-0000-0000-000000000001', keywords=['A', 'B'])
        c.save()

    def test_new_card_with_wrong_keywords(self):
        c = Card(name='A', oracle_id='00000000-0000-0000-0000-000000000001', keywords=[{}, 1])
        c.save()
        self.assertRaises(ValidationError, lambda: c.full_clean())
