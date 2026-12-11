import json
from collections import defaultdict
from functools import cache
from itertools import batched
from typing import Iterable, List, Sequence, TypeVar
from django.db import connections
from django.db.models import Model, Manager, QuerySet, CharField, JSONField
from django.db.models.base import DEFERRED
from django.utils.html import format_html
from rest_framework.serializers import ModelSerializer, BaseSerializer
from .scryfall import scryfall_query_string_for_card_names, scryfall_link_for_query

_T = TypeVar('_T', bound=Model)
MUTABLE_TYPES = (dict, list, set, bytearray)


@cache
def positions_of(attnames: tuple[str, ...]) -> dict[str, int]:
    return {attname: position for position, attname in enumerate(attnames)}


class BatchedUpdateQuerySet(QuerySet[_T]):
    def bulk_update(self, objs: Iterable[_T], fields: Iterable[str], batch_size: int | None = None) -> int:
        '''Runs each batch before building the next, where Django builds them all first.'''
        objs, fields = tuple(objs), tuple(fields)
        if not objs:
            return super().bulk_update(objs, fields, batch_size)
        max_batch_size = connections[self.db].ops.bulk_batch_size(['pk', 'pk', *(self.model._meta.get_field(name) for name in fields)], objs)
        size = min(batch_size, max_batch_size) if batch_size else max_batch_size
        written = 0
        for batch in batched(objs, size):
            written += super().bulk_update(batch, fields, batch_size=batch_size)
        return written


class BatchedUpdateManager(Manager[_T]):
    _queryset_class = BatchedUpdateQuerySet


class BatchedUpdateModelMixin(Model):
    objects = BatchedUpdateManager()

    class Meta:
        abstract = True


class ChangedFieldsQuerySet(QuerySet[_T]):
    def bulk_update(self, objs: Iterable[_T], fields: Iterable[str], batch_size: int | None = None) -> int:
        '''Writes only the fields each object changed since it was loaded, together with the objects that changed the
        same ones.'''
        fields = tuple(fields)
        super().bulk_update((), fields, batch_size)
        attnames = [self.model._meta.get_field(name).attname for name in fields]  # type: ignore[union-attr]
        groups = defaultdict[tuple[str, ...], list[_T]](list)
        for obj in objs:
            groups[tuple(name for name, attname in zip(fields, attnames) if obj.changed_since_loaded(attname))].append(obj)  # type: ignore[attr-defined]
        groups.pop((), None)
        written = 0
        for changed, group in groups.items():
            written += super().bulk_update(group, changed, batch_size)
            for obj in group:
                obj.remember_stored(changed)  # type: ignore[attr-defined]
        return written


class ChangedFieldsManager(Manager[_T]):
    _queryset_class = ChangedFieldsQuerySet


class BatchedChangedFieldsQuerySet(ChangedFieldsQuerySet[_T], BatchedUpdateQuerySet[_T]):  # type: ignore[override]
    pass


class LoadedValuesModelMixin(Model):
    '''Remembers the values stored in the database, keeping the row Django loaded rather than a copy.'''
    objects = ChangedFieldsManager()
    _loaded_positions: dict[str, int] = {}
    _loaded_values: Sequence[object] = ()

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values, *, fetch_mode=None):
        instance = super().from_db(db, field_names, values, fetch_mode=fetch_mode)
        instance._loaded_positions = positions_of(tuple(field_names))
        instance._loaded_values = values
        return instance

    def loaded_value(self, attname: str, default: object = None) -> object:
        position = self._loaded_positions.get(attname)
        return default if position is None else self._loaded_values[position]

    def changed_since_loaded(self, attname: str) -> bool:
        '''A field not loaded, or still holding the mutable value it was loaded with, may have changed in place.'''
        loaded = self.loaded_value(attname, DEFERRED)
        if loaded is DEFERRED:
            return True
        current = self.__dict__.get(attname, loaded)
        return current is loaded and isinstance(loaded, MUTABLE_TYPES) or current != loaded

    def remember_stored(self, field_names: Iterable[str] | None = None) -> None:
        '''Takes the current values of the given fields, or of every field, as the stored ones.'''
        fields = self._meta.concrete_fields if field_names is None else [self._meta.get_field(name) for name in field_names]
        positions, values = self._loaded_positions, list(self._loaded_values)
        for field in fields:
            if field.attname in self.__dict__:  # type: ignore[union-attr]
                if field.attname not in positions:  # type: ignore[union-attr]
                    positions = {**positions, field.attname: len(values)}  # type: ignore[union-attr]
                    values.append(None)
                values[positions[field.attname]] = self.__dict__[field.attname]  # type: ignore[union-attr]
        self._loaded_positions, self._loaded_values = positions, values

    def save(self, *args, **kwargs):
        result = super().save(*args, **kwargs)
        # the receivers of post_save still compared against the values replaced by this save
        self.remember_stored(kwargs.get('update_fields'))
        return result

    def refresh_from_db(self, using=None, fields=None, from_queryset=None):
        super().refresh_from_db(using, fields, from_queryset)
        self.remember_stored(fields)


class NamedModel(LoadedValuesModelMixin):
    '''Base for the models identified by a unique name, telling a rename from the name they were loaded with,
    without querying for the stored one.'''

    @staticmethod
    def name_field(max_length: int = 255, **kwargs) -> CharField:
        '''Builds the name field, so that every child can adjust it without repeating the shared parts.'''
        return CharField(max_length=max_length, unique=True, blank=False, **kwargs)

    # only a default: every child overrides it with its own length, validators and descriptions
    name = name_field()

    class Meta:
        abstract = True

    @property
    def renamed_from(self) -> str | None:
        '''The name still stored in the database, empty unless this instance carries a pending rename.'''
        stored = self.loaded_value('name')
        return stored if isinstance(stored, str) and stored != self.name else None


class ScryfallLinkMixin:
    def cards(self) -> Iterable[str]:
        raise NotImplementedError

    def query_string(self):
        return scryfall_query_string_for_card_names(list(self.cards()))

    def scryfall_link(self, raw=False):
        cards = list(self.cards())
        match cards:
            case []:
                return None
            case _:
                link = scryfall_link_for_query(scryfall_query_string_for_card_names(cards))
                if raw:
                    return link
                plural = 's' if len(cards) > 1 else ''
                return format_html('<a href="{}" target="_blank">Show card{} on scryfall</a>', link, plural)


class PreSaveManager(ChangedFieldsManager[_T]):
    _queryset_class = BatchedChangedFieldsQuerySet

    def bulk_create(self, objs: Iterable[_T], skip_pre_save=False, *args, **kwargs) -> List[_T]:  # type: ignore[override]
        if not skip_pre_save:
            for obj in objs:
                obj.pre_save()  # type: ignore[attr-defined]
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(self, objs: Iterable[_T], fields: Sequence[str], skip_pre_save=False, *args, **kwargs) -> int:  # type: ignore[override]
        if not skip_pre_save:
            for obj in objs:
                obj.pre_save()  # type: ignore[attr-defined]
        return super().bulk_update(objs, fields, *args, **kwargs)


class PreSaveModelMixin(LoadedValuesModelMixin):
    objects = PreSaveManager()  # type: ignore[misc]

    def pre_save(self):
        pass

    def save(self, skip_pre_save=False, *args, **kwargs):
        if not skip_pre_save:
            self.pre_save()
        return super().save(*args, **kwargs)

    class Meta:
        abstract = True
        base_manager_name = 'objects'


class PreSaveSerializedManager(PreSaveManager[_T]):
    def get_queryset(self) -> QuerySet:
        return super().get_queryset().defer('serialized')

    def bulk_serialize(self, objs: Sequence['PreSaveSerializedModelMixin'], serializer: type[ModelSerializer], *args, **kwargs) -> int:
        fields = list(kwargs.pop('fields', []))
        if 'serialized' not in fields:
            fields.append('serialized')
        for obj in objs:
            obj.pre_save()
        for obj, data in zip(objs, serializer(objs, many=True).data):
            # the round trip turns the serializer output into the plain JSON types the stored value loads as
            obj.serialized = json.loads(json.dumps(dict(data)))
        return super(Manager, self).bulk_update(objs, *args, fields=fields, **kwargs)  # type: ignore[misc]


class SerializedObjectsManager(Manager):
    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(serialized__isnull=False).only('serialized')


class PreSaveSerializedModelMixin(PreSaveModelMixin):
    objects = PreSaveSerializedManager()  # type: ignore[misc]
    serialized_objects = SerializedObjectsManager()
    serialized = JSONField(null=True, blank=True, editable=False)

    def update_serialized(self, serializer: type[ModelSerializer]):
        self.serialized = dict(serializer(self).data)

    class Meta:
        abstract = True
        base_manager_name = 'objects'


class PreSerializedSerializer(BaseSerializer):
    def to_representation(self, instance: PreSaveSerializedModelMixin):
        return instance.serialized
