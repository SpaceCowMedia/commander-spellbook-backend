from functools import cached_property
from django.db import models, router, transaction
from django.db.models import Q
from django.dispatch import receiver
from django.db.models.signals import post_save
from django.core.validators import MinValueValidator
from django.db.models.functions import Length, Lower
from django.core.exceptions import ValidationError, ObjectDoesNotExist
from .constants import MAX_CARD_NAME_LENGTH
from .playable import Playable
from .utils import PRODUCED_MANA_KINDS, as_number, strip_accents, simplify_card_name_on_database, simplify_card_name_with_spaces_on_database, cast_case_insensitive_trigram_indexes, case_insensitive_trigram_indexes, CardType
from .recipe import update_variants, update_combo_names
from .mixins import ScryfallLinkMixin, PreSaveModelMixin, NamedModel
from .feature import Feature
from .fields import KeywordsField
from .ingredient import Ingredient
from .feature_attribute import AttributeValue, attributes_field
from .references import references_to_features_not_needed
from .explanation import Explanation


IMAGE_URI_HELP_TEXT = 'The image format, and with it the file extension, may vary'
COMMANDER_NAMES = (
    'Asmoranomardicadaistinaculdacar',
    'Enolc, Perfect Clone',
    'Grist, the Hunger Tide',
    'The Eternity Elevator',
    'The Faction Dragon',
    'The Goblin Sparring Grounds',
    'The Grand Calcutron',
    'The Magical City, New',
    'The Mystery Raceway',
    'The Waffle Restaurant',
)


class LayoutRotation(models.TextChoices):
    CLOCKWISE = 'clockwise', 'Clockwise'
    COUNTERCLOCKWISE = 'counterclockwise', 'Counterclockwise'
    FLIP = 'flip', 'Flip'


class Card(NamedModel, Playable, PreSaveModelMixin, ScryfallLinkMixin):
    id: int
    oracle_id = models.UUIDField(unique=True, blank=True, null=True, verbose_name='Scryfall Oracle ID of card')
    number = models.BigIntegerField(unique=True, blank=True, null=True, editable=False, help_text='Compact identifier of a card an editor has curated, and the only way other models reference it', verbose_name='card number')
    name = NamedModel.name_field(max_length=MAX_CARD_NAME_LENGTH, verbose_name='name of card')
    name_unaccented = models.CharField(max_length=MAX_CARD_NAME_LENGTH, unique=True, blank=False, verbose_name='name of card without accents', editable=False)
    name_unaccented_simplified = models.GeneratedField(
        db_persist=True,
        expression=simplify_card_name_on_database('name_unaccented'),
        output_field=models.CharField(max_length=MAX_CARD_NAME_LENGTH, unique=True, blank=False, verbose_name='name of card without accents or hyphens', editable=False))
    name_unaccented_simplified_with_spaces = models.GeneratedField(
        db_persist=True,
        expression=simplify_card_name_with_spaces_on_database('name_unaccented'),
        output_field=models.CharField(max_length=MAX_CARD_NAME_LENGTH, unique=True, blank=False, verbose_name='name of card without accents or hyphens, with spaces', editable=False))

    @classmethod
    def scryfall_fields(cls):
        return [
            'identity',
            'color',
            'spoiler',
            'faces',
            'type_line',
            'oracle_text',
            'keywords',
            'mana_value',
            'mana_cost',
            'power',
            'toughness',
            'loyalty',
            'power_value',
            'toughness_value',
            'loyalty_value',
            'layout',
            'produced_mana',
            'reserved',
            'latest_printing_set',
            'latest_printing_date',
            'reprinted',
            'game_changer',
            'game_changer_categories',
            'tutor',
            'mass_land_denial',
            'extra_turn',
            'image_uri_front_png',
            'image_uri_front_large',
            'image_uri_front_normal',
            'image_uri_front_small',
            'image_uri_front_art_crop',
            'layout_rotation_front',
            'image_uri_back_png',
            'image_uri_back_large',
            'image_uri_back_normal',
            'image_uri_back_small',
            'image_uri_back_art_crop',
        ]
    faces = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)], help_text='Number of faces (subcards) this card is split into, such as double-faced cards, adventures, split cards and so on. 1 for normal cards.', verbose_name='number of faces of card')
    type_line = models.CharField(max_length=MAX_CARD_NAME_LENGTH, blank=True, verbose_name='type line of card')
    oracle_text = models.TextField(blank=True, verbose_name='oracle text of card')
    keywords = KeywordsField(verbose_name='oracle keywords of card')
    mana_cost = models.CharField(max_length=128, blank=True, help_text='Mana cost of the card, in the {1}{W}{U} format', verbose_name='mana cost of card')
    power = models.CharField(max_length=16, blank=True, help_text='Power of the card, which can be a value such as * or 1+*', verbose_name='power of card')
    toughness = models.CharField(max_length=16, blank=True, help_text='Toughness of the card, which can be a value such as * or 1+*', verbose_name='toughness of card')
    loyalty = models.CharField(max_length=16, blank=True, help_text='Starting loyalty of the card, which can be a value such as X', verbose_name='loyalty of card')
    power_value = models.IntegerField(blank=True, null=True, help_text='Power as a number, when it is one, so that a search can compare it', verbose_name='numeric power of card')
    toughness_value = models.IntegerField(blank=True, null=True, help_text='Toughness as a number, when it is one, so that a search can compare it', verbose_name='numeric toughness of card')
    loyalty_value = models.IntegerField(blank=True, null=True, help_text='Loyalty as a number, when it is one, so that a search can compare it', verbose_name='numeric loyalty of card')
    layout = models.CharField(max_length=32, blank=True, help_text='Scryfall layout of the card, such as normal, transform or adventure', verbose_name='layout of card')
    produced_mana = models.CharField(max_length=6, blank=True, default='', verbose_name='mana produced by card', choices=[(kinds, kinds) for kinds in PRODUCED_MANA_KINDS])
    produced_mana_count = models.GeneratedField(
        db_persist=True,
        expression=Length('produced_mana'),
        output_field=models.PositiveSmallIntegerField(default=0, verbose_name='kinds of mana produced by card'),
    )
    reserved = models.BooleanField(default=False, verbose_name='reserved list card')
    latest_printing_set = models.CharField(max_length=10, blank=True, help_text='Set code of latest printing of card', verbose_name='latest printing set of card')
    latest_printing_date = models.DateField(blank=True, null=True, help_text='Release date of the printing the set code names', verbose_name='latest printing date of card')
    reprinted = models.BooleanField(default=False, verbose_name='reprinted card')
    tutor = models.BooleanField(default=False, verbose_name='tutor card')
    mass_land_denial = models.BooleanField(default=False, help_text='Whether this card can inhibit or destroy numerous lands', verbose_name='mass land denial card')
    extra_turn = models.BooleanField(default=False, verbose_name='extra turn card')
    is_commander = models.GeneratedField(
        db_persist=True,
        expression=Q(name__in=COMMANDER_NAMES) | Q(  # type: ignore[arg-type]
            Q(type_line__regex=r'^[^/]*Legendary[^/]*(Creature|Background)') | Q(Q(type_line__regex=r'^[^/]*Legendary[^/]*(Vehicle|Spacecraft)'), ~Q(power='')) | Q(oracle_text__contains='can be your commander'),
            ~Q(Q(layout='meld'), ~Q(oracle_text__iregex='meld')),
            legal_commander=True,
        ),
        output_field=models.BooleanField(
            help_text="Whether the card can start the game in the command zone, judged by its front face the way Scryfall's is:commander does: the type line before its first slash, which only the face separator holds. A meld result is never a card of a deck.",
            verbose_name='commander card',
        ),
    )
    game_changer = models.BooleanField(default=False, help_text='Whether this card is in the official Game Changer card list', verbose_name='game changer card')
    game_changer_categories = KeywordsField(help_text='Categories of the official Game Changer card list this card is in, such as fastmana', verbose_name='game changer categories of card')
    repeatable_extra_turn = models.BooleanField(default=False, help_text='Whether this card takes an extra turn every time it is used, which counts it as two extra turn cards for the brackets. Set by editors, never by Scryfall.', verbose_name='repeatable extra turn card')
    image_uri_front_png = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the front of the card in full size, not for hotlinking')
    image_uri_front_large = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the front of the card in large size')
    image_uri_front_normal = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the front of the card in normal size')
    image_uri_front_small = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the front of the card in small size')
    image_uri_front_art_crop = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the card art crop')
    layout_rotation_front = models.CharField(max_length=20, choices=LayoutRotation.choices, blank=True, null=True, verbose_name='layout rotation of the front of the card')
    image_uri_back_png = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the back of the card in full size, not for hotlinking')
    image_uri_back_large = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the back of the card in large size')
    image_uri_back_normal = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the back of the card in normal size')
    image_uri_back_small = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the back of the card in small size')
    image_uri_back_art_crop = models.URLField(blank=True, null=True, help_text=IMAGE_URI_HELP_TEXT, verbose_name='image URI of the back of the card art crop')

    features: 'models.ManyToManyField[Feature, FeatureOfCard]' = models.ManyToManyField(
        to=Feature,
        through='FeatureOfCard',
        related_name='cards',
        blank=True,
        verbose_name='features of card',
    )
    featureofcard_set: models.Manager['FeatureOfCard']
    variant_count = models.PositiveIntegerField(default=0, editable=False)
    added = models.DateTimeField(auto_now_add=True, editable=False)
    updated = models.DateTimeField(auto_now=True, editable=False)

    class Meta:
        verbose_name = 'card'
        verbose_name_plural = 'cards'
        default_manager_name = 'objects'
        ordering = ['name']
        indexes = case_insensitive_trigram_indexes(
            'card',
            'name',
            'type_line',
            'oracle_text',
            'mana_cost',
            name_unaccented='name_unacc',
            name_unaccented_simplified='name_unac_sim',
            name_unaccented_simplified_with_spaces='name_unac_sim_sp',
        ) + cast_case_insensitive_trigram_indexes('card', 'keywords') + [
            models.Index(Lower('name'), name='card_lower_name_idx'),
            models.Index(Lower('name_unaccented'), name='card_lower_name_unacc_idx'),
            models.Index(fields=['mana_cost']),
            models.Index(fields=['power_value']),
            models.Index(fields=['toughness_value']),
            models.Index(fields=['loyalty_value']),
            models.Index(fields=['-variant_count', 'id'], condition=Q(is_commander=True), name='card_commanders_idx'),
        ]

    def __str__(self):
        return self.name

    def cards(self):
        return [self.name] if self.name else []

    def face_name(self, face: int | None, short: bool = False) -> str:
        '''Returns the name of the given 1-based face index, or the whole card name if the index is blank or out of range.
        With short, the name of a legendary creature is cut before the comma, the way such a card is commonly called.'''
        names = self.name.split(' // ')
        if face is not None and 1 <= face <= len(names):
            name = names[face - 1]
            face_types = self.card_types[face - 1] if face <= len(self.card_types) else []
        else:
            name = self.name
            face_types = self.card_types[0] if len(names) == 1 and self.card_types else []
        if short and ',' in name and set(face_types).issuperset({CardType.LEGENDARY, CardType.CREATURE}):
            return name.split(',', 1)[0]
        return name

    def pre_save(self):
        self.name_unaccented = strip_accents(self.name)
        self.power_value = as_number(self.power)
        self.toughness_value = as_number(self.toughness)
        self.loyalty_value = as_number(self.loyalty)

    def ensure_number(self):
        '''Gives this card the next card number, if an editor has not curated it yet.

        The alias has to be threaded through explicitly: the router sends every query to the connection
        of the request in progress, so a transaction opened on the default alias would leave the lock
        of an admin request on another connection, outside of it.'''
        if self.number is not None:
            return
        database = router.db_for_write(Card)
        with transaction.atomic(using=database):
            last = Card.objects.using(database).select_for_update().filter(number__isnull=False).order_by('-number').first()
            self.number = (last.number if last else 0) + 1
            Card.objects.using(database).filter(pk=self.pk).update(number=self.number)

    @cached_property
    def card_types(self) -> list[list[str]]:
        return [face_type_line.replace('Time Lord', 'TimeLord').split() for face_type_line in self.type_line.split(' // ')]

    def is_of_type(self, card_type: CardType) -> bool:
        return card_type.value in self.type_line


@receiver(post_save, sender=Card, dispatch_uid='update_variant_fields')
def update_variant_fields(sender, instance: Card, created, raw, **kwargs):
    # every field of a card takes part in the computed fields of its variants, the name included
    if raw or created:
        return
    update_variants(uses=instance)


@receiver(post_save, sender=Card, dispatch_uid='update_combo_fields')
def update_combo_fields(sender, instance: Card, created, raw, **kwargs):
    # the name of a combo is the only thing a card contributes to it
    if raw or created or not instance.renamed_from:
        return
    update_combo_names(uses=instance)


class UsesCard(models.Model):
    '''Mixin for models pointing to a Card, that allows to specify which face of a multi-faced card is used.'''
    card = models.ForeignKey(to=Card, to_field='number', on_delete=models.CASCADE, limit_choices_to={'number__isnull': False})
    card_id: int

    used_face = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        default=None,
        validators=[MinValueValidator(1)],
        help_text='For multi-faced cards (double-faced, adventures, split cards...), the 1-based index of the face actually used. Leave blank to use the whole card.',
        verbose_name='used face',
    )

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if self.used_face is None:
            return
        try:
            card = self.card
        except ObjectDoesNotExist:
            return
        if card is None or card.faces <= 1:
            raise ValidationError({'used_face': 'A used face can only be specified for cards with more than one face.'})
        if self.used_face > card.faces:
            raise ValidationError({'used_face': f'The used face must be a number between 1 and {card.faces}.'})

    def clean_fields(self, exclude=None):
        '''An ingredient whose must be commander an editor checks has to be a card able to be one. The
        check lives here because it is skipped where the flag cannot be edited, such as in variants.'''
        super().clean_fields(exclude=exclude)
        if exclude and 'must_be_commander' in exclude or not getattr(self, 'must_be_commander', False):
            return
        try:
            card = self.card
        except ObjectDoesNotExist:
            return
        if card is not None and not card.is_commander:
            raise ValidationError({'must_be_commander': f'{card.name} cannot be a commander.'})


class FeatureOfCard(Ingredient, Explanation, UsesCard):
    '''A card producing a feature on its own: its texts reach a variant the way the texts of a combo do,
    and its attributes hold what else it provides to the combos needing the feature.'''
    id: int
    feature = models.ForeignKey(to=Feature, on_delete=models.CASCADE)
    feature_id: int
    attributes = attributes_field('FeatureOfCardAttribute')

    @classmethod
    def text_fields_with_references(cls) -> list[str]:
        return [*Ingredient.text_fields_with_references(), *Explanation.text_fields_with_references()]

    def clean(self):
        '''A feature of a card needs no feature, so its texts cannot reference one: no variant would be
        sure to replace it, and a card is named by its own name.'''
        super().clean()
        errors = {
            field: f'A card feature cannot reference features, since it needs none: {", ".join(references)}.'
            for field in self.text_fields_with_references()
            if (references := references_to_features_not_needed([getattr(self, field)], ()))
        }
        if errors:
            raise ValidationError(errors)

    class Meta(Ingredient.Meta):
        indexes = Ingredient.card_state_trigram_indexes('foc') + Explanation.text_trigram_indexes('foc')

    def __str__(self):
        return f'{self.feature} for card {self.card_id}'


class FeatureOfCardAttribute(AttributeValue):
    producer = models.ForeignKey(to=FeatureOfCard, on_delete=models.CASCADE, db_column='featureofcard_id')
    producer_id: int

    class Meta:
        unique_together = [('producer', 'attribute')]
