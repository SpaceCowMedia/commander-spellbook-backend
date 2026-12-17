from typing import Any
from django.contrib import admin
from django.db import DataError, transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest
from django.core.exceptions import ValidationError
from spellbook.models import Card
from spellbook.models.template import Template, TemplateReplacement
from spellbook.transformers.scryfall_query_transformer import scryfall_query_parser
from .card_admin import IMAGE_FIELDS, card_images
from .utils import SpellbookAdminForm, SpellbookModelAdmin, SpellbookStackedInline, CustomFilter


def matched_cards(template: Template) -> QuerySet[Card]:
    return template.matches.order_by('-variant_count', 'pk').only('name', *IMAGE_FIELDS)


class TemplateReplacementAdminInline(SpellbookStackedInline):
    model = TemplateReplacement
    extra = 0
    autocomplete_fields = ['card']
    verbose_name = 'Replacement'
    verbose_name_plural = 'Replacements'


class TemplateAdminForm(SpellbookAdminForm):
    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        replacement_forms: str = self.data.get('templatereplacement_set-TOTAL_FORMS', '0')
        if cleaned_data.get('scryfall_query'):
            if replacement_forms.isdigit():
                replacement_form_count = int(replacement_forms)
                if replacement_form_count > 0 and not all(self.data.get(f'templatereplacement_set-{i}-DELETE', 'off') == 'on' for i in range(replacement_form_count)):
                    self.add_error('scryfall_query', 'Cannot have both a Scryfall query and replacements')
            try:
                with transaction.atomic():
                    if not Card.objects.filter(scryfall_query_parser(cleaned_data['scryfall_query'])).exists():
                        self.add_error('scryfall_query', 'This query matches no card.')
            except ValidationError as e:
                self.add_error('scryfall_query', e)
            except DataError as e:
                self.add_error('scryfall_query', f'The database cannot read this query: {str(e).splitlines()[0]}')
        elif replacement_forms == '0':
            self.add_error('scryfall_query', 'Must have either a Scryfall query or replacements')
        return cleaned_data


class TemplateReplacementsFilter(CustomFilter):
    title = 'has replacements'
    parameter_name = 'has_replacements'
    data_type = bool

    def lookups(self, request, model_admin):
        return [(True, 'Yes'), (False, 'No')]

    def filter(self, value: bool):
        if value:
            return Q(replacements__isnull=False)
        else:
            return Q(replacements__isnull=True)


@admin.register(Template)
class TemplateAdmin(SpellbookModelAdmin):
    form = TemplateAdminForm
    readonly_fields = ['id', 'scryfall_link', 'updated', 'created']
    fields = ['name', 'id', 'updated', 'created', 'scryfall_query', 'scryfall_link', 'description']
    list_display = ['name', 'id', 'scryfall_query', 'updated', 'variant_count']
    search_fields = [
        '=pk',
        'name',
        'scryfall_query',
    ]
    list_filter = [TemplateReplacementsFilter]
    inlines = [TemplateReplacementAdminInline]

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj is not None and obj.pk is not None:
            context['matched_cards'] = matched_cards(obj)[:60]
            context['matched_card_count'] = obj.matches.count()
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_autocomplete_extra(self, request: HttpRequest, obj: Template):
        return {'examples': [{'text': card.name} | card_images(card) for card in matched_cards(obj)[:6]]}
