import json
import gzip
import datetime
from unittest.mock import patch
from django.utils import timezone
from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import QuerySet
from django.tasks import TaskResult, TaskResultStatus
from django.test import override_settings
from multiprocessing_utils import split_into_chunks
from requests import Response
from spellbook.models import Combo, SaltVote, Variant, VariantAlias, recompute_all_counts
from spellbook.serializers import VariantSerializer
from constants import VARIANTS_FILE_NAME
from spellbook.tasks import combo_of_the_day_task, generate_variants_task, export_variants_task, update_variants_task, notify_task, EventNotification
from spellbook.tasks.discord_webhook import discord_webhook
from spellbook.tasks.export_variants import build_document, export_variants_chunk, export_variant_aliases_chunk
from website.models import COMBO_OF_THE_DAY_PROPERTY, WebsiteProperty
from .testing import SpellbookTestCaseWithSeeding
from spellbook.models import id_from_cards_and_templates_ids


class TasksTest(SpellbookTestCaseWithSeeding):
    def test_generate_variants(self):
        u = User.objects.create(username='test', password='test')
        result: TaskResult = generate_variants_task.enqueue(started_by_user_id=u.pk)
        self.assertTrue(result.is_finished)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        v1_id = id_from_cards_and_templates_ids([self.c8_id, self.c1_id], [self.t1_id])
        v2_id = id_from_cards_and_templates_ids([self.c3_id, self.c1_id, self.c2_id], [self.t1_id])
        v3_id = id_from_cards_and_templates_ids([self.c5_id, self.c6_id, self.c2_id, self.c3_id], [self.t1_id])
        v4_id = id_from_cards_and_templates_ids([self.c8_id, self.c1_id], [])
        v5_id = id_from_cards_and_templates_ids([self.c3_id, self.c1_id, self.c2_id], [])
        v6_id = id_from_cards_and_templates_ids([self.c5_id, self.c6_id, self.c2_id, self.c3_id], [])
        v7_id = id_from_cards_and_templates_ids([self.c1_id, self.c2_id, self.c3_id, self.c4_id, self.c5_id, self.c6_id], [])
        v8_id = id_from_cards_and_templates_ids([self.c1_id, self.c2_id], [self.t1_id, self.t2_id])
        self.assertEqual(Variant.objects.count(), self.expected_variant_count)
        for v in Variant.objects.all():
            self.assertEqual(v.status, Variant.Status.NEW)
        variant_ids = {v.id for v in Variant.objects.all()}
        self.assertSetEqual(variant_ids, {v1_id, v2_id, v3_id, v4_id, v5_id, v6_id, v7_id, v8_id})
        # Generation refreshes the denormalized counts on its own
        self.assertVariantCountsAreExact()
        single_combo_generator = Variant.objects.get(id=v1_id).of.first()
        expected_variants_ids = set(single_combo_generator.variants.values_list('id', flat=True))
        Variant.objects.all().delete()
        result: TaskResult = generate_variants_task.enqueue(started_by_user_id=u.pk, combos=[single_combo_generator.id])
        self.assertTrue(result.is_finished)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        self.assertSetEqual(set(Variant.objects.values_list('id', flat=True)), expected_variants_ids)
        self.assertTrue(result.return_value.endswith(f' for combo {single_combo_generator.id}'))
        # Combos that lost their variants to the deletion above are brought back down to zero
        self.assertVariantCountsAreExact()

    def test_generate_variants_for_selected_combos(self):
        super().generate_variants()
        selected = list(Combo.objects.filter(status=Combo.Status.GENERATOR, variants__isnull=False).distinct().order_by('id')[:2])
        self.assertEqual(len(selected), 2)
        expected_variants_ids = set(Variant.objects.filter(of__in=selected).values_list('id', flat=True))
        self.assertLess(len(expected_variants_ids), Variant.objects.count())
        Variant.objects.all().delete()
        result: TaskResult = generate_variants_task.enqueue(combos=[combo.id for combo in selected])
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        self.assertSetEqual(set(Variant.objects.values_list('id', flat=True)), expected_variants_ids)
        self.assertTrue(result.return_value.endswith(' for 2 selected combos'))
        self.assertVariantCountsAreExact()

    def test_recompute_combo_variant_counts(self):
        super().generate_variants()
        self.assertGreater(Combo.objects.filter(variants__isnull=False).distinct().count(), 0)
        # Generation leaves every variant in the NEW status, and those still have to be counted
        self.assertSetEqual({v.status for v in Variant.objects.all()}, {Variant.Status.NEW})
        recompute_all_counts()
        self.assertVariantCountsAreExact()
        # The count doesn't change when variants move to a non public status
        Variant.objects.update(status=Variant.Status.NOT_WORKING)
        recompute_all_counts()
        recompute_all_counts()
        self.assertVariantCountsAreExact()
        # Combos without variants are reset to zero
        Combo.objects.update(variant_count=42)
        Variant.objects.all().delete()
        recompute_all_counts()
        self.assertFalse(Combo.objects.exclude(variant_count=0).exists())

    def test_export_variants(self):
        super().generate_variants()
        with self.settings(VERSION='abc'):
            file_path = settings.STATIC_BULK_FOLDER / VARIANTS_FILE_NAME
            result: TaskResult = export_variants_task.enqueue(file=True, s3=False)
            self.assertTrue(result.is_finished)
            self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
            self.assertTrue(file_path.exists())
            with open(file_path) as f:
                data = json.load(f)
            self.assertEqual(len(data['variants']), 0)
            self.assertEqual(len(data['aliases']), 1)
            self.assertEqual(data['version'], 'abc')
            self.assertLessEqual(datetime.datetime.fromisoformat(data['timestamp']), timezone.now())
            for export_status in Variant.public_statuses():
                with self.subTest(export_status=export_status):
                    Variant.objects.update(status=export_status)
                    recompute_all_counts()
                    result: TaskResult = export_variants_task.enqueue(file=True, s3=False)
                    self.assertTrue(result.is_finished)
                    self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
                    with open(file_path) as f:
                        data = json.load(f)
                    self.assertEqual(len(data['variants']), Variant.objects.count())
                    for variant in data['variants']:
                        self.assertIn('salt', variant)
                        self.assertIn('saltVoteCount', variant)

    def test_export_variants_in_multiple_batches(self):
        super().generate_and_publish_variants()
        file_path = settings.STATIC_BULK_FOLDER / VARIANTS_FILE_NAME
        expected_ids = list(Variant.objects.filter(status__in=Variant.public_statuses()).values_list('id', flat=True))
        self.assertGreater(len(expected_ids), 1)
        with patch('spellbook.tasks.export_variants.DEFAULT_BATCH_SIZE', 1):
            result: TaskResult = export_variants_task.enqueue(file=True, s3=False)
        self.assertTrue(result.is_finished)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        with open(file_path) as f:
            data = json.load(f)
        self.assertEqual([variant['id'] for variant in data['variants']], expected_ids)
        with gzip.open(str(file_path) + '.gz', mode='rt', encoding='utf8') as fz:
            self.assertEqual(json.load(fz), data)

    def test_export_variants_writes_only_changed_representations(self):
        super().generate_and_publish_variants()
        Variant.objects.filter(pk=Variant.objects.order_by('pk').values('pk')[:1]).update(status=Variant.Status.DRAFT)
        recompute_all_counts()
        result: TaskResult = export_variants_task.enqueue(file=True, s3=False)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)

        def written_variant_ids() -> set[str]:
            with patch.object(QuerySet, 'bulk_update', autospec=True, side_effect=QuerySet.bulk_update) as bulk_update:
                result: TaskResult = export_variants_task.enqueue(file=True, s3=False)
                self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
            return {obj.pk for call in bulk_update.call_args_list if call.args[0].model is Variant for obj in call.args[1]}
        self.assertSetEqual(written_variant_ids(), set())
        changed = Variant.objects.filter(status__in=Variant.public_statuses()).order_by('pk').first()
        assert changed is not None
        Variant.objects.filter(pk=changed.pk).update(popularity=1234)
        self.assertSetEqual(written_variant_ids(), {changed.pk})
        self.assertEqual(Variant.objects.defer(None).get(pk=changed.pk).serialized['popularity'], 1234)
        with open(settings.STATIC_BULK_FOLDER / VARIANTS_FILE_NAME) as f:
            exported = {variant['id']: variant for variant in json.load(f)['variants']}
        self.assertEqual(exported[changed.pk]['popularity'], 1234)
        self.assertEqual(len(exported), Variant.objects.filter(status__in=Variant.public_statuses()).count())

    def test_bulk_serialize_writes_only_the_representations_that_changed(self):
        super().generate_and_publish_variants()
        # the representation stored by generate_and_publish_variants predates the status it sets
        self.assertEqual(Variant.objects.bulk_serialize(list(Variant.objects.defer(None)), serializer=VariantSerializer), Variant.objects.count())
        self.assertEqual(Variant.objects.bulk_serialize(list(Variant.objects.defer(None)), serializer=VariantSerializer), 0)
        self.assertEqual(Variant.objects.bulk_serialize(list(Variant.objects.defer(None)), serializer=VariantSerializer, fields=['status']), 0)
        # without the stored representation loaded, there is nothing to compare it with
        self.assertEqual(Variant.objects.bulk_serialize(list(Variant.objects.all()), serializer=VariantSerializer), Variant.objects.count())

    def test_export_variants_chunks_assembly(self):
        super().generate_and_publish_variants()
        variants_ids = list(Variant.objects.filter(status__in=Variant.public_statuses()).values_list('id', flat=True))
        aliases_ids = list(VariantAlias.objects.values_list('id', flat=True))
        # Reassembles the document the very way the forked workers of a parallel export do
        document = json.loads(''.join(build_document(
            [export_variants_chunk(chunk) for chunk in split_into_chunks(variants_ids, 3)],
            [export_variant_aliases_chunk(chunk) for chunk in split_into_chunks(aliases_ids, 3)],
        )))
        self.assertEqual([variant['id'] for variant in document['variants']], variants_ids)
        self.assertEqual([alias['id'] for alias in document['aliases']], aliases_ids)
        self.assertEqual(document['version'], settings.VERSION)

    def test_update_variants_recomputes_salt(self):
        super().generate_and_publish_variants()
        variant_id = Variant.objects.values_list('id', flat=True)[0]
        for score in (0, 1, 2, 3, 3):
            SaltVote.objects.create(user=User.objects.create(username=f'voter{score}{User.objects.count()}'), variant_id=variant_id, score=score)
        with patch('spellbook.tasks.update_variants.edhrec', return_value={}):
            result: TaskResult = update_variants_task.enqueue()
        self.assertTrue(result.is_finished)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        variant = Variant.objects.defer(None).get(pk=variant_id)
        self.assertEqual((variant.salt, variant.salt_vote_count), (1.8, 5))
        self.assertEqual((variant.serialized['salt'], variant.serialized['salt_vote_count']), (1.8, 5))

    def test_notify(self):
        # The only meaningful test is to check that discord utils are available
        import text_utils
        text_utils.discord_chunk('test')

    def test_notify_variants(self):
        super().generate_and_publish_variants()
        first, second, example = Variant.objects.order_by('id')[:3]
        Variant.objects.filter(pk__in=[first.pk, second.pk]).update(status=Variant.Status.OK, spoiler=False)
        Variant.objects.filter(pk=example.pk).update(status=Variant.Status.EXAMPLE, spoiler=False)

        def line(variant: Variant):
            return f'[{variant.name}](<{variant.spellbook_link(raw=True)}>)\n'
        with patch('spellbook.tasks.notify.discord_webhook') as webhook:
            result: TaskResult = notify_task.enqueue(event=EventNotification.variant_published, identifiers=[first.id, second.id, example.id])
            self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
            webhook.assert_called_once()
            text: str = webhook.call_args.args[0]
            self.assertTrue(text.startswith('The following combos have been added to the site:\n'))
            self.assertIn(line(first), text)
            self.assertIn(line(second), text)
            self.assertTrue(text.endswith('The following example combo has been added to the site:\n' + line(example)))
        with patch('spellbook.tasks.notify.discord_webhook') as webhook:
            result = notify_task.enqueue(event=EventNotification.variant_updated, identifiers=[example.id])
            self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
            webhook.assert_called_once_with('The following example combo has been updated:\n' + line(example))

    @override_settings(DISCORD_WEBHOOK_URL='https://discord.test/webhook')
    def test_discord_webhook_failures(self):
        def response(status_code: int, content: dict) -> Response:
            result = Response()
            result.status_code = status_code
            result._content = json.dumps(content).encode()
            result.headers['Via'] = '1.1 google'
            return result
        sent = response(200, {'id': '1'})
        rate_limited = response(429, {'message': 'You are being rate limited.', 'retry_after': 0.3, 'global': False})
        with self.subTest('a rate limited message is sent again after the requested pause'):
            with patch('requests.post', side_effect=[sent, rate_limited, sent, sent]) as post, patch('time.sleep') as sleep:
                discord_webhook('\n'.join(letter * 1500 for letter in 'abc'))
            self.assertEqual([call.kwargs['json']['content'][0] for call in post.call_args_list], ['a', 'b', 'b', 'c'])
            sleep.assert_called_once()
            self.assertGreaterEqual(sleep.call_args.args[0], 0.3)
        with self.subTest('any other failure is raised with its status code'):
            with patch('requests.post', return_value=response(404, {'message': 'Unknown Webhook'})) as post:
                with self.assertRaisesMessage(Exception, 'Webhook failed with status code 404'):
                    discord_webhook('test')
            post.assert_called_once()

    def test_combo_of_the_day(self):
        super().generate_and_publish_variants()
        result: TaskResult = combo_of_the_day_task.enqueue()
        self.assertTrue(result.is_finished)
        self.assertEqual(result.status, TaskResultStatus.SUCCESSFUL)
        check = WebsiteProperty.objects.get(key=COMBO_OF_THE_DAY_PROPERTY).value
        self.assertTrue(Variant.objects.filter(pk=check).exists())
