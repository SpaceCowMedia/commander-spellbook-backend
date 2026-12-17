from datetime import timedelta
from django.apps import apps
from django.contrib import admin
from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_tasks.backends.database.models import DBTaskResult
from django_tasks.base import TaskResultStatus
from spellbook.models import Card


def rendered_for_localization(value) -> str:
    return f'data-iso="{value.isoformat()}"'


def task_result(**kwargs) -> DBTaskResult:
    return DBTaskResult.objects.create(
        args_kwargs={'args': [], 'kwargs': {}},
        task_path='spellbook.tasks.export_variants.export_variants_task',
        backend_name='default',
        run_after=timezone.now(),
        **kwargs,
    )


class LocalDatetimeAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='admin', password='admin', email='admin@example.com')
        cls.task_result = task_result(started_at=timezone.now(), finished_at=timezone.now())
        cls.log_entry = LogEntry.objects.create(user=cls.admin, object_repr='Generated Variants', action_flag=ADDITION)

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def assertRendersForLocalization(self, url: str, *values):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('class="local-datetime"', content)
        for value in values:
            self.assertIn(rendered_for_localization(value), content)

    def test_task_result_datetimes_are_rendered_for_localization(self):
        self.task_result.refresh_from_db()
        datetimes = (self.task_result.enqueued_at, self.task_result.started_at, self.task_result.finished_at)
        for url in (
            reverse('admin:django_tasks_database_dbtaskresult_changelist'),
            reverse('admin:django_tasks_database_dbtaskresult_change', args=[self.task_result.pk]),
        ):
            with self.subTest(url=url):
                self.assertRendersForLocalization(url, *datetimes)

    def test_log_entry_action_time_is_rendered_for_localization(self):
        self.log_entry.refresh_from_db()
        for url in (
            reverse('admin:admin_logentry_changelist'),
            reverse('admin:admin_logentry_change', args=[self.log_entry.pk]),
        ):
            with self.subTest(url=url):
                self.assertRendersForLocalization(url, self.log_entry.action_time)

    def test_task_result_changelist_sorts_by_the_localized_column(self):
        older = task_result()
        DBTaskResult.objects.filter(pk=older.pk).update(enqueued_at=timezone.now() - timedelta(days=1))
        url = reverse('admin:django_tasks_database_dbtaskresult_changelist')
        # the index the o parameter counts in, which includes the action checkbox when the admin has actions
        column = self.client.get(url).context['cl'].list_display.index('enqueued_at_local')
        for ordering, expected in ((column, 'enqueued_at'), (-column, '-enqueued_at')):
            with self.subTest(ordering=ordering):
                response = self.client.get(url, query_params={'o': str(ordering)})  # type: ignore
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [result.pk for result in response.context['cl'].result_list],
                    list(DBTaskResult.objects.order_by(expected).values_list('pk', flat=True)),
                )


class TaskResultChangeViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='admin', password='admin', email='admin@example.com')

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def change_view(self, result: DBTaskResult) -> str:
        response = self.client.get(reverse('admin:django_tasks_database_dbtaskresult_change', args=[result.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_failed_task_shows_its_error_in_place_of_its_last_log_message(self):
        result = task_result(
            status=TaskResultStatus.FAILED,
            metadata={'progress': '81/100', 'log': 'Processing 194257 variants...'},
            exception_class_path='backend.management.commands.task_worker.TaskInterrupted',
            traceback='Traceback (most recent call last):\n  File "x.py", line 1, in <module>\nbackend.management.commands.task_worker.TaskInterrupted: Only 0.77 GiB of memory was left\n',
        )
        content = self.change_view(result)
        self.assertIn('id="progress-bar" class="failed"', content)
        self.assertIn('color: var(--error-fg);">backend.management.commands.task_worker.TaskInterrupted: Only 0.77 GiB of memory was left</pre>', content)
        self.assertNotIn('<pre style="white-space: pre-wrap;">Processing 194257 variants...</pre>', content)

    def test_a_task_failed_without_a_traceback_shows_its_exception(self):
        content = self.change_view(task_result(status=TaskResultStatus.FAILED, exception_class_path='builtins.MemoryError'))
        self.assertIn('color: var(--error-fg);">builtins.MemoryError</pre>', content)

    def test_the_changelist_marks_the_progress_of_failed_tasks(self):
        task_result(status=TaskResultStatus.FAILED, metadata={'progress': '81/100'})
        task_result(status=TaskResultStatus.SUCCEEDED, metadata={'progress': '100/100'})
        response = self.client.get(reverse('admin:django_tasks_database_dbtaskresult_changelist'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('<div class="failed">81/100</div>', content)
        self.assertIn('<div class="">100/100</div>', content)

    def test_a_task_not_failed_shows_its_last_log_message(self):
        content = self.change_view(task_result(status=TaskResultStatus.RUNNING, metadata={'progress': '81/100', 'log': 'Processing 194257 variants...'}))
        self.assertIn('id="progress-bar"></div>', content)
        self.assertIn('<pre style="white-space: pre-wrap;">Processing 194257 variants...</pre>', content)


class ChangelistColumnsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='admin', password='admin', email='admin@example.com')

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def changelists(self):
        for model in apps.get_models():
            if not admin.site.is_registered(model) or type(admin.site.get_model_admin(model)).__module__.split('.')[0] not in ('backend', 'spellbook', 'website'):
                continue
            response = self.client.get(reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_changelist'))
            self.assertEqual(response.status_code, 200, model._meta.label)
            changelist = response.context['cl']
            yield model, changelist, [column for column in changelist.list_display if column != 'action_checkbox']

    def test_every_changelist_shows_the_id_as_its_second_column(self):
        for model, _, columns in self.changelists():
            with self.subTest(model=model._meta.label):
                self.assertEqual(columns[1], 'number' if model is Card else model._meta.pk.name)

    def test_every_changelist_column_is_sortable(self):
        for model, changelist, columns in self.changelists():
            for column in columns:
                with self.subTest(model=model._meta.label, column=column):
                    self.assertIsNotNone(changelist.get_ordering_field(column))
                    response = self.client.get(reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_changelist'), query_params={'o': str(changelist.list_display.index(column))})  # type: ignore
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(changelist.list_display.index(column), response.context['cl'].get_ordering_field_columns())
