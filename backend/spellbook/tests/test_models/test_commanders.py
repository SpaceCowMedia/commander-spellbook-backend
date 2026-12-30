from django.test import TestCase
from spellbook.models import Card, Template, TemplateMatch
from spellbook.models.commanders import CHOSEN_COLOR, UNKNOWN_RULEBREAKER, Commander, CommanderPool, companions_of, has_activated_ability, leads


def card(name: str, identity: str = 'C', type_line: str = 'Legendary Creature — Human', oracle_text: str = '', **kwargs) -> Card:
    return Card.objects.create(**{'name': name, 'identity': identity, 'type_line': type_line, 'oracle_text': oracle_text, 'mana_value': 3, 'legal_commander': True, **kwargs})


def spell(identity: str, type_line: str = 'Sorcery') -> Card:
    '''A card of the deck, never asked whether it can be a commander, so it needs no row.'''
    return Card(name=f'{type_line} {identity}', identity=identity, type_line=type_line, mana_value=3, legal_commander=True)


PARTNER = 'Partner (You can have two commanders if both have partner.)'
FRIENDS_FOREVER = 'Partner—Friends forever (You can have two commanders if both have this ability.)'
CHOOSE_A_BACKGROUND = 'Choose a Background (You can have a Background as a second commander.)'
DOCTORS_COMPANION = "Doctor's companion (You can have two commanders if the other is the Doctor.)"
CHOSEN_COLOR_TEXT = 'If {} is your commander, choose a color before the game begins. {} is the chosen color.'


def background(name: str, identity: str) -> Card:
    return card(name, identity=identity, type_line='Legendary Enchantment — Background')


def pool(*cards: Card, templates: dict[int, list[Card]] = {}) -> CommanderPool:
    return CommanderPool(
        commanders=[Commander.of(c) for c in cards],
        template_candidates={template_id: frozenset(Commander.of(c) for c in candidates) for template_id, candidates in templates.items()},
    )


class CommanderTests(TestCase):
    def test_partner_kinds_are_tags(self):
        self.assertEqual(Commander.of(card('A', oracle_text=f'Flying\n{PARTNER}')).pairs_as, {'partner:'})
        self.assertEqual(Commander.of(card('B', oracle_text='Partner')).pairs_with, {'partner:'})
        self.assertEqual(Commander.of(card('C', oracle_text=FRIENDS_FOREVER)).pairs_as, {'partner:friends forever'})
        self.assertEqual(Commander.of(card('D', oracle_text='Partner with E (When this creature enters, target player may put E into their hand from their library, then shuffle.)')).pairs_as, {'partner with:D|E'})
        self.assertEqual(Commander.of(card('F', oracle_text='Creatures you control have partner.')).pairs_as, frozenset())

    def test_choose_a_background_pairs_with_a_background_only(self):
        chooser = Commander.of(card('A', oracle_text=CHOOSE_A_BACKGROUND))
        first, second = (Commander.of(background(name, 'W')) for name in ('B', 'C'))
        self.assertTrue(chooser.pairs(first))
        self.assertTrue(first.pairs(chooser))
        self.assertFalse(first.pairs(second))
        self.assertFalse(chooser.pairs(Commander.of(card('D', oracle_text=CHOOSE_A_BACKGROUND))))

    def test_doctors_companion_pairs_with_a_time_lord_doctor_only(self):
        companion = Commander.of(card('A', oracle_text=DOCTORS_COMPANION))
        self.assertTrue(companion.pairs(Commander.of(card('B', type_line='Legendary Creature — Time Lord Doctor'))))
        self.assertFalse(companion.pairs(Commander.of(card('C', type_line='Legendary Creature — Time Lord Scientist', oracle_text=DOCTORS_COMPANION))))
        self.assertFalse(companion.pairs(Commander.of(card('D', type_line='Legendary Creature — Time Lord Doctor Human'))))

    def test_partner_groups_pair_only_among_themselves(self):
        partner, other_partner = (Commander.of(card(name, oracle_text=PARTNER)) for name in ('A', 'B'))
        friend, other_friend = (Commander.of(card(name, oracle_text=FRIENDS_FOREVER)) for name in ('C', 'D'))
        self.assertTrue(partner.pairs(other_partner))
        self.assertTrue(friend.pairs(other_friend))
        self.assertFalse(partner.pairs(friend))
        self.assertFalse(partner.pairs(partner))

    def test_rules(self):
        self.assertEqual(Commander.of(card('The Prismatic Piper', oracle_text=CHOSEN_COLOR_TEXT.format('The Prismatic Piper', 'The Prismatic Piper'))).rule, CHOSEN_COLOR)
        self.assertEqual(Commander.of(card('Seluma, Light of Aysen', keywords=['Rulebreaker'])).rule, 'Seluma, Light of Aysen')
        self.assertEqual(Commander.of(card('Someone New', keywords=['Rulebreaker'])).rule, UNKNOWN_RULEBREAKER)
        self.assertEqual(Commander.of(card('Someone')).rule, '')


class LeadsTests(TestCase):
    def test_a_commander_leads_its_color_identity(self):
        commander = Commander.of(card('A', identity='WU'))
        self.assertTrue(leads([commander], [spell('W'), spell('U'), spell('WU'), spell('C')]))
        self.assertFalse(leads([commander], [spell('W'), spell('B')]))

    def test_two_commanders_lead_their_colors_together(self):
        commanders = [Commander.of(card('A', identity='W')), Commander.of(card('B', identity='B'))]
        self.assertTrue(leads(commanders, [spell('WB')]))
        self.assertFalse(leads(commanders, [spell('WR')]))

    def test_a_chosen_color_covers_one_color(self):
        piper = Commander.of(card('The Prismatic Piper', oracle_text=CHOSEN_COLOR_TEXT.format('The Prismatic Piper', 'The Prismatic Piper')))
        self.assertTrue(leads([piper], [spell('G'), spell('C')]))
        self.assertFalse(leads([piper], [spell('G'), spell('R')]))
        self.assertTrue(leads([piper, Commander.of(card('B', identity='U'))], [spell('UG')]))

    def test_rulebreakers(self):
        swamp = card('Swamp', identity='B', type_line='Basic Land — Swamp')
        cases = {
            'Grizzlegom, Hurloon Hero': ('RG', [card('Watery Grave', identity='UB', type_line='Land — Island Swamp'), swamp], [spell('B')]),
            'Maular, the Next Evolution': ('G', [card('Big', identity='U', type_line='Creature — Leviathan', mana_value=8), swamp], [card('Small', identity='U', type_line='Creature — Leviathan', mana_value=6)]),
            'Seluma, Light of Aysen': ('W', [card('Angel', identity='B', type_line='Creature — Angel'), swamp], [spell('B')]),
            'The Everforger': ('C', [card('Golem', identity='R', type_line='Artifact Creature — Golem'), card('Sword', identity='R', type_line='Artifact — Equipment'), swamp], [card('Rock', identity='R', type_line='Artifact')]),
            'The Unluckiest Planeswalker': ('R', [card('Aura', identity='U', type_line='Enchantment — Aura'), swamp], [card('Enchantment', identity='U', type_line='Enchantment')]),
            'Valko Indorian': ('B', [card('Phyrexian', identity='W', type_line='Creature — Phyrexian Horror'), card('Forest', identity='G', type_line='Basic Land — Forest')], [spell('W')]),
            'Whtz, the Bibliophile': ('WU', [], [swamp]),
        }
        for name, (identity, allowed, refused) in cases.items():
            with self.subTest(rulebreaker=name):
                commander = Commander.of(card(name, identity=identity, keywords=['Rulebreaker']))
                self.assertTrue(leads([commander], allowed))
                for refused_card in refused:
                    self.assertFalse(leads([commander], [*allowed, refused_card]))

    def test_tolabow_adds_one_color_to_instants_and_sorceries(self):
        tolabow = Commander.of(card('Tolabow, Loch Rascal', identity='U', keywords=['Rulebreaker']))
        self.assertTrue(leads([tolabow], [spell('R', 'Instant'), spell('UR', 'Sorcery'), card('Mountain', identity='R', type_line='Basic Land — Mountain')]))
        self.assertFalse(leads([tolabow], [spell('R', 'Instant'), spell('B', 'Sorcery')]))
        self.assertFalse(leads([tolabow], [spell('R', 'Creature')]))

    def test_an_unknown_rulebreaker_leads_anything(self):
        self.assertTrue(leads([Commander.of(card('Someone New', identity='W', keywords=['Rulebreaker']))], [spell('B')]))


class CanLeadTests(TestCase):
    def test_a_lone_commander_without_partners_leads_its_identity(self):
        commander = card('A', identity='W')
        sut = pool(card('B', identity='B', oracle_text=PARTNER))
        self.assertTrue(sut.can_lead([(commander, 1)], (), [commander, spell('W')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [commander, spell('B')]))

    def test_a_partner_takes_a_second_commander_from_the_pool(self):
        commander = card('A', identity='G', oracle_text=PARTNER)
        sut = pool(commander, card('B', identity='R', oracle_text=PARTNER), card('C', identity='U', oracle_text=FRIENDS_FOREVER))
        self.assertTrue(sut.can_lead([(commander, 1)], (), [commander, spell('R')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [commander, spell('U')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [commander, spell('R'), spell('B')]))

    def test_partner_with_pairs_with_its_partner_only(self):
        commander = card('Pir', identity='U', oracle_text='Partner with Toothy (When this creature enters, ...)')
        toothy = card('Toothy', identity='U', oracle_text='Partner with Pir (When this creature enters, ...)')
        sut = pool(commander, toothy, card('B', identity='R', oracle_text=PARTNER))
        self.assertTrue(sut.can_lead([(commander, 1), (toothy, 1)], (), [spell('U')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [spell('R')]))

    def test_a_background_finds_a_commander_choosing_it(self):
        commander = background('A', 'W')
        sut = pool(commander, background('B', 'B'), card('C', identity='R', oracle_text=CHOOSE_A_BACKGROUND))
        self.assertTrue(sut.can_lead([(commander, 1)], (), [spell('WR')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [spell('WB')]))

    def test_faceless_one_is_a_background_choosing_a_background_with_a_chosen_color(self):
        faceless = card('Faceless One', type_line='Legendary Enchantment Creature — Background', oracle_text=f'{CHOSEN_COLOR_TEXT.format("Faceless One", "Faceless One")}\n{CHOOSE_A_BACKGROUND}')
        commander = background('A', 'W')
        sut = pool(commander, faceless)
        self.assertTrue(sut.can_lead([(commander, 1)], (), [spell('WG')]))
        self.assertFalse(sut.can_lead([(commander, 1)], (), [spell('WG'), spell('B')]))
        self.assertTrue(sut.can_lead([(faceless, 1)], (), [spell('WR')]))
        self.assertFalse(sut.can_lead([(faceless, 1)], (), [spell('UR')]))

    def test_doctors_companion_finds_a_doctor(self):
        companion = card('A', identity='W', oracle_text=DOCTORS_COMPANION)
        sut = pool(companion, card('The Doctor', identity='R', type_line='Legendary Creature — Time Lord Doctor'), card('B', identity='B', oracle_text=DOCTORS_COMPANION))
        self.assertTrue(sut.can_lead([(companion, 1)], (), [spell('WR')]))
        self.assertFalse(sut.can_lead([(companion, 1)], (), [spell('WB')]))

    def test_grist_leads_alone(self):
        grist = card('Grist, the Hunger Tide', identity='BG', type_line='Legendary Planeswalker — Grist', oracle_text="As long as Grist isn't on the battlefield, it's a 1/1 Insect creature in addition to its other types.")
        sut = pool(card('B', identity='W', oracle_text=PARTNER))
        self.assertTrue(sut.can_lead([(grist, 1)], (), [grist, spell('BG')]))
        self.assertFalse(sut.can_lead([(grist, 1)], (), [grist, spell('W')]))

    def test_commanders_that_cannot_be_a_deck_of_commanders(self):
        first, second, third = (card(name, identity='W', oracle_text=PARTNER) for name in ('A', 'B', 'C'))
        sut = pool(first, second, third)
        self.assertTrue(sut.can_lead([(first, 1), (second, 1)], (), [spell('W')]))
        self.assertFalse(sut.can_lead([(first, 1), (second, 1), (third, 1)], (), [spell('W')]))
        self.assertFalse(sut.can_lead([(first, 2)], (), [spell('W')]))
        self.assertFalse(sut.can_lead([(first, 1), (card('D', identity='W'), 1)], (), [spell('W')]))
        self.assertFalse(sut.can_lead([(card('E', identity='W', type_line='Creature — Human'), 1)], (), [spell('W')]))

    def test_a_template_stands_for_its_commanders(self):
        partner = card('B', identity='U', oracle_text=PARTNER)
        other_partner = card('C', identity='R', oracle_text=PARTNER)
        sut = pool(partner, other_partner, templates={1: [card('A', identity='W'), partner, other_partner]})
        self.assertTrue(sut.can_lead([], [(1, 1)], [spell('W')]))
        self.assertTrue(sut.can_lead([], [(1, 1)], [spell('UR')]))
        self.assertFalse(sut.can_lead([], [(1, 1)], [spell('WR')]))
        self.assertFalse(sut.can_lead([], [(2, 1)], []))
        self.assertFalse(sut.can_lead([(partner, 1)], [(2, 1)], []))
        self.assertTrue(sut.can_lead([(partner, 1)], [(1, 1)], [spell('U')]))
        self.assertFalse(sut.can_lead([(partner, 1)], [(1, 1)], [spell('W')]))

    def test_each_copy_of_a_template_is_a_commander(self):
        partner = card('B', identity='U', oracle_text=PARTNER)
        other_partner = card('C', identity='R', oracle_text=PARTNER)
        sut = pool(partner, other_partner, templates={1: [card('A', identity='W'), partner, other_partner]})
        self.assertTrue(sut.can_lead([], [(1, 2)], [spell('UR')]))
        self.assertFalse(sut.can_lead([], [(1, 2)], [spell('W')]))
        self.assertFalse(sut.can_lead([(card('D', identity='G', oracle_text=PARTNER), 1)], [(1, 2)], [spell('G')]))


class CommanderPoolLoadTests(TestCase):
    def test_load(self):
        Card.objects.create(name='A', identity='W', type_line='Legendary Creature — Human', oracle_text=PARTNER)
        Card.objects.create(name='B', identity='U', type_line='Legendary Creature — Human', oracle_text=PARTNER, legal_commander=False)
        Card.objects.create(name='C', identity='B', type_line='Creature — Human', oracle_text=PARTNER)
        Card.objects.create(name='D', identity='R', type_line='Legendary Enchantment — Background')
        Card.objects.create(name='E', identity='G', type_line='Legendary Creature — Human')
        curated_rulebreaker = Card.objects.create(name='Someone New', identity='G', type_line='Legendary Creature — Human', keywords=['Rulebreaker'])
        Card.objects.create(name='Nobody Uses Me', identity='G', type_line='Legendary Creature — Human', keywords=['Rulebreaker'])
        seluma = Card.objects.create(name='Seluma, Light of Aysen', identity='W', type_line='Legendary Creature — Angel', keywords=['Rulebreaker'])
        template = Template.objects.create(name='T')
        for name in ('A', 'C', 'E'):
            TemplateMatch.objects.create(template=template, card=Card.objects.get(name=name))
        sut = CommanderPool.load([curated_rulebreaker, seluma], {template.pk: list(TemplateMatch.objects.filter(template=template).values_list('card_id', flat=True))})
        self.assertEqual({commander.name for commander in sut.commanders}, {'A', 'D'})
        self.assertEqual({commander.name for commander in sut.template_candidates[template.pk]}, {'A', 'E'})
        self.assertEqual(sut.unknown_rulebreakers, ['Someone New'])


class CompanionsTests(TestCase):
    def test_restrictions(self):
        plains = Card(name='Plains', type_line='Basic Land — Plains', oracle_text='({T}: Add {W}.)')
        cases = {
            'Gyruda, Doom of Depths': (
                [plains, Card(name='Even', type_line='Sorcery', mana_value=2)],
                [Card(name='Odd', type_line='Sorcery', mana_value=3)],
            ),
            'Jegantha, the Wellspring': (
                [
                    plains,
                    Card(name='Hybrid', mana_cost='{2}{W/U}{W}{U}'),
                    Card(name='Split', mana_cost='{1}{R} // {1}{U}', layout='split'),
                    Card(name='Adventure', mana_cost='{2}{R} // {R}', layout='adventure'),
                ],
                [
                    Card(name='Colored', mana_cost='{1}{W}{W}'),
                    Card(name='X', mana_cost='{X}{X}{R}'),
                    Card(name='Hybrid Generic', mana_cost='{2/W}{2/W}'),
                    Card(name='Split of a Color', mana_cost='{1}{R} // {R}', layout='split'),
                ],
            ),
            'Kaheera, the Orphanguard': (
                [
                    plains,
                    Card(name='Spell', type_line='Sorcery'),
                    Card(name='Cat', type_line='Creature — Human Cat'),
                    Card(name='Changeling', type_line='Creature — Shapeshifter', keywords=['Changeling']),
                ],
                [
                    Card(name='Human', type_line='Creature — Human'),
                    Card(name='Back', type_line='Creature — Human // Creature — Cat'),
                ],
            ),
            'Keruga, the Macrosage': (
                [plains, Card(name='Three', type_line='Sorcery', mana_value=3)],
                [Card(name='Two', type_line='Sorcery', mana_value=2)],
            ),
            'Lurrus of the Dream-Den': (
                [
                    plains,
                    Card(name='Cheap Permanent', type_line='Artifact', mana_value=2),
                    Card(name='Expensive Spell', type_line='Instant', mana_value=7),
                ],
                [Card(name='Expensive Permanent', type_line='Artifact', mana_value=3)],
            ),
            'Obosh, the Preypiercer': (
                [plains, Card(name='Odd', type_line='Sorcery', mana_value=3)],
                [Card(name='Even', type_line='Sorcery', mana_value=2), Card(name='Free', type_line='Artifact', mana_value=0)],
            ),
            'Umori, the Collector': (
                [plains, Card(name='Artifact', type_line='Artifact'), Card(name='Artifact Creature', type_line='Artifact Creature — Golem')],
                [Card(name='Creature', type_line='Creature — Human')],
            ),
            'Zirda, the Dawnwaker': (
                [
                    plains,
                    Card(name='Active', type_line='Creature — Human', oracle_text='{T}: Draw a card.'),
                    Card(name='Spell', type_line='Sorcery', oracle_text='Draw a card.'),
                ],
                [Card(name='Passive', type_line='Creature — Human', oracle_text='Flying')],
            ),
        }
        for name, (allowed, refused) in cases.items():
            companion = card(name, identity='W')
            for pk, other in enumerate([*allowed, *refused], start=companion.pk + 1):
                other.pk = pk
            with self.subTest(companion=name):
                self.assertEqual(companions_of({companion: 1}, None), {companion})
                self.assertEqual(companions_of(dict.fromkeys([companion, *allowed], 1), None), {companion})
            for refused_card in refused:
                with self.subTest(companion=name, refused=refused_card.name):
                    self.assertEqual(companions_of(dict.fromkeys([companion, *allowed, refused_card], 1), None), set())

    def test_umori_accepts_any_shared_card_type(self):
        umori = card('Umori, the Collector', identity='BG')
        commander = card('Commander', identity='WUBRG')
        forest = card('Forest', identity='G', type_line='Basic Land — Forest')
        for name, type_lines, accepted in (
            ('instants', ['Instant', 'Instant // Land'], True),
            ('a half of a split card', ['Sorcery', 'Instant // Sorcery'], True),
            ('kindred cards', ['Kindred Instant — Goblin', 'Kindred Enchantment — Goblin'], True),
            ('a shared supertype', ['Legendary Artifact', 'Legendary Enchantment'], False),
            ('the back face', ['Sorcery // Land', 'Instant // Land'], False),
        ):
            with self.subTest(name):
                others = [card(f'{name} {i}', type_line=type_line, layout='split' if type_line == 'Instant // Sorcery' else 'modal_dfc') for i, type_line in enumerate(type_lines)]
                self.assertEqual(companions_of(dict.fromkeys([umori, forest, *others], 1), None), {umori} if accepted else set())
                self.assertEqual(companions_of(dict.fromkeys([umori, forest, commander, *others], 1), [commander]), set())

    def test_lutri_refuses_several_copies_of_a_nonland_card(self):
        lutri = card('Lutri, the Spellchaser', identity='UR')
        island = card('Island', identity='U', type_line='Basic Land — Island')
        petitioners = card('Persistent Petitioners', identity='U', type_line='Creature — Human Advisor')
        self.assertEqual(companions_of({lutri: 1, island: 30, petitioners: 1}, None), {lutri})
        self.assertEqual(companions_of({lutri: 1, island: 30, petitioners: 2}, None), set())

    def test_no_deck_has_yorion_as_its_companion(self):
        self.assertEqual(companions_of({card('Yorion, Sky Nomad', identity='WU'): 1}, None), set())

    def test_known_commanders_hold_the_colors_of_the_companion_and_meet_its_restriction(self):
        obosh = card('Obosh, the Preypiercer', identity='BR')
        commander = card('A', identity='UBR')
        self.assertEqual(companions_of(dict.fromkeys([obosh, commander], 1), [commander]), {obosh})
        blue_red = card('B', identity='UR')
        self.assertEqual(companions_of(dict.fromkeys([obosh, blue_red], 1), [blue_red]), set())
        partners = [card('C', identity='B', oracle_text=PARTNER), card('D', identity='R', oracle_text=PARTNER)]
        self.assertEqual(companions_of(dict.fromkeys([obosh, *partners], 1), partners), {obosh})
        even = card('E', identity='BR', mana_value=4)
        self.assertEqual(companions_of(dict.fromkeys([obosh, even], 1), [even]), set())
        self.assertEqual(companions_of({obosh: 1}, [obosh]), set())
        self.assertEqual(companions_of({obosh: 1}, []), set())

    def test_activated_abilities(self):
        for active, name, fields in (
            (True, 'a cost', {'oracle_text': 'Flying\n{2}, {T}: Draw a card.'}),
            (True, 'a loyalty ability', {'type_line': 'Planeswalker — Jace', 'oracle_text': '+1: Draw a card.'}),
            (True, 'a keyword with a reminder text', {'oracle_text': 'Crew 2 (Tap any number of creatures you control with total power 2 or more: This Vehicle becomes an artifact creature until end of turn.)'}),
            (True, 'a keyword without a reminder text', {'type_line': 'Artifact — Equipment', 'oracle_text': 'Equipped creature gets +1/+1.\nEquip {2}'}),
            (True, 'a kind of cycling', {'oracle_text': 'Trample\nBasic landcycling {2}'}),
            (True, 'a basic land type', {'type_line': 'Land — Island Swamp', 'oracle_text': 'This land enters tapped.'}),
            (True, 'a half of a split card', {'layout': 'split', 'type_line': 'Enchantment — Room // Enchantment — Room', 'oracle_text': 'Creatures you control have haste.\n\n{2}: Draw a card.'}),
            (False, 'an ability given to another object', {'oracle_text': 'Creatures you control have "{T}: Add {G}."'}),
            (False, 'an ability a reminder text explains', {'oracle_text': 'Create a Treasure token. (It\'s an artifact with "{T}, Sacrifice this token: Add one mana of any color.")'}),
            (False, 'a keyword given to other cards', {'oracle_text': 'Each land card in your hand has cycling {R}. ({R}, Discard that card: Draw a card.)'}),
            (False, 'the back face', {'layout': 'transform', 'type_line': 'Creature — Human // Land', 'oracle_text': 'Flying\n\n{T}: Add {G}.'}),
        ):
            with self.subTest(name):
                self.assertEqual(has_activated_ability(Card(**{'type_line': 'Creature — Human', **fields})), active)
