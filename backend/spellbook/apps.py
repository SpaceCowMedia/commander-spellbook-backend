from django.apps import AppConfig


class SpellbookConfig(AppConfig):
    name = 'spellbook'

    def ready(self):
        from . import checks  # noqa: F401
