import contextlib
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import askterm
import doctor
import engine
import session
from scripts.check_upgrade import wait_for_server


class Runtime(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine, "DATA", self.root))
        self.enterContext(patch.object(engine, "ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def test_header_versions_and_masks(self):
        header = bytearray(128)
        header[:4] = b"ASML"
        struct.pack_into("<Q", header, 104, len(header))
        for version, flags, mask, valid in (
            (1, 3, 0, True), (2, 7, 0, True), (3, 7, 0, False),
            (4, 31, 127, True), (4, 15, 0, True), (4, 15, 8, True),
            (4, 31, 1, False), (4, 31, 16, False), (4, 63, 0, False),
            (4, 27, 0, False), (4, 30, 0, False), (4, 7, 0, False),
        ):
            with self.subTest(version=version, flags=flags, mask=mask):
                for offset, value in ((4, version), (60, flags), (120, mask)):
                    struct.pack_into("<I", header, offset, value)
                if valid:
                    self.assertEqual(engine.model_version(header), version)
                else:
                    with self.assertRaises(ValueError):
                        engine.model_version(header)
        with self.assertRaises(ValueError):
            engine.model_version(header[:64])

    def test_runtime_isolation(self):
        self.assertEqual(engine.runtime(2, 31), ("", 2))
        self.assertEqual(engine.runtime(2, 32), ("-prefill", 2))
        self.assertEqual(engine.runtime(2), ("-prefill", 2))
        with patch.dict(os.environ, ASKTERM_PREFILL="1", ASKTERM_THREADS="4"):
            self.assertEqual(engine.runtime(2, 1), ("-prefill", 4))
            self.assertEqual(engine.runtime(4), ("-q4", 1))
        with patch.dict(os.environ, ASKTERM_ENGINE="/old/asm-llm"):
            self.assertEqual(engine.runtime(2), ("", 1))
        for key in ("ASKTERM_PREFILL", "ASKTERM_THREADS"):
            with patch.dict(os.environ, {key: "32"}), self.assertRaises(ValueError):
                engine.runtime(2)

    def test_server_banner_timeout_and_eof(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb") as stream, os.fdopen(write, "wb", buffering=0) as writer:
            writer.write(b"Serving ")
            with self.assertRaises(TimeoutError):
                wait_for_server(stream, 4567, timeout=0.05)
            writer.write(b"http://127.0.0.1:4567/v1\n")
            wait_for_server(stream, 4567)
            writer.close()
            with self.assertRaises(RuntimeError):
                wait_for_server(stream, 4567)

    def test_interactive_uses_the_selected_q4_model(self):
        (self.root / "default").write_text("0.6B-q4\n")
        model = self.root / "Qwen3-0.6B-q4.asmbin"
        header = bytearray(128)
        struct.pack_into("<4sI", header, 0, b"ASML", 4)
        struct.pack_into("<I", header, 60, 15)
        struct.pack_into("<Q", header, 104, len(header))
        model.write_bytes(header)
        with (patch("session.library") as library, patch("session.Chat") as chat,
              patch("builtins.input", return_value="/exit"), contextlib.redirect_stdout(io.StringIO())):
            library.return_value.askterm_open.return_value = 0
            chat.return_value.limit = 512
            session.interactive("system", 16, 0, None, str)
        library.assert_called_once_with("-q4")
        library.return_value.askterm_threads.assert_not_called()
        library.return_value.askterm_open.assert_called_once_with(os.fsencode(model), 512)
        library.return_value.askterm_close.assert_called_once()
        self.assertFalse(chat.call_args.kwargs["prefill"])

    @patch("session.engine.Tokenizer")
    def test_batch_positions_and_reset(self, tokenizer):
        tok = tokenizer.return_value
        tok.vocab = 151936
        tok.context = 64
        tok.prompt.return_value = [1, 2, 3, 4, 5]
        lib = Mock()
        lib.askterm_argmax.return_value = 0
        chat = session.Chat(bytes(128), lib, "sys", 0, None, prefill=True)
        for word in ("first", "second"):
            list(chat.turn(word, 2))
        chat.position = 0
        list(chat.turn("first", 2))
        batches = [(list(ids), pos, predict, width)
                   for (ids, pos, predict, width), _ in lib.askterm_batch.call_args_list]
        self.assertEqual(batches, [(tokens, start + offset, flag, len(tokens))
                                   for start in (0, 7, 0)
                                   for tokens, offset, flag in (([1, 2, 3, 4], 0, 0), ([5], 4, 1))])
        self.assertEqual([x.args[1] for x in lib.askterm_step.call_args_list], [5, 6, 12, 13, 5, 6])
        self.assertEqual(chat.position, 7)
        for text in ("", "a\0b", "я" * 300):
            chat.encode(text)
            tok.encode.assert_called_with(text)
        lib.askterm_encode.assert_not_called()

    def fake_engine(self, source):
        engine.model_path().write_bytes(b"fixture")
        exe = self.root / "asm-llm"
        exe.write_text(f"#!{sys.executable}\n" + source)
        exe.chmod(0o700)
        tok = self.enterContext(patch("engine.Tokenizer")).return_value
        tok.version = 2
        tok.prompt.return_value = [1]
        tok.piece.side_effect = lambda token: bytes([token])

    def test_utf8_token_stream(self):
        self.fake_engine("import sys\nprint('GEN_TOKENS:208,175', file=sys.stderr)\n")
        stats = {}
        self.assertEqual("".join(engine.generate([], 3, stats=stats)), "Я")
        self.assertEqual(stats["finish_reason"], "stop")
        with self.assertRaisesRegex(ValueError, "token limit"):
            list(engine.generate([], 2, require_eos=True))

    def test_close_before_first_token(self):
        self.fake_engine("import time\ntime.sleep(3)\n")
        with patch("engine.subprocess.Popen", wraps=subprocess.Popen) as start:
            with self.assertRaises(ConnectionAbortedError):
                list(engine.generate([], cancelled=Mock(side_effect=[False, True])))
            start.assert_called_once()

    @patch("platform.system", return_value="Darwin")
    @patch("platform.machine", return_value="arm64")
    @patch("session.library")
    @patch("subprocess.run")
    def test_doctor_checks_installation(self, run, library, machine, system):
        run.return_value = subprocess.CompletedProcess([], 2, b"", b"--print-tokens --tokens --raw")
        (self.root / "engine-version").write_text(engine.REVISION)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(doctor.diagnose(), 0)
            engine.model_path().write_bytes(b"broken")
            self.assertEqual(doctor.diagnose(), 1)
            library.side_effect = OSError("missing")
            (self.root / "engine-version").write_text("old")
            self.assertEqual(doctor.diagnose(), 1)
        for msg in ("Engine ok", "Model missing", "Model failed", "Chat failed", "Engine failed"):
            self.assertIn(msg, out.getvalue())

    def test_offline_dispatch(self):
        with patch("engine.generate") as generate, patch("git_context.context", return_value=0) as context:
            self.assertEqual(askterm.main(["что у меня изменилось?", "--json"]), 0)
            context.assert_called_once_with(True)
            self.assertEqual(askterm.plan(["Покажи последние пять коммитов"]), ["git", "log", "--oneline", "-5"])
            with patch("git_context.staged_prompt", side_effect=ValueError("No staged changes")):
                with self.assertRaises(ValueError):
                    askterm.main(["suggest-commit"])
            with self.assertRaises(ValueError):
                askterm.main(["--run", "context"])
            generate.assert_not_called()
