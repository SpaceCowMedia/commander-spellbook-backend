from typing import Sequence
import uuid
import re
from functools import reduce
from collections import defaultdict
from django.tasks import TaskResult, TaskResultStatus
from django.contrib.admin import ActionLocation
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth.models import User
from django.db.models import Model
from django.urls import reverse
from spellbook.tasks.generate_variants import generate_variants_task
from website.tests.testing import BaseTestCase
from spellbook.variants.multiset import FrozenMultiset
from spellbook.models import Card, Feature, Combo, CardInCombo, Template, TemplateInCombo, DEFAULT_BATCH_SIZE, recompute_all_counts
from spellbook.models import CardUsedInVariantSuggestion, TemplateRequiredInVariantSuggestion, FeatureProducedInVariantSuggestion
from spellbook.models import VariantSuggestion, VariantAlias, Variant, ZoneLocation
from spellbook.models import FeatureOfCard, FeatureNeededInCombo, FeatureProducedInCombo, FeatureRemovedInCombo, FeatureAttribute
from spellbook.serializers import VariantSerializer
from spellbook.models.references import TEXT_KEYS


FEATURE_WITH_ATTRIBUTES_PATTERN = re.compile(r'([^?!-]+)(\?[^?!-]+)?(![^?!-]+)?(-[^?!-]+)?')


def save_dictionary(producer: FeatureOfCard | FeatureProducedInCombo, dictionary: dict) -> None:
    '''Saves what a producer provides the way the admin does: its texts in the fields of the same name,
    and every other key as an attribute holding its text, if any.'''
    for key, value in dictionary.items():
        if key in TEXT_KEYS:
            setattr(producer, key, value)
    producer.save()
    for key, value in dictionary.items():
        if key not in TEXT_KEYS:
            attribute, _ = FeatureAttribute.objects.get_or_create(name=key)
            producer.attributes.add(attribute, through_defaults={'value': value or ''})


def card_number(card: Card) -> int:
    '''The number a curated card is referenced by, which every model pointing at a card stores.'''
    assert card.number is not None
    return card.number


def curated_card(**kwargs) -> Card:
    '''A card an editor has taken in, which is the only kind another model can reference.'''
    card = Card.objects.create(**kwargs)
    card.ensure_number()
    return card


class SpellbookTestCase(BaseTestCase):
    def tearDown(self):
        self.assertVariantCountsAreExact()
        super().tearDown()

    def post_object_tool(self, model: type[Model], pk: object, action: str, **data: str):
        '''Posts a change form action the way its object tools button does.'''
        url = reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_change', args=[pk])
        return self.client.post(url, {f'{ActionLocation.CHANGE_FORM.value}-action': action, ACTION_CHECKBOX_NAME: str(pk), **data})

    def assertVariantCountsAreExact(self):
        '''Checks every denormalized count against the query it stands for.

        Running on the tiny fixtures of a test costs nothing, so every test that touches variants,
        the admin, the API or generation doubles as a proof that the write path it exercises reports
        what it changed.
        '''
        public = Variant.objects.filter(status__in=Variant.public_statuses())
        for combo in Combo.objects.all():
            with self.subTest(combo=combo.id):
                self.assertEqual(combo.variant_count, Variant.objects.filter(of=combo).count())
                self.assertEqual(combo.public_variant_count, public.filter(of=combo).count())
        for variant in Variant.objects.defer(None):
            with self.subTest(variant=variant.id):
                self.assertEqual(variant.variant_count, public.filter(of__variants=variant.id).distinct().count())
                if variant.serialized is not None:
                    self.assertEqual(variant.serialized['variant_count'], variant.variant_count)
                    self.assertEqual(variant.serialized['salt'], variant.salt)
                    self.assertEqual(variant.serialized['salt_vote_count'], variant.salt_vote_count)
        for card in Card.objects.all():
            with self.subTest(card=card.id):
                self.assertEqual(card.variant_count, public.filter(uses=card).distinct().count())
        for template in Template.objects.all():
            with self.subTest(template=template.id):
                self.assertEqual(template.variant_count, public.filter(requires=template).distinct().count())

    def assertMultisetEqual(self, a, b):
        if isinstance(a, FrozenMultiset):
            a = {k: v for k, v in a.items()}
        if isinstance(b, FrozenMultiset):
            b = {k: v for k, v in b.items()}
        self.assertDictEqual(a, b)

    @classmethod
    def generate_variants(cls):
        result: TaskResult = generate_variants_task.enqueue()
        assert result.is_finished
        assert result.status == TaskResultStatus.SUCCESSFUL, '\n'.join(e.traceback for e in result.errors)

    @classmethod
    def bulk_serialize_variants(cls, q: Sequence[Variant] | None = None, extra_fields=[]):
        if q is None:
            q = list(Variant.objects.all())
        Variant.objects.bulk_serialize(q, serializer=VariantSerializer, fields=extra_fields, batch_size=DEFAULT_BATCH_SIZE)

    @classmethod
    def update_variants(cls):
        variants = list(Variant.objects.only('id'))
        for variant in variants:
            variant.update_variant()
            variant.pre_save = lambda: None
        Variant.objects.bulk_update(variants, Variant.computed_fields(), batch_size=DEFAULT_BATCH_SIZE)
        recompute_all_counts()

    @classmethod
    def generate_and_publish_variants(cls):
        cls.generate_variants()
        cls.bulk_serialize_variants()
        Variant.objects.update(status=Variant.Status.OK)
        cls.update_variants()

    @classmethod
    def setup_combo_graph(cls, model: dict[tuple[str, ...] | str, tuple[str, ...]]):
        card_ids_by_name: dict[str, int] = {}
        feature_ids_by_name: dict[str, int] = {}
        template_ids_by_name: dict[str, int] = {}
        attribute_ids_by_name: dict[str, int] = {}
        combo_id = 1
        feature_of_card_id = 1
        for recipe, result in model.items():
            cards = defaultdict[str, int](int)
            templates = defaultdict[str, int](int)
            features = list[tuple[str, int, bool]]()
            cards_in_replacements = dict[str, bool]()
            templates_in_replacements = dict[str, bool]()
            if isinstance(recipe, str):
                if '*' in recipe:
                    recipe, quantity = recipe.split('*')
                    recipe = recipe.strip()
                    quantity = quantity.strip()
                    if not quantity.isdigit():
                        recipe, quantity = quantity, recipe
                    quantity = int(quantity)
                else:
                    quantity = 1
                recipe = recipe.strip()
                assert len(recipe) > 0 and not recipe[0].islower() and recipe[0] != 'T'
                card_id = card_ids_by_name.setdefault(recipe, reduce(lambda x, y: max(x, y), card_ids_by_name.values(), 0) + 1)
                c, _ = Card.objects.get_or_create(pk=card_id, number=card_id, name=recipe, identity='W', legal_commander=True, spoiler=False, type_line='Test Card')
                for r in result:
                    feature, attributes = r.split('/') if '/' in r else (r, '')
                    feature = feature.strip()
                    assert not feature.startswith('-')
                    attributes = [a.strip() for a in attributes.split(',') if a.strip()]
                    feature_id = feature_ids_by_name.setdefault(feature, reduce(lambda x, y: max(x, y), feature_ids_by_name.values(), 0) + 1)
                    f, _ = Feature.objects.get_or_create(pk=feature_id, name=feature, description='Test Feature', status=Feature.Status.HIDDEN_UTILITY if feature.startswith('u') else Feature.Status.STANDALONE)
                    foc = FeatureOfCard.objects.create(pk=feature_of_card_id, card=c, feature=f, zone_locations=ZoneLocation.BATTLEFIELD, quantity=quantity)
                    for attribute in attributes:
                        attribute_id = attribute_ids_by_name.setdefault(attribute, reduce(lambda x, y: max(x, y), attribute_ids_by_name.values(), 0) + 1)
                        a, _ = FeatureAttribute.objects.get_or_create(pk=attribute_id, name=attribute)
                        foc.attributes.add(a)
                    feature_of_card_id += 1
            else:
                for element in recipe:
                    # a ~ prefix marks an ingredient that is not in replacements
                    in_replacements = not element.strip().startswith('~')
                    if not in_replacements:
                        element = element.strip().removeprefix('~')
                    if '*' in element:
                        element, quantity = element.split('*')
                        quantity = quantity.strip()
                        element = element.strip()
                        if not quantity.isdigit():
                            element, quantity = quantity, element
                        quantity = int(quantity)
                    else:
                        quantity = 1
                    element = element.strip()
                    if element[0].islower():
                        features.append((element, quantity, in_replacements))
                    elif element[0] == 'T':
                        templates[element] += quantity
                        templates_in_replacements[element] = in_replacements
                    else:
                        cards[element] += quantity
                        cards_in_replacements[element] = in_replacements
                combo = Combo.objects.create(pk=combo_id, mana_needed='', is_mana_needed_an_accurate_minimum=True, easy_prerequisites='Test Easy Prerequisites', notable_prerequisites='Test Notable Prerequisites', description='Test Description', status=Combo.Status.GENERATOR)
                for i, (card, quantity) in enumerate(cards.items(), start=1):
                    card_id = card_ids_by_name.setdefault(card, reduce(lambda x, y: max(x, y), card_ids_by_name.values(), 0) + 1)
                    c, _ = Card.objects.get_or_create(pk=card_id, number=card_id, name=card, identity='W', legal_commander=True, spoiler=False, type_line='Test Card')
                    CardInCombo.objects.create(card=c, combo=combo, order=i, zone_locations=ZoneLocation.BATTLEFIELD, quantity=quantity, in_replacements=cards_in_replacements[card])
                for i, (template, quantity) in enumerate(templates.items(), start=1):
                    template_id = template_ids_by_name.setdefault(template, reduce(lambda x, y: max(x, y), template_ids_by_name.values(), 0) + 1)
                    t, _ = Template.objects.get_or_create(pk=template_id, name=template, scryfall_query='o:test', description='Test Template')
                    TemplateInCombo.objects.create(template=t, combo=combo, order=i, zone_locations=ZoneLocation.BATTLEFIELD, quantity=quantity, in_replacements=templates_in_replacements[template])
                for r, quantity, in_replacements in features:
                    r = FEATURE_WITH_ATTRIBUTES_PATTERN.match(r)
                    assert r is not None
                    feature, any_of_attributes, all_of_attributes, none_of_attributes = r.groups()
                    feature_id = feature_ids_by_name.setdefault(feature, reduce(lambda x, y: max(x, y), feature_ids_by_name.values(), 0) + 1)
                    f, _ = Feature.objects.get_or_create(pk=feature_id, name=feature, description='Test Feature', status=Feature.Status.HIDDEN_UTILITY if feature.startswith('u') else Feature.Status.STANDALONE)
                    fnc = FeatureNeededInCombo.objects.create(feature=f, combo=combo, quantity=quantity, in_replacements=in_replacements)
                    for attribute in (any_of_attributes or '').removeprefix('?').split(','):
                        attribute = attribute.strip()
                        if attribute:
                            attribute_id = attribute_ids_by_name.setdefault(attribute, reduce(lambda x, y: max(x, y), attribute_ids_by_name.values(), 0) + 1)
                            a, _ = FeatureAttribute.objects.get_or_create(pk=attribute_id, name=attribute)
                            fnc.any_of_attributes.add(a)
                    for attribute in (all_of_attributes or '').removeprefix('!').split(','):
                        attribute = attribute.strip()
                        if attribute:
                            attribute_id = attribute_ids_by_name.setdefault(attribute, reduce(lambda x, y: max(x, y), attribute_ids_by_name.values(), 0) + 1)
                            a, _ = FeatureAttribute.objects.get_or_create(pk=attribute_id, name=attribute)
                            fnc.all_of_attributes.add(a)
                    for attribute in (none_of_attributes or '').removeprefix('-').split(','):
                        attribute = attribute.strip()
                        if attribute:
                            attribute_id = attribute_ids_by_name.setdefault(attribute, reduce(lambda x, y: max(x, y), attribute_ids_by_name.values(), 0) + 1)
                            a, _ = FeatureAttribute.objects.get_or_create(pk=attribute_id, name=attribute)
                            fnc.none_of_attributes.add(a)
                for r in result:
                    feature, attributes = r.split('/') if '/' in r else (r, '')
                    feature = feature.strip()
                    attributes = [a.strip() for a in attributes.split(',') if a.strip()]
                    if feature.startswith('-'):
                        assert not attributes
                        feature = feature[1:]
                        feature_id = feature_ids_by_name.setdefault(feature, reduce(lambda x, y: max(x, y), feature_ids_by_name.values(), 0) + 1)
                        f, _ = Feature.objects.get_or_create(pk=feature_id, name=feature, description='Test Feature', status=Feature.Status.HIDDEN_UTILITY if feature.startswith('u') else Feature.Status.STANDALONE)
                        FeatureRemovedInCombo.objects.create(feature=f, combo=combo)
                    else:
                        feature_id = feature_ids_by_name.setdefault(feature, reduce(lambda x, y: max(x, y), feature_ids_by_name.values(), 0) + 1)
                        f, _ = Feature.objects.get_or_create(pk=feature_id, name=feature, description='Test Feature', status=Feature.Status.HIDDEN_UTILITY if feature.startswith('u') else Feature.Status.STANDALONE)
                        fpc = FeatureProducedInCombo.objects.create(feature=f, combo=combo)
                        for attribute in attributes:
                            attribute_id = attribute_ids_by_name.setdefault(attribute, reduce(lambda x, y: max(x, y), attribute_ids_by_name.values(), 0) + 1)
                            a, _ = FeatureAttribute.objects.get_or_create(pk=attribute_id, name=attribute)
                            fpc.attributes.add(a)
                combo_id += 1


class SpellbookTestCaseWithSeeding(SpellbookTestCase):
    expected_variant_count = 8
    admin: User
    user: User
    # Ids of the seeded objects, assigned by setUpTestData
    c1_id: int
    c2_id: int
    c3_id: int
    c4_id: int
    c5_id: int
    c6_id: int
    c7_id: int
    c8_id: int
    t1_id: int
    t2_id: int
    f1_id: int
    f2_id: int
    f3_id: int
    f4_id: int
    f5_id: int
    f6_id: int
    b1_id: int
    b2_id: int
    b3_id: int
    b4_id: int
    b5_id: int
    b6_id: int
    b7_id: int
    b8_id: int
    b9_id: int
    s1_id: int
    a1_id: str

    @classmethod
    def setUpTestData(cls):
        '''
        Populate the database with some test data.
        If used to generate variants, the expected generated variants are:
        - <Variant: A A + B B + C C + D' D + E É + F "F" ➜ 2 FB + 2 FC + FD> with id '1-2-3-4-5-6'
        - <Variant: H-H + A A ➜ FB> with id '1-8'
        - <Variant: B B + E É + C C + F "F" + TA ➜ FB + FD> with id '2-3-5-6--1'
        - <Variant: B B + C C + A A + TA ➜ FB + FD> with id '1-2-3--1'
        - <Variant: H-H + A A + TA ➜ FB + FD> with id '1-8--1'
        - <Variant: B B + C C + A A ➜ FB + FC> with id '1-2-3'
        - <Variant: B B + C C + E É + F "F" ➜ FB + FC> with id '2-3-5-6'
        - <Variant: A A + B B + TA + TB ➜ FD> with id '1-2--1-2'
        '''
        super().setUpTestData()
        fa1 = FeatureAttribute.objects.create(name='FA1')
        fa2 = FeatureAttribute.objects.create(name='FA2')
        c1 = Card.objects.create(number=1, name='A A', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000001'), identity='W', color='W', legal_commander=True, spoiler=False, type_line='Instant', oracle_text='x1', keywords=['keyword1', 'keyword2'], game_changer=True, extra_turn=True, image_uri_front_png='http://localhost/x.png', image_uri_back_normal='http://localhost/x.jpg')
        c2 = Card.objects.create(number=2, name='B B', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000002'), identity='U', color='U', legal_commander=True, spoiler=False, type_line='Sorcery', oracle_text='x2 x3', mana_value=3, game_changer=True)
        c3 = Card.objects.create(number=3, name='C C', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000003'), identity='B', color='B', legal_commander=True, spoiler=False, type_line='Creature', oracle_text='xx4', price_tcgplayer=2.71, price_cardkingdom=3.14, price_cardmarket=1.59)
        c4 = Card.objects.create(number=4, name='D\' D', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000004'), identity='R', color='R', legal_commander=True, spoiler=True, type_line='Battle', oracle_text='x5x', keywords=['keyword3'], price_tcgplayer=3.14, price_cardkingdom=1.59, price_cardmarket=2.65)
        c5 = Card.objects.create(number=5, name='E É', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000005'), identity='WUBRG', color='G', legal_commander=True, spoiler=True, type_line='Legendary Planeswalker', oracle_text='E É can be your commander.', price_tcgplayer=1.23, price_cardkingdom=4.56, price_cardmarket=7.89)
        c6 = Card.objects.create(number=6, name='F "F"', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000006'), identity='WU', color='WU', legal_commander=True, spoiler=False, type_line='Enchantment', oracle_text='x6', mana_value=6, legal_brawl=False)
        c7 = Card.objects.create(number=7, name='G G _____', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000007'), identity='WB', color='WB', legal_commander=False, spoiler=False, type_line='Artifact', oracle_text='x7x7')
        c8 = Card.objects.create(number=8, name='H-H', oracle_id=uuid.UUID('00000000-0000-0000-0000-000000000008'), identity='C', color='C', legal_commander=True, spoiler=False, type_line='Land', oracle_text='x8. x9.', mana_value=8)
        f1 = Feature.objects.create(name='FA', description='Feature A', status=Feature.Status.HIDDEN_UTILITY)
        f2 = Feature.objects.create(name='FB', description='Feature B', status=Feature.Status.CONTEXTUAL)
        f3 = Feature.objects.create(name='FC', description='Feature C', status=Feature.Status.HELPER)
        f4 = Feature.objects.create(name='FD', description='Feature D', status=Feature.Status.STANDALONE)
        f5 = Feature.objects.create(name='FE', description='Feature E', status=Feature.Status.STANDALONE, uncountable=True)
        f6 = Feature.objects.create(name='FF', description='Feature F', status=Feature.Status.PUBLIC_UTILITY)
        b1 = Combo.objects.create(mana_needed='{W}{W}', is_mana_needed_an_accurate_minimum=True, easy_prerequisites='Some easy requisites.', notable_prerequisites='Some notable requisites.', description='a1', status=Combo.Status.GENERATOR, notes='aa1', comment='***1')
        b2 = Combo.objects.create(mana_needed='{U}{U}', is_mana_needed_an_accurate_minimum=True, easy_prerequisites='Some easy requisites.', notable_prerequisites='Some notable requisites.', description='b2', status=Combo.Status.GENERATOR, notes='bb2', comment='***2')
        b3 = Combo.objects.create(mana_needed='{B}{B}', notable_prerequisites='Some requisites.', description='c3', status=Combo.Status.UTILITY, notes='cc3', comment='***3')
        b4 = Combo.objects.create(mana_needed='{R}{R}', is_mana_needed_an_accurate_minimum=False, notable_prerequisites='Some requisites.', description='d4', status=Combo.Status.GENERATOR, notes='dd4', comment='***4')
        b5 = Combo.objects.create(mana_needed='{G}{G}', notable_prerequisites='Some requisites.', description='e5', status=Combo.Status.UTILITY, notes='ee5', comment='***5')
        b6 = Combo.objects.create(mana_needed='{W}{U}{B}{R}{G}', notable_prerequisites='Some requisites.', description='f6', status=Combo.Status.GENERATOR, allow_many_cards=True, notes='ff6', comment='***6')
        b7 = Combo.objects.create(mana_needed='{W}{U}{B}{R}{G}', notable_prerequisites='Some requisites.', description='g7', status=Combo.Status.DRAFT, notes='gg7', comment='***7')
        b8 = Combo.objects.create(mana_needed='{W}{U}{B}{R}{G}', notable_prerequisites='Some requisites.', description='h8', status=Combo.Status.NEEDS_REVIEW, notes='hh8', comment='***8')
        b9 = Combo.objects.create(mana_needed='', is_mana_needed_an_accurate_minimum=True, easy_prerequisites='Some easy requisites.', notable_prerequisites='Some notable requisites.', description='i9', status=Combo.Status.GENERATOR, notes='ii9', comment='***9')
        t1 = Template.objects.create(name='TA', scryfall_query='tou>5', description='hello.')
        t2 = Template.objects.create(name='TB')
        t2.replacements.add(c3)
        fc1 = FeatureOfCard.objects.create(card=c1, feature=f1, zone_locations=ZoneLocation.BATTLEFIELD, quantity=1, notable_prerequisites='Some requisites for card.')
        fc1.attributes.add(fa2)
        FeatureOfCard.objects.create(card=c1, feature=f1, zone_locations=ZoneLocation.BATTLEFIELD, quantity=1, notable_prerequisites='Some requisites for card two.', easy_prerequisites='Some easy requisites for card two.')
        fn1 = FeatureNeededInCombo.objects.create(feature=f1, combo=b1, quantity=1)
        fn1.any_of_attributes.add(fa1, fa2)
        CardInCombo.objects.create(card=c2, combo=b1, order=1, zone_locations=ZoneLocation.HAND, quantity=1)
        CardInCombo.objects.create(card=c3, combo=b1, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped', quantity=1)
        fp1 = FeatureProducedInCombo.objects.create(feature=f2, combo=b1)
        fp1.attributes.add(fa1, fa2)
        FeatureProducedInCombo.objects.create(feature=f3, combo=b1)
        fn2 = FeatureNeededInCombo.objects.create(feature=f2, combo=b2, quantity=1)
        fn2.all_of_attributes.add(fa1, fa2)
        FeatureRemovedInCombo.objects.create(feature=f3, combo=b2)
        TemplateInCombo.objects.create(template=t1, combo=b2, order=1, zone_locations=ZoneLocation.GRAVEYARD, graveyard_card_state='on top')
        fp3 = FeatureProducedInCombo.objects.create(feature=f4, combo=b2)
        fp3.attributes.add(fa2)
        CardInCombo.objects.create(card=c4, combo=b3, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(card=c5, combo=b3, order=2, zone_locations=ZoneLocation.BATTLEFIELD + ZoneLocation.HAND + ZoneLocation.COMMAND_ZONE)
        CardInCombo.objects.create(card=c6, combo=b3, order=3, zone_locations=ZoneLocation.COMMAND_ZONE, must_be_commander=True)
        CardInCombo.objects.create(card=c7, combo=b3, order=4, zone_locations=ZoneLocation.LIBRARY, library_card_state='on top')
        fp4 = FeatureProducedInCombo.objects.create(feature=f1, combo=b3)
        fp4.attributes.add(fa1)
        CardInCombo.objects.create(card=c5, combo=b5, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(card=c6, combo=b5, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='attacking')
        fp5 = FeatureProducedInCombo.objects.create(feature=f1, combo=b5)
        fp5.attributes.add(fa2)
        fp6 = FeatureProducedInCombo.objects.create(feature=f2, combo=b4)
        fp6.attributes.add(fa1, fa2)
        FeatureProducedInCombo.objects.create(feature=f2, combo=b4)
        CardInCombo.objects.create(card=c8, combo=b4, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(card=c1, combo=b4, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='blocking')
        FeatureProducedInCombo.objects.create(feature=f4, combo=b6)
        CardInCombo.objects.create(card=c1, combo=b6, order=1, zone_locations=ZoneLocation.HAND)
        CardInCombo.objects.create(card=c2, combo=b6, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='face down')
        CardInCombo.objects.create(card=c3, combo=b6, order=3, zone_locations=ZoneLocation.GRAVEYARD, graveyard_card_state='with a sticker')
        CardInCombo.objects.create(card=c4, combo=b6, order=4, zone_locations=ZoneLocation.EXILE, exile_card_state='with a cage counter')
        CardInCombo.objects.create(card=c5, combo=b6, order=5, zone_locations=ZoneLocation.COMMAND_ZONE, must_be_commander=True)
        CardInCombo.objects.create(card=c6, combo=b6, order=6, zone_locations=ZoneLocation.LIBRARY, library_card_state='at the bottom')
        FeatureProducedInCombo.objects.create(feature=f5, combo=b7)
        fn3 = FeatureNeededInCombo.objects.create(feature=f4, combo=b7, quantity=1)
        fn3.none_of_attributes.add(fa1)
        FeatureProducedInCombo.objects.create(feature=f5, combo=b8)
        FeatureNeededInCombo.objects.create(feature=f4, combo=b8, quantity=1)
        CardInCombo.objects.create(card=c1, combo=b9, order=1, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped')
        CardInCombo.objects.create(card=c2, combo=b9, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped')
        TemplateInCombo.objects.create(template=t1, combo=b9, order=1, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped')
        TemplateInCombo.objects.create(template=t2, combo=b9, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped')
        FeatureProducedInCombo.objects.create(feature=f4, combo=b9)

        s1 = VariantSuggestion.objects.create(status=VariantSuggestion.Status.NEW, mana_needed='{W}{W}', easy_prerequisites='Some easy requisites.', notable_prerequisites='Some notable requisites.', description='1', spoiler=True, suggested_by=None)
        CardUsedInVariantSuggestion.objects.create(card=c1.name, suggestion=s1, order=1, zone_locations=ZoneLocation.HAND)
        CardUsedInVariantSuggestion.objects.create(card=c2.name, suggestion=s1, order=2, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='tapped')
        TemplateRequiredInVariantSuggestion.objects.create(template=t1.name, suggestion=s1, order=1, zone_locations=ZoneLocation.GRAVEYARD, graveyard_card_state='on top')
        FeatureProducedInVariantSuggestion.objects.create(feature=f1.name, suggestion=s1)

        a1 = VariantAlias.objects.create(id='1', description='a1')

        # Save ids
        cls.c1_id = card_number(c1)
        cls.c2_id = card_number(c2)
        cls.c3_id = card_number(c3)
        cls.c4_id = card_number(c4)
        cls.c5_id = card_number(c5)
        cls.c6_id = card_number(c6)
        cls.c7_id = card_number(c7)
        cls.c8_id = card_number(c8)
        cls.t1_id = t1.id
        cls.t2_id = t2.id
        cls.f1_id = f1.id
        cls.f2_id = f2.id
        cls.f3_id = f3.id
        cls.f4_id = f4.id
        cls.f5_id = f5.id
        cls.f6_id = f6.id
        cls.b1_id = b1.id
        cls.b2_id = b2.id
        cls.b3_id = b3.id
        cls.b4_id = b4.id
        cls.b5_id = b5.id
        cls.b6_id = b6.id
        cls.b7_id = b7.id
        cls.b8_id = b8.id
        cls.b9_id = b9.id
        cls.s1_id = s1.id
        cls.a1_id = a1.id

        cls.user = User.objects.create(username='user', password='user')
        cls.admin = User.objects.create(username='admin', password='admin', is_staff=True, is_superuser=True)
