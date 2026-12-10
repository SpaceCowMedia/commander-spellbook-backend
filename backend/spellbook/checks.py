from collections.abc import Sequence
from django.apps import AppConfig, apps
from django.core.checks import CheckMessage, Error, Tags, register
from django.core.exceptions import FieldDoesNotExist
from django.db.models import F, Field, Model, OrderBy
CHECKED_APPS = ('spellbook', 'website')


@register(Tags.models)
def check_total_orderings(*, app_configs: Sequence[AppConfig] | None = None, databases: Sequence[str] | None = None, **kwargs) -> list[CheckMessage]:
    '''Every default ordering ends ties on a unique field, so that a page of results, or the results of a search
    sorted by score, come in the same order every time.'''
    return [
        error
        for app_config in app_configs or apps.get_app_configs()
        if app_config.label in CHECKED_APPS
        for model in app_config.get_models()
        for error in ordering_errors(model)
    ]


def ordering_errors(model: type[Model]) -> list[CheckMessage]:
    ordering = model._meta.ordering
    if not ordering or any(orders_by_unique_field(model, field) for field in ordering):
        return []
    return [Error(
        'The ordering has no unique field, which leaves ties in an arbitrary order.',
        hint="Add 'pk' to Meta.ordering.",
        obj=model,
        id='spellbook.E001',
    )]


def orders_by_unique_field(model: type[Model], field: object) -> bool:
    if isinstance(field, OrderBy):
        field = field.expression
    if isinstance(field, F):
        field = field.name  # type: ignore  # missing from the stubs
    if not isinstance(field, str):
        return False
    name = field.removeprefix('-')
    if name == 'pk':
        return True
    try:
        model_field = model._meta.get_field(name)
    except FieldDoesNotExist:
        return False
    return isinstance(model_field, Field) and model_field.unique
