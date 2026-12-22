from rest_framework import serializers
from spellbook.models import BracketRule, BracketVerdict


class BracketVerdictSerializer(serializers.Serializer):
    bracket = serializers.IntegerField(min_value=1, max_value=5)
    verdict = serializers.ChoiceField(choices=BracketVerdict.choices)


class BracketReasonSerializer(serializers.Serializer):
    rule = serializers.ChoiceField(choices=BracketRule.choices)
    not_allowed = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=5), help_text='Brackets this reason rules out')
    judgement_call = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=5), help_text='Brackets this reason leaves to a judgement call')
    cards = serializers.ListField(child=serializers.CharField(), help_text='Names of the cards that trigger this reason, empty when combos do')


def serialized_verdicts(verdicts: dict[int, BracketVerdict]) -> list[dict]:
    return [{'bracket': bracket, 'verdict': verdict} for bracket, verdict in verdicts.items()]
