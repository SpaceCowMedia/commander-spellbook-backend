import json
from dataclasses import dataclass
from itertools import islice
from typing import Any, Callable, Iterable, Sequence
from datetime import datetime
from django.db import DataError, router, transaction
from django.db.models import Model, TextField, DateTimeField, Count, F, Func, IntegerField, Q, When, Case, Max, Subquery
from django.contrib import admin, messages
from django.db.models.query import QuerySet
from django.apps import apps
from django.http import Http404, HttpRequest, JsonResponse
from django.http.response import HttpResponse
from django.forms import BoundField, ModelForm
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.formats import localize
from django.core.checks import CheckMessage, Error
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.core.validators import EMPTY_VALUES
from django.forms import JSONField as JSONFormField, Media, Textarea, TextInput
from django.contrib.admin.exceptions import NotRegistered
from django.contrib.admin import ActionLocation, ModelAdmin, StackedInline, TabularInline, action
from django.contrib.admin.utils import NestedObjects, display_for_value, lookup_spawns_duplicates, model_format_dict, quote
from django.utils.text import capfirst
from django.contrib.admin.widgets import AutocompleteSelect
from django.contrib.admin.options import EMPTY_VALUE_STRING, IS_POPUP_VAR, TO_FIELD_VAR, BaseModelAdmin
from django.contrib.admin.views.autocomplete import AutocompleteJsonView
from django.contrib.admin.views.main import ORDER_VAR, ChangeList
from django.template.loader import render_to_string
from django.utils.safestring import SafeText
from constants import SORTED_COLORS
from common.itertools_utils import roundrobin
from adminsortable2.admin import SortableAdminBase
from spellbook.variants.variants_generator import DEFAULT_CARD_LIMIT
from spellbook.models import FeatureAttribute, FeatureOfCardAttribute
from spellbook.models.utils import sanitize_newlines_apostrophes_and_quotes, sanitize_mana, sanitize_scryfall_query
from spellbook.models.validators import REFERENCES_VALIDATOR


MESSAGE_LIST_LIMIT = 10


def join_for_message(items: Iterable[object]) -> str:
    '''Joins a list shown in a message, cutting it short when it is too long to read.'''
    items = list(items)
    shown = ', '.join(map(str, items[:MESSAGE_LIST_LIMIT]))
    return shown if len(items) <= MESSAGE_LIST_LIMIT else f'{shown} and {len(items) - MESSAGE_LIST_LIMIT} more'


def datetime_to_html(datetime: datetime | None) -> SafeText:
    if datetime is None:
        return mark_safe('-')
    return format_html('<span class="local-datetime" data-iso="{}">{}</span>', datetime.isoformat(), localize(datetime))


class NormalizedTextareaWidget(Textarea):
    def value_from_datadict(self, data, files, name: str):
        s = super().value_from_datadict(data, files, name)
        return sanitize_newlines_apostrophes_and_quotes(s)


def attribute_autocomplete() -> AutocompleteSelect:
    '''The select of the admin picking an attribute, whose assets and source every attribute name is picked with.'''
    return AutocompleteSelect(FeatureOfCardAttribute._meta.get_field('attribute'), admin.site)


def attribute_autocomplete_source() -> dict[str, str]:
    '''Where the autocomplete of the admin lists attribute names, and the parameters it asks for.'''
    autocomplete = attribute_autocomplete()
    return {
        'url': autocomplete.get_url(),
        'app_label': autocomplete.field.model._meta.app_label,
        'model_name': autocomplete.field.model._meta.model_name,
        'field_name': autocomplete.field.name,
    }


class ReferencesAutocompleteMixin:
    '''Marks the widgets of the fields whose texts hold references, which reference_autocomplete.js completes.'''
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)  # type: ignore[misc]
        if formfield is not None and REFERENCES_VALIDATOR in db_field.validators:
            formfield.widget.attrs['data-references'] = True
        return formfield


class AttributesWidget(Textarea):
    '''The explanation and the attributes of a producer, each attribute holding a text or nothing, shown
    as a summary of the texts written and of the attribute names, which opens an editor of the fields of
    the explanation, then of the attributes one by one, each picked from the autocomplete of the admin,
    or of the whole of them as YAML or JSON. The fields of the explanation are rendered here, with their
    own widgets, for the editor to show them. The JSON it carries is submitted as it is, its texts
    normalized the way the other texts of the admin are.'''
    template_name = 'admin/spellbook/widgets/dictionary.html'
    # what the user may do with the attributes from the editor, which the form sets for each request
    links: dict[str, bool] = {}
    # what the user may do with the rows of the attributes, and the attributes those hold as far as the user may see them, which the form sets
    permissions: dict[str, bool] = {}
    initial_attributes = '{}'
    # the fields of the explanation of the producer and what they and the attributes do, which the form sets
    explanation: list[BoundField] = []
    explanation_help = ''
    attributes_help = ''
    # what the ids of the select of an attribute and of its links hold, until the editor names them after the row
    key_placeholder = '__key__'

    @property
    def media(self):
        return attribute_autocomplete().media + Media(js=['admin/js/admin/RelatedObjectLookups.js', 'admin/js/js-yaml/4.1.0/js-yaml.min.js', 'admin/js/dictionary_editor.js'], css={'all': ['admin/css/dictionary_editor.css']})

    def key_template(self) -> str:
        '''The select of the attribute of a row, wrapped in the links of the admin to add, change or view
        an attribute and to copy its name, which refer to attributes by name.'''
        opts = FeatureAttribute._meta
        return render_to_string('admin/widgets/related_widget_wrapper.html', {
            'rendered_widget': format_html('<select class="dictionary-key" id="id_{}"></select>', self.key_placeholder),
            'name': self.key_placeholder,
            'model': opts.verbose_name,
            'model_name': opts.model_name,
            'url_params': f'{TO_FIELD_VAR}=name&{IS_POPUP_VAR}=1',
            'view_related_url_params': f'{TO_FIELD_VAR}=name',
            'add_related_url': reverse(f'admin:{opts.app_label}_{opts.model_name}_add'),
            'change_related_template_url': reverse(f'admin:{opts.app_label}_{opts.model_name}_change', args=['__fk__']),
            **self.links,
        })

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        try:
            parsed = json.loads(context['widget']['value'] or '{}')
        except ValueError:
            parsed = None
        context['widget']['keys'] = list(parsed) if isinstance(parsed, dict) else None
        context['widget']['autocomplete'] = attribute_autocomplete_source()
        context['widget']['permissions'] = self.permissions
        context['widget']['initial_attributes'] = self.initial_attributes
        context['widget']['shows_attributes'] = self.permissions.get('view', False) or self.permissions.get('add', False)
        context['widget']['key_template'] = self.key_template()
        context['widget']['key_placeholder'] = self.key_placeholder
        context['widget']['explanation'] = self.explanation
        context['widget']['explanation_help'] = self.explanation_help
        context['widget']['attributes_help'] = self.attributes_help
        context['widget']['written_texts'] = [field.label for field in self.explanation if isinstance(field.value(), str) and field.value()]
        context['widget']['explanation_errors'] = [f'{field.label}: {error}' for field in self.explanation for error in field.errors]
        return context

    def value_from_datadict(self, data, files, name: str):
        value = super().value_from_datadict(data, files, name)
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return value
        if not isinstance(parsed, dict) or not all(text is None or isinstance(text, str) for text in parsed.values()):
            return value
        return json.dumps({name: text if text is None else sanitize_newlines_apostrophes_and_quotes(text) for name, text in parsed.items()}, ensure_ascii=False)


class AttributesFormField(JSONFormField):
    '''The attributes of a producer, mapping their names to a text or nothing, which the form of the
    producer saves on its relationships with them.'''
    empty_values = [value for value in EMPTY_VALUES if not isinstance(value, dict)]
    widget = AttributesWidget

    def to_python(self, value):
        value = super().to_python(value)
        return {} if value is None else value


class SpellbookAdminForm(ModelForm):
    def clean_mana_needed(self):
        if self.cleaned_data['mana_needed']:
            return sanitize_mana(self.cleaned_data['mana_needed'])
        return self.cleaned_data['mana_needed']

    def clean_scryfall_query(self):
        if self.cleaned_data['scryfall_query']:
            return sanitize_scryfall_query(self.cleaned_data['scryfall_query'])
        return self.cleaned_data['scryfall_query']


def count_subquery(queryset: QuerySet, field: str = 'pk') -> Subquery:
    '''The number of distinct values of the field among the rows of the queryset, which is correlated to the outer one
    through OuterRef, zero without rows. A bare subquery keeps a scored search grouping by the outer object alone,
    where grouping by anything else would compute it for every match.'''
    count = Func(F(field), template='COUNT(DISTINCT %(expressions)s)', output_field=IntegerField())
    return Subquery(queryset.order_by().annotate(count=count).values('count'), output_field=IntegerField())


class SpellbookAdminChangelist(ChangeList):
    model_admin: 'SpellbookModelAdmin'

    def get_filters(self, request):
        filters = super().get_filters(request)
        self.extra_lookup_params = filters[2]
        return filters

    def get_queryset(self, request, exclude_parameters=None):
        if exclude_parameters is not None:
            return super().get_queryset(request, exclude_parameters)
        # The listed rows are ordered while being built from the root queryset, which the total count also reads
        root_queryset = self.root_queryset
        self.root_queryset = self.model_admin.get_changelist_queryset(request, root_queryset)
        try:
            return super().get_queryset(request, exclude_parameters)
        finally:
            self.root_queryset = root_queryset


def local_datetime_display(field: DateTimeField):
    @admin.display(description=field.verbose_name, ordering=field.name)
    def display(obj=None):
        if obj is None:
            return None
        return datetime_to_html(getattr(obj, field.name))
    return display


class LocalDatetimeAdminMixin(ModelAdmin):
    '''Renders the datetime fields an admin shows as readonly through the script that rewrites them in the timezone of whoever reads the page.

    The renderings are named once, at registration: a single ModelAdmin instance serves every request,
    so naming them while answering one would race with the others.
    '''

    def __init__(self, model: type, admin_site: admin.AdminSite):
        super().__init__(model, admin_site)
        self.local_datetime_aliases: dict[str, str] = {}
        for field in self.model._meta.fields:
            if isinstance(field, DateTimeField):
                alias = f'{field.name}_local'
                self.local_datetime_aliases[field.name] = alias
                setattr(self, alias, local_datetime_display(field))

    def local_datetime_alias(self, name: str) -> str:
        '''The name a datetime field is rendered under, for the admins listing their fields by hand.'''
        return self.local_datetime_aliases.get(name, name)

    def localize_datetimes(self, names, only=None) -> list:
        def localized(name):
            alias = self.local_datetime_aliases.get(name) if isinstance(name, str) else None
            if alias is None or only is not None and name not in only and alias not in only:
                return name
            return alias
        return [
            tuple(localized(n) for n in name) if isinstance(name, tuple) else localized(name)
            for name in names
        ]

    def get_list_display(self, request):
        return self.localize_datetimes(super().get_list_display(request))

    def get_readonly_fields(self, request, obj=None):
        return self.localize_datetimes(super().get_readonly_fields(request, obj))

    def get_fields(self, request, obj=None):
        # an editable datetime has to keep its widget, so only the ones rendered as text are localized
        return self.localize_datetimes(super().get_fields(request, obj), only=self.get_readonly_fields(request, obj))

    def get_fieldsets(self, request, obj=None):
        readonly_fields = self.get_readonly_fields(request, obj)
        return [
            (name, {**options, 'fields': self.localize_datetimes(options['fields'], only=readonly_fields)})
            for name, options in super().get_fieldsets(request, obj)
        ]


@dataclass(frozen=True)
class ObjectTool:
    '''A change form action shown among the object tools, as a button posting it the way Django's action bar would.'''
    field_name: str
    action: str
    description: str
    input_name: str | None
    input_placeholder: str


def object_tool(*, shown_for: Callable[[Any], bool] | None = None, input_name: str | None = None, input_placeholder: str = ''):
    '''Tunes the object tools button of a change form action: shown only for the objects passing shown_for, and next
    to a text input posted as input_name for the action to read, its placeholder formatted like action descriptions.'''
    def decorator(func):
        if shown_for is not None:
            func.shown_for = shown_for
        if input_name is not None:
            func.input_name = input_name
            func.input_placeholder = input_placeholder
        return func
    return decorator


type NestedLabels = list[str | NestedLabels]
type NestedDeletedObjects = list[tuple[type[Model], str] | NestedDeletedObjects]


@dataclass
class DeletedObject:
    model: type[Model]
    label: str
    groups: dict[type[Model], list[DeletedObject]]
    shown: bool = False


def deleted_objects_from_nested_list(nested: NestedDeletedObjects) -> list[DeletedObject]:
    objects: list[DeletedObject] = []
    for entry in nested:
        if isinstance(entry, list):
            for child in deleted_objects_from_nested_list(entry):
                objects[-1].groups.setdefault(child.model, []).append(child)
        else:
            objects.append(DeletedObject(*entry, groups={}))
    return objects


def nested_list_from_deleted_objects(objects: list[DeletedObject]) -> NestedLabels:
    nested: NestedLabels = []
    for obj in objects:
        nested.append(obj.label)
        children: NestedLabels = []
        for model, group in obj.groups.items():
            shown = [child for child in group if child.shown]
            children.extend(nested_list_from_deleted_objects(shown))
            if hidden := len(group) - len(shown):
                children.append(f'…and {hidden} more {model._meta.verbose_name if hidden == 1 else model._meta.verbose_name_plural}.')
        if children:
            nested.append(children)
    return nested


def limit_nested_list(nested: NestedDeletedObjects, limit: int | None) -> NestedLabels:
    '''Turns a nested list of (model, label) pairs into a nested list of labels showing at most limit of them,
    but always every top-level one: the deeper ones are spent level by level, shared evenly among the parents
    and then among the models of their children, and each model says how many of its objects it leaves out.'''
    objects = deleted_objects_from_nested_list(nested)
    level = objects
    budget = None if limit is None else limit - len(objects)
    while level and (budget is None or budget > 0):
        level = list(islice(roundrobin(*(roundrobin(*obj.groups.values()) for obj in level)), budget))
        for obj in level:
            obj.shown = True
        if budget is not None:
            budget -= len(level)
    return nested_list_from_deleted_objects(objects)


class SpellbookAutocompleteJsonView(AutocompleteJsonView):
    '''Django's admin autocomplete, adding to each result the keys get_autocomplete_extra of its model admin gives,
    the count of all results, and the messages of a search refusing its input, or of a database refusing the search, as a 400 response.
    Asked without field_name, it searches the model app_label and model_name name, by primary key, or answers the object pk names.'''

    def get(self, request, *args, **kwargs):
        self.term, self.model_admin, self.source_field, to_field_name = self.process_request(request)
        if not self.has_perm(request):
            raise PermissionDenied
        try:
            self.object_list = self.get_queryset()
            with transaction.atomic(using=self.object_list.db):
                context = self.get_context_data()
                results = [self.serialize_result(obj, to_field_name) for obj in context['object_list']]
        except ValidationError as e:
            return JsonResponse({'errors': e.messages}, status=400)
        except DataError as e:
            return JsonResponse({'errors': [str(e).splitlines()[0]]}, status=400)
        return JsonResponse({
            'results': results,
            'pagination': {'more': context['page_obj'].has_next(), 'count': context['paginator'].count},
        })

    def process_request(self, request):
        if 'field_name' in request.GET:
            return super().process_request(request)
        try:
            model_admin = self.admin_site.get_model_admin(apps.get_model(request.GET['app_label'], request.GET['model_name']))
        except (KeyError, LookupError, NotRegistered) as e:
            raise PermissionDenied from e
        if not model_admin.get_search_fields(request):
            raise Http404(f'{type(model_admin).__qualname__} must have search_fields for the autocomplete_view.')
        return request.GET.get('term', ''), model_admin, None, model_admin.opts.pk.attname

    def get_queryset(self):
        if self.source_field is not None:
            return super().get_queryset()
        pk = self.request.GET.get('pk')
        if pk is not None:
            try:
                return self.model_admin.get_queryset(self.request).filter(pk=pk)
            except (ValueError, ValidationError):
                return self.model_admin.get_queryset(self.request).none()
        queryset, use_distinct = self.model_admin.get_search_results(self.request, self.model_admin.get_queryset(self.request), self.term)
        return queryset.distinct() if use_distinct else queryset

    def serialize_result(self, obj, to_field_name):
        result = super().serialize_result(obj, to_field_name)
        get_autocomplete_extra = getattr(self.model_admin, 'get_autocomplete_extra', None)
        if get_autocomplete_extra is not None:
            result |= get_autocomplete_extra(self.request, obj)
        return result


class AutocompleteTextInput(TextInput):
    '''A text input completed by the admin autocomplete of a model,
    which admin_autocomplete.js starts on its own with the jQuery UI the page loads.'''

    def __init__(self, model: type[Model], admin_site: admin.AdminSite, attrs=None):
        super().__init__(attrs)
        self.model = model
        self.admin_site = admin_site

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        attrs.update({
            'data-ajax--url': reverse(f'{self.admin_site.name}:autocomplete'),
            'data-app-label': self.model._meta.app_label,
            'data-model-name': self.model._meta.model_name,
            'class': f'{attrs.get("class", "")} admin-text-autocomplete'.strip(),
        })
        return attrs


class FormfieldNameOverridesMixin(BaseModelAdmin):
    '''formfield_overrides by field name, which win over the ones by field class and lose to the widgets a form names.'''
    formfield_name_overrides: dict[str, dict[str, Any]] = {}

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        return super().formfield_for_dbfield(db_field, request, **(self.formfield_name_overrides.get(db_field.name, {}) | kwargs))

    def check(self, **kwargs) -> list[CheckMessage]:
        errors = super().check(**kwargs)
        for name in self.formfield_name_overrides:
            try:
                self.model._meta.get_field(name)
            except FieldDoesNotExist:
                errors.append(Error(
                    f'formfield_name_overrides names {name}, which is not a field of {self.model._meta.label}.',
                    obj=type(self),
                    id='spellbook.E002',
                ))
        return errors


class SpellbookTabularInline(FormfieldNameOverridesMixin, TabularInline):
    pass


class SpellbookStackedInline(FormfieldNameOverridesMixin, StackedInline):
    pass


class SpellbookModelAdmin(FormfieldNameOverridesMixin, LocalDatetimeAdminMixin, SortableAdminBase, ModelAdmin):
    form = SpellbookAdminForm

    class Media:
        js = ['admin/js/jquery.init.js', 'admin/js/admin_autocomplete.js']

    delete_confirmation_max_display = None
    delete_confirmation_max_objects = 100
    search_help_text = 'Type text to search for, using spaces to separate multiple terms.' \
        ' Wrap terms in quotes to search for exact phrases.' \
        ' Use " + " instead of space to require multiple terms to be present on different related objects.' \
        ' Use " | " instead of space to require at least one of the terms to be present.' \
        ' You can\'t use " + " and " | " together.'

    formfield_overrides = {
        TextField: {'widget': NormalizedTextareaWidget},
    }

    def get_autocomplete_extra(self, request: HttpRequest, obj: Any) -> dict[str, Any]:
        '''Keys added to the result of the admin autocomplete for this object.'''
        return {}

    def get_search_results(self, request, queryset, search_term: str):
        result = queryset
        search_done = False
        split_by_or = search_term.replace(' + ', ' ').split(' | ')
        sub_terms: list[str] = []
        if len(split_by_or) > 1:
            may_have_duplicates = False
            first = True
            for sub_term in split_by_or:
                sub_term = sub_term.strip()
                if sub_term:
                    sub_terms.append(sub_term)
                    partial_result, d = super().get_search_results(request, queryset, sub_term)
                    search_done = True
                    may_have_duplicates |= d
                    if first:
                        first = False
                        result = partial_result
                    else:
                        result = result | partial_result
        else:
            may_have_duplicates = True
            split_by_and = search_term.split(' + ')
            for sub_term in split_by_and:
                sub_term = sub_term.strip()
                if sub_term:
                    sub_terms.append(sub_term)
                    result, d = super().get_search_results(request, result, sub_term)
                    search_done = True
                    may_have_duplicates &= d
        if search_done and not request.GET.get(ORDER_VAR):
            result = self.sort_search_results(request, result, search_term, sub_terms)
            # scoring aggregates the joined rows of each object into one, leaving no duplicates for a DISTINCT to remove
            may_have_duplicates = False
        return result, search_done and may_have_duplicates

    def sort_search_results(self, request, queryset: QuerySet, search_term: str, sub_terms: list[str]) -> QuerySet:
        cases: list[When] = []
        max_points = len(sub_terms) * len(self.search_fields)
        matchers = ['iexact', 'istartswith', 'icontains']
        for x, matcher in enumerate(matchers, start=1):
            base_points = (len(matchers) - x) * max_points
            for i, term in enumerate(sub_terms):
                for j, field in enumerate(self.get_search_fields(request)):
                    if field.startswith('=') or field.endswith('__iexact'):
                        if matcher not in ['iexact']:
                            continue
                    if field.startswith('^') or field.endswith('__istartswith'):
                        if matcher not in ['iexact', 'istartswith']:
                            continue
                    field = field \
                        .removeprefix('=') \
                        .removeprefix('^') \
                        .removeprefix('@') \
                        .removesuffix('__iexact') \
                        .removesuffix('__istartswith') \
                        .removesuffix('__icontains') \
                        .removesuffix('__search')
                    points = base_points + (len(sub_terms) - i) * len(self.search_fields) - j
                    cases.append(When(**{f'{field}__{matcher}': term, 'then': points}))
        # ties keep the order the results had, which the ordering check makes total
        ordering = queryset.query.order_by or self.model._meta.ordering
        # Here using annotate instead of alias avoids repeating the case when clause three times in the query
        return queryset.annotate(
            _match_points=Max(
                Case(
                    *cases,
                    default=0,
                )
            )
        ).order_by('-_match_points', *ordering)

    def response_action(self, request, queryset, action_location=ActionLocation.CHANGE_LIST):
        # update() refuses a queryset ordered by the search score, an aggregate
        return super().response_action(request, queryset.order_by(), action_location)

    def save_related(self, request: HttpRequest, form, formsets, change: bool):
        super().save_related(request, form, formsets, change)
        self.after_save_related(request, form, formsets, change)

    def after_save_related(self, request: HttpRequest, form, formsets, change: bool):
        pass

    def get_changelist(self, request, **kwargs: Any) -> type[ChangeList]:
        return SpellbookAdminChangelist

    def get_changelist_queryset(self, request: HttpRequest, queryset: QuerySet) -> QuerySet:
        '''Adds to the queryset what only the rows listed by the changelist need, such as the annotations its columns
        show or sort by, which the autocomplete, the change form, the filter facets and the total count go without.'''
        return queryset

    def get_object_tools(self, request: HttpRequest, obj: Model) -> list[ObjectTool]:
        field_name = self.action_form(auto_id=None, prefix=ActionLocation.CHANGE_FORM.value)['action'].html_name
        names = model_format_dict(self.opts)
        return [
            ObjectTool(
                field_name=field_name,
                action=action.name,
                description=action.description % names,
                input_name=getattr(action.func, 'input_name', None),
                input_placeholder=capfirst(getattr(action.func, 'input_placeholder', '') % names),
            )
            for action in self.get_actions(request, action_location=ActionLocation.CHANGE_FORM).values()
            if action is not None and getattr(action.func, 'shown_for', lambda _: True)(obj)
        ]

    def get_deleted_objects(self, objs: Sequence[Model] | QuerySet[Model], request: HttpRequest) -> tuple[NestedLabels, dict[str, int], set[str], list[str]]:  # type: ignore[override]
        objs = list(objs)
        if not objs:
            return [], {}, set(), []
        collector = NestedObjects(using=router.db_for_write(type(objs[0])), origin=objs)
        collector.collect(objs)
        perms_needed: set[str] = set()

        def format_callback(obj: Model) -> tuple[type[Model], str]:
            model = type(obj)
            opts = obj._meta
            label = f'{capfirst(opts.verbose_name)}: {obj}'
            if self.admin_site.is_registered(model):
                if not self.admin_site.get_model_admin(model).has_delete_permission(request, obj):
                    perms_needed.add(str(opts.verbose_name))
                try:
                    url = reverse(f'{self.admin_site.name}:{opts.app_label}_{opts.model_name}_change', args=(quote(obj.pk),))
                except NoReverseMatch:
                    pass
                else:
                    label = format_html('{}: <a href="{}">{}</a>', capfirst(opts.verbose_name), url, display_for_value(str(obj), EMPTY_VALUE_STRING))
            return model, label

        to_delete = limit_nested_list(collector.nested(format_callback), self.delete_confirmation_max_objects)
        protected = [format_callback(obj)[1] for obj in collector.protected]
        model_count = {str(next(iter(instances))._meta.verbose_name_plural): len(instances) for instances in collector.model_objs.values()}
        return to_delete, model_count, perms_needed, protected

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        context['object_tools'] = self.get_object_tools(request, obj) if change and obj is not None else []
        # Django's action bar would list every action regardless of shown_for and without their inputs
        context['action_form'] = None
        return super().render_change_form(request, context, add, change, form_url, obj)


class MergeableModelAdmin(SpellbookModelAdmin):
    '''Adds a "merge into" action that redirects to the deletion page of the object being merged,
    where confirming moves every relationship and reference to the other object before deleting it.'''
    actions = ['merge']

    def merge_objects(self, from_obj: Any, to_obj: Any) -> None:
        raise NotImplementedError()

    def admin_url_name(self, view: str) -> str:
        return f'{self.opts.app_label}_{self.opts.model_name}_{view}'

    @object_tool(input_name='into', input_placeholder='%(verbose_name)s ID')
    @action(description='Merge into', permissions=['delete'], location=ActionLocation.CHANGE_FORM)
    def merge(self, request: HttpRequest, queryset: QuerySet) -> HttpResponse | None:
        obj = queryset.get()
        into_id = request.POST.get('into', '').strip()
        if not into_id:
            messages.error(request, f'No {self.opts.verbose_name} selected for merging.')
        elif into_id == str(obj.pk):
            messages.error(request, f'Cannot merge a {self.opts.verbose_name} into itself.')
        else:
            try:
                into_obj = self.model.objects.get(pk=into_id)
            except (self.model.DoesNotExist, ValueError):
                messages.error(request, f'Invalid {self.opts.verbose_name} selected for merging.')
            else:
                return redirect(reverse(f'admin:{self.admin_url_name("delete")}', args=[obj.pk]) + f'?merge_into={into_obj.pk}')
        return None

    def delete_view(self, request: HttpRequest, object_id: str, extra_context=None) -> HttpResponse:
        merge_into = request.GET.get('merge_into')
        if merge_into is not None:
            try:
                into_obj = self.model.objects.get(pk=merge_into)
                extra_context = extra_context or {}
                extra_context['merge_into'] = into_obj
                extra_context['title'] = f'Merge {self.opts.verbose_name} {object_id} into {into_obj.pk}'
            except (self.model.DoesNotExist, ValueError):
                pass
        return super().delete_view(request, object_id, extra_context)

    def delete_model(self, request: HttpRequest, obj: Model) -> None:
        merge_into = request.POST.get('merge_into')
        if merge_into is not None:
            try:
                into_obj = self.model.objects.get(pk=merge_into)
                self.merge_objects(obj, into_obj)
                messages.success(request, f'{str(self.opts.verbose_name).capitalize()} "{obj}" merged into "{into_obj}" successfully.')
            except (self.model.DoesNotExist, ValueError):
                messages.error(request, f'Invalid {self.opts.verbose_name} selected for merging. Deletion aborted.')
                return
        super().delete_model(request, obj)


class CustomFilter(admin.SimpleListFilter):
    data_type: type = str

    def queryset(self, request: Any, queryset: QuerySet[Any]) -> QuerySet[Any] | None:
        value: Any = self.value()
        allowed_values = {str(lookup) for lookup, _ in self.lookup_choices}
        if value is None or value not in allowed_values:
            return queryset
        if self.data_type is bool and value in ('True', 'False'):
            value = value == 'True'
        q = self.filter(self.data_type(value))
        filtered = queryset.filter(q)
        return filtered.distinct() if q_spawns_duplicates(queryset.model._meta, q) else filtered

    def filter(self, value: Any) -> Q:
        raise NotImplementedError()

    def get_facet_counts(self, pk_attname, filtered_qs):
        qs = [self.filter(choice[0]) for choice in self.lookup_choices]
        distinct = any(q_spawns_duplicates(filtered_qs.model._meta, q) for q in qs)
        return {f'{i}__c': Count(pk_attname, filter=q, distinct=distinct) for i, q in enumerate(qs)}


def q_spawns_duplicates(opts, q: Q) -> bool:
    return any(
        q_spawns_duplicates(opts, child) if isinstance(child, Q) else isinstance(child, tuple) and lookup_spawns_duplicates(opts, child[0])
        for child in q.children
    )


class IdentityFilter(CustomFilter):
    title = 'identity'
    parameter_name = 'identity'

    def lookups(self, request, model_admin):
        return [(i, i) for i in SORTED_COLORS.values()]

    def filter(self, value: str) -> Q:
        return Q(identity=value)


class AbstractCountFilter(CustomFilter):
    field_name: str
    title: str
    parameter_name: str
    soft_max_count: int
    min_count: int = 0

    def __init__(self, request, params: dict[str, list[str]], model, model_admin):
        self.one_more_than_max = self.soft_max_count + 1
        self.one_more_than_max_display = f'{self.one_more_than_max}+'
        if not self.parameter_name:
            self.parameter_name = self.field_name
        if not self.title:
            self.title = self.field_name.replace('_', ' ')
        super().__init__(request, params, model, model_admin)

    def lookups(self, request, model_admin):
        return [(i, str(i)) for i in range(self.min_count, self.one_more_than_max)] + [(self.one_more_than_max_display, self.one_more_than_max_display)]

    def filter(self, value: str) -> Q:
        match value:
            case self.one_more_than_max_display:
                return Q(**{f'{self.field_name}__gte': self.one_more_than_max})
            case _:
                return Q(**{f'{self.field_name}': int(value)})


class CardCountListFilter(AbstractCountFilter):
    field_name = 'card_count'
    soft_max_count = DEFAULT_CARD_LIMIT
    min_count = 1


class IngredientCountListFilter(AbstractCountFilter):
    field_name = 'ingredient_count'
    soft_max_count = 9
    min_count = 1
