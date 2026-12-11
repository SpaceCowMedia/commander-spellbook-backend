from django.db import migrations, connection


class Migration(migrations.Migration):

    dependencies = [
        ('spellbook', '0086_total_orderings'),
    ]

    # update_variants rewrites about four in five variants every run, a page of rows at a time in one
    # transaction, so a page stays HOT only while it has room for a new version of most of its rows
    operations = [
        migrations.RunSQL(
            'ALTER TABLE spellbook_variant SET (fillfactor = 55)',
            reverse_sql='ALTER TABLE spellbook_variant RESET (fillfactor)',
        ),
    ] if connection.vendor == 'postgresql' else []
