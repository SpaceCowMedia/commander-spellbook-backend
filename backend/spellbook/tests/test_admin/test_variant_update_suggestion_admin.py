from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.urls import reverse
from spellbook.models import VariantUpdateSuggestion
from ..testing import SpellbookTestCaseWithSeeding


class VariantUpdateSuggestionAdminTests(SpellbookTestCaseWithSeeding):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.duplicates = [
            VariantUpdateSuggestion.objects.create(kind=VariantUpdateSuggestion.Kind.OTHER, issue='Same issue', suggested_by=self.user).pk
            for _ in range(3)
        ]
        self.other = VariantUpdateSuggestion.objects.create(kind=VariantUpdateSuggestion.Kind.OTHER, issue='Different problem').pk

    def run_action(self, action: str, selected: list[int], query: dict[str, str], select_across: bool = False):
        return self.client.post(
            reverse('admin:spellbook_variantupdatesuggestion_changelist'),
            data={'action': action, ACTION_CHECKBOX_NAME: selected, 'select_across': '1' if select_across else '0'},
            query_params=query,
        )

    def with_status(self, status: VariantUpdateSuggestion.Status) -> set[int]:
        return set(VariantUpdateSuggestion.objects.filter(status=status).values_list('pk', flat=True))

    def test_status_actions_while_searching(self):
        queries = [{}, {'q': 'Same'}, {'q': 'Same issue'}, {'q': 'Same + issue'}, {'q': 'Same | issue'}, {'q': 'user'}, {'q': 'Same', 'o': '2'}]
        actions = [('set_accepted', VariantUpdateSuggestion.Status.ACCEPTED), ('set_rejected', VariantUpdateSuggestion.Status.REJECTED)]
        for query in queries:
            for action, status in actions:
                with self.subTest(query=query, action=action):
                    VariantUpdateSuggestion.objects.update(status=VariantUpdateSuggestion.Status.NEW)
                    response = self.run_action(action, self.duplicates[:1], query)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(self.with_status(status), set(self.duplicates[:1]))

    def test_status_action_across_search_results(self):
        response = self.run_action('set_accepted', self.duplicates[:1], {'q': 'Same'}, select_across=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.with_status(VariantUpdateSuggestion.Status.ACCEPTED), set(self.duplicates))
        self.assertEqual(self.with_status(VariantUpdateSuggestion.Status.NEW), {self.other})
