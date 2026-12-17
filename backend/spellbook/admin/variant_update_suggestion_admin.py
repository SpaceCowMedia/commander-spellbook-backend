from typing import Any
from django.contrib import admin
from django.contrib.admin import action
from django.utils import timezone
from spellbook.tasks import notify_task, EventNotification
from .utils import SpellbookAdminForm, SpellbookModelAdmin, SpellbookTabularInline
from spellbook.models import Combo, VariantUpdateSuggestion, VariantInVariantUpdateSuggestion


class VariantInVariantUpdateSuggestionAdmin(SpellbookTabularInline):
    model = VariantInVariantUpdateSuggestion
    extra = 0
    verbose_name = 'variant in suggestion'
    verbose_name_plural = 'variants in suggestion'
    autocomplete_fields = ['variant']
    fields = ['variant', 'spellbook_link', 'issue']
    readonly_fields = ['spellbook_link']


class VariantUpdateSuggestionAdminForm(SpellbookAdminForm):
    def related_combos(self):
        if self.instance.pk is None:
            return Combo.objects.none()
        return Combo.objects.filter(
            included_in_variants__variant_update_suggestions__suggestion=self.instance
        ).distinct().order_by('-created')


@action(description='Mark selected suggestions as REJECTED')
def set_rejected(modeladmin, request, queryset):
    queryset.update(status=VariantUpdateSuggestion.Status.REJECTED, updated=timezone.now())
    ids = queryset.exclude(suggested_by=request.user).values_list('pk', flat=True)
    if ids:
        notify_task.enqueue(
            event=EventNotification.variant_update_suggestion_rejected,
            identifiers=[str(pk) for pk in ids],
        )


@action(description='Mark selected suggestions as ACCEPTED')
def set_accepted(modeladmin, request, queryset):
    queryset.update(status=VariantUpdateSuggestion.Status.ACCEPTED, updated=timezone.now())
    ids = queryset.exclude(suggested_by=request.user).values_list('pk', flat=True)
    if ids:
        notify_task.enqueue(
            event=EventNotification.variant_update_suggestion_accepted,
            identifiers=[str(pk) for pk in ids],
        )


@admin.register(VariantUpdateSuggestion)
class VariantUpdateSuggestionAdmin(SpellbookModelAdmin):
    form = VariantUpdateSuggestionAdminForm
    readonly_fields = ['id', 'suggested_by', 'updated', 'created']
    fieldsets = [
        ('General', {'fields': [
            'id',
            'suggested_by',
            'comment',
            'updated',
            'created',
        ]}),
        ('Editable', {'fields': [
            'kind',
            'issue',
            'solution',
        ]}),
        ('Review', {'fields': [
            'status',
            'notes',
        ]}),
    ]
    inlines = [VariantInVariantUpdateSuggestionAdmin]
    list_filter = ['status', 'kind']
    list_display = ['suggestion', 'id', 'kind', 'status', 'updated', 'suggested_by']
    actions = [set_accepted, set_rejected]
    search_fields = [
        '=pk',
        '=suggested_by__username',
        'issue',
        'solution',
        'notes',
        'comment',
    ]

    @admin.display(description='variant update suggestion', ordering='pk')
    def suggestion(self, obj: VariantUpdateSuggestion) -> str:
        return str(obj)

    def get_readonly_fields(self, request: Any, obj: Any | None = ...) -> list[str] | tuple[Any, ...]:
        return list(super().get_readonly_fields(request, obj)) + (
            ['comment'] if obj and not obj.suggested_by == request.user else []
        )

    def save_form(self, request: Any, form: Any, change: bool) -> Any:
        new_object = super().save_form(request, form, change)
        if change:
            if 'status' in form.changed_data and request.user != new_object.suggested_by:
                match new_object.status:
                    case VariantUpdateSuggestion.Status.ACCEPTED:
                        notify_task.enqueue(
                            event='variant_update_suggestion_accepted',
                            identifiers=[str(new_object.pk)],
                        )
                    case VariantUpdateSuggestion.Status.REJECTED:
                        notify_task.enqueue(
                            event='variant_update_suggestion_rejected',
                            identifiers=[str(new_object.pk)],
                        )
        return new_object

    def save_model(self, request: Any, obj: Any, form: Any, change: bool):
        if not change:
            form.instance.suggested_by = request.user
        super().save_model(request, obj, form, change)
