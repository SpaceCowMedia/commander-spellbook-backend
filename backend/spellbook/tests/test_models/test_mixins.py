from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from spellbook.models import Card, CardInCombo
from spellbook.tests.testing import SpellbookTestCaseWithSeeding


class ChangedFieldsManagerTests(SpellbookTestCaseWithSeeding):
    def card_updates(self, queries: CaptureQueriesContext) -> list[str]:
        return [query['sql'] for query in queries if query['sql'].startswith('UPDATE "spellbook_card"')]

    @contextmanager
    def django_bulk_updates(self):
        calls: list[tuple[int, tuple[str, ...]]] = []
        original = QuerySet.bulk_update

        def record(queryset, objs, fields, batch_size=None):
            calls.append((len(objs), tuple(fields)))
            return original(queryset, objs, fields, batch_size)

        with patch.object(QuerySet, 'bulk_update', record):
            yield calls

    def test_only_the_changed_fields_of_each_object_are_written(self):
        cards = list(Card.objects.order_by('pk'))
        cards[0].price_tcgplayer += 1
        cards[1].price_tcgplayer += 1
        cards[1].oracle_text = 'Changed.'
        cards[2].oracle_text = 'Changed.'
        with CaptureQueriesContext(connection) as queries:
            written = Card.objects.bulk_update(cards, ['price_tcgplayer', 'oracle_text', 'type_line'])
        self.assertEqual(written, 3)
        updates = self.card_updates(queries)
        self.assertEqual(len(updates), 3)
        self.assertTrue(updates[0].startswith('UPDATE "spellbook_card" SET "price_tcgplayer" = '))
        self.assertNotIn('"oracle_text"', updates[0])
        self.assertIn('"price_tcgplayer"', updates[1])
        self.assertIn('"oracle_text"', updates[1])
        self.assertTrue(updates[2].startswith('UPDATE "spellbook_card" SET "oracle_text" = '))
        self.assertFalse(any('"type_line"' in sql for sql in updates))
        self.assertEqual(Card.objects.get(pk=cards[1].pk).oracle_text, 'Changed.')
        self.assertEqual(Card.objects.get(pk=cards[0].pk).price_tcgplayer, cards[0].price_tcgplayer)

    def test_unchanged_objects_are_not_written_and_written_ones_are_not_written_again(self):
        cards = list(Card.objects.all())
        cards[0].oracle_text = 'Changed.'
        self.assertEqual(Card.objects.bulk_update(cards, ['oracle_text', 'price_tcgplayer']), 1)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(Card.objects.bulk_update(cards, ['oracle_text', 'price_tcgplayer']), 0)
        self.assertFalse(self.card_updates(queries))

    def test_objects_not_loaded_and_fields_not_loaded_are_written(self):
        stored = Card.objects.order_by('pk').first()
        assert stored is not None
        built = Card(pk=stored.pk, name=stored.name, oracle_text='Built.', price_tcgplayer=Decimal('7.00'))
        deferred = Card.objects.only('pk', 'name').get(pk=stored.pk)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(Card.objects.bulk_update([built], ['oracle_text', 'price_tcgplayer']), 1)
        self.assertIn('"price_tcgplayer"', self.card_updates(queries)[0])
        deferred.oracle_text = Card.objects.get(pk=stored.pk).oracle_text
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(Card.objects.bulk_update([deferred], ['oracle_text']), 1)
        self.assertEqual(len(self.card_updates(queries)), 1)

    def test_values_changed_in_place_are_written(self):
        card = Card.objects.order_by('pk').first()
        assert card is not None
        card.keywords.append('Flying')
        self.assertEqual(Card.objects.bulk_update([card], ['keywords']), 1)
        self.assertIn('Flying', Card.objects.get(pk=card.pk).keywords)

    def test_each_batch_runs_before_the_next_is_built(self):
        cards = list(Card.objects.order_by('pk')[:5])
        for card in cards:
            card.oracle_text = 'Changed.'
        with self.django_bulk_updates() as calls:
            self.assertEqual(Card.objects.bulk_update(cards, ['oracle_text'], batch_size=2), 5)
        self.assertEqual([size for size, _ in calls], [0, 2, 2, 1])

    def test_django_validation_is_kept(self):
        with self.assertRaises(ValueError):
            Card.objects.bulk_update(Card.objects.all(), [])
        with self.assertRaises(ValueError):
            Card.objects.bulk_update(Card.objects.all(), ['oracle_text'], batch_size=0)
        self.assertEqual(Card.objects.bulk_update([], ['oracle_text']), 0)

    def test_batched_updates_write_every_field_one_batch_at_a_time(self):
        rows = list(CardInCombo.objects.order_by('pk')[:5])
        with self.django_bulk_updates() as calls:
            self.assertEqual(CardInCombo.objects.bulk_update(rows, ['quantity', 'order'], batch_size=2), 5)
        self.assertEqual(calls, [(size, ('quantity', 'order')) for size in (2, 2, 1)])
