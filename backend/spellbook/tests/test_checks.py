from itertools import count
from django.db import models
from django.test import SimpleTestCase
from django.test.utils import isolate_apps
from spellbook.checks import check_total_orderings, ordering_errors


@isolate_apps('spellbook')
class TotalOrderingCheckTests(SimpleTestCase):
    model_numbers = count()

    def ordered_model(self, *ordering) -> type[models.Model]:
        class Meta:
            app_label = 'spellbook'

        Meta.ordering = list(ordering)  # type: ignore
        attributes = {
            '__module__': __name__,
            'Meta': Meta,
            'name': models.CharField(max_length=10),
            'key': models.CharField(max_length=10, unique=True),
            'parent': models.ForeignKey('self', on_delete=models.CASCADE, null=True),
        }
        return type(f'Model{next(self.model_numbers)}', (models.Model,), attributes)

    def test_project_orderings_pass(self):
        self.assertEqual(check_total_orderings(), [])

    def test_orderings_with_a_unique_field_pass(self):
        for ordering in (
            [],
            ['id'],
            ['-id'],
            ['pk'],
            ['-pk'],
            ['name', 'key'],
            ['name', '-key'],
            [models.F('id').desc()],
            [models.F('name'), models.F('pk')],
            [models.Case(models.When(name='a', then=models.Value(0)), default=models.Value(1)), 'id'],
        ):
            with self.subTest(ordering=ordering):
                self.assertEqual(ordering_errors(self.ordered_model(*ordering)), [])

    def test_orderings_without_a_unique_field_fail(self):
        for ordering in (
            ['name'],
            ['-name'],
            ['?'],
            ['parent'],
            ['parent__id'],
            [models.F('name').asc()],
            [models.Case(models.When(name='a', then=models.Value(0)), default=models.Value(1))],
        ):
            with self.subTest(ordering=ordering):
                errors = ordering_errors(self.ordered_model(*ordering))
                self.assertEqual([error.id for error in errors], ['spellbook.E001'])
