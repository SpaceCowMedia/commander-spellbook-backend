from django.contrib import admin
from django.db.models.query import QuerySet
from django.http import HttpRequest
from spellbook.models import VariantAlias


@admin.register(VariantAlias)
class VariantAliasAdmin(admin.ModelAdmin):
    readonly_fields = ['updated', 'created']
    fields = ['id', 'updated', 'created', 'variant', 'description']
    list_display = ['alias', 'id', 'aliased_variant', 'updated']
    search_fields = [
        '=pk',
        'variant__pk',
        'description',
    ]
    raw_id_fields = ['variant']
    list_filter = [
        ('variant', admin.EmptyFieldListFilter)  # type: ignore  # deprecated typing
    ]

    @admin.display(description='variant alias', ordering='pk')
    def alias(self, obj: VariantAlias) -> str:
        return str(obj)

    @admin.display(description='variant', ordering='variant__pk')
    def aliased_variant(self, obj: VariantAlias):
        return obj.variant

    def get_queryset(self, request: HttpRequest) -> QuerySet[VariantAlias]:
        return super().get_queryset(request).select_related('variant')

    def get_readonly_fields(self, request: HttpRequest, obj: VariantAlias | None = None) -> list[str]:
        readonly_fields = list(super().get_readonly_fields(request, obj))
        if obj:
            readonly_fields.append('id')
        return readonly_fields
