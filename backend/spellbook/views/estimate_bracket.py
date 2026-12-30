from djangorestframework_camel_case.render import CamelCaseJSONRenderer
from rest_framework import parsers, serializers
from rest_framework.response import Response
from rest_framework.request import Request
from drf_spectacular.utils import extend_schema, extend_schema_field, OpenApiParameter
from api_docs import ESTIMATE_BRACKET_DESCRIPTION
from spellbook.models import BracketEstimate, Card, Variant, estimate_bracket
from spellbook.serializers import BracketReasonSerializer, BracketVerdictSerializer, serialized_verdicts
from website.views import PlainTextDeckListParser
from .filters import AbstractBooleanFilter
from .utils import DecklistAPIView, FilterFormBrowsableAPIRenderer, find_variants


class EstimateBracketResultSerializer(serializers.Serializer):
    bracket = serializers.IntegerField(allow_null=True, help_text='Lowest bracket that allows the deck or leaves it to a judgement call, none when no bracket does')
    verdicts = serializers.SerializerMethodField()
    reasons = serializers.ListField(child=BracketReasonSerializer())

    @extend_schema_field(BracketVerdictSerializer(many=True))
    def get_verdicts(self, obj: BracketEstimate):
        return serialized_verdicts(obj.verdicts)


class UnknownCommandersFilter(AbstractBooleanFilter):
    query_param = 'unknown_commanders'
    title = 'Unknown commanders'
    description = 'When true, an empty commander list is treated as unknown commanders instead of no commanders.'
    enabled_label = 'Treat missing commanders as unknown'
    disabled_label = 'Treat missing commanders as absent'


class EstimateBracketView(DecklistAPIView):
    __doc__ = ESTIMATE_BRACKET_DESCRIPTION
    permission_classes: list = []
    parser_classes = [PlainTextDeckListParser, parsers.JSONParser]
    renderer_classes = [CamelCaseJSONRenderer, FilterFormBrowsableAPIRenderer]
    filter_backends = [UnknownCommandersFilter]
    response = EstimateBracketResultSerializer
    deck_card_fields = (
        *DecklistAPIView.deck_card_fields,
        'extra_turn',
        'game_changer',
        'game_changer_categories',
        'keywords',
        'layout',
        'legal_commander',
        'mana_cost',
        'mana_value',
        'mass_land_denial',
        'oracle_text',
        'type_line',
    )
    parameters = [
        OpenApiParameter(
            name=UnknownCommandersFilter.query_param,
            type=bool,
            required=False,
            description=UnknownCommandersFilter.description,
        ),
    ]

    @extend_schema(request=DecklistAPIView.request, parameters=parameters, responses=response)
    def get(self, request: Request) -> Response:
        deck = self.parse(request)
        unknown_commanders = UnknownCommandersFilter().is_enabled(request)
        cards: dict[Card, int] = dict(deck.cards.items())
        commanders: set[Card] | None = set(deck.commanders.distinct_elements())
        if unknown_commanders and not commanders:
            commanders = None
        variant_id_list = find_variants(deck, missing=0)
        variants_query = Variant.recipes_prefetched \
            .filter(status__in=Variant.public_statuses()) \
            .filter(pk__in=variant_id_list)
        included_variants = [(v, v.get_recipe()) for v in variants_query]
        if commanders is not None:
            # a combo that needs another commander is only included by changing commanders
            included_variants = [
                (v, recipe)
                for v, recipe in included_variants
                if all(card in commanders for card_in_variant, card in recipe.cards if card_in_variant.must_be_commander)
            ]

        result = estimate_bracket(
            cards=cards,
            commanders=commanders,
            included_variants=included_variants,
        )
        serializer = self.response(result)
        return Response(serializer.data)

    @extend_schema(request=DecklistAPIView.request, parameters=parameters, responses=response)
    def post(self, request: Request) -> Response:
        return self.get(request)
