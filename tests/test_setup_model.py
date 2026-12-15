import hashlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import askterm
import engine
import setup_model as setup


class Models(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = tmp / "data"
        self.enterContext(patch.object(engine, "DATA", self.data))
        self.enterContext(patch.object(setup, "DATA", self.data))
        self.enterContext(patch.object(setup, "ROOT", tmp))
        self.enterContext(patch.dict(os.environ, {"ASKTERM_MODEL": "", "ASKTERM_THREADS": "1",
                                                  "ASKTERM_PREFILL": "0"}))
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.run = self.enterContext(patch("subprocess.run"))
        self.disk = self.enterContext(patch("shutil.disk_usage"))
        self.disk.return_value.free = 1 << 40
        (tmp / "export_weights.py").touch()
        self.default = self.data / "default"

    def test_manifests(self):
        self.assertEqual(set(engine.MODEL_NAMES), set(setup.OUTPUT_BYTES))
        for family, total in [("0.6B", 1514733440), ("1.7B", 4074974309), ("4B", 8056447931)]:
            revision, files = setup.SNAPSHOTS[family]
            self.assertRegex(revision, "^[0-9a-f]{40}$")
            self.assertEqual(sum(size for size, _ in files.values()), total)
            for _, digest in files.values():
                self.assertRegex(digest, "^[0-9a-f]{64}$")

    def test_list_without_installation_and_invalid_names(self):
        self.assertEqual(askterm.main(["models"]), 0)
        for name in engine.MODEL_NAMES:
            self.assertIn(name, self.output.getvalue())
        for args in (["install"], ["install", "../bad"], ["list", "4B"], ["use", ""], ["get", "4B"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                setup.models(args)
        self.assertFalse(self.data.exists())
        self.run.assert_not_called()

    def test_resume_download_and_reuse_verified_file(self):
        path = setup.ROOT / "model.safetensors"
        path.write_bytes(b"ab")
        digest = hashlib.sha256(b"abc").hexdigest()
        self.run.side_effect = lambda *args, **kwargs: path.write_bytes(b"abc")
        for _ in range(2):
            setup.fetch(path.parent, path.name, 3, digest)
        self.run.assert_called_once()
        args = self.run.call_args.args[0]
        self.assertEqual(args[args.index("--continue-at") + 1], "-")
        self.assertIn(setup.SNAPSHOTS["0.6B"][0], args[-1])

    def test_low_space_stops_before_download(self):
        self.disk.return_value.free = 10
        with self.assertRaisesRegex(ValueError, "space"):
            setup.setup()
        self.assertIn("Download remaining", self.output.getvalue())
        self.assertIn("Free", self.output.getvalue())
        self.run.assert_not_called()
        self.assertFalse(self.default.exists())

    def test_install_verified_shards_and_select(self):
        revision, manifest = setup.SNAPSHOTS["1.7B"]
        cache = self.data / revision
        cache.mkdir(parents=True)
        (cache / "model.safetensors").write_bytes(b"unverified")
        target = self.data / "Qwen3-1.7B-q4.asmbin"

        def download(directory, file, size, digest, base):
            self.assertEqual(directory, cache)
            self.assertEqual((size, digest), manifest[file])
            self.assertTrue(base.endswith(f"Qwen3-1.7B/resolve/{revision}"))
            (directory / file).write_bytes(b"verified")

        def convert(args, check):
            self.assertTrue(check)
            self.assertFalse(target.exists())
            self.assertEqual(args[-4:], ["--quant", "q4_0", "--embed-quant", "q4_0"])
            source = Path(args[args.index("--model-dir") + 1])
            self.assertEqual({path.name for path in source.iterdir()}, set(manifest))
            args[args.index("--out") + 1].write_bytes(b"q4")

        self.run.side_effect = convert
        with patch.object(setup, "fetch", side_effect=download), patch.object(engine, "validate_model", return_value=4):
            self.assertEqual(setup.models(["install", "1.7B-q4"]), 0)
            self.assertFalse(self.default.exists())
            self.assertEqual(target.read_bytes(), b"q4")
            self.assertEqual(setup.models(["install", "1.7B-q4"]), 0)
            self.run.assert_called_once()
            self.assertEqual(setup.models(["use", "1.7B-q4"]), 0)
        self.assertEqual(engine.model_path(), target)
        self.assertEqual(self.default.read_text(), "1.7B-q4\n")
        self.assertEqual(setup.models(["list"]), 0)
        self.assertIn("* 1.7B-q4", self.output.getvalue())
        self.assertEqual([path.name for path in cache.iterdir()], ["model.safetensors"])

    def test_preserve_choice_on_missing_invalid_or_failed_write(self):
        self.data.mkdir()
        self.default.write_text("0.6B\n")
        with self.assertRaisesRegex(ValueError, "install"):
            setup.models(["use", "4B"])
        target = self.data / "Qwen3-4B.asmbin"
        target.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            setup.models(["use", "4B"])
        with patch.object(engine, "validate_model", return_value=2):
            with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
                setup.models(["use", "4B"])
            self.assertEqual(self.default.read_text(), "0.6B\n")
            with patch.dict(os.environ, {"ASKTERM_MODEL": "/tmp/override"}):
                self.assertEqual(setup.models(["use", "4B"]), 0)
                self.assertEqual(engine.model_path(), Path("/tmp/override").resolve())
                self.assertIn("overrides", self.output.getvalue())
            self.assertEqual(engine.model_path(), target)

    def test_preserve_model_and_choice_if_export_or_validation_fails(self):
        self.data.mkdir()
        self.default.write_text("1.7B\n")
        target = self.data / "Qwen3-0.6B.asmbin"
        target.write_bytes(b"original")
        revision, files = setup.SNAPSHOTS["0.6B"]
        cache = self.data / revision
        cache.mkdir()
        for file in files:
            (cache / file).write_bytes(b"fixture")

        def convert(args, check):
            self.assertNotIn("--quant", args)
            args[args.index("--out") + 1].write_bytes(b"broken")

        with patch.object(setup, "fetch"):
            self.run.side_effect = subprocess.CalledProcessError(1, "export")
            with self.assertRaises(subprocess.CalledProcessError):
                setup.setup()
            self.run.side_effect = convert
            with self.assertRaises(ValueError):
                setup.setup()
        self.assertEqual(target.read_bytes(), b"original")
        self.assertEqual(self.default.read_text(), "1.7B\n")
        self.assertTrue((cache / "model.safetensors").exists())
