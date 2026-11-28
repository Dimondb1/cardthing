"""Duplicate pages Google's Search Console showed splitting searches between them (the owner, 28 Nov 2026: "Use our
in built Claude checks better to ensure we have less duplicates"). Each pair was told apart by a rule that misread
it, or never offered to Claude at all:

- the Dragon Ball B32 box, "Ultra Bout 5" and "Ultra Bout Series Set 05": "5" and "05" were two numbers, so the
  pair was Different and not even Claude's sure same could merge it;
- One Piece's EB-05 pack, "EB05 Heroines Edition Vol.2" and "Extra Booster Pack EB-05": the volume only one name
  says was a number the other lacked;
- "Scene Box Hero's United" and "Scene Box Heroes Unite": no key in common, so never offered;
- and a pair Claude had already called the same, held back by the old rule, waited for ever."""

from unittest import mock

from django.test import SimpleTestCase

from . import checks, judge
from .management.commands.merge_duplicates import DIFFERENT, POSSIBLE, certainty, stem_key, why_not_merge
from .matching import identity_numbers, key_text, numbers_differ, same_product
from .models import CheckAnswer, ClaudeAsk, Product
from .testing import make_game, make_set
from .tests_judge import reply
from .tests_pairs import PairBase

B32 = ("CG Masters Ultra Bout 5 Booster Box DBS-B32", "CG Masters: Ultra Bout Series Set 05 Chromatic Ascension [B32] Booster Box")
EB05 = ("EB05 Heroines Edition Vol.2 Booster Pack", "One Piece Card Game Extra Booster Pack EB-05")
HEROES = ("Marvel Super Heroes Scene Box Hero's United", "Marvel Super Heroes Scene Box Heroes Unite")


class NumberTests(SimpleTestCase):
    def test_a_leading_zero_is_the_same_number(self):
        self.assertEqual(identity_numbers("Ultra Bout Series Set 05", "dragon-ball-super"), frozenset({"5"}))
        self.assertEqual(identity_numbers("Gem Pack Vol 04 Booster Box", "pokemon"),
                         identity_numbers("Gem Pack Vol 4 Booster Box", "pokemon"))
        self.assertIn(" 5 ", key_text("Ultra Bout Series Set 05 Booster Box", "dragon-ball-super"))
        self.assertFalse(numbers_differ(*B32, "dragon-ball-super"))
        self.assertTrue(same_product(*B32, "dragon-ball-super"))
        # Numbers that differ still differ, and a code keeps its own zero.
        self.assertTrue(numbers_differ("Gem Pack Vol 4 Booster Box", "Gem Pack Vol 6 Booster Box", "pokemon"))
        self.assertIn("eb5", key_text("Extra Booster Pack EB-05", "one-piece"))

    def test_a_volume_only_one_name_says_is_no_difference_under_one_set_code(self):
        self.assertFalse(numbers_differ(*EB05, "one-piece"))
        self.assertFalse(numbers_differ(*reversed(EB05), "one-piece"))
        # Without the shared code, or with two volumes, or a count that is not a volume, the numbers still differ.
        self.assertTrue(numbers_differ("Heroines Edition Vol.2 Booster Pack", "Extra Booster Pack", "one-piece"))
        self.assertTrue(numbers_differ("EB05 Vol.2 Booster Pack", "EB05 Vol.3 Booster Pack", "one-piece"))
        self.assertTrue(numbers_differ("OP09 Booster Pack 2 Pack Bundle", "OP09 Booster Pack", "one-piece"))

    def test_a_trademark_sign_is_no_part_of_a_name(self):
        from .management.commands.merge_duplicates import merge_key
        from .search import normalise

        self.assertEqual(normalise("The Hobbit™ Play Booster Box"), "the hobbit play booster box")
        self.assertEqual(normalise("Pokémon® Trading Card Game"), "pokemon trading card game")
        self.assertEqual(merge_key("The Hobbit™ Play Booster Box", "magic-the-gathering"),
                         merge_key("The Hobbit Play Booster Box", "magic-the-gathering"))
        self.assertEqual(merge_key("Tales of Middle-earth™ Special Edition Collector Booster Box", "magic-the-gathering"),
                         merge_key("Tales of Middle-earth Special Edition Collector Booster Box", "magic-the-gathering"))

    def test_slips_and_plurals_share_a_stem_key_and_other_sets_do_not(self):
        self.assertEqual(stem_key(HEROES[0], "magic-the-gathering", "collection_box"),
                         stem_key(HEROES[1], "magic-the-gathering", "collection_box"))
        for first, second in (("Paldea Evolved Booster Box", "Paldean Fates Booster Box"),
                              ("Gem Pack Vol 4 Booster Box", "Gem Pack Vol 6 Booster Box")):
            self.assertNotEqual(stem_key(first, "pokemon", "booster_box"), stem_key(second, "pokemon", "booster_box"))
        # Another type of product, a one-word name, or no type: no key.
        self.assertNotEqual(stem_key(HEROES[0], "magic-the-gathering", "collection_box"),
                            stem_key(HEROES[1], "magic-the-gathering", "booster_box"))
        self.assertEqual(stem_key("Dynasty Booster Box", "pokemon", ""), "")


class PairTests(PairBase):
    def game_pair(self, game_name, slug, names, product_type):
        game = make_game(name=game_name, slug=slug)
        product_set = make_set(game, name="A Set", slug=f"{slug}-set", code="")
        first, second = (Product.objects.create(game=game, product_set=product_set, name=name, product_type=product_type,
                                                slug=f"{slug}-{n}") for n, name in enumerate(names))
        self.shop(50, product=first, title=first.name)
        self.shop(52, product=second, title=second.name)
        return first, second

    def test_each_search_console_pair_is_offered_and_no_rule_calls_it_different(self):
        for game_name, slug, names, kind in (("Dragon Ball Super Card Game", "dragon-ball-super", B32, "booster_box"),
                                             ("One Piece Card Game", "one-piece", EB05, "booster_pack"),
                                             ("Magic: The Gathering", "magic-the-gathering", HEROES, "collection_box")):
            first, second = self.game_pair(game_name, slug, names, kind)
            with self.subTest(names=names):
                self.assertIn(frozenset((first.pk, second.pk)), self.pairs())
                self.assertEqual(why_not_merge(first, second), "")
                # Their words differ, so it is Claude's or the owner's to say: never the hourly merge's.
                self.assertEqual(certainty(first, second), POSSIBLE)

    def test_claudes_sure_same_merges_the_b32_pair(self):
        first, second = self.game_pair("Dragon Ball Super Card Game", "dragon-ball-super", B32, "booster_box")
        self.switch_on()
        self.ask(lambda key, params: reply(key, "same", confidence="high"))
        self.assertEqual([a.kind for a in self.answers()], [CheckAnswer.Kind.MERGE])
        self.assertEqual(Product.objects.filter(pk__in=[first.pk, second.pk], is_active=True).count(), 1)

    def test_a_same_the_old_rule_held_back_is_merged_once_the_rule_is_mended_at_no_cost(self):
        first, second = self.game_pair("Dragon Ball Super Card Game", "dragon-ball-super", B32, "booster_box")
        self.switch_on()
        # As it was: Claude sure they are the same, the rule calling them Different, so the pair was held.
        with mock.patch("catalogue.management.commands.merge_duplicates.why_not_merge",
                        lambda keep, other, apart=frozenset(): "their numbers differ"):
            self.ask(lambda key, params: reply(key, "same", confidence="high"))
        self.assertEqual([a.kind for a in self.answers()], [CheckAnswer.Kind.HELD])
        asked = ClaudeAsk.objects.count()
        # The next run lifts the hold and merges on the answer Claude already gave: nothing more is sent.
        self.assertEqual(judge.lift_holds(), 1)
        judge.act_on_earlier()
        self.assertEqual(ClaudeAsk.objects.count(), asked)
        self.assertEqual(Product.objects.filter(pk__in=[first.pk, second.pk], is_active=True).count(), 1)
        self.assertEqual(sorted(a.kind for a in self.answers()), [CheckAnswer.Kind.MERGE])

    def test_a_hold_the_rules_still_stand_behind_is_not_lifted(self):
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        eldraine = make_set(magic, name="Throne of Eldraine", slug="throne-of-eldraine", code="ELD")
        set_box = Product.objects.create(game=magic, product_set=eldraine, name="Throne of Eldraine Set Booster Box",
                                         product_type="booster_box", slug="eld-set")
        draft = Product.objects.create(game=magic, product_set=eldraine, name="Throne of Eldraine Booster Box",
                                       product_type="booster_box", slug="eld-draft")
        self.shop(110, product=set_box, title=set_box.name)
        self.shop(100, product=draft, title=draft.name)
        self.assertEqual(certainty(draft, set_box), DIFFERENT)
        self.switch_on()
        self.ask(lambda key, params: reply(key, "same", confidence="high"))
        self.assertEqual([a.kind for a in self.answers()], [CheckAnswer.Kind.HELD])
        self.assertEqual(judge.lift_holds(), 0)
        self.assertEqual(checks.held_apart(), {frozenset((set_box.pk, draft.pk))})
