from collections import defaultdict
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode
from adminsortable2.admin import CustomInlineFormSet
from django.contrib.admin import ActionLocation, action
from django.contrib.admin.options import InlineModelAdmin
from django.db.models import Case, Exists, OuterRef, Subquery, Sum, When, Count, Q, QuerySet
from django.contrib import admin, messages
from django.forms.models import BaseModelFormSet
from django.http import HttpResponse
from django.http.request import HttpRequest
from django.forms import Textarea
from django.template.response import TemplateResponse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString, mark_safe
from django.urls import reverse
from django.shortcuts import redirect
from django.utils import timezone
from django.tasks import TaskResult
from spellbook.models import Card, Explanation, FeatureAttribute, FeatureNeededInCombo, FeatureProducedInCombo, Template, Feature, Combo, CardInCombo, TemplateInCombo, Variant, VariantIncludesCombo, VariantOfCombo, VariantSuggestion, CardUsedInVariantSuggestion, TemplateRequiredInVariantSuggestion, ZoneLocation
from spellbook.models.references import ALIAS_MARKER, ALIAS_PREFIX, ATTRIBUTE_NAME_RESERVED_CHARACTERS, BUILT_IN_KEYS, FACE_MARKER, FEATURE_NAME_RESERVED_CHARACTERS, KEY_MARKER, LINE_REFERENCE_PREFIX, REFERENCE_BRACKETS, SELECTOR_MARKER, attribute_keys_referenced, references_past_copies_needed, references_to_features_not_needed, references_to_unknown_keys
from spellbook.models.utils import sanitize_newlines_apostrophes_and_quotes
from spellbook.tasks import generate_variants_task
from .utils import ReferencesAutocompleteMixin, SpellbookModelAdmin, SpellbookTabularInline, SpellbookAdminForm, CustomFilter, IngredientCountListFilter, attribute_autocomplete_source, join_for_message, object_tool
from .card_admin import card_images
from .ingredient_admin import ComboIngredientAdmin, IngredientForm, WithFeatureAttributesAdminInline


DUPLICATE_CONFIRMATION_INPUT_NAME = '_confirm_duplicate'
DUPLICATE_CANCELLATION_INPUT_NAME = '_cancel_duplicate'
DUPLICATE_COMBOS_DISPLAY_LIMIT = 10
ALL_ZONE_LOCATIONS = ''.join(ZoneLocation.values)


def create_missing_object_message(url: str) -> str:
    return f'<a href="{url}" target="_blank"><u>Click here to add it</u></a>. Remember to refresh this page after adding the missing item.'


def find_duplicate_combos(
    cards: dict[int, int],
    templates: dict[int, int],
    features_needed: dict[int, int],
    excluded_combo_id: int | None = None,
) -> list[Combo]:
    '''Find the combos requiring exactly the given cards, templates and features, in the given quantities.'''
    duplicate_combos_query = Combo.objects.filter(
        rows_adding_up_to(CardInCombo, 'card_id', cards),
        rows_adding_up_to(TemplateInCombo, 'template_id', templates),
        rows_adding_up_to(FeatureNeededInCombo, 'feature_id', features_needed),
    )
    if excluded_combo_id is not None:
        duplicate_combos_query = duplicate_combos_query.exclude(pk=excluded_combo_id)
    return list(duplicate_combos_query.only('pk', 'status', 'name'))


def rows_adding_up_to(model: type[CardInCombo | TemplateInCombo | FeatureNeededInCombo], key: str, quantities: dict[int, int]) -> Q:
    '''Matches the combos whose rows of the given model add up to exactly the given quantities by key.

    Each model is grouped on its own: grouping the three together would multiply their rows into each other's sums.
    Only the combos having a row of the first key are grouped, as every combo matching has one.'''
    if not quantities:
        return Q(~Exists(model.objects.filter(combo_id=OuterRef('pk'))))
    sums = {f'quantity_{i}': Sum('quantity', filter=Q(**{key: k})) for i, k in enumerate(quantities)}
    matching_combos = model.objects \
        .filter(combo_id__in=Subquery(model.objects.filter(**{key: next(iter(quantities))}).values('combo_id'))) \
        .values('combo_id') \
        .alias(total=Sum('quantity'), **sums) \
        .filter(total=sum(quantities.values()), **{alias: quantity for alias, quantity in zip(sums, quantities.values())}) \
        .values('combo_id')
    return Q(pk__in=matching_combos)


def submitted_quantities(formset: BaseModelFormSet | None, related_field_name: str) -> dict[int, int] | None:
    '''Sum the submitted quantities by related object id, or None if the submitted data can't be interpreted.

    The id read is the one the foreign key stores, which for a card is its number rather than its primary key.'''
    if formset is None or formset.model is None or not formset.is_valid():
        return None
    target = formset.model._meta.get_field(related_field_name).target_field.attname
    quantity_by_id = defaultdict[int, int](int)
    for form_data in formset.cleaned_data:
        if not form_data or form_data.get('DELETE'):
            continue
        related_object = form_data.get(related_field_name)
        if related_object is None:
            continue
        quantity_by_id[getattr(related_object, target)] += form_data.get('quantity') or 1
    return quantity_by_id


def submitted_multiple_copies(data: Mapping[str, Any], prefix: str) -> bool:
    '''Whether the submitted inline rows with the given prefix require more than one copy of something.'''
    total_forms: str = data.get(f'{prefix}-TOTAL_FORMS', '0')
    if not total_forms.isdigit():
        return False
    for i in range(int(total_forms)):
        quantity: str = data.get(f'{prefix}-{i}-quantity', '1')
        if quantity.isdigit() and int(quantity) > 1 and data.get(f'{prefix}-{i}-DELETE', 'off') != 'on':
            return True
    return False


def duplicate_combos_links(duplicate_combos: list[Combo]) -> SafeString:
    links = format_html_join(
        ', ',
        '<a href="{}" target="_blank">[{}] {}</a>',
        (
            (reverse('admin:spellbook_combo_change', args=[combo.pk]), combo.get_status_display(), combo.pk)
            for combo in duplicate_combos[:DUPLICATE_COMBOS_DISPLAY_LIMIT]
        ),
    )
    if len(duplicate_combos) > DUPLICATE_COMBOS_DISPLAY_LIMIT:
        links += mark_safe('...')
    return links


def reference_syntax(inline_admin_formsets) -> dict[str, Any]:
    '''What reference_autocomplete.js completes references with: their syntax, the rows needing the
    features they can name, and where attribute names are listed.'''
    return {
        'brackets': REFERENCE_BRACKETS,
        'aliasPrefix': ALIAS_PREFIX,
        'linePrefix': LINE_REFERENCE_PREFIX,
        'faceMarker': FACE_MARKER,
        'selectorMarker': SELECTOR_MARKER,
        'keyMarker': KEY_MARKER,
        'aliasMarker': ALIAS_MARKER,
        'featureNameReserved': FEATURE_NAME_RESERVED_CHARACTERS,
        'attributeNameReserved': ATTRIBUTE_NAME_RESERVED_CHARACTERS,
        'builtInKeys': BUILT_IN_KEYS,
        'neededFeatures': next((inline.formset.prefix for inline in inline_admin_formsets if inline.formset.model is FeatureNeededInCombo), None),
        'attributeSource': attribute_autocomplete_source(),
    }


class ComboForm(SpellbookAdminForm):
    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        if not cleaned_data.get('allow_multiple_copies') and submitted_multiple_copies(self.data, 'cardincombo_set'):
            self.add_error('allow_multiple_copies', 'Cannot require more than one copy of the same card without allowing multiple copies')
        return cleaned_data

    def variants_of_this(self):
        if self.instance.pk is None:
            return Variant.objects.none()
        return self.instance.variants.order_by(Case(
            When(status=Variant.Status.NEEDS_REVIEW, then=0),
            When(status=Variant.Status.DRAFT, then=1),
            When(status=Variant.Status.NEW, then=2),
            default=2
        ), '-updated')

    def variants_that_include_this(self):
        if self.instance.pk is None:
            return Variant.objects.none()
        return self.instance.included_in_variants.order_by(Case(
            When(status=Variant.Status.NEEDS_REVIEW, then=0),
            When(status=Variant.Status.DRAFT, then=1),
            When(status=Variant.Status.NEW, then=2),
            default=2
        ), '-updated')

    class Meta:
        widgets = {
            'notes': Textarea(attrs={'rows': 2}),
            'comment': Textarea(attrs={'rows': 2}),
        }


class ComboIngredientForm(IngredientForm):
    def clean(self):
        if not self.fields['zone_locations'].required and not self.cleaned_data.get('zone_locations'):
            self.cleaned_data['zone_locations'] = ALL_ZONE_LOCATIONS
        return super().clean()


class ComboIngredientInlineFormSet(CustomInlineFormSet):
    def is_utility_combo(self) -> bool:
        status = self.data.get('status') if self.is_bound else self.instance.status
        return status == Combo.Status.UTILITY

    def add_fields(self, form: ComboIngredientForm, index: int | None) -> None:
        super().add_fields(form, index)  # type: ignore  # untyped third party method
        if self.is_utility_combo():
            form.fields['zone_locations'].required = False


class ComboIngredientAdminInline(ReferencesAutocompleteMixin, ComboIngredientAdmin):
    '''Inline of an ingredient of a combo. Starting locations are optional on utility combos, since they don't
    restrict what such a combo matches: leaving them blank saves the ingredient as starting in every zone.'''
    form = ComboIngredientForm
    formset = ComboIngredientInlineFormSet


class CardInComboAdminInline(ComboIngredientAdminInline):
    fields = ['card', ComboIngredientAdmin.fields[0], 'used_face', *ComboIngredientAdmin.fields[1:]]  # pyright: ignore[reportGeneralTypeIssues]
    model = CardInCombo
    verbose_name = 'Card'
    verbose_name_plural = 'Required Cards'
    autocomplete_fields = ['card']

    def get_extra(self, request: HttpRequest, obj: Combo | None = None, **kwargs: Any) -> int:
        result = super().get_extra(request, obj, **kwargs)
        if hasattr(request, 'from_suggestion') and request.from_suggestion is not None:  # type: ignore
            result += len(request.from_suggestion.uses_dict)  # type: ignore
        return result


class TemplateInComboAdminInline(ComboIngredientAdminInline):
    fields = ['template', *ComboIngredientAdmin.fields]
    model = TemplateInCombo
    verbose_name = 'Template'
    verbose_name_plural = 'Required Templates'
    autocomplete_fields = ['template']

    def get_extra(self, request: HttpRequest, obj: Combo | None = None, **kwargs: Any) -> int:
        result = super().get_extra(request, obj, **kwargs)
        if hasattr(request, 'from_suggestion') and request.from_suggestion is not None:  # type: ignore
            result += len(request.from_suggestion.requires_dict)  # type: ignore
        return result


class FeatureNeededInComboAdminInline(ReferencesAutocompleteMixin, ComboIngredientAdmin):
    fields = [
        'feature',
        *ComboIngredientAdmin.fields,
        'any_of_attributes',
        'all_of_attributes',
        'none_of_attributes',
    ]
    model = FeatureNeededInCombo
    verbose_name = 'Feature'
    verbose_name_plural = 'Required Features'
    autocomplete_fields = ['feature', 'any_of_attributes', 'all_of_attributes', 'none_of_attributes']

    def get_extra(self, request: HttpRequest, obj: Combo | None = None, **kwargs: Any) -> int:
        result = super().get_extra(request, obj, **kwargs)
        if hasattr(request, 'from_suggestion') and request.from_suggestion is not None:  # type: ignore
            result += len(request.from_suggestion.needs_dict)  # type: ignore
        if hasattr(request, 'parent_feature') and request.parent_feature is not None:  # type: ignore
            result += 1
        if hasattr(request, 'child_feature') and request.child_feature is not None:  # type: ignore
            result += 1
        return result


class FeatureProducedInComboAdminInline(ReferencesAutocompleteMixin, WithFeatureAttributesAdminInline):
    model = FeatureProducedInCombo
    related_field = 'feature'
    fields = tuple(Explanation.explanation_fields())
    extra = 0
    verbose_name = 'Feature'
    verbose_name_plural = 'Produced Features'

    def get_extra(self, request: HttpRequest, obj: Combo | None = None, **kwargs: Any) -> int:
        result = super().get_extra(request, obj, **kwargs)
        if hasattr(request, 'from_suggestion') and request.from_suggestion is not None:  # type: ignore
            result += len(request.from_suggestion.produces_dict)  # type: ignore
        if hasattr(request, 'parent_feature') and request.parent_feature is not None:  # type: ignore
            result += 1
        if hasattr(request, 'child_feature') and request.child_feature is not None:  # type: ignore
            result += 1
        return result


class FeatureRemovedInComboAdminInline(SpellbookTabularInline):
    model = Combo.removes.through
    extra = 0
    verbose_name = 'Feature'
    verbose_name_plural = 'Removed Features'
    autocomplete_fields = ['feature']
    classes = ['collapse']


class PayoffFilter(CustomFilter):
    title = 'is payoff'
    parameter_name = 'payoff'
    data_type = bool

    def lookups(self, request, model_admin):
        return [(True, 'Yes'), (False, 'No')]

    def filter(self, value: bool) -> Q:
        return Q(
            pk__in=Combo.objects.alias(
                needs_utility_count=Count('needs', distinct=True, filter=Q(needs__status__in=(Feature.Status.HIDDEN_UTILITY, Feature.Status.PUBLIC_UTILITY))),
                needs_count=Count('needs', distinct=True),
                is_payoff=Q(needs_count__gt=0, needs_utility_count=0),
            ).filter(is_payoff=value),
        )


class VariantRelatedFilter(CustomFilter):
    title = 'how is used by variants'
    parameter_name = 'in_variants'

    def lookups(self, request, model_admin):
        return [
            ('unused', 'Unused'),
            ('overlapping', 'Overlapping'),
            ('redundant', 'Redundant'),
            ('not_working', 'Not Working'),
        ]

    def filter(self, value: str) -> Q:
        generated = VariantOfCombo.objects.filter(combo=OuterRef('pk'))
        match value:
            case 'unused':
                return Q(~Exists(VariantIncludesCombo.objects.filter(combo=OuterRef('pk'))), status__in=(Combo.Status.GENERATOR, Combo.Status.UTILITY))
            case 'overlapping':
                return Q(
                    pk__in=Combo.objects.alias(
                        possible_overlaps=Count('variants__of', distinct=True),
                    ).filter(possible_overlaps__gt=1),
                )
            case 'redundant':
                generated_by_another = VariantOfCombo.objects.filter(variant=OuterRef('variant')).exclude(combo=OuterRef(OuterRef('pk')))
                return Q(Exists(generated), ~Exists(generated.exclude(Exists(generated_by_another))))
            case 'not_working':
                return Q(Exists(generated), ~Exists(generated.exclude(variant__status=Variant.Status.NOT_WORKING)))
        return Q()


def describe_combos(ids: list[int]) -> str:
    return f'combo {ids[0]}' if len(ids) == 1 else f'combos {join_for_message(ids)}'


@admin.register(Combo)
class ComboAdmin(ReferencesAutocompleteMixin, SpellbookModelAdmin):
    form = ComboForm
    save_as = True
    readonly_fields = ['id', 'scryfall_link', 'updated', 'created']
    fieldsets = [
        ('Generated', {'fields': ['id', 'scryfall_link', 'updated', 'created']}),
        ('More Requirements', {'fields': [('mana_needed', 'is_mana_needed_an_accurate_minimum'), 'easy_prerequisites', 'notable_prerequisites']}),
        ('Description', {'fields': ['status', 'allow_many_cards', 'allow_multiple_copies', 'description', 'notes', 'comment']}),
    ]
    inlines = [
        CardInComboAdminInline,
        FeatureNeededInComboAdminInline,
        TemplateInComboAdminInline,
        FeatureProducedInComboAdminInline,
        FeatureRemovedInComboAdminInline,
    ]
    list_filter = ['status', 'allow_many_cards', 'allow_multiple_copies', IngredientCountListFilter, PayoffFilter, VariantRelatedFilter]
    search_fields = [
        '=pk',
        'uses__name',
        'uses__name_unaccented',
        'uses__name_unaccented_simplified',
        'uses__name_unaccented_simplified_with_spaces',
        'requires__name',
        'produces__name',
        'needs__name'
    ]
    list_display = ['name', 'id', 'status', 'allow_many_cards', 'allow_multiple_copies', 'updated', 'variant_count']
    actions = ['generate_variants']

    def get_autocomplete_extra(self, request: HttpRequest, obj: Combo):
        return {
            'status': obj.get_status_display(),
            'cards': [{'text': row.card.name, 'quantity': row.quantity} | card_images(row.card) for row in obj.cardincombo_set.select_related('card').order_by('order', 'pk')],
            'templates': [{'text': row.template.name, 'quantity': row.quantity} for row in obj.templateincombo_set.select_related('template').order_by('order', 'pk')],
            'needs': [{'text': row.feature.name, 'quantity': row.quantity} for row in obj.featureneededincombo_set.select_related('feature').order_by('order', 'pk')],
            'produces': [{'text': row.feature.name, 'quantity': 1} for row in obj.featureproducedincombo_set.select_related('feature').order_by('pk')],
        }

    def get_inline_formsets(self, request, formsets, inline_instances, obj=None, **kwargs):
        inline_admin_formsets = super().get_inline_formsets(request, formsets, inline_instances, obj=obj, **kwargs)
        for inline_admin_formset in inline_admin_formsets:
            classes: list[str] = inline_admin_formset.classes.split()
            if 'collapse' in classes:
                if isinstance(inline_admin_formset.opts, FeatureRemovedInComboAdminInline):
                    if obj and obj.removes.exists():
                        classes.remove('collapse')
            inline_admin_formset.classes = ' '.join(classes)
        return inline_admin_formsets

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        context['reference_syntax'] = reference_syntax(context['inline_admin_formsets'])
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_fieldsets(self, request, obj):
        fieldsets = super().get_fieldsets(request, obj)
        if not obj or not obj.uses.exists():
            fieldsets = fieldsets[1:]
        return fieldsets

    def get_changeform_initial_data(self, request: HttpRequest) -> dict[str, str | list[str]]:
        initial_data = super().get_changeform_initial_data(request)
        from_suggestion_id = request.GET.get('from_variant_suggestion', None)
        parent_feature = request.GET.get('parent_feature', None)
        child_feature = request.GET.get('child_feature', None)
        if from_suggestion_id:
            try:
                from_suggestion = VariantSuggestion.objects.get(pk=from_suggestion_id)
                request.from_suggestion = from_suggestion  # type: ignore
                initial_data['description'] = from_suggestion.description
                initial_data['mana_needed'] = from_suggestion.mana_needed
                initial_data['easy_prerequisites'] = from_suggestion.easy_prerequisites
                initial_data['notable_prerequisites'] = from_suggestion.notable_prerequisites
                # Handle suggested produced features
                suggested_produced_features = list[str](from_suggestion.produces.values_list('feature', flat=True))
                found_produced_features = {f.name: f for f in Feature.objects.filter(name__in=suggested_produced_features)}
                for feature_name in suggested_produced_features:
                    if feature_name not in found_produced_features:
                        add_feature_link = reverse('admin:spellbook_feature_add') + '?' + urlencode({
                            'name': feature_name,
                            'status': Feature.Status.HELPER,
                        })
                        messages.warning(request, mark_safe(
                            f'Could not find produced feature "{feature_name}" in database. {create_missing_object_message(add_feature_link)}'
                        ))
                request.from_suggestion.suggested_produced_features = suggested_produced_features  # type: ignore
                request.from_suggestion.produces_dict = found_produced_features  # type: ignore
                # Handle suggested used cards
                suggested_used_cards = list(from_suggestion.uses.all())
                found_used_cards = dict[str, Card]()
                for suggested_card in suggested_used_cards:
                    card_query = Q(name__iexact=suggested_card.card) \
                        | Q(name_unaccented__iexact=suggested_card.card) \
                        | Q(name_unaccented_simplified__iexact=suggested_card.card) \
                        | Q(name_unaccented_simplified_with_spaces__iexact=suggested_card.card)
                    query_result = list(Card.objects.filter(card_query)[:2])
                    if not query_result:
                        card_query = Q(name__icontains=suggested_card.card) \
                            | Q(name_unaccented__icontains=suggested_card.card) \
                            | Q(name_unaccented_simplified__icontains=suggested_card.card) \
                            | Q(name_unaccented_simplified_with_spaces__icontains=suggested_card.card)
                        query_result = list(Card.objects.filter(card_query)[:2])
                    if len(query_result) == 1:
                        found_used_cards[suggested_card.card] = query_result[0]
                    elif len(query_result) > 1:
                        picked = query_result[0]
                        messages.warning(request, f'Found multiple cards matching "{suggested_card.card}" in database. Check if {picked.name} is correct.')
                        found_used_cards[suggested_card.card] = picked
                    else:
                        add_card_link = reverse('admin:spellbook_card_add') + '?' + urlencode({
                            'name': suggested_card.card,
                        })
                        messages.warning(request, mark_safe(
                            f'Could not find used card "{suggested_card.card}" in database. {create_missing_object_message(add_card_link)}'
                        ))
                for name, found in list(found_used_cards.items()):
                    if found.number is None:
                        curate_link = reverse('admin:spellbook_card_change', args=[found.pk])
                        messages.warning(request, mark_safe(
                            f'The card "{found.name}" is in the database but has not been curated, so a combo cannot use it yet.'
                            f' <a href="{curate_link}" target="_blank"><u>Click here to curate it</u></a>.'
                            ' Remember to refresh this page afterwards.'
                        ))
                        del found_used_cards[name]
                request.from_suggestion.suggested_used_cards = suggested_used_cards  # type: ignore
                request.from_suggestion.uses_dict = found_used_cards  # type: ignore
                # Handle suggested required templates
                suggested_required_templates = list(from_suggestion.requires.all())
                found_required_templates: dict[str, Template] = {}
                found_needed_features: dict[str, Feature] = {}
                for suggested_template in suggested_required_templates:
                    t = Template.objects.filter(name__iexact=suggested_template.template).first()
                    if t:
                        found_required_templates[suggested_template.template] = t
                    f = Feature.objects.filter(name__iexact=suggested_template.template).first()
                    if f:
                        found_needed_features[suggested_template.template] = f
                    if not t and not f:
                        add_template_link = reverse('admin:spellbook_template_add') + '?' + urlencode({
                            'name': suggested_template.template,
                            'scryfall_query': suggested_template.scryfall_query or '',
                        })
                        messages.warning(request, mark_safe(
                            f'Could not find required template "{suggested_template.template}" in database. {create_missing_object_message(add_template_link)}'
                        ))
                request.from_suggestion.suggested_required_templates = suggested_required_templates  # type: ignore
                request.from_suggestion.needs_dict = found_needed_features  # type: ignore
                request.from_suggestion.requires_dict = {template_name: found_required_templates[template_name] for template_name in found_required_templates.keys() - found_needed_features.keys()}  # type: ignore
            except VariantSuggestion.DoesNotExist:
                pass
        if parent_feature:
            try:
                feature = Feature.objects.get(pk=parent_feature)
                request.parent_feature = feature  # type: ignore
            except Feature.DoesNotExist:
                pass
        if child_feature:
            try:
                feature = Feature.objects.get(pk=child_feature)
                request.child_feature = feature  # type: ignore
            except Feature.DoesNotExist:
                pass
        return initial_data

    def get_formset_kwargs(self, request: HttpRequest, obj: Any, inline: InlineModelAdmin, prefix: str) -> dict[str, Any]:
        formset_kwargs = super().get_formset_kwargs(request, obj, inline, prefix)
        if not obj.pk and hasattr(request, 'from_suggestion') and request.from_suggestion is not None:  # type: ignore
            initial: list = formset_kwargs.setdefault('initial', [])
            if isinstance(inline, CardInComboAdminInline):
                suggestion_name_to_card_id: dict[str, Any] = {name: c.number for name, c in request.from_suggestion.uses_dict.items()}  # type: ignore
                suggested_used_cards: list[CardUsedInVariantSuggestion] = request.from_suggestion.suggested_used_cards  # type: ignore
                for suggested_card in suggested_used_cards:
                    initial.append({
                        'card': suggestion_name_to_card_id.get(suggested_card.card, None),
                        'quantity': suggested_card.quantity,
                        'zone_locations': suggested_card.zone_locations,
                        'battlefield_card_state': suggested_card.battlefield_card_state,
                        'exile_card_state': suggested_card.exile_card_state,
                        'library_card_state': suggested_card.library_card_state,
                        'graveyard_card_state': suggested_card.graveyard_card_state,
                        'must_be_commander': suggested_card.must_be_commander,
                    })
            elif isinstance(inline, TemplateInComboAdminInline):
                suggestion_name_to_template_id: dict[str, Any] = {name: t.pk for name, t in request.from_suggestion.requires_dict.items()}  # type: ignore
                suggested_required_templates: list[TemplateRequiredInVariantSuggestion] = request.from_suggestion.suggested_required_templates  # type: ignore
                for suggested_template in suggested_required_templates:
                    if suggested_template.template in suggestion_name_to_template_id:
                        initial.append({
                            'template': suggestion_name_to_template_id[suggested_template.template],
                            'quantity': suggested_template.quantity,
                            'zone_locations': suggested_template.zone_locations,
                            'battlefield_card_state': suggested_template.battlefield_card_state,
                            'exile_card_state': suggested_template.exile_card_state,
                            'library_card_state': suggested_template.library_card_state,
                            'graveyard_card_state': suggested_template.graveyard_card_state,
                            'must_be_commander': suggested_template.must_be_commander,
                        })
            elif isinstance(inline, FeatureNeededInComboAdminInline):
                suggestion_name_to_feature_id: dict[str, Any] = {name: f.pk for name, f in request.from_suggestion.needs_dict.items()}  # type: ignore
                suggested_required_templates: list[TemplateRequiredInVariantSuggestion] = request.from_suggestion.suggested_required_templates  # type: ignore
                for suggested_template in suggested_required_templates:
                    if suggested_template.template in suggestion_name_to_feature_id:
                        initial.append({
                            'feature': suggestion_name_to_feature_id[suggested_template.template],
                            'quantity': suggested_template.quantity,
                        })
            elif isinstance(inline, FeatureProducedInComboAdminInline):
                suggestion_name_to_feature_id: dict[str, Any] = {name: f.pk for name, f in request.from_suggestion.produces_dict.items()}  # type: ignore
                suggested_produced_features: list[str] = request.from_suggestion.suggested_produced_features  # type: ignore
                for suggested_feature in suggested_produced_features:
                    if suggested_feature in suggestion_name_to_feature_id:
                        initial.append({
                            'feature': suggestion_name_to_feature_id[suggested_feature],
                        })
        if not obj.pk and hasattr(request, 'parent_feature') and request.parent_feature is not None and isinstance(inline, FeatureNeededInComboAdminInline):  # type: ignore
            initial = formset_kwargs.setdefault('initial', [])
            initial.append({
                'feature': request.parent_feature.pk,  # type: ignore
            })
        if not obj.pk and hasattr(request, 'child_feature') and request.child_feature is not None and isinstance(inline, FeatureProducedInComboAdminInline):  # type: ignore
            initial = formset_kwargs.setdefault('initial', [])
            initial.append({
                'feature': request.child_feature.pk,  # type: ignore
            })
        return formset_kwargs

    def lookup_allowed(self, lookup: str, value: str, request) -> bool:
        if lookup in (
            'variants__pk',
            'included_in_variants__pk',
            'uses__pk',
            'requires__pk',
            'produces__pk',
            'needs__pk',
        ):
            return True
        return super().lookup_allowed(lookup, value, request)  # type: ignore  # deprecated typing

    def _create_formsets(self, request: HttpRequest, obj, change: bool):
        formsets, inline_instances = super()._create_formsets(request, obj, change)  # type: ignore  # private method
        if request.method == 'POST':
            self.reject_combo_without_replacements(formsets)
            self.reject_references_beyond_requirements(request, formsets)
            if DUPLICATE_CONFIRMATION_INPUT_NAME not in request.POST:
                self.reject_duplicate_combo(request, obj, formsets)
        return formsets, inline_instances

    def reject_combo_without_replacements(self, formsets: list[BaseModelFormSet]):
        '''
        Reject a combo whose every ingredient opted out of replacements, because the features it
        produces would then have nothing to be named with in the texts referencing them.
        '''
        formsets_by_model = {formset.model: formset for formset in formsets}
        rows = list[dict[str, Any]]()
        for model in (CardInCombo, TemplateInCombo, FeatureNeededInCombo):
            formset = formsets_by_model.get(model)
            if formset is None or not formset.is_valid():
                return  # the submitted data has errors of its own, and is going to be shown back to the editor anyway
            rows.extend(form_data for form_data in formset.cleaned_data if form_data and not form_data.get('DELETE'))
        if rows and not any(form_data.get('in_replacements') for form_data in rows):
            formsets_by_model[CardInCombo].non_form_errors().append(
                'This combo was not saved, because none of its ingredients is in replacements.'
                ' Check that box on at least one of them, so that the features it produces have something to be named with.'
            )

    def reject_references_beyond_requirements(self, request: HttpRequest, formsets: list[BaseModelFormSet]):
        '''
        Reject a combo whose texts reference a feature it does not require, which its variants only replace
        when one of their cards happens to produce it, select by position a copy of a feature past the
        ones it requires, which none of its rows is satisfied by, or write a key that is neither built in nor
        a feature attribute, which no producer can hold. The combo form is cleaned only after its
        formsets are built, so its texts are read the way its widgets read them.
        '''
        formsets_by_model = {formset.model: formset for formset in formsets}
        texts = [sanitize_newlines_apostrophes_and_quotes(request.POST.get(field, '')) for field in Combo.text_fields_with_references()]
        copies_needed = dict[str, int]()
        for model in (CardInCombo, TemplateInCombo, FeatureNeededInCombo):
            formset = formsets_by_model.get(model)
            if formset is None or not formset.is_valid():
                return  # the submitted data has errors of its own, and is going to be shown back to the editor anyway
            for form_data in formset.cleaned_data:
                if form_data and not form_data.get('DELETE'):
                    texts.extend(form_data.get(field) or '' for field in model.text_fields_with_references())
                    if model is FeatureNeededInCombo:
                        feature = form_data['feature']
                        copies_needed[feature.name] = 1 if feature.uncountable else copies_needed.get(feature.name, 0) + form_data['quantity']
        produced = formsets_by_model.get(FeatureProducedInCombo)
        if produced is None or not produced.is_valid():
            return
        for form_data in produced.cleaned_data:
            if form_data and not form_data.get('DELETE'):
                texts.extend(form_data.get(field) or '' for field in FeatureProducedInCombo.text_fields_with_references())
                texts.extend((form_data.get('attribute_texts') or {}).values())
        errors = formsets_by_model[FeatureNeededInCombo].non_form_errors()
        if references := references_to_features_not_needed(texts, copies_needed):
            errors.append(
                f'This combo was not saved, because its texts reference features it does not require: {join_for_message(references)}.'
                ' Require those features, or reference the ones it requires by their exact names.'
            )
        if references := references_past_copies_needed(texts, copies_needed):
            errors.append(
                f'This combo was not saved, because its texts select copies of features it does not require: {join_for_message(references)}.'
                ' A number counts through the copies the combo requires of that feature, from 1, in the order of its rows.'
            )
        if references := references_to_unknown_keys(texts, FeatureAttribute.objects.filter(name__in=attribute_keys_referenced(texts)).values_list('name', flat=True)):
            errors.append(
                f'This combo was not saved, because its texts write keys that are no feature attribute: {join_for_message(references)}.'
                ' Create those attributes first, or write a built-in key.'
            )

    def reject_duplicate_combo(self, request: HttpRequest, obj: Combo | None, formsets: list[BaseModelFormSet]):
        '''
        Look for combos with the same requirements as the submitted one, before it gets saved.
        When some are found the submitted data is rejected, so that the editor can either confirm
        the duplicate on the confirmation page, or go back to the form and change the combo.
        '''
        formsets_by_model = {formset.model: formset for formset in formsets}
        cards = submitted_quantities(formsets_by_model.get(CardInCombo), 'card')
        templates = submitted_quantities(formsets_by_model.get(TemplateInCombo), 'template')
        features_needed = submitted_quantities(formsets_by_model.get(FeatureNeededInCombo), 'feature')
        if cards is None or templates is None or features_needed is None:
            return  # the submitted data has errors of its own, and is going to be shown back to the editor anyway
        duplicate_combos = find_duplicate_combos(
            cards=cards,
            templates=templates,
            features_needed=features_needed,
            excluded_combo_id=obj.pk if obj is not None else None,
        )
        if not duplicate_combos:
            return
        formsets_by_model[CardInCombo].non_form_errors().append(format_html(
            'This combo was not saved, because it has the same used cards, required templates and needed features as {} other {}, with ids: {}.'
            ' Change them to make this combo unique, or save it again and confirm to have a duplicate anyway.',
            len(duplicate_combos),
            'combo' if len(duplicate_combos) == 1 else 'combos',
            duplicate_combos_links(duplicate_combos),
        ))
        if DUPLICATE_CANCELLATION_INPUT_NAME not in request.POST:
            request.duplicate_combos_to_confirm = duplicate_combos  # type: ignore

    def _changeform_view(self, request: HttpRequest, object_id, form_url, extra_context):
        response = super()._changeform_view(request, object_id, form_url, extra_context)  # type: ignore  # private method
        duplicate_combos: list[Combo] | None = getattr(request, 'duplicate_combos_to_confirm', None)
        if duplicate_combos:
            if response.context_data['adminform'].form.errors:
                # A combo with errors of its own is shown back to the editor with them, instead of the confirmation page
                messages.warning(request, format_html(
                    'This combo would still be a duplicate of {} other {}, with ids: {}, once the errors below are fixed.'
                    ' Saving it again will then ask you to confirm the duplicate.',
                    len(duplicate_combos),
                    'combo' if len(duplicate_combos) == 1 else 'combos',
                    duplicate_combos_links(duplicate_combos),
                ))
                return response
            if request.method == 'POST' and '_saveasnew' in request.POST:
                object_id = None  # saving as new adds a combo, like the add form does
            return self.render_duplicate_confirmation(request, object_id, duplicate_combos)
        return response

    def render_duplicate_confirmation(self, request: HttpRequest, object_id, duplicate_combos: list[Combo]) -> TemplateResponse:
        opts = self.model._meta
        return TemplateResponse(request, 'admin/spellbook/combo/duplicate_confirmation.html', {
            **self.admin_site.each_context(request),
            'title': 'Are you sure?',
            'subtitle': None,
            'opts': opts,
            'object_id': object_id,
            'add': object_id is None,
            'duplicate_combos': duplicate_combos[:DUPLICATE_COMBOS_DISPLAY_LIMIT],
            'duplicate_combo_count': len(duplicate_combos),
            'preserved_form_data': [
                (name, value)
                for name, values in request.POST.lists()
                for value in values
                if name != 'csrfmiddlewaretoken'
            ],
            'confirmation_input_name': DUPLICATE_CONFIRMATION_INPUT_NAME,
            'cancellation_input_name': DUPLICATE_CANCELLATION_INPUT_NAME,
        })

    def after_save_related(self, request, form, formsets, change):
        instance: Combo = form.instance
        if change:
            # Set all new variants to restore. Both statuses are non public, so no count moves.
            # A variant writes the texts of every combo it includes, its generators among them,
            # so editing an utility combo has to reach them too.
            updated = Variant.objects.filter(
                includes=instance,
                status=Variant.Status.NEW,
            ).update(status=Variant.Status.RESTORE, updated=timezone.now())
            if updated:
                messages.info(request, f'Set {updated} "New" variants to "Restore" status.')

    @object_tool(shown_for=lambda combo: combo.status == Combo.Status.GENERATOR)
    @action(description='Generate variants for this combo', description_plural='Generate variants for selected combos', location=[ActionLocation.CHANGE_FORM, ActionLocation.CHANGE_LIST])  # type: ignore[call-overload]
    def generate_variants(self, request: HttpRequest, queryset: QuerySet[Combo]) -> HttpResponse | None:
        statuses = dict(queryset.order_by('pk').values_list('pk', 'status'))
        generators = [pk for pk, status in statuses.items() if status == Combo.Status.GENERATOR]
        skipped = [pk for pk, status in statuses.items() if status != Combo.Status.GENERATOR]
        if skipped:
            level = messages.WARNING if generators else messages.ERROR
            messages.add_message(request, level, f'Skipped {describe_combos(skipped)}: only generator combos generate variants.')
        if not generators:
            return None
        result: TaskResult = generate_variants_task.enqueue(combos=generators, started_by_user_id=request.user.pk)
        messages.info(request, f'Enqueued variant generation task for {describe_combos(generators)}.')
        return redirect('admin:django_tasks_database_dbtaskresult_change', result.id)
