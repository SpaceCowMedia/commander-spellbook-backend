from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models.query import QuerySet
from django.utils.http import urlencode
from django.utils.html import format_html
from django.urls import reverse, path
from django.http import HttpRequest
from django.shortcuts import redirect
from django.contrib import admin, messages
from django.contrib.admin import action
from django.forms import Textarea
from django.utils import timezone
from django.tasks import TaskResult
from spellbook.models import Variant, CardInVariant, TemplateInVariant, DEFAULT_BATCH_SIZE, recompute_counts, refresh_contained_reasons
from spellbook.transformers.variants_query_transformer import variants_query_parser
from spellbook.serializers import VariantSerializer
from spellbook.tasks import export_variants_task, notify_task, generate_variants_task
from .utils import IdentityFilter, SpellbookModelAdmin, SpellbookAdminForm, CardCountListFilter
from .card_admin import card_images
from .ingredient_admin import IngredientAdmin


class CardInVariantAdminInline(IngredientAdmin):
    # generation reads the quantity and the commanders from the combos again every time
    readonly_fields = ['card_name', 'quantity', 'must_be_commander']
    fields = ['card_name', IngredientAdmin.fields[0], 'used_face', *IngredientAdmin.fields[1:]]  # pyright: ignore[reportGeneralTypeIssues]
    model = CardInVariant
    verbose_name = 'Card'
    verbose_name_plural = 'Cards'
    can_delete = False

    def has_add_permission(self, request, obj: Variant | None = None) -> bool:
        return False

    def has_delete_permission(self, request, obj: Variant | None = None) -> bool:
        return False

    def card_name(self, instance):
        card = instance.card
        html = '<a href="{}" class="card-name">{}</a>'
        return format_html(html, reverse('admin:spellbook_card_change', args=(card.pk,)), card.name)


class TemplateInVariantAdminInline(IngredientAdmin):
    readonly_fields = ['template', 'quantity', 'must_be_commander']
    fields = ['template', *IngredientAdmin.fields]
    model = TemplateInVariant
    verbose_name = 'Template'
    verbose_name_plural = 'Templates'
    can_delete = False

    def has_add_permission(self, request, obj: Variant | None = None) -> bool:
        return False

    def has_delete_permission(self, request, obj: Variant | None = None) -> bool:
        return False


class VariantForm(SpellbookAdminForm):
    class Meta:
        widgets = {
            'notes': Textarea(attrs={'rows': 2}),
            'comment': Textarea(attrs={'rows': 2}),
        }


def set_status(request, queryset, status: Variant.Status):
    publish = status in Variant.public_statuses()
    now = timezone.now()
    # The admin serves its requests on a connection of its own, so the transaction has to be opened
    # on the database the router picks rather than on the default one: the lock below is taken by the
    # routed connection, and would find itself still in autocommit if the block were opened elsewhere.
    using = router.db_for_write(Variant)
    with transaction.atomic(using=using):
        # Locking in primary key order keeps two editors working on overlapping selections from
        # deadlocking, or from counting each other's half applied statuses. The ids are taken from
        # the action queryset first because a search can leave it with a DISTINCT that no database
        # accepts together with a row lock.
        ids = list(queryset.values_list('pk', flat=True))
        locked = Variant.objects.using(using).filter(pk__in=ids).order_by('pk').select_for_update()
        variants = list(VariantSerializer.prefetch_related(locked))
        unpublished = [variant for variant in variants if not variant.published]
        published = [variant for variant in variants if variant.published]
        # Only the variants crossing the public boundary move any count, their own and their siblings', or the bracket of the variants containing them
        crossing = [variant.pk for variant in variants if (variant.status in Variant.public_statuses()) != publish]
        for variant in variants:
            variant.published = variant.published or publish
            variant.status = status
            variant.updated = now
        Variant.objects.bulk_serialize(variants, fields=['status', 'published', 'updated'], serializer=VariantSerializer, batch_size=DEFAULT_BATCH_SIZE)
        recompute_counts(variant_ids=crossing)
    # outside the transaction, since writing other variants while holding the locks above could deadlock two editors
    refresh_contained_reasons(crossing, containing=True)
    plural = 's' if len(variants) > 1 else ''
    messages.success(request, f'{len(variants)} variant{plural} marked as {status.label}.')
    if publish:
        if unpublished:
            notify_task.enqueue(
                event='variant_published',
                identifiers=[str(variant.pk) for variant in unpublished],
            )
        if published:
            notify_task.enqueue(
                event='variant_updated',
                identifiers=[str(variant.pk) for variant in published],
            )


def status_action(status: Variant.Status):
    @action(description=f'Mark selected variants as {status.label}')
    def set_status_action(modeladmin, request, queryset: QuerySet):
        set_status(request, queryset, status)
    set_status_action.__name__ = f'set_{status.name.lower()}'
    return set_status_action


@admin.register(Variant)
class VariantAdmin(SpellbookModelAdmin):
    form = VariantForm
    generated_readonly_fields = [
        'id',
        'updated',
        'created',
        'produces_link',
        'of_link',
        'includes_link',
        'identity',
        'spoiler',
        'scryfall_link',
        'spellbook_link',
        'popularity',
        'hulkline',
    ]
    readonly_fields = generated_readonly_fields + Variant.computed_fields()
    fieldsets = [
        ('Generated', {'fields': generated_readonly_fields}),  # type: ignore[typeddict-item]
        ('Editable', {'fields': [
            'status',
            'mana_needed',
            'easy_prerequisites',
            'notable_prerequisites',
            'description',
            'notes',
            'comment',
        ]}),
        ('Bracket', {
            'fields': ['bracket', 'bracket_reasons'],
            'classes': ['collapse'],
            'description': 'Bracket-related data for this variant.',
        }),
        ('Legalities', {
            'fields': Variant.legalities_fields(),
            'classes': ['collapse'],
            'description': 'Legalities are updated during generation.',
        }),
        ('Prices', {
            'fields': Variant.prices_fields(),
            'classes': ['collapse'],
            'description': 'Prices are updated during generation.',
        }),
    ]
    list_filter = ['status', CardCountListFilter, IdentityFilter, 'legal_commander', 'spoiler']
    list_display = ['name', 'id', 'status', 'identity', 'updated', 'created']
    actions = [status_action(status) for status in Variant.Status]
    search_fields = ['pk']
    search_help_text = 'You can search variants using the usual Commander Spellbook query syntax.'

    def get_autocomplete_extra(self, request: HttpRequest, obj: Variant):
        return {
            'status': obj.get_status_display(),
            'cards': [{'text': row.card.name, 'quantity': row.quantity, 'used_face': row.used_face} | card_images(row.card) for row in obj.cardinvariant_set.select_related('card').order_by('order', 'pk')],
            'templates': [{'text': row.template.name, 'quantity': row.quantity} for row in obj.templateinvariant_set.select_related('template').order_by('order', 'pk')],
            'needs': [],
            'produces': [{'text': row.feature.name, 'quantity': row.quantity} for row in obj.featureproducedbyvariant_set.select_related('feature').order_by('pk')],
        }

    @admin.display(description='produces')
    def produces_link(self, obj: Variant):
        features = [
            (f'{produced.quantity}x ' if produced.quantity > 1 else '') + produced.feature.name
            for produced
            in obj.featureproducedbyvariant_set.all()
        ]
        format_for_each = '{}<br>'
        html = f'<a href="{{}}">{format_for_each * len(features)}</a>'
        return format_html(html, reverse('admin:spellbook_feature_changelist') + '?' + urlencode({'produced_by_variants__pk': str(obj.pk)}), *features)

    @admin.display(description='of')
    def of_link(self, obj):
        combos = list(obj.of.all())
        format_for_each = '{}<br>'
        html = f'<a href="{{}}">{format_for_each * len(combos)}</a>'
        return format_html(html, reverse('admin:spellbook_combo_changelist') + '?' + urlencode({'variants__pk': str(obj.pk)}), *combos)

    @admin.display(description='includes')
    def includes_link(self, obj):
        combos = list(obj.includes.all())
        format_for_each = '{}<br>'
        html = f'<a href="{{}}">{format_for_each * len(combos)}</a>'
        return format_html(html, reverse('admin:spellbook_combo_changelist') + '?' + urlencode({'included_in_variants__pk': str(obj.pk)}), *combos)

    def get_inlines(self, request, obj: Variant | None = None):
        inlines: list = []
        if obj is None or obj.pk is None or obj.uses.exists():
            inlines.append(CardInVariantAdminInline)
        if obj is None or obj.pk is None or obj.requires.exists():
            inlines.append(TemplateInVariantAdminInline)
        return inlines

    def generate(self, request: HttpRequest):
        if request.method == 'POST' and request.user.is_authenticated:
            # Unchecked checkboxes are not posted at all, so presence means enabled
            full = bool(request.POST.get('full'))
            result: TaskResult = generate_variants_task.enqueue(started_by_user_id=request.user.pk, incremental=not full)
            if full:
                messages.info(request, 'Enqueued full variant generation task for all combos.')
            else:
                messages.info(request, 'Enqueued incremental variant generation task.')
            return redirect('admin:django_tasks_database_dbtaskresult_change', result.id)
        return redirect('admin:spellbook_variant_changelist')

    def export(self, request: HttpRequest):
        if request.method == 'POST' and request.user.is_authenticated:
            from ..tasks.s3_upload import can_upload_to_s3
            s3 = can_upload_to_s3()
            result: TaskResult = export_variants_task.enqueue(file=not s3, s3=s3)
            messages.info(request, 'Enqueued variant export task.')
            return redirect('admin:django_tasks_database_dbtaskresult_change', result.id)
        return redirect('admin:spellbook_variant_changelist')

    def get_urls(self):
        return [
            path(
                'generate/',
                self.admin_site.admin_view(view=self.generate, cacheable=False),  # pyright: ignore[reportArgumentType]
                name='spellbook_variant_generate',
            ),
            path(
                'export/',
                self.admin_site.admin_view(view=self.export, cacheable=False),  # pyright: ignore[reportArgumentType]
                name='spellbook_variant_export',
            ),
        ] + super().get_urls()

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_search_results(self, request: HttpRequest, queryset, search_term: str) -> tuple[QuerySet, bool]:
        try:
            result = variants_query_parser(queryset, search_term)
            return result, False
        except ValidationError as e:
            for message in e.messages:
                messages.warning(request, message)
            return queryset, False

    def after_save_related(self, request, form, formsets, change):
        variant: Variant = form.instance
        if change and 'status' in form.changed_data:
            if variant.status in Variant.public_statuses():
                if variant.published:
                    notify_task.enqueue(
                        event='variant_updated',
                        identifiers=[str(variant.pk)],
                    )
                else:
                    variant.published = True
                    notify_task.enqueue(
                        event='variant_published',
                        identifiers=[str(variant.pk)],
                    )
        variant.update_variant()
        # Feature: update serialized JSON when variant is edited
        # effectively resulting in a real time update of the variant
        variant.update_serialized(VariantSerializer)
        variant.save()
        if change and 'status' in form.changed_data:
            recompute_counts(variant_ids=[variant.pk])

    def lookup_allowed(self, lookup: str, value: str, request) -> bool:
        if lookup in (
            'generated_by__pk',
            'uses__pk',
            'of__pk',
            'includes__pk',
        ):
            return True
        return super().lookup_allowed(lookup, value, request)  # type: ignore  # deprecated typing
