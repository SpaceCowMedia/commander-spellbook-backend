from datetime import timedelta
from unittest.mock import patch
from django.contrib.admin import site
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.db import router, transaction
from django.forms.models import model_to_dict
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from spellbook.admin import variant_admin
from spellbook.models import Card, CardInVariant, Feature, TemplateInVariant, Variant, variant_counts
from ..testing import SpellbookTestCaseWithSeeding


class VariantAdminTests(SpellbookTestCaseWithSeeding):
    def test_changelist_view(self):
        self.generate_variants()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_variant_changelist'))
        self.assertEqual(response.status_code, 200)
        content = str(response.content)
        self.assertIn('Generate variants', content)
        self.assertIn('name="full"', content)

    def test_change_view_renders_datetimes_for_localization(self):
        self.generate_variants()
        variant: Variant = Variant.objects.first()  # type: ignore
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_variant_change', args=[variant.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for value in (variant.created, variant.updated):
            self.assertIn(f'data-iso="{value.isoformat()}"', content)

    def test_must_be_commander_is_read_only(self):
        self.generate_variants()
        variant = Variant.objects.get(cardinvariant__must_be_commander=True)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('admin:spellbook_variant_change', args=[variant.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('class="field-must_be_commander"', content)
        self.assertNotIn('name="cardinvariant_set-0-must_be_commander"', content)

    def test_a_stale_commander_flag_does_not_break_the_card_form(self):
        self.generate_variants()
        card_in_variant = CardInVariant.objects.get(must_be_commander=True)
        Card.objects.filter(number=card_in_variant.card_id).update(legal_commander=False)
        request = RequestFactory().get('/')
        request.user = self.admin
        form_class = variant_admin.CardInVariantAdminInline(Variant, site).get_formset(request, card_in_variant.variant).form
        data = model_to_dict(card_in_variant, fields=form_class.base_fields) | {'zone_locations': list(card_in_variant.zone_locations)}
        form = form_class(data=data, instance=card_in_variant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_changelist_sorts_by_creation_date(self):
        self.generate_variants()
        now = timezone.now()
        # generation stamps every variant within the same instant: spreading the dates apart makes
        # the creation order differ from the primary key order the changelist falls back on
        for days, variant_id in enumerate(Variant.objects.order_by('pk').values_list('pk', flat=True)):
            Variant.objects.filter(pk=variant_id).update(created=now - timedelta(days=days))
        self.client.force_login(self.admin)
        url = reverse('admin:spellbook_variant_changelist')
        # the index the o parameter counts in, which includes the action checkbox when the admin has actions
        column = self.client.get(url).context['cl'].list_display.index('created_local')
        for ordering, expected in ((column, 'created'), (-column, '-created')):
            with self.subTest(ordering=ordering):
                response = self.client.get(url, query_params={'o': str(ordering)})  # type: ignore
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [variant.pk for variant in response.context['cl'].result_list],
                    list(Variant.objects.order_by(expected).values_list('pk', flat=True)),
                )

    def test_generate_enqueues_incremental_generation_by_default(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('admin:spellbook_variant_generate'))
        self.assertEqual(response.status_code, 302)
        # The test task backend runs the task immediately: without stored
        # fingerprints the incremental run falls back to a full generation
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)

    def test_generate_enqueues_full_generation_with_flag(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('admin:spellbook_variant_generate'), data={'full': 'on'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)


class VariantAdminBracketTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        Feature.objects.filter(name='FB').update(status=Feature.Status.STANDALONE)
        self.generate_and_publish_variants()
        self.client.force_login(self.admin)
        self.part = f'{self.c1_id}-{self.c8_id}'
        self.whole = f'{self.part}--{self.t1_id}'

    def edit(self, variant_id: str, **fields: str):
        url = reverse('admin:spellbook_variant_change', args=[variant_id])
        context = self.client.get(url).context
        formsets = [inline.formset for inline in context['inline_admin_formsets']]
        forms = [context['adminform'].form, *(form for formset in formsets for form in (formset.management_form, *formset.forms))]
        data = {field.html_name: field.value() for form in forms for field in form if field.value() is not None}
        self.assertEqual(self.client.post(url, data | fields).status_code, 302)

    def assertBrackets(self, part: int, whole: int):
        self.assertEqual(
            dict(Variant.objects.filter(pk__in=[self.part, self.whole]).values_list('pk', 'bracket')),
            {self.part: part, self.whole: whole},
        )
        self.assertEqual(Variant.objects.defer(None).get(pk=self.part).serialized['bracket'], part)

    def test_editing_the_notable_prerequisites_updates_the_bracket_of_the_variant_and_of_those_containing_it(self):
        self.assertBrackets(part=3, whole=3)
        self.edit(self.part, notable_prerequisites='')
        self.assertBrackets(part=4, whole=4)
        self.edit(self.part, notable_prerequisites='Some requisites.')
        self.assertBrackets(part=3, whole=3)

    def test_the_status_action_updates_the_bracket_of_the_variants_containing_the_selected_ones(self):
        self.edit(self.part, notable_prerequisites='')
        for action, whole in (('set_draft', 3), ('set_ok', 4)):
            with self.subTest(action=action):
                self.client.post(reverse('admin:spellbook_variant_changelist'), data={'action': action, ACTION_CHECKBOX_NAME: [self.part]})
                self.assertBrackets(part=4, whole=whole)

    def test_a_posted_quantity_is_ignored(self):
        self.edit(self.whole, **{'cardinvariant_set-0-quantity': '2', 'templateinvariant_set-0-quantity': '2'})
        for model in (CardInVariant, TemplateInVariant):
            with self.subTest(model=model.__name__):
                self.assertEqual(set(model.objects.filter(variant=self.whole).values_list('quantity', flat=True)), {1})


class RecordingTransactions:
    '''Stands in for django.db.transaction, remembering the database every block is opened on.'''

    def __init__(self):
        self.opened: list[str | None] = []

    def atomic(self, using=None, *args, **kwargs):
        self.opened.append(using)
        return transaction.atomic(using, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(transaction, name)


class VariantStatusActionTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.generate_variants()
        self.bulk_serialize_variants()
        self.client.force_login(self.admin)

    def selection(self, count: int) -> list[str]:
        return list(Variant.objects.order_by('pk').values_list('pk', flat=True)[:count])

    def set_status(self, action: str, ids: list[str]):
        return self.client.post(
            reverse('admin:spellbook_variant_changelist'),
            data={'action': action, ACTION_CHECKBOX_NAME: ids},
            follow=True,
        )

    def test_the_action_marks_every_selected_variant(self):
        ids = self.selection(3)
        response = self.set_status('set_ok', ids)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(Variant.objects.filter(status=Variant.Status.OK).values_list('pk', flat=True)),
            set(ids),
        )
        self.assertTrue(all(Variant.objects.filter(pk__in=ids).values_list('published', flat=True)))

    def test_reference_variants_are_visible_only_to_editors(self):
        ids = self.selection(3)
        self.set_status('set_ok', ids)
        response = self.set_status('set_reference', ids[1:])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(Variant.objects.filter(status=Variant.Status.REFERENCE).values_list('pk', flat=True)),
            set(ids[1:]),
        )
        response = self.client.get(reverse('variants-list'))
        self.assertEqual({variant['id'] for variant in response.json()['results']}, set(ids))
        self.client.logout()
        response = self.client.get(reverse('variants-list'))
        self.assertEqual([variant['id'] for variant in response.json()['results']], ids[:1])
        for variant_id in ids[1:]:
            self.assertEqual(self.client.get(reverse('variants-detail', args=[variant_id])).status_code, 404)

    def test_the_action_names_the_database_it_works_on(self):
        '''The admin answers its requests on a connection of its own, so a block opened on the default
        alias leaves the row lock, and the writes it guards, outside any transaction. PostgreSQL then
        gets asked for a lock through a connection still in autocommit, refuses it, and the whole
        action comes back as a 500 however few or many variants were selected.'''
        recorder = RecordingTransactions()
        with patch.object(variant_admin, 'transaction', recorder), patch.object(variant_counts, 'transaction', recorder):
            response = self.set_status('set_ok', self.selection(3))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(None, recorder.opened, 'Every transaction has to name its database, leaving the choice to the router instead of to the default alias.')
        self.assertEqual(set(recorder.opened), {router.db_for_write(Variant)})
