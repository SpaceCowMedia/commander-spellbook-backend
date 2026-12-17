from django.contrib import admin
from django.http import HttpRequest
from django.utils.html import format_html
from django_tasks.backends.database.admin import DBTaskResultAdmin
from django_tasks.backends.database.models import DBTaskResult
from django_tasks.base import TaskResultStatus
from spellbook.admin.utils import LocalDatetimeAdminMixin

admin.site.unregister(DBTaskResult)


class TaskNameFilter(admin.SimpleListFilter):
    title = "task name"
    parameter_name = "task_path"

    def lookups(self, request, model_admin):
        task_names: list[str] = sorted(DBTaskResult.objects.values_list("task_path", flat=True).distinct())
        return [(name, name.rsplit(".", 1)[1]) for name in task_names]

    def queryset(self, request, queryset):
        value = self.value()
        if value:
            return queryset.filter(task_path=value)
        return queryset


@admin.register(DBTaskResult)
class TaskResultAdmin(LocalDatetimeAdminMixin, DBTaskResultAdmin):
    date_hierarchy = 'enqueued_at'
    list_filter = ('status', TaskNameFilter)  # type: ignore[assignment]
    list_display = (  # type: ignore[assignment]
        'task_name',
        'id',
        'status',
        'progress',
        'enqueued_at',
        'started_at',
        'finished_at',
        'priority',
        'queue_name',
    )

    @admin.display(description='task name', ordering='task_path')
    def task_name(self, obj: DBTaskResult) -> str:
        return obj.task_name

    @admin.display(ordering='metadata__progress')
    def progress(self, obj: DBTaskResult) -> str:
        if not obj.metadata.get('progress'):
            return self.get_empty_value_display()
        return format_html('<div class="{}">{}</div>', 'failed' if obj.status == TaskResultStatus.FAILED else '', obj.metadata['progress'])

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj is not None and obj.status == TaskResultStatus.FAILED:
            context['error'] = next((line for line in reversed(obj.traceback.splitlines()) if line.strip()), obj.exception_class_path or 'The task failed')
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_fields(self, request: HttpRequest, obj: DBTaskResult | None = None):
        fields = super().get_fields(request, obj)
        fields.remove(self.local_datetime_alias('run_after'))
        return fields
