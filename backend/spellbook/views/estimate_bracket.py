from rest_framework import parsers, serializers
from rest_framework.response import Response
from rest_framework.request import Request
from drf_spectacular.utils import extend_schema, extend_schema_field
from api_docs import ESTIMATE_BRACKET_DESCRIPTION
from spellbook.models import BracketEstimate, Card, Variant, estimate_bracket
from spellbook.serializers import BracketReasonSerializer, BracketVerdictSerializer, serialized_verdicts
from website.views import PlainTextDeckListParser
from .utils import DecklistAPIView, find_variants


class EstimateBracketResultSerializer(serializers.Serializer):
    bracket = serializers.IntegerField(allow_null=True, help_text='Lowest bracket that allows the deck or leaves it to a judgement call, none when no bracket does')
    verdicts = serializers.SerializerMethodField()
    reasons = serializers.ListField(child=BracketReasonSerializer())

    @extend_schema_field(BracketVerdictSerializer(many=True))
    def get_verdicts(self, obj: BracketEstimate):
        return serialized_verdicts(obj.verdicts)


class EstimateBracketView(DecklistAPIView):
    __doc__ = ESTIMATE_BRACKET_DESCRIPTION
    permission_classes: list = []
    parser_classes = [PlainTextDeckListParser, parsers.JSONParser]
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

    @extend_schema(request=DecklistAPIView.request, responses=response)
    def get(self, request: Request) -> Response:
        deck = self.parse(request)
        cards: dict[Card, int] = dict(deck.cards.items())
        commanders: set[Card] = set(deck.commanders.distinct_elements())
        variant_id_list = find_variants(deck, missing=0)
        variants_query = Variant.recipes_prefetched \
            .filter(status__in=Variant.public_statuses()) \
            .filter(pk__in=variant_id_list)
        # a combo that needs another commander is only included by changing commanders
        included_variants = [
            (v, recipe)
            for v, recipe in ((v, v.get_recipe()) for v in variants_query)
            if all(card in commanders for card_in_variant, card in recipe.cards if card_in_variant.must_be_commander)
        ]

        result = estimate_bracket(
            cards=cards,
            commanders=commanders,
            included_variants=included_variants,
        )
        serializer = self.response(result)
        return Response(serializer.data)

    @extend_schema(request=DecklistAPIView.request, responses=response)
    def post(self, request: Request) -> Response:
        return self.get(request)
