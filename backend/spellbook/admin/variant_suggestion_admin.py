from typing import Any
from django.contrib import admin, messages
from django.contrib.admin import action
from django.db.models import Q
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.urls import reverse, path
from django.http.request import HttpRequest
from django.shortcuts import redirect
from spellbook.models import Card, Template, VariantSuggestion, CardUsedInVariantSuggestion, TemplateRequiredInVariantSuggestion, FeatureProducedInVariantSuggestion
from spellbook.tasks import notify_task, EventNotification
from .ingredient_admin import OrderedIngredientAdmin
from .utils import AutocompleteTextInput, SpellbookModelAdmin, SpellbookTabularInline, CardCountListFilter, CustomFilter


class CardUsedInVariantSuggestionAdminInline(OrderedIngredientAdmin):
    fields = ['card', *OrderedIngredientAdmin.fields]
    model = CardUsedInVariantSuggestion
    verbose_name = 'Card'
    verbose_name_plural = 'Cards'
    max_num = VariantSuggestion.max_cards

    formfield_name_overrides = {'card': {'widget': AutocompleteTextInput(Card, admin.site)}}


class TemplateRequiredInVariantAdminInline(OrderedIngredientAdmin):
    fields = ['template', 'scryfall_query', *OrderedIngredientAdmin.fields]
    model = TemplateRequiredInVariantSuggestion
    verbose_name = 'Template'
    verbose_name_plural = 'Templates'
    max_num = VariantSuggestion.max_templates

    formfield_name_overrides = {'template': {'widget': AutocompleteTextInput(Template, admin.site)}}


class FeatureProducedInVariantAdminInline(SpellbookTabularInline):
    fields = ['feature']
    model = FeatureProducedInVariantSuggestion
    verbose_name = 'Feature'
    verbose_name_plural = 'Features'
    min_num = 1
    max_num = VariantSuggestion.max_features
    extra = 0


class VariantOfFilter(CustomFilter):
    title = 'is a variant of an existing combo'
    parameter_name = 'has_variant_of'
    data_type = bool

    def lookups(self, request, model_admin):
        return [(True, 'Yes'), (False, 'No')]

    def filter(self, value: bool) -> Q:
        return Q(variant_of__isnull=not value)


@action(description='Mark selected suggestions as REJECTED')
def set_rejected(modeladmin, request, queryset):
    queryset.update(status=VariantSuggestion.Status.REJECTED, updated=timezone.now())
    ids = queryset.exclude(suggested_by=request.user).values_list('pk', flat=True)
    if ids:
        notify_task.enqueue(
            event=EventNotification.variant_suggestion_rejected,
            identifiers=[str(pk) for pk in ids],
        )


@admin.register(VariantSuggestion)
class VariantSuggestionAdmin(SpellbookModelAdmin):
    save_as = True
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
            'variant_of',
            'mana_needed',
            'easy_prerequisites',
            'notable_prerequisites',
            'description',
            'spoiler',
        ]}),
        ('Review', {'fields': [
            'status',
            'notes',
        ]}),
    ]
    inlines = [CardUsedInVariantSuggestionAdminInline, TemplateRequiredInVariantAdminInline, FeatureProducedInVariantAdminInline]
    list_filter = ['status', VariantOfFilter, CardCountListFilter, 'spoiler']
    list_display = ['name', 'id', 'status', 'spoiler', 'updated', 'created']
    actions = [set_rejected]
    search_fields = [
        '=pk',
        '=suggested_by__username',
        'uses__card',
        'uses__card_unaccented',
        'uses__card_unaccented_simplified',
        'uses__card_unaccented_simplified_with_spaces',
        'requires__template',
        'produces__feature',
        'notes',
        'comment',
    ]
    raw_id_fields = ['variant_of']

    def get_readonly_fields(self, request: Any, obj: Any | None = ...) -> list[str] | tuple[Any, ...]:
        return list(super().get_readonly_fields(request, obj)) + (
            ['comment'] if obj and not obj.suggested_by == request.user else []
        )

    def save_form(self, request: Any, form: Any, change: bool) -> Any:
        new_object = super().save_form(request, form, change)
        if change:
            if 'status' in form.changed_data and request.user != new_object.suggested_by:
                match new_object.status:
                    case VariantSuggestion.Status.ACCEPTED:
                        notify_task.enqueue(
                            event='variant_suggestion_accepted',
                            identifiers=[str(new_object.pk)],
                        )
                    case VariantSuggestion.Status.REJECTED:
                        notify_task.enqueue(
                            event='variant_suggestion_rejected',
                            identifiers=[str(new_object.pk)],
                        )
        return new_object

    def save_model(self, request: Any, obj: Any, form: Any, change: bool):
        if not change:
            form.instance.suggested_by = request.user
        super().save_model(request, obj, form, change)

    def accept_as_update(self, request: HttpRequest, pk: int, combo_pk: int):
        suggestion_url = reverse('admin:spellbook_variantsuggestion_change', args=[pk])
        messages.warning(request, mark_safe(
            f'You should edit the combo below so that it will also generate <a href="{suggestion_url}" target="_blank">the suggested variant #{pk}</a>'
        ))
        return redirect('admin:spellbook_combo_change', combo_pk)

    def get_urls(self):
        return [
            path(
                'accept-as-update/<int:pk>/<int:combo_pk>',
                self.admin_site.admin_view(view=self.accept_as_update, cacheable=False),
                name='spellbook_variantsuggestion_accept_as_update',
            ),
        ] + super().get_urls()
