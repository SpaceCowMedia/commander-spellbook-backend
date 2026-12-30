import re
from dataclasses import dataclass
from functools import cache
from itertools import combinations
from typing import Collection, Iterable, Sequence
from django.db import models, connection
from django.dispatch import receiver
from django.db.models.signals import post_save, pre_delete
from django.utils.html import format_html
from django.core.validators import MinValueValidator
from django.core.exceptions import ValidationError
from .playable import Playable
from .explanation import Explanation
from .recipe import Recipe
from .mixins import BatchedUpdateModelMixin, ScryfallLinkMixin, PreSaveSerializedModelMixin, PreSaveSerializedManager
from .card import Card, UsesCard
from .template import Template, TemplateMatch
from .commanders import CommanderPool, companions_of
from .feature import Feature
from .ingredient import OrderedIngredient, ZoneLocation
from .combo import Combo
from .utils import CardType, mana_value, merge_color_identities, case_insensitive_trigram_indexes, DEFAULT_BATCH_SIZE


_INFINITE_TURNS_REGEX = r'(?:near-)?infinite (?:extra )?turns?'
MASS_LAND_DENIAL_PATTERN = re.compile(r'mass land (?:destruction|denial|removal)', re.IGNORECASE)
EXTRA_TURN_PATTERN = re.compile(_INFINITE_TURNS_REGEX, re.IGNORECASE)
EXTRA_TURN_FOR_OPPONENT_PATTERN = re.compile(_INFINITE_TURNS_REGEX + r' for .* opponent', re.IGNORECASE)
SKIP_TURNS_PATTERN = re.compile(r'(?:infinite(?:ly)? )?skip (?:(?:all )?(?:your |their )|infinite )?(?:future )?turns?', re.IGNORECASE)
CONTROL_ALL_OPPONENTS_PATTERN = re.compile(r'you control (?:your|(up to )?three) opponents', re.IGNORECASE)
CONTROL_SOME_OPPONENTS_PATTERN = re.compile(r'you control (?:one|an|(?:up to )?two) opponents', re.IGNORECASE)


class RecipePrefetchedManager(PreSaveSerializedManager):
    def get_queryset(self):
        return super().get_queryset().prefetch_related(
            'cardinvariant_set',
            'cardinvariant_set__card',
            'templateinvariant_set',
            'templateinvariant_set__template',
            'featureproducedbyvariant_set',
            'featureproducedbyvariant_set__feature',
        )


class RenamePrefetchedManager(PreSaveSerializedManager):
    '''Prefetches only what recomputing the name of a variant reads, with the ingredients joined to
    the names they display, so that a rename does not build the rest of the recipe.'''
    def get_queryset(self):
        return super().get_queryset().prefetch_related(
            models.Prefetch('cardinvariant_set', queryset=CardInVariant.objects.select_related('card').only('variant_id', 'quantity', 'card__name')),
            models.Prefetch('templateinvariant_set', queryset=TemplateInVariant.objects.select_related('template').only('variant_id', 'quantity', 'template__name')),
            models.Prefetch('featureproducedbyvariant_set', queryset=FeatureProducedByVariant.objects.select_related('feature').only('variant_id', 'quantity', 'feature__name')),
        )


DEFAULT_VIEW_ORDERING = (models.F('popularity').desc(nulls_last=True), models.F('identity_count').asc(), models.F('card_count').asc(), models.F('created').desc(), models.F('id'))
EXACT_SEARCH_FIELDS = Playable.legalities_fields() + ['identity', 'hulkline', 'tutor', 'game_changer', 'reserved', 'mass_land_denial', 'extra_turn']


def view_ordering_indexes(*fields: str, **labels: str) -> list[models.Index]:
    '''One index per field the search filters variants by an exact value, carrying the leading key of
    the default view ordering right after it, so that such a search reads its page of results straight
    out of the index instead of sorting every variant the field matches or walking the view ordering
    index past every variant it rejects. A field the search only compares by range gains nothing from
    this, since a range over the leading column no longer leaves the rows in the ordering. Named after
    the field, without the prefix a legality flag carries, unless a keyword argument abbreviates it to
    keep the name within the 30 character limit. On SQLite, which rejects a NULLS LAST modifier inside
    an index, each field keeps a plain index of its own instead.'''
    if connection.vendor != 'postgresql':
        return [models.Index(fields=[field]) for field in fields]
    return [
        models.Index(models.F(field), DEFAULT_VIEW_ORDERING[0], name=f'variant_{labels.get(field, field.removeprefix('legal_'))}_pop_idx')
        for field in fields
    ]


class Variant(Recipe, Playable, Explanation, PreSaveSerializedModelMixin, ScryfallLinkMixin):
    objects: PreSaveSerializedManager  # type: ignore[misc]
    recipes_prefetched = RecipePrefetchedManager()
    rename_prefetched = RenamePrefetchedManager()

    class Status(models.TextChoices):
        NEW = 'N'
        DRAFT = 'D'
        NEEDS_REVIEW = 'NR'
        OK = 'OK'
        EXAMPLE = 'E'
        RESTORE = 'R'
        NOT_WORKING = 'NW'
        REFERENCE = 'RF'

    @classmethod
    def public_statuses(cls):
        return (cls.Status.OK, cls.Status.EXAMPLE)

    @classmethod
    def preview_statuses(cls):
        return (cls.Status.DRAFT, cls.Status.NEEDS_REVIEW, cls.Status.REFERENCE)

    id = models.CharField(max_length=128, primary_key=True, verbose_name='ID')
    uses: 'models.ManyToManyField[Card, CardInVariant]' = models.ManyToManyField(
        to=Card,
        through='CardInVariant',
        related_name='used_in_variants',
        help_text='Cards that this variant uses',
        editable=False,
    )
    cardinvariant_set: models.Manager['CardInVariant']
    requires: 'models.ManyToManyField[Template, TemplateInVariant]' = models.ManyToManyField(
        to=Template,
        through='TemplateInVariant',
        related_name='required_by_variants',
        blank=True,
        verbose_name='required templates',
    )
    templateinvariant_set: models.Manager['TemplateInVariant']
    produces: 'models.ManyToManyField[Feature, FeatureProducedByVariant]' = models.ManyToManyField(
        to=Feature,
        through='FeatureProducedByVariant',
        related_name='produced_by_variants',
        help_text='Features that this variant produces',
        editable=False,
    )
    featureproducedbyvariant_set: models.Manager['FeatureProducedByVariant']
    includes: 'models.ManyToManyField[Combo, VariantIncludesCombo]' = models.ManyToManyField(
        to=Combo,
        through='VariantIncludesCombo',
        related_name='included_in_variants',
        help_text='Combo that this variant includes',
        editable=False,
    )
    variantincludescombo_set: models.Manager['VariantIncludesCombo']
    of: 'models.ManyToManyField[Combo, VariantOfCombo]' = models.ManyToManyField(
        to=Combo,
        through='VariantOfCombo',
        related_name='variants',
        help_text='Combo that this variant is an instance of',
        editable=False,
    )
    variantofcombo_set: models.Manager['VariantOfCombo']
    status = models.CharField(choices=Status.choices, db_default=Status.NEW, max_length=2)
    mana_value_needed = models.PositiveIntegerField(editable=False, help_text='Calculated from mana_needed.')
    created = models.DateTimeField(auto_now_add=True, editable=False)
    updated = models.DateTimeField(auto_now=True, editable=False)
    generated_by = models.CharField(max_length=255, null=True, blank=True, editable=False, help_text='Task that generated this variant')
    popularity = models.PositiveIntegerField(db_default=None, null=True, editable=False, help_text='Popularity of this variant, provided by EDHREC')
    salt = models.FloatField(null=True, default=None, editable=False, help_text='Average salt score of the recent votes, once they are enough')
    salt_vote_count = models.PositiveIntegerField(default=0, db_default=0, editable=False, help_text='Number of recent salt votes')
    description_line_count = models.PositiveIntegerField(editable=False)
    prerequisites_line_count = models.PositiveIntegerField(editable=False, help_text='Number of lines in the other prerequisites')
    published = models.BooleanField(editable=False, default=False)
    variant_count = models.PositiveIntegerField(editable=False, default=0, help_text='Number of variants generated by the same generator combos')
    hulkline = models.BooleanField(editable=False, default=False, help_text='Whether the variant is a Protean Hulk line')
    tutor = models.BooleanField(editable=False, default=False, help_text='Whether the variant uses a card that can tutor for other cards')
    game_changer = models.BooleanField(editable=False, default=False, help_text='Whether the variant uses a card in the official Game Changer card list')
    reserved = models.BooleanField(editable=False, default=False, help_text='Whether the variant uses a card on the Reserved List')
    mass_land_denial = models.BooleanField(editable=False, default=False, help_text='Whether the variant produces mass land denial')
    extra_turn = models.BooleanField(editable=False, default=False, help_text='Whether the variant produces extra turns for its controller')
    bracket = models.PositiveSmallIntegerField(null=True, editable=False, help_text='Lowest bracket that allows the variant or leaves it to a judgement call, none when no bracket does, counting the public variants made of some of its cards and templates')
    bracket_reasons = models.JSONField(default=list, editable=False, help_text='The bracket rules the variant triggers, each with the brackets it rules out and those it leaves to a judgement call')

    @classmethod
    @cache
    def computed_fields(cls):
        '''
        Returns the fields that are computed from other fields and related models.
        '''
        return cls.recipe_fields() + cls.playable_fields() + [
            'hulkline',
            'tutor',
            'game_changer',
            'reserved',
            'mass_land_denial',
            'extra_turn',
            'bracket',
            'bracket_reasons',
            'mana_value_needed',
            'description_line_count',
            'prerequisites_line_count',
        ]

    class Meta:
        verbose_name = 'variant'
        verbose_name_plural = 'variants'
        default_manager_name = 'objects'
        ordering = [
            models.Case(
                models.When(status='N', then=models.Value(0)),
                models.When(status='D', then=models.Value(1)),
                models.When(status='OK', then=models.Value(2)),
                models.When(status='E', then=models.Value(3)),
                models.When(status='RF', then=models.Value(4)),
                models.When(status='R', then=models.Value(5)),
                models.When(status='NW', then=models.Value(6)),
                default=models.Value(10),
            ),
            '-created',
            'pk'
        ]
        indexes = [
            # the copies of cards a variant asks for, by which find_variants reaches the variants using none of the deck's cards
            models.Index(models.F('card_count') - models.F('template_count'), name='variant_cards_needed_idx'),
            models.Index(fields=['status']),
            models.Index(fields=['-created']),
            models.Index(fields=['-updated']),
            models.Index(fields=['prerequisites_line_count']),
            models.Index(fields=['description_line_count']),
            *(models.Index(fields=[field]) for field in Playable.playable_fields() if field not in EXACT_SEARCH_FIELDS),
        ] + view_ordering_indexes(
            *EXACT_SEARCH_FIELDS,
            legal_pauper_commander_main='pdh_main',
            legal_pauper_commander='pdh',
            legal_competitive_brawl='comp_brawl',
            mass_land_denial='mld',
        ) + ([
            # SQLite rejects a NULLS LAST modifier inside an index, which the default ordering needs
            models.Index(*DEFAULT_VIEW_ORDERING, name='variant_view_ordering_idx'),
            models.Index(*('identity_count',) + DEFAULT_VIEW_ORDERING, name='variant_ic_view_ordering_idx'),
            models.Index(*('variant_count',) + DEFAULT_VIEW_ORDERING, name='variant_vc_view_ordering_idx'),
            models.Index(*('card_count',) + DEFAULT_VIEW_ORDERING, name='variant_cc_view_ordering_idx'),
            models.Index(*('result_count',) + DEFAULT_VIEW_ORDERING, name='variant_rc_view_ordering_idx'),
            models.Index(models.F('salt').desc(nulls_last=True), *DEFAULT_VIEW_ORDERING, name='variant_salt_ordering_idx'),
            models.Index(models.F('popularity').asc(nulls_last=True), *DEFAULT_VIEW_ORDERING[1:], name='variant_pop_asc_ordering_idx'),
            models.Index(models.F('salt').asc(nulls_last=True), *DEFAULT_VIEW_ORDERING, name='variant_salt_asc_ordering_idx'),
            models.Index(models.F('bracket').asc(nulls_last=True), *DEFAULT_VIEW_ORDERING, name='variant_br_ordering_idx'),
            models.Index(models.F('bracket').desc(nulls_last=True), *DEFAULT_VIEW_ORDERING, name='variant_br_desc_ordering_idx'),
        ] if connection.vendor == 'postgresql' else []) + case_insensitive_trigram_indexes(
            'variant',
            'description',
            easy_prerequisites='easy_prereq',
            notable_prerequisites='notabl_prereq',
        )

    def cards(self) -> dict[str, int]:
        return {c.card.name: c.quantity for c in self.cardinvariant_set.all()}

    def templates(self) -> dict[str, int]:
        return {t.template.name: t.quantity for t in self.templateinvariant_set.all()}

    def features_produced(self) -> dict[str, int]:
        return {f.feature.name: f.quantity for f in self.featureproducedbyvariant_set.all()}

    def pre_save(self):
        self.mana_value_needed = mana_value(self.mana_needed)
        self.description_line_count = self.description.count('\n') + 1 if self.description else 0
        self.prerequisites_line_count = (
            self.easy_prerequisites.count('\n') + 1 if self.easy_prerequisites else 0
        ) + (
            self.notable_prerequisites.count('\n') + 1 if self.notable_prerequisites else 0
        )

    @dataclass(frozen=True)
    class Recipe:
        cards: list[tuple['CardInVariant', Card]]
        templates: list[tuple['TemplateInVariant', Template]]
        features: list[tuple['FeatureProducedByVariant', Feature]]

    def update_variant(self, commanders: CommanderPool | None = None):
        return self.update_variant_from_recipe(self.get_recipe(), commanders)

    def get_recipe(self) -> 'Variant.Recipe':
        return Variant.Recipe(
            [(civ, civ.card) for civ in self.cardinvariant_set.all()],
            [(tiv, tiv.template) for tiv in self.templateinvariant_set.all()],
            [(fp, fp.feature) for fp in self.featureproducedbyvariant_set.all()],
        )

    def update_variant_from_recipe(
            self,
            recipe: 'Variant.Recipe',
            commanders: CommanderPool | None = None,
    ) -> bool:
        previous_values = {field: getattr(self, field) for field in self.computed_fields()}
        self.update_recipe_from_memory(
            cards={c.name: civ.quantity for civ, c in recipe.cards},
            templates={t.name: tiv.quantity for tiv, t in recipe.templates},
            features_needed={},
            features_produced={f.name: fp.quantity for fp, f in recipe.features},
            features_removed={},
        )
        requires_commander = any(civ.must_be_commander for civ, _ in recipe.cards) or any(tiv.must_be_commander for tiv, _ in recipe.templates)
        self.update_playable_fields((card for _, card in recipe.cards), requires_commander=requires_commander)
        self.mana_value_needed = mana_value(self.mana_needed)
        battlefield_mana_value = sum(card.mana_value for civ, card in recipe.cards if ZoneLocation.BATTLEFIELD in civ.zone_locations)
        self.hulkline = \
            battlefield_mana_value <= 6 \
            and not requires_commander \
            and all(
                CardType.CREATURE in card.type_line and (ZoneLocation.BATTLEFIELD in civ.zone_locations and not civ.battlefield_card_state or ZoneLocation.LIBRARY in civ.zone_locations and not civ.library_card_state)
                for civ, card in recipe.cards
            ) \
            and all(
                'creature' in template.name.lower() and 'non-creature' not in template.name.lower() and (ZoneLocation.BATTLEFIELD in tiv.zone_locations and not tiv.battlefield_card_state or ZoneLocation.LIBRARY in tiv.zone_locations and not tiv.library_card_state)
                for tiv, template in recipe.templates
            ) \
            and (
                battlefield_mana_value <= 4 or all(name.split(',', 1)[0] not in self.notable_prerequisites for _, card in recipe.cards for name in card.name.split(' // '))
            )
        self.tutor = any(card.tutor for _, card in recipe.cards)
        self.game_changer = any(card.game_changer for _, card in recipe.cards)
        self.reserved = any(card.reserved for _, card in recipe.cards)
        self.mass_land_denial = any(MASS_LAND_DENIAL_PATTERN.search(feature.name) for _, feature in recipe.features)
        self.extra_turn = any(
            EXTRA_TURN_PATTERN.search(feature.name) and not EXTRA_TURN_FOR_OPPONENT_PATTERN.search(feature.name)
            for _, feature in recipe.features
        )
        # read back by estimate_bracket below, which is why they are computed before it runs
        estimate = estimate_bracket(
            cards={card: c.quantity for c, card in recipe.cards},
            commanders=None,
            included_variants=[(self, recipe)],
            commander_pool=commanders,
        )
        # the reasons of the variants it contains stay until refresh_contained_reasons looks them up again
        self.bracket_reasons, self.bracket = merged_bracket([reason.stored() for reason in estimate.reasons], stored_parts(self.pk, self.bracket_reasons))
        new_values = {field: getattr(self, field) for field in self.computed_fields()}
        return previous_values != new_values

    def update_playable_fields(self, cards: Iterable['Card'], requires_commander: bool) -> bool:
        '''Returns True if any field was changed, False otherwise.'''
        cards = list(cards)
        old_values = {field: getattr(self, field) for field in self.playable_fields()}
        self.mana_value = sum(card.mana_value for card in cards)
        self.identity = merge_color_identities(playable.identity for playable in cards)
        self.color = merge_color_identities(playable.color for playable in cards)
        self.spoiler = any(playable.spoiler for playable in cards)
        self.legal_commander = all(playable.legal_commander for playable in cards)
        self.legal_pauper_commander_main = all(playable.legal_pauper_commander_main for playable in cards)
        pauper_commanders = [playable for playable in cards if not playable.legal_pauper_commander_main]
        pauper_commanders_identity = merge_color_identities(playable.identity for playable in pauper_commanders)
        self.legal_pauper_commander = all(playable.legal_pauper_commander for playable in cards) and (
            len(pauper_commanders) == 0 or self.identity == pauper_commanders_identity and (
                len(pauper_commanders) == 1 or (
                    len(pauper_commanders) == 2 and all('Partner' in playable.keywords for playable in pauper_commanders)
                )
            )
        )
        self.legal_oathbreaker = all(playable.legal_oathbreaker for playable in cards)
        self.legal_predh = all(playable.legal_predh for playable in cards)
        self.legal_standard_brawl = all(playable.legal_standard_brawl for playable in cards)
        self.legal_brawl = all(playable.legal_brawl for playable in cards)
        self.legal_competitive_brawl = all(playable.legal_competitive_brawl for playable in cards)
        self.legal_alchemy = not requires_commander and all(playable.legal_alchemy for playable in cards)
        self.legal_vintage = not requires_commander and all(playable.legal_vintage for playable in cards)
        self.legal_legacy = not requires_commander and all(playable.legal_legacy for playable in cards)
        self.legal_premodern = not requires_commander and all(playable.legal_premodern for playable in cards)
        self.legal_modern = not requires_commander and all(playable.legal_modern for playable in cards)
        self.legal_pioneer = not requires_commander and all(playable.legal_pioneer for playable in cards)
        self.legal_standard = not requires_commander and all(playable.legal_standard for playable in cards)
        self.legal_pauper = not requires_commander and all(playable.legal_pauper for playable in cards)
        self.price_tcgplayer = sum(playable.price_tcgplayer for playable in cards)
        self.price_cardkingdom = sum(playable.price_cardkingdom for playable in cards)
        self.price_cardmarket = sum(playable.price_cardmarket for playable in cards)
        new_values = {field: getattr(self, field) for field in self.playable_fields()}
        return old_values != new_values

    def spellbook_link(self, raw=False):
        path = f'combo/{self.pk}'
        link = 'https://commanderspellbook.com/' + path
        if raw:
            return link
        text = 'Show combo on Commander Spellbook'
        if self.status not in Variant.public_statuses():
            if self.status in Variant.preview_statuses():
                text = 'Show combo preview on Commander Spellbook (remember to login to see it)'
            else:
                return None
        return format_html('<a href="{}" target="_blank">{}</a>', link, text)


class CardInVariant(OrderedIngredient, UsesCard):
    id: int
    variant = models.ForeignKey(to=Variant, on_delete=models.CASCADE)
    variant_id: str

    def __str__(self):
        return f'{self.card} in {self.variant.pk}'

    class Meta(OrderedIngredient.Meta):
        unique_together = [('card', 'variant')]
        indexes = [
            models.Index(fields=['variant_id'], include=['id', 'card_id', 'quantity'], name='cardinvariant_variant_idx'),
        ] if connection.vendor == 'postgresql' else []


class TemplateInVariant(OrderedIngredient):
    id: int
    template = models.ForeignKey(to=Template, on_delete=models.CASCADE)
    template_id: int
    variant = models.ForeignKey(to=Variant, on_delete=models.CASCADE)
    variant_id: str

    def __str__(self):
        return f'{self.template} in {self.variant.pk}'

    class Meta(OrderedIngredient.Meta):
        unique_together = [('template', 'variant')]
        indexes = [
            models.Index(fields=['variant_id'], include=['id', 'template_id', 'quantity'], name='templateinvariant_variant_idx'),
        ] if connection.vendor == 'postgresql' else []


class FeatureProducedByVariant(BatchedUpdateModelMixin):
    id: int
    feature = models.ForeignKey(to=Feature, on_delete=models.CASCADE)
    feature_id: int
    variant = models.ForeignKey(to=Variant, on_delete=models.CASCADE)
    variant_id: str
    quantity = models.PositiveSmallIntegerField(default=1, blank=False, verbose_name='quantity', validators=[MinValueValidator(1)])

    def __str__(self):
        return f'{self.feature} produced by {self.variant.pk}'

    class Meta:
        unique_together = [('feature', 'variant')]

    def clean(self):
        super().clean()
        if self.quantity > 1 and self.feature.uncountable:
            raise ValidationError('Uncountable features can only appear in one copy.')


class VariantOfCombo(models.Model):
    id: int
    variant = models.ForeignKey(to=Variant, on_delete=models.CASCADE)
    variant_id: str
    combo = models.ForeignKey(to=Combo, on_delete=models.CASCADE)
    combo_id: int

    def __str__(self):
        return f'Variant {self.variant.pk} of {self.combo_id}'

    class Meta:
        unique_together = [('variant', 'combo')]


class VariantIncludesCombo(models.Model):
    id: int
    variant = models.ForeignKey(to=Variant, on_delete=models.CASCADE)
    variant_id: str
    combo = models.ForeignKey(to=Combo, on_delete=models.CASCADE)
    combo_id: int

    def __str__(self):
        return f'Variant {self.variant.pk} includes {self.combo_id}'

    class Meta:
        unique_together = [('variant', 'combo')]


@receiver(post_save, sender=Variant.uses.through, dispatch_uid='update_variant_on_cards')
@receiver(post_save, sender=Variant.requires.through, dispatch_uid='update_variant_on_templates')
def update_variant_on_ingredient(sender, instance: CardInVariant | TemplateInVariant, raw=False, **kwargs):
    if raw:
        return
    variant = instance.variant
    if variant.update_variant():
        variant.save(update_fields=Variant.computed_fields())


@receiver(post_save, sender=Variant, dispatch_uid='update_containing_variants')
def update_containing_variants(sender, instance: Variant, created, raw=False, **kwargs):
    if raw or created:
        return
    # the variants containing it merge its combo reasons while it is public, and its name lists the pieces telling which ones those are
    if instance.changed_since_loaded('status') or instance.changed_since_loaded('name') or \
            combo_reasons(instance.pk, instance.bracket_reasons) != combo_reasons(instance.pk, instance.loaded_value('bracket_reasons', [])):  # type: ignore[arg-type]
        refresh_contained_reasons([instance.pk], containing=True)
        # other pieces contain other variants, which a later save of this instance would otherwise forget
        instance.refresh_from_db(fields=['bracket', 'bracket_reasons'])


@receiver(pre_delete, sender=Combo, dispatch_uid='combo_deleted')
def combo_delete(sender, instance: Combo, **kwargs):
    Variant.objects.alias(
        of_count=models.Count('of', distinct=True),
    ).filter(
        of_count=1,
        of=instance,
    ).update(
        status=Variant.Status.RESTORE,
    )
    # A new variant still generated by other combos holds the texts this one wrote, as when it is edited
    Variant.objects.filter(
        includes=instance,
        status=Variant.Status.NEW,
    ).update(
        status=Variant.Status.RESTORE,
    )


class BracketVerdict(models.TextChoices):
    ALLOWED = 'allowed'
    JUDGEMENT_CALL = 'judgement_call'
    NOT_ALLOWED = 'not_allowed'


class BracketRule(models.TextChoices):
    BANNED_CARDS = 'banned_cards'
    CONTEXTUAL_TWO_CARD_COMBO = 'contextual_two_card_combo'
    CONTEXTUAL_WIN_FROM_HAND = 'contextual_win_from_hand'
    CONTROL_ALL_OPPONENTS = 'control_all_opponents'
    CONTROL_SOME_OPPONENTS = 'control_some_opponents'
    EXTRA_TURN_CARDS = 'extra_turn_cards'
    FAST_MANA_GAME_CHANGERS = 'fast_mana_game_changers'
    GAME_CHANGERS = 'game_changers'
    INFINITE_EXTRA_TURNS = 'infinite_extra_turns'
    LOCK = 'lock'
    MANY_GAME_CHANGERS = 'many_game_changers'
    MASS_LAND_DENIAL = 'mass_land_denial'
    SKIP_TURNS = 'skip_turns'
    THREE_CARD_COMBO_WITH_COMMANDER = 'three_card_combo_with_commander'
    THREE_CARD_COMBO_WITH_LIBRARY_CARD = 'three_card_combo_with_library_card'
    TOO_MANY_FAST_MANA_GAME_CHANGERS = 'too_many_fast_mana_game_changers'
    TOO_MANY_GAME_CHANGERS = 'too_many_game_changers'
    TWO_CARD_COMBO = 'two_card_combo'
    UNLIKELY_EXTRA_TURNS = 'unlikely_extra_turns'
    UNLIKELY_MASS_LAND_DENIAL = 'unlikely_mass_land_denial'
    WIN_FROM_HAND = 'win_from_hand'
    WIN_FROM_ONE_PERMANENT = 'win_from_one_permanent'


BRACKETS = (1, 2, 3, 4, 5)
# the brackets each rule rules out, then the ones it leaves to a judgement call: every other bracket allows it
BRACKET_RULE_VERDICTS: dict[BracketRule, tuple[tuple[int, ...], tuple[int, ...]]] = {
    BracketRule.BANNED_CARDS: ((1, 2, 3, 4, 5), ()),
    BracketRule.CONTEXTUAL_TWO_CARD_COMBO: ((), (1, 2, 3)),
    BracketRule.CONTEXTUAL_WIN_FROM_HAND: ((), (1, 2, 3)),
    BracketRule.CONTROL_ALL_OPPONENTS: ((1, 2, 3), ()),
    BracketRule.CONTROL_SOME_OPPONENTS: ((1, 2), (3,)),
    BracketRule.EXTRA_TURN_CARDS: ((1, 2, 3), ()),
    BracketRule.FAST_MANA_GAME_CHANGERS: ((1, 2, 3), ()),
    BracketRule.GAME_CHANGERS: ((1, 2), ()),
    BracketRule.INFINITE_EXTRA_TURNS: ((1, 2, 3), ()),
    BracketRule.LOCK: ((1, 2), (3,)),
    BracketRule.MANY_GAME_CHANGERS: ((1, 2, 3), ()),
    BracketRule.MASS_LAND_DENIAL: ((1, 2, 3, 4), ()),
    BracketRule.SKIP_TURNS: ((1, 2), (3,)),
    BracketRule.THREE_CARD_COMBO_WITH_COMMANDER: ((), (1, 2, 3)),
    BracketRule.THREE_CARD_COMBO_WITH_LIBRARY_CARD: ((), (1, 2, 3)),
    BracketRule.TOO_MANY_FAST_MANA_GAME_CHANGERS: ((1, 2, 3, 4), ()),
    BracketRule.TOO_MANY_GAME_CHANGERS: ((1, 2, 3, 4), ()),
    BracketRule.TWO_CARD_COMBO: ((1, 2, 3), ()),
    BracketRule.UNLIKELY_EXTRA_TURNS: ((), (1, 2, 3)),
    BracketRule.UNLIKELY_MASS_LAND_DENIAL: ((), (1, 2, 3, 4)),
    BracketRule.WIN_FROM_HAND: ((1, 2, 3), ()),
    BracketRule.WIN_FROM_ONE_PERMANENT: ((), (1, 2, 3)),
}


@dataclass(frozen=True)
class BracketReason:
    '''A rule some cards or variants trigger, with the brackets it rules out or leaves to a judgement call.'''
    rule: BracketRule
    cards: list[str]
    variants: list[str]

    @property
    def not_allowed(self) -> tuple[int, ...]:
        return BRACKET_RULE_VERDICTS[self.rule][0]

    @property
    def judgement_call(self) -> tuple[int, ...]:
        return BRACKET_RULE_VERDICTS[self.rule][1]

    def stored(self) -> dict:
        '''The reason as a variant stores it, its brackets included, since the rules can change before a variant is generated again.'''
        return {
            'rule': self.rule.value,
            'not_allowed': list(self.not_allowed),
            'judgement_call': list(self.judgement_call),
            'cards': self.cards,
            'variants': self.variants,
        }


def bracket_verdicts(reasons: Iterable[tuple[Iterable[int], Iterable[int]]]) -> dict[int, BracketVerdict]:
    '''The verdict of each bracket: the worst one any reason, given as the brackets it rules out and those it leaves to a judgement call, gives it.'''
    verdicts: dict[int, BracketVerdict] = dict.fromkeys(BRACKETS, BracketVerdict.ALLOWED)
    for not_allowed, judgement_call in reasons:
        for bracket in judgement_call:
            if verdicts[bracket] == BracketVerdict.ALLOWED:
                verdicts[bracket] = BracketVerdict.JUDGEMENT_CALL
        for bracket in not_allowed:
            verdicts[bracket] = BracketVerdict.NOT_ALLOWED
    return verdicts


def lowest_open_bracket(verdicts: dict[int, BracketVerdict]) -> int | None:
    '''The lowest bracket that allows the cards or leaves them to a judgement call, none when every bracket rules them out.'''
    return next((bracket for bracket, verdict in verdicts.items() if verdict != BracketVerdict.NOT_ALLOWED), None)


@dataclass(frozen=True, order=True, slots=True)
class Piece:
    '''One copy of a card or a template a variant uses: a variant using two copies of a card holds two pieces,
    so that a variant needing both is made of its pieces only where both are.'''
    kind: str  # 'card' or 'template'
    id: int  # the card number or the template primary key
    copy: int  # 0 for the first copy, 1 for the second and so on


Pieces = frozenset[Piece]


def load_pieces(**ingredient_filter) -> dict[str, Pieces]:
    '''The pieces of the variants the filter matches.'''
    pieces = dict[str, set[Piece]]()
    for kind, model in (('card', CardInVariant), ('template', TemplateInVariant)):
        for variant_id, piece_id, quantity in model.objects.filter(**ingredient_filter).order_by().values_list('variant_id', f'{kind}_id', 'quantity'):
            pieces.setdefault(variant_id, set()).update(Piece(kind, piece_id, copy) for copy in range(quantity))
    return {variant_id: frozenset(items) for variant_id, items in pieces.items()}


def parts_of(pieces: Pieces, by_pieces: dict[Pieces, list[str]]) -> list[str]:
    '''The variants made of some of the given pieces, but not all of them.'''
    found = set[Pieces]()
    for size in range(1, len(pieces)):
        found.update(frozenset(subset) for subset in combinations(sorted(pieces), size) if frozenset(subset) in by_pieces)
    return [variant_id for subset in found for variant_id in by_pieces[subset]]


def combo_reasons(variant_id: str, reasons: list[dict]) -> list[dict]:
    '''The stored reasons a variant's own combo triggers, the only ones the variants containing it merge.'''
    return [reason for reason in reasons if variant_id in reason['variants']]


def own_reasons(variant_id: str, reasons: list[dict]) -> list[dict]:
    '''The stored reasons a variant triggers by itself: those of its cards, and those of its own combo.'''
    own = list[dict]()
    for reason in reasons:
        variants = [variant_id] if variant_id in reason['variants'] else []
        if reason['cards'] or variants:
            own.append({**reason, 'variants': variants})
    return own


def stored_parts(variant_id: str, reasons: list[dict]) -> list[tuple[str, list[dict]]]:
    '''The contained variants the stored reasons of a variant name, each with the reasons naming it.'''
    parts = dict[str, list[dict]]()
    for reason in reasons:
        for part_id in reason['variants']:
            if part_id != variant_id:
                parts.setdefault(part_id, []).append(reason)
    return list(parts.items())


def merged_bracket(own: list[dict], parts: Iterable[tuple[str, list[dict]]]) -> tuple[list[dict], int | None]:
    '''A variant's own reasons with the combo reasons of the variants it contains, one for each rule naming every
    combo that triggers it, as the bracket estimate of a deck holding its cards reads, and the lowest bracket they
    leave open. The card reasons of a contained variant add nothing, since its cards are the variant's too.'''
    by_rule = {reason['rule']: {**reason, 'variants': list(reason['variants'])} for reason in own}
    for part_id, reasons in parts:
        for reason in reasons:
            if part_id in reason['variants']:
                by_rule.setdefault(reason['rule'], {**reason, 'cards': [], 'variants': []})['variants'].append(part_id)
    reasons = [{**reason, 'variants': sorted(reason['variants'])} for _, reason in sorted(by_rule.items())]
    return reasons, lowest_open_bracket(bracket_verdicts((reason['not_allowed'], reason['judgement_call']) for reason in reasons))


def refresh_contained_reasons(variant_ids: Collection[str] | None = None, containing: bool = False) -> int:
    '''Merges into the reasons of the given variants, every variant when none are given, the combo reasons of the
    public variants made of some of their pieces, and writes their brackets. With containing, the variants made of
    their pieces and more are merged again too, for when the given variants changed on their own. A variant only
    contains variants generated by a combo it includes, since generation includes every combo its pieces hold,
    which is what narrows the lookups. Returns how many variants changed.'''
    if variant_ids is None:
        pieces = load_pieces()
        targets = set(pieces)
    else:
        targets = set(variant_ids)
        pieces = load_pieces(variant_id__in=targets)
        if containing:
            generators = VariantOfCombo.objects.filter(variant_id__in=targets).values('combo_id')
            candidates = load_pieces(variant_id__in=set(VariantIncludesCombo.objects.filter(combo_id__in=generators).order_by().values_list('variant_id', flat=True)) - targets)
            # a variant made of the pieces of another holds the first of them too, which spares comparing every pair
            by_first_piece = dict[Piece, list[Pieces]]()
            for items in pieces.values():
                by_first_piece.setdefault(min(items), []).append(items)
            targets |= {candidate for candidate, items in candidates.items() if any(part < items for piece in items for part in by_first_piece.get(piece, ()))}
            pieces |= candidates
        included = VariantIncludesCombo.objects.filter(variant_id__in=targets).values('combo_id')
        parts = set(VariantOfCombo.objects.filter(combo_id__in=included).order_by().values_list('variant_id', flat=True))
        pieces |= load_pieces(variant_id__in=parts - pieces.keys())
    rows = {pk: (status, bracket, reasons) for pk, status, bracket, reasons in Variant.objects.filter(pk__in=pieces.keys()).order_by().values_list('pk', 'status', 'bracket', 'bracket_reasons')}
    public_statuses = Variant.public_statuses()
    by_pieces = dict[Pieces, list[str]]()
    for variant_id, items in pieces.items():
        if variant_id in rows and rows[variant_id][0] in public_statuses:
            by_pieces.setdefault(items, []).append(variant_id)
    changed = dict[str, tuple[list[dict], int | None]]()
    for target in targets:
        if target not in rows or target not in pieces:
            continue
        _, bracket, reasons = rows[target]
        merged = merged_bracket(own_reasons(target, reasons), ((part, rows[part][2]) for part in parts_of(pieces[target], by_pieces)))
        if merged != (reasons, bracket):
            changed[target] = merged
    variants = list(Variant.objects.filter(pk__in=changed.keys()).order_by().only('bracket', 'bracket_reasons'))
    for variant in variants:
        variant.bracket_reasons, variant.bracket = changed[variant.pk]
    Variant.objects.bulk_update(variants, fields=['bracket', 'bracket_reasons'], skip_pre_save=True, batch_size=DEFAULT_BATCH_SIZE)
    return len(variants)


def load_commander_pool(recipes: Iterable[Variant.Recipe]) -> CommanderPool:
    '''The commanders the bracket rules of the given recipes can count: the cards able to pair, and the cards each template in the command zone stands for.'''
    recipes = list(recipes)
    return commander_pool_for([card for recipe in recipes for _, card in recipe.cards], (tiv for recipe in recipes for tiv, _ in recipe.templates))


def commander_pool_for(cards: Iterable[Card], templates_in_variants: Iterable['TemplateInVariant']) -> CommanderPool:
    '''The pool of the cards able to pair, and of the cards each of the templates in the command zone stands for.'''
    template_matches = {tiv.template_id: list[int]() for tiv in templates_in_variants if ZoneLocation.COMMAND_ZONE in tiv.zone_locations}
    for template_id, card_pk in TemplateMatch.objects.filter(template_id__in=template_matches.keys()).order_by().values_list('template_id', 'card_id'):
        template_matches[template_id].append(card_pk)
    return CommanderPool.load(cards, template_matches)


def can_be_commander(ingredient: 'CardInVariant | TemplateInVariant', piece: Card | Template, cards: Collection[Card], commander_pool: CommanderPool) -> bool:
    '''Whether the piece can be the commander of a deck holding the given cards, alone or with a partner from the pool.'''
    if isinstance(piece, Card):
        return commander_pool.can_lead([(piece, 1)], [], cards)
    return ZoneLocation.COMMAND_ZONE in ingredient.zone_locations and commander_pool.can_lead([], [(piece.pk, 1)], cards)


def is_planeswalker(card: Card) -> bool:
    return CardType.PLANESWALKER in card.card_types[0]


@dataclass(frozen=True)
class BracketEstimate:
    reasons: list[BracketReason]
    verdicts: dict[int, BracketVerdict]
    bracket: int | None


def estimate_bracket(cards: dict[Card, int], commanders: set[Card] | None, included_variants: Sequence[tuple[Variant, Variant.Recipe]], commander_pool: CommanderPool | None = None) -> BracketEstimate:
    '''The verdict of each bracket on a list of cards, out of what those cards and the combos they make are.
    A piece counts as a possible commander only if it can lead the other cards of its combo, loading the pool for that when none is given.
    A companion counts as a commander, since it starts outside the game and can be put into the hand from there.'''
    if commander_pool is None:
        commander_pool = load_commander_pool(recipe for _, recipe in included_variants)
    companions = companions_of(cards, commanders)
    if commanders is not None:
        commanders = commanders | companions
    reason_cards: dict[BracketRule, list[str]] = {}
    reason_variants: dict[BracketRule, list[str]] = {}
    for variant, recipe in included_variants:
        relevant = any(feature.status == Feature.Status.STANDALONE for _, feature in recipe.features)
        borderline_relevant = any(feature.status in (Feature.Status.STANDALONE, Feature.Status.CONTEXTUAL) for _, feature in recipe.features)
        sure_cards = 0
        commander_cards = 0
        library_cards = 0
        # the pieces that cannot start in hand or in the command zone, which only a board already built can hold
        board_pieces: list[CardInVariant | TemplateInVariant] = []
        pieces: list[tuple[CardInVariant | TemplateInVariant, Card | Template]] = [*recipe.cards, *recipe.templates]
        combo_cards = [card for _, card in recipe.cards]
        for card_in_variant, card in pieces:
            if ZoneLocation.LIBRARY in card_in_variant.zone_locations:
                library_cards += card_in_variant.quantity
                continue
            # the official guidance counts the commander as a card, which players do not widely agree on, so it is an arguable one
            is_commander = commanders is not None and card in commanders or commanders is None and card_in_variant.must_be_commander
            if not is_commander and ZoneLocation.HAND not in card_in_variant.zone_locations and ZoneLocation.COMMAND_ZONE not in card_in_variant.zone_locations:
                board_pieces.append(card_in_variant)
            if is_commander or (commanders is None or isinstance(card, Template)) and (card in companions or can_be_commander(card_in_variant, card, combo_cards, commander_pool)):
                commander_cards += card_in_variant.quantity
            else:
                sure_cards += card_in_variant.quantity
        arguable_cards = int(bool(variant.notable_prerequisites)) + int(not borderline_relevant) + commander_cards
        definitely_two_card = sure_cards + arguable_cards <= 2
        arguably_two_card = sure_cards <= 2 and sure_cards + arguable_cards <= 3
        rules: list[BracketRule] = []
        if borderline_relevant and arguably_two_card:
            if sure_cards + commander_cards > 2:
                rules.append(BracketRule.THREE_CARD_COMBO_WITH_COMMANDER)
            # two cards are enough with any number of others in the library
            elif library_cards and not (sure_cards + library_cards <= 2 and sure_cards + library_cards + arguable_cards <= 3):
                rules.append(BracketRule.THREE_CARD_COMBO_WITH_LIBRARY_CARD)
            elif relevant and definitely_two_card:
                rules.append(BracketRule.TWO_CARD_COMBO)
            else:
                rules.append(BracketRule.CONTEXTUAL_TWO_CARD_COMBO)
        if relevant and not variant.notable_prerequisites and not board_pieces:
            rules.append(BracketRule.WIN_FROM_HAND)
        elif borderline_relevant and not board_pieces:
            rules.append(BracketRule.CONTEXTUAL_WIN_FROM_HAND)
        elif borderline_relevant and len(board_pieces) == 1 and board_pieces[0].quantity == 1 and ZoneLocation.BATTLEFIELD in board_pieces[0].zone_locations:
            rules.append(BracketRule.WIN_FROM_ONE_PERMANENT)
        for rule, triggered in (
            (BracketRule.MASS_LAND_DENIAL, variant.mass_land_denial),
            (BracketRule.INFINITE_EXTRA_TURNS, variant.extra_turn),
            (BracketRule.CONTROL_ALL_OPPONENTS, any(CONTROL_ALL_OPPONENTS_PATTERN.search(feature.name) for _, feature in recipe.features)),
            (BracketRule.LOCK, any('lock' in feature.name.lower() for _, feature in recipe.features)),
            (BracketRule.SKIP_TURNS, any(SKIP_TURNS_PATTERN.search(feature.name) for _, feature in recipe.features)),
            (BracketRule.CONTROL_SOME_OPPONENTS, any(CONTROL_SOME_OPPONENTS_PATTERN.search(feature.name) for _, feature in recipe.features)),
        ):
            if triggered:
                rules.append(rule)
        for rule in rules:
            reason_variants.setdefault(rule, []).append(variant.id)

    game_changers = [card for card in cards if card.game_changer]
    fast_mana_game_changers = [card for card in game_changers if 'fastmana' in card.game_changer_categories]
    game_changer_count = sum(cards[card] for card in game_changers)
    fast_mana_game_changer_count = sum(cards[card] for card in fast_mana_game_changers)
    # a planeswalker reaches mass land denial or extra turns only through an ultimate
    extra_turn_cards = [card for card in cards if card.extra_turn and not is_planeswalker(card)]
    for rule, triggering_cards in (
        (BracketRule.BANNED_CARDS, [card for card in cards if not card.legal_commander]),
        (BracketRule.MASS_LAND_DENIAL, [card for card in cards if card.mass_land_denial and not is_planeswalker(card)]),
        (BracketRule.UNLIKELY_MASS_LAND_DENIAL, [card for card in cards if card.mass_land_denial and is_planeswalker(card)]),
        (BracketRule.TOO_MANY_GAME_CHANGERS, game_changers if game_changer_count >= 7 else []),
        (BracketRule.MANY_GAME_CHANGERS, game_changers if 4 <= game_changer_count <= 6 else []),
        (BracketRule.GAME_CHANGERS, game_changers if game_changer_count <= 3 and not fast_mana_game_changers else []),
        (BracketRule.TOO_MANY_FAST_MANA_GAME_CHANGERS, fast_mana_game_changers if fast_mana_game_changer_count >= 4 else []),
        (BracketRule.FAST_MANA_GAME_CHANGERS, fast_mana_game_changers if fast_mana_game_changer_count <= 3 else []),
        (BracketRule.EXTRA_TURN_CARDS, extra_turn_cards if sum(cards[card] for card in extra_turn_cards) >= 2 else []),
        (BracketRule.UNLIKELY_EXTRA_TURNS, [card for card in cards if card.extra_turn and is_planeswalker(card)]),
    ):
        if triggering_cards:
            reason_cards[rule] = [card.name for card in triggering_cards]

    reasons = [
        BracketReason(rule=rule, cards=reason_cards.get(rule, []), variants=reason_variants.get(rule, []))
        for rule in BracketRule
        if rule in reason_cards or rule in reason_variants
    ]
    verdicts = bracket_verdicts((reason.not_allowed, reason.judgement_call) for reason in reasons)
    return BracketEstimate(
        reasons=reasons,
        verdicts=verdicts,
        bracket=lowest_open_bracket(verdicts),
    )
