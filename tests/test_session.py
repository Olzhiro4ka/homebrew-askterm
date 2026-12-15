import random
import unittest
from unittest.mock import Mock, patch

import session


class SessionTest(unittest.TestCase):
    def test_seed(self):
        scores = [1.0, 0.4, 0.1, -0.5]
        def draw():
            rng = random.Random(123)
            return [session.sample(scores, 1, rng) for _ in range(24)]
        self.assertEqual(draw(), draw())
        self.assertGreater(len(set(draw())), 1)
        self.assertEqual(session.sample(scores, 1e-12, random.Random(1)), 0)

    @patch("session.engine.Tokenizer")
    def test_cursor(self, tokenizer):
        tok = tokenizer.return_value
        tok.context = 64
        tok.vocab = 151936
        tok.prompt.return_value = [1, 2]
        tok.piece.return_value = b"hi"
        lib = Mock()
        lib.askterm_argmax.side_effect = [3, 0, 3, 0, 3]
        chat = session.Chat(bytes(128), lib, "system", 0, None)
        self.assertEqual("".join(chat.turn("first", 8)), "hi")
        self.assertEqual(chat.position, 5)
        self.assertEqual("".join(chat.turn("second", 8)), "hi")
        self.assertEqual(chat.position, 10)
        self.assertEqual([x.args[1] for x in lib.askterm_step.call_args_list], list(range(10)))
        with self.assertRaises(ValueError):
            list(chat.turn("overflow", 60))
        partial = chat.turn("cancel", 8)
        next(partial)
        partial.close()
        self.assertEqual(chat.position, 10)
