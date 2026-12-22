from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field
from spellbook.models import Variant, BracketRule, BracketVerdict, bracket_verdicts


class BracketVerdictSerializer(serializers.Serializer):
    bracket = serializers.IntegerField(min_value=1, max_value=5)
    verdict = serializers.ChoiceField(choices=BracketVerdict.choices)


class BracketReasonSerializer(serializers.Serializer):
    rule = serializers.ChoiceField(choices=BracketRule.choices)
    not_allowed = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=5), help_text='Brackets this reason rules out')
    judgement_call = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=5), help_text='Brackets this reason leaves to a judgement call')
    cards = serializers.ListField(child=serializers.CharField(), help_text='Names of the cards that trigger this reason, empty when variants do')
    variants = serializers.ListField(child=serializers.CharField(), help_text='Ids of the variants whose combos trigger this reason, empty when cards do')


def serialized_verdicts(verdicts: dict[int, BracketVerdict]) -> list[dict]:
    return [{'bracket': bracket, 'verdict': verdict} for bracket, verdict in verdicts.items()]


class VariantBracketSerializer(serializers.ModelSerializer):
    bracket_verdicts = serializers.SerializerMethodField()
    bracket_reasons = BracketReasonSerializer(many=True, read_only=True)

    @extend_schema_field(BracketVerdictSerializer(many=True))
    def get_bracket_verdicts(self, obj: Variant):
        return serialized_verdicts(bracket_verdicts((reason['not_allowed'], reason['judgement_call']) for reason in obj.bracket_reasons))

    class Meta:
        model = Variant
        fields = [
            'bracket_verdicts',
            'bracket_reasons',
        ]
