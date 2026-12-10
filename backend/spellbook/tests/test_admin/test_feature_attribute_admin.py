import json
from django.contrib.admin.utils import quote
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from spellbook.admin.feature_attribute_admin import merge_feature_attribute
from spellbook.models import CardInCombo, Combo, Feature, FeatureAttribute, FeatureNeededInCombo, FeatureOfCard, FeatureProducedInCombo, ZoneLocation
from spellbook.models.references import remove_references, rename_references
from ..testing import SpellbookTestCaseWithSeeding


class FeatureAttributeAdminTests(SpellbookTestCaseWithSeeding):
    def test_reserved_characters_are_rejected(self):
        for name in ('With$Dollar', 'With|Pipe'):
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    FeatureAttribute(name=name).full_clean()
        FeatureAttribute(name='With Spaces').full_clean()

    def test_rename_attribute_references(self):
        for test_text, verified_text, old_name, new_name in [
            ('[[Feature$Attr]]', '[[Feature$Other]]', 'Attr', 'Other'),
            ('[[Feature$attr]]', '[[Feature$Other]]', 'Attr', 'Other'),
            ('[[Feature$Attr]] and [[Feature$Attr]]', '[[Feature$Other]] and [[Feature$Other]]', 'Attr', 'Other'),
            ('[[Feature$Attr]] and [[Feature$Untouched]]', '[[Feature$Other]] and [[Feature$Untouched]]', 'Attr', 'Other'),
            ('[[Attr$Attr]]', '[[Attr$Other]]', 'Attr', 'Other'),
            ('[[Feature$Attr|alias]]', '[[Feature$Other|alias]]', 'Attr', 'Other'),
            ('[[Feature#2$Attr|alias]]', '[[Feature#2$Other|alias]]', 'Attr', 'Other'),
            # attribute names with spaces, on both ends of the rename
            ('[[Feature$Old Attribute]]', '[[Feature$New Attribute]]', 'Old Attribute', 'New Attribute'),
            ('[[Feature$old attribute|alias]]', '[[Feature$New Attribute|alias]]', 'Old Attribute', 'New Attribute'),
            ('[[Feature$Old]] [[Feature$Old Attribute]]', '[[Feature$Old]] [[Feature$New]]', 'Old Attribute', 'New'),
            # a positional selector is never an attribute name
            ('[[Feature$2]]', '[[Feature$2]]', '2', 'Other'),
            ('[[Feature]]', '[[Feature]]', 'Attr', 'Other'),
            ('[[Feature$Attr@description]]', '[[Feature$Other@description]]', 'Attr', 'Other'),
            ('[[Feature$attr@notes]] and [[Feature$Attr]]', '[[Feature$Other@notes]] and [[Feature$Other]]', 'Attr', 'Other'),
            ('[[Feature$Old Attribute@sac step|alias]]', '[[Feature$New Attribute@sac step|alias]]', 'Old Attribute', 'New Attribute'),
            ('[[Feature$2@description]]', '[[Feature$2@description]]', '2', 'Other'),
            ('[[Attr@Attr]]', '[[Attr@Attr]]', 'Attr', 'Other'),
        ]:
            with self.subTest(test_text=test_text, old_name=old_name, new_name=new_name):
                self.assertEqual(rename_references(test_text, 'selector', old_name, new_name), verified_text)

    def test_replace_attribute_references(self):
        attribute = FeatureAttribute.objects.create(name='Old Attribute')
        feature = Feature.objects.create(name='Renaming Feature')
        combo = Combo.objects.create(
            status=Combo.Status.UTILITY,
            description='[[Renaming Feature$Old Attribute]] does something',
            notes='[[Renaming Feature$Old Attribute]]',
            comment='[[Renaming Feature$Old Attribute]]',
            easy_prerequisites='[[Renaming Feature$Old Attribute]]',
            notable_prerequisites='[[Renaming Feature$Old Attribute]]',
            mana_needed='{1} for [[Renaming Feature$Old Attribute]]',
        )
        card_in_combo = CardInCombo.objects.create(
            combo=combo,
            card_id=self.c1_id,
            order=1,
            zone_locations=ZoneLocation.BATTLEFIELD,
            battlefield_card_state='next to [[Renaming Feature$Old Attribute]]',
        )
        feature_in_combo = FeatureNeededInCombo.objects.create(
            combo=combo,
            feature=feature,
            order=1,
            zone_locations=ZoneLocation.GRAVEYARD,
            graveyard_card_state='below [[Renaming Feature$Old Attribute]]',
        )
        feature_in_combo.any_of_attributes.add(attribute)
        feature_of_card = FeatureOfCard.objects.create(
            card_id=self.c2_id,
            feature=feature,
            zone_locations=ZoneLocation.BATTLEFIELD,
            notable_prerequisites='needs [[Renaming Feature$Old Attribute]]',
        )
        feature_of_card.attributes.add(attribute)
        untouched = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Renaming Feature$Other Attribute]]')

        attribute.name = 'New Attribute'
        attribute.save()

        combo.refresh_from_db()
        self.assertEqual(combo.description, '[[Renaming Feature$New Attribute]] does something')
        self.assertEqual(combo.notes, '[[Renaming Feature$New Attribute]]')
        self.assertEqual(combo.comment, '[[Renaming Feature$New Attribute]]')
        self.assertEqual(combo.easy_prerequisites, '[[Renaming Feature$New Attribute]]')
        self.assertEqual(combo.notable_prerequisites, '[[Renaming Feature$New Attribute]]')
        self.assertEqual(combo.mana_needed, '{1} for [[Renaming Feature$New Attribute]]')
        card_in_combo.refresh_from_db()
        self.assertEqual(card_in_combo.battlefield_card_state, 'next to [[Renaming Feature$New Attribute]]')
        feature_in_combo.refresh_from_db()
        self.assertEqual(feature_in_combo.graveyard_card_state, 'below [[Renaming Feature$New Attribute]]')
        feature_of_card.refresh_from_db()
        self.assertEqual(feature_of_card.notable_prerequisites, 'needs [[Renaming Feature$New Attribute]]')
        untouched.refresh_from_db()
        self.assertEqual(untouched.description, '[[Renaming Feature$Other Attribute]]')

    def test_replace_attribute_references_ignores_relationships(self):
        attribute = FeatureAttribute.objects.create(name='Old Attribute')
        feature = Feature.objects.create(name='Some Feature')
        unrelated_combo = Combo.objects.create(
            status=Combo.Status.UTILITY,
            description='[[Some Feature$Old Attribute]] is only mentioned here',
        )
        card_in_unrelated_combo = CardInCombo.objects.create(
            combo=unrelated_combo,
            card_id=self.c1_id,
            order=1,
            zone_locations=ZoneLocation.BATTLEFIELD,
            battlefield_card_state='next to [[Some Feature$Old Attribute]]',
        )
        feature_of_card = FeatureOfCard.objects.create(
            card_id=self.c2_id,
            feature=feature,
            zone_locations=ZoneLocation.BATTLEFIELD,
            notable_prerequisites='needs [[Some Feature$Old Attribute]]',
        )

        attribute.name = 'New Attribute'
        attribute.save()

        unrelated_combo.refresh_from_db()
        self.assertEqual(unrelated_combo.description, '[[Some Feature$New Attribute]] is only mentioned here')
        card_in_unrelated_combo.refresh_from_db()
        self.assertEqual(card_in_unrelated_combo.battlefield_card_state, 'next to [[Some Feature$New Attribute]]')
        feature_of_card.refresh_from_db()
        self.assertEqual(feature_of_card.notable_prerequisites, 'needs [[Some Feature$New Attribute]]')

    def test_rename_from_admin_updates_references(self):
        self.client.force_login(self.admin)
        attribute = FeatureAttribute.objects.create(name='Old Attribute')
        combo = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Some Feature$Old Attribute]]')
        feature = Feature.objects.create(name='Some Feature')
        feature_in_combo = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        feature_in_combo.any_of_attributes.add(attribute)
        response = self.client.post(
            f'/admin/spellbook/featureattribute/{attribute.id}/change/',
            {'name': 'New Attribute'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        attribute.refresh_from_db()
        self.assertEqual(attribute.name, 'New Attribute')
        combo.refresh_from_db()
        self.assertEqual(combo.description, '[[Some Feature$New Attribute]]')

    def test_merge_feature_attribute_moves_every_relationship(self):
        source = FeatureAttribute.objects.create(name='Source Attribute')
        target = FeatureAttribute.objects.create(name='Target Attribute')
        feature = Feature.objects.create(name='Merging Feature')
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        needed = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        needed.any_of_attributes.add(source)
        needed.all_of_attributes.add(source)
        needed.none_of_attributes.add(source)
        produced = FeatureProducedInCombo.objects.create(combo=combo, feature=feature)
        produced.attributes.add(source)
        feature_of_card = FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        feature_of_card.attributes.add(source)

        merge_feature_attribute(source, target)

        self.assertEqual(list(needed.any_of_attributes.all()), [target])
        self.assertEqual(list(needed.all_of_attributes.all()), [target])
        self.assertEqual(list(needed.none_of_attributes.all()), [target])
        self.assertEqual(list(produced.attributes.all()), [target])
        self.assertEqual(list(feature_of_card.attributes.all()), [target])

    def test_merge_feature_attribute_drops_duplicate_relationships(self):
        source = FeatureAttribute.objects.create(name='Source Attribute')
        target = FeatureAttribute.objects.create(name='Target Attribute')
        other = FeatureAttribute.objects.create(name='Other Attribute')
        feature = Feature.objects.create(name='Merging Feature')
        combo = Combo.objects.create(status=Combo.Status.UTILITY)
        needed = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        needed.any_of_attributes.add(source, target, other)
        feature_of_card = FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        feature_of_card.attributes.add(source, target)

        merge_feature_attribute(source, target)

        self.assertCountEqual(needed.any_of_attributes.all(), [target, other])
        self.assertCountEqual(feature_of_card.attributes.all(), [target])

    def test_renaming_an_attribute_renames_it_as_a_key(self):
        attribute = FeatureAttribute.objects.create(name='effect')
        feature = Feature.objects.create(name='Keyed Feature')
        combo = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Keyed Feature|outlet]], [[Keyed Feature@effect]] and [[!outlet@Effect]], not [[Keyed Feature@effects]]')
        FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        produced = FeatureProducedInCombo.objects.create(combo=combo, feature=Feature.objects.create(name='Produced Feature'), notes='then [[Keyed Feature@effect]]')
        produced.attributes.add(attribute, through_defaults={'value': '[[!outlet@effect]] twice'})
        feature_of_card = FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        feature_of_card.attributes.add(attribute, through_defaults={'value': 'adding {C}'})

        attribute.name = 'outcome'
        attribute.save()

        combo.refresh_from_db()
        self.assertEqual(combo.description, '[[Keyed Feature|outlet]], [[Keyed Feature@outcome]] and [[!outlet@outcome]], not [[Keyed Feature@effects]]')
        produced.refresh_from_db()
        self.assertEqual(produced.notes, 'then [[Keyed Feature@outcome]]')
        self.assertEqual(list(produced.attributes.through.objects.filter(producer=produced).values_list('attribute__name', 'value')), [('outcome', '[[!outlet@outcome]] twice')])
        self.assertEqual(list(feature_of_card.attributes.through.objects.filter(producer=feature_of_card).values_list('attribute__name', 'value')), [('outcome', 'adding {C}')])

    def test_remove_attribute_references(self):
        for test_text, verified_text in [
            ('[[Feature$Attr]] does it', ' does it'),
            ('[[Feature$attr@description]] and [[Feature#2$Attr|alias]]', ' and '),
            ('[[Feature@Attr]] and [[Feature@Attrs]]', ' and [[Feature@Attrs]]'),
            ('[[Feature$2@Attr]] but [[Feature$2]] and [[Feature$Other@notes]]', ' but [[Feature$2]] and [[Feature$Other@notes]]'),
            ('[[Feature$Old Attribute]] [[Feature$Old]]', '[[Feature$Old Attribute]] [[Feature$Old]]'),
            # the uses of an alias defined by a removed reference write nothing either
            ('[[Feature$Attr|outlet]] then [[!outlet@notes]]', ' then '),
            ('[[Feature|outlet]] then [[!outlet@Attr]] and [[!outlet]]', '[[Feature|outlet]] then  and [[!outlet]]'),
            # unless they write another key, the first of them then defining the alias
            ('[[Feature#2@Attr|outlet]], [[!outlet]], [[!outlet@notes]] and [[!outlet@name]]', ', , [[Feature#2@notes|outlet]] and [[!outlet@name]]'),
        ]:
            with self.subTest(test_text=test_text):
                self.assertEqual(remove_references(test_text, 'Attr'), verified_text)

    def test_deleting_an_attribute_removes_its_references_and_keys(self):
        attribute = FeatureAttribute.objects.create(name='effect')
        other = FeatureAttribute.objects.create(name='outcome')
        feature = Feature.objects.create(name='Keyed Feature')
        combo = Combo.objects.create(
            status=Combo.Status.UTILITY,
            description='Use [[Keyed Feature$Effect]] for [[Keyed Feature@effect]], then [[Keyed Feature@outcome]]',
            notes='[[Keyed Feature@effect|outlet]] from [[!outlet@name]]',
        )
        needed = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD, battlefield_card_state='with [[Keyed Feature@effect]]')
        needed.any_of_attributes.add(attribute, other)
        produced = FeatureProducedInCombo.objects.create(combo=combo, feature=Feature.objects.create(name='Produced Feature'), notes='then [[Keyed Feature$effect]]')
        produced.attributes.add(attribute, through_defaults={'value': 'its own text'})
        produced.attributes.add(other, through_defaults={'value': '[[Keyed Feature@effect]] twice'})
        feature_of_card = FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        feature_of_card.attributes.add(attribute, other)
        untouched = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Keyed Feature@effects]]')

        attribute.delete()

        combo.refresh_from_db()
        self.assertEqual(combo.description, 'Use  for , then [[Keyed Feature@outcome]]')
        self.assertEqual(combo.notes, ' from [[Keyed Feature@name|outlet]]')
        needed.refresh_from_db()
        self.assertEqual(needed.battlefield_card_state, 'with ')
        self.assertEqual(list(needed.any_of_attributes.all()), [other])
        produced.refresh_from_db()
        self.assertEqual(produced.notes, 'then ')
        self.assertEqual(list(produced.attributes.through.objects.filter(producer=produced).values_list('attribute__name', 'value')), [('outcome', ' twice')])
        self.assertEqual(list(feature_of_card.attributes.values_list('name', flat=True)), ['outcome'])
        untouched.refresh_from_db()
        self.assertEqual(untouched.description, '[[Keyed Feature@effects]]')

    def test_delete_from_admin_removes_the_references(self):
        self.client.force_login(self.admin)
        attribute = FeatureAttribute.objects.create(name='Some Attribute')
        combo = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Some Feature$Some Attribute]] does it')

        response = self.client.post(f'/admin/spellbook/featureattribute/{attribute.id}/delete/', {'post': 'yes'}, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(FeatureAttribute.objects.filter(pk=attribute.pk).exists())
        combo.refresh_from_db()
        self.assertEqual(combo.description, ' does it')

    def test_change_view_lists_the_combos_needing_or_producing_a_feature_with_the_attribute(self):
        self.client.force_login(self.admin)
        attribute = FeatureAttribute.objects.create(name='effect')
        feature = Feature.objects.create(name='Keyed Feature')
        needing = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureNeededInCombo.objects.create(combo=needing, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD).any_of_attributes.add(attribute)
        FeatureNeededInCombo.objects.create(combo=needing, feature=Feature.objects.create(name='Other Feature'), order=2, zone_locations=ZoneLocation.BATTLEFIELD).none_of_attributes.add(attribute)
        producing = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureProducedInCombo.objects.create(combo=producing, feature=feature).attributes.add(attribute)
        Combo.objects.create(status=Combo.Status.UTILITY, description='[[Keyed Feature@effect]]')

        response = self.client.get(f'/admin/spellbook/featureattribute/{attribute.id}/change/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['adminform'].form.used_in_combos()), [producing, needing])
        self.assertContains(response, 'Needs Keyed Feature with it in any of attributes')
        self.assertContains(response, 'Needs Other Feature with it in none of attributes')
        self.assertContains(response, 'Produces Keyed Feature with it')
        self.assertContains(response, 'In total there are 2 combos where effect is used.')

    def test_the_popups_of_the_attributes_editor_refer_to_attributes_by_name(self):
        self.client.force_login(self.admin)
        name = 'A "quoted" one/50% ?#_5F'
        response = self.client.post(f'{reverse("admin:spellbook_featureattribute_add")}?_to_field=name&_popup=1', {'name': name, '_to_field': 'name', '_popup': '1'})
        self.assertEqual(json.loads(response.context['popup_response_data'])['value'], name)
        attribute = FeatureAttribute.objects.get(name=name)
        change_url = reverse('admin:spellbook_featureattribute_change', args=[quote(name)])
        response = self.client.get(change_url, {'_to_field': 'name', '_popup': '1'})
        self.assertEqual(response.context['original'], attribute)
        response = self.client.post(f'{change_url}?_to_field=name&_popup=1', {'name': 'Renamed "one"', '_to_field': 'name', '_popup': '1'})
        self.assertEqual(json.loads(response.context['popup_response_data']), {'action': 'change', 'value': quote(name), 'obj': 'Renamed "one"', 'new_value': 'Renamed "one"'})

    def test_merging_keeps_the_value_a_producer_gives_the_target(self):
        source = FeatureAttribute.objects.create(name='Source Attribute')
        target = FeatureAttribute.objects.create(name='Target Attribute')
        feature = Feature.objects.create(name='Merging Feature')
        valued = FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        valued.attributes.add(source, through_defaults={'value': 'from the source'})
        valued.attributes.add(target, through_defaults={'value': 'from the target'})
        tagged = FeatureOfCard.objects.create(card_id=self.c2_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD)
        tagged.attributes.add(source, through_defaults={'value': 'from the source'})
        tagged.attributes.add(target)

        merge_feature_attribute(source, target)

        through = FeatureOfCard.attributes.through
        self.assertEqual(list(through.objects.filter(producer=valued).values_list('attribute__name', 'value')), [('Target Attribute', 'from the target')])
        self.assertEqual(list(through.objects.filter(producer=tagged).values_list('attribute__name', 'value')), [('Target Attribute', 'from the source')])

    def test_merge_feature_attribute_updates_references(self):
        source = FeatureAttribute.objects.create(name='Source Attribute')
        target = FeatureAttribute.objects.create(name='Target Attribute')
        feature = Feature.objects.create(name='Merging Feature')
        combo = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Merging Feature$Source Attribute]] does something')
        needed = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        needed.any_of_attributes.add(source)

        merge_feature_attribute(source, target)

        combo.refresh_from_db()
        self.assertEqual(combo.description, '[[Merging Feature$Target Attribute]] does something')

    def test_merge_from_admin_deletes_the_merged_attribute(self):
        self.client.force_login(self.admin)
        source = FeatureAttribute.objects.create(name='Source Attribute')
        target = FeatureAttribute.objects.create(name='Target Attribute')
        feature = Feature.objects.create(name='Merging Feature')
        combo = Combo.objects.create(status=Combo.Status.UTILITY, description='[[Merging Feature$Source Attribute]]')
        needed = FeatureNeededInCombo.objects.create(combo=combo, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD)
        needed.any_of_attributes.add(source)

        response = self.client.post(f'/admin/spellbook/featureattribute/{source.id}/merge/', {'into': str(target.id)}, follow=True)
        self.assertEqual(response.status_code, 200)
        response = self.client.post(f'/admin/spellbook/featureattribute/{source.id}/delete/?merge_into={target.id}', {'post': 'yes', 'merge_into': str(target.id)}, follow=True)
        self.assertEqual(response.status_code, 200)

        self.assertFalse(FeatureAttribute.objects.filter(pk=source.pk).exists())
        self.assertEqual(list(needed.any_of_attributes.all()), [target])
        combo.refresh_from_db()
        self.assertEqual(combo.description, '[[Merging Feature$Target Attribute]]')

    def test_change_form_offers_the_merge_button(self):
        self.client.force_login(self.admin)
        attribute = FeatureAttribute.objects.create(name='Some Attribute')

        response = self.client.get(f'/admin/spellbook/featureattribute/{attribute.id}/change/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<span class="button__text">Merge into</span>', html=False)
        self.assertContains(response, 'placeholder="Feature attribute ID"')

    def test_merge_from_admin_rejects_merging_into_itself(self):
        self.client.force_login(self.admin)
        attribute = FeatureAttribute.objects.create(name='Some Attribute')

        response = self.post_object_tool(FeatureAttribute, attribute.id, 'merge', into=str(attribute.id))
        response = self.client.get(response['Location'])

        self.assertEqual(response.status_code, 200)
        self.assertTrue(FeatureAttribute.objects.filter(pk=attribute.pk).exists())
        self.assertContains(response, 'Cannot merge a feature attribute into itself.')


class FeatureAttributeAdminUsageCountTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.attribute = FeatureAttribute.objects.create(name='effect')
        self.unused = FeatureAttribute.objects.create(name='unused')
        feature = Feature.objects.create(name='Keyed Feature')
        needing_and_producing = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureNeededInCombo.objects.create(combo=needing_and_producing, feature=feature, order=1, zone_locations=ZoneLocation.BATTLEFIELD).any_of_attributes.add(self.attribute)
        FeatureNeededInCombo.objects.create(combo=needing_and_producing, feature=Feature.objects.create(name='Other Feature'), order=2, zone_locations=ZoneLocation.BATTLEFIELD).none_of_attributes.add(self.attribute)
        FeatureProducedInCombo.objects.create(combo=needing_and_producing, feature=feature).attributes.add(self.attribute)
        producing = Combo.objects.create(status=Combo.Status.UTILITY)
        FeatureProducedInCombo.objects.create(combo=producing, feature=feature).attributes.add(self.attribute)
        for _ in range(2):
            FeatureOfCard.objects.create(card_id=self.c1_id, feature=feature, zone_locations=ZoneLocation.BATTLEFIELD).attributes.add(self.attribute)

    def listed_counts(self, **query_params) -> list[tuple[int, int, int]]:
        response = self.client.get(reverse('admin:spellbook_featureattribute_changelist'), query_params=query_params)  # type: ignore
        self.assertEqual(response.status_code, 200)
        return [(attribute.id, attribute.used_in_combos_count, attribute.used_in_cards_count) for attribute in response.context['cl'].result_list]

    def test_the_changelist_counts_the_combos_and_cards_the_change_form_lists(self):
        listed = self.listed_counts()
        self.assertEqual(len(listed), FeatureAttribute.objects.count())
        for attribute_id, combos, cards in listed:
            with self.subTest(attribute=attribute_id):
                form = self.client.get(reverse('admin:spellbook_featureattribute_change', args=[attribute_id])).context['adminform'].form
                self.assertEqual(combos, form.used_in_combos().count())
                self.assertEqual(cards, form.used_in_cards().count())
        counts = {attribute_id: (combos, cards) for attribute_id, combos, cards in listed}
        self.assertEqual(counts[self.attribute.id], (2, 1))
        self.assertEqual(counts[self.unused.id], (0, 0))

    def test_the_changelist_sorts_by_each_count(self):
        for column, index in (('3', 1), ('4', 2)):
            with self.subTest(column=column):
                counts = [row[index] for row in self.listed_counts(o=f'-{column}')]
                self.assertEqual(counts, sorted(counts, reverse=True))
                self.assertGreater(counts[0], counts[-1])

    def test_the_changelist_counts_the_searched_attributes(self):
        self.assertEqual(self.listed_counts(q='effect'), [(self.attribute.id, 2, 1)])

    def test_the_autocomplete_does_not_count_the_usages(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('admin:autocomplete'), query_params={  # type: ignore
                'app_label': 'spellbook',
                'model_name': 'featureofcardattribute',
                'field_name': 'attribute',
                'term': 'e',
            })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['results'])
        self.assertFalse([query['sql'] for query in queries if 'UNION' in query['sql']])

    def test_the_autocomplete_lists_once_each_attribute_of_the_selected_feature(self):
        feature = Feature.objects.get(name='Keyed Feature')
        for term in ('', 'eff'):
            with self.subTest(term=term):
                response = self.client.get(reverse('admin:autocomplete'), query_params={  # type: ignore
                    'app_label': 'spellbook',
                    'model_name': 'featureneededincombo',
                    'field_name': 'any_of_attributes',
                    'feature_id': feature.pk,
                    'term': term,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual([result['text'] for result in response.json()['results']], ['effect'])
