from rest_framework import serializers
from spellbook.models import Card
from .utils import KeywordsModelSerializer


class CardSerializer(KeywordsModelSerializer):
    id = serializers.IntegerField(source='number', read_only=True)

    class Meta:
        model = Card
        fields = [
            'id',
            'name',
            'oracle_id',
            'spoiler',
            'faces',
            'type_line',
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
