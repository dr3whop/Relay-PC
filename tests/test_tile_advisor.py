"""Fixed tile readings only. No browser, model, or native input."""
from unittest import TestCase

from tile_advisor import choose, forecast, legal


class TileAdvisorTests(TestCase):
    def test_combine_only_once_and_count_all_rows(self):
        board = (2,2,4,4, 8,0,8,16, 2,2,2,2, 0,4,4,4)
        self.assertEqual(forecast(board,"left"),
                         ((4,8,0,0, 16,16,0,0, 4,4,0,0, 8,4,0,0),44))
        self.assertEqual(forecast(board,"right"),
                         ((0,0,4,8, 0,0,16,16, 0,0,4,4, 0,0,4,8),44))

    def test_columns_merge_from_the_leading_edge(self):
        board = (2,8,0,4, 0,8,4,2, 2,8,4,0, 2,8,4,2)
        self.assertEqual(forecast(board,"up"),
                         ((4,16,8,4, 2,16,4,4, 0,0,0,0, 0,0,0,0),48))
        self.assertEqual(forecast(board,"down"),
                         ((0,0,0,0, 0,0,0,0, 2,16,4,4, 4,16,8,4),48))

    def test_corner_arrows_exclude_unchanged_boards_and_do_not_mutate(self):
        board = [4,2]+[0]*14
        original = tuple(board)
        self.assertEqual(set(legal(board)), {"right","down"})
        self.assertEqual(forecast(board,"up"), (original,0))
        move, reason = choose(board)
        self.assertIn(move,legal(board))
        self.assertIn("13 empty squares", reason)
        self.assertEqual(tuple(board),original)

    def test_early_merge_makes_space(self):
        board = (2,2)+(0,)*14
        move, reason = choose(board)
        self.assertIn(move, ("left","right"))
        self.assertIn("4 points",reason)
        self.assertIn("14 empty squares",reason)

    def test_full_board_can_still_have_a_play(self):
        board = (2,4,8,16, 4,8,16,32, 8,16,32,64, 16,32,64,64)
        self.assertTrue(legal(board))
        move, _ = choose(board)
        self.assertIn(move,legal(board))
        self.assertEqual(forecast(board,move)[1],128)

    def test_no_merge_and_no_space_is_terminal(self):
        board = (2,4,2,4, 4,2,4,2)*2
        self.assertEqual(legal(board), ())
        self.assertIsNone(choose(board)[0])
        for arrow in ("up","down","left","right"):
            self.assertEqual(forecast(board,arrow), (board,0))

    def test_near_capacity_preserves_options_for_both_possible_new_tiles(self):
        board = (32,8,16,2, 16,32,4,64, 64,0,8,16, 4,16,2,8)
        move, reason = choose(board)
        self.assertEqual(move,"up")
        self.assertIn("either new tile",reason)
        for direction in legal(board):
            after, _ = forecast(board,direction)
            gap = after.index(0)
            safe = all(legal(after[:gap]+(tile,)+after[gap+1:]) for tile in (2,4))
            self.assertEqual(safe,direction==move)

    def test_prioritizes_available_goal_and_keeps_large_values_exact(self):
        board = (1024,1024,256,128, 16,32,64,64, 8,4,2,4, 2,8,2,8)
        move, reason = choose(board)
        self.assertIn(move, ("left","right"))
        self.assertIn("2048", reason)
        self.assertIn(2048,forecast(board,move)[0])
        self.assertEqual(forecast((2048,2048)+(0,)*14,"left"), ((4096,)+(0,)*15,4096))

    def test_reject_bad_observations_and_non_arrow_inputs(self):
        for board in ((0,)*15,(0,)*17,(False,)*16,(1,)*16,(-2,)*16,(3,)*16,(2.0,)*16):
            with self.subTest(board=board):
                with self.assertRaises(ValueError):
                    choose(board)
        for key in ("enter","space","tab",""):
            with self.assertRaises(ValueError):
                forecast((2,)*16,key)
