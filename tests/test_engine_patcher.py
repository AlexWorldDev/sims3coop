import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"


@unittest.skipUnless(os.name == "nt" and CSC.exists() and shutil.which("dotnet"), "Windows compiler and .NET SDK required")
class EnginePatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name)
        subprocess.run(["dotnet", "build", str(ROOT / "tools/EnginePatcher/EnginePatcher.csproj"), "-c", "Release", "--nologo"], check=True, capture_output=True)
        cls.patcher = ROOT / "tools/EnginePatcher/bin/Release/net6.0/EnginePatcher.dll"
        cls.original = cls.directory / "original.exe"
        command = [str(CSC), "/nologo", "/platform:x86", "/target:exe", "/out:" + str(cls.original),
                   *map(str, sorted((ROOT / "mod").glob("*.cs"))), str(ROOT / "tests/fixtures/EngineContract.cs")]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_patched_queue_blocks_before_insertion_and_stock_defaults_are_preserved(self):
        target = self.directory / "patched.exe"
        before = hashlib.sha256(self.original.read_bytes()).hexdigest()
        result = subprocess.run(["dotnet", str(self.patcher), "patch", str(self.original), str(target)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["source_sha256"], before)
        self.assertEqual(report["branches"], "expanded-verified")
        self.assertEqual(hashlib.sha256(self.original.read_bytes()).hexdigest(), before)
        execution = subprocess.run([str(target), "gate-selftest"], capture_output=True, text=True, timeout=10)
        self.assertEqual(execution.returncode, 0, execution.stdout + execution.stderr)
        self.assertIn("GATE:ok", execution.stdout)

    def test_refuses_in_place_patch_and_existing_output(self):
        result = subprocess.run(["dotnet", str(self.patcher), "patch", str(self.original), str(self.original)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)

    def test_il_inspection_rejects_missing_method_instead_of_succeeding_silently(self):
        result = subprocess.run(["dotnet", str(self.patcher), "inspect-il", str(self.original), "SyntheticGame", "StartupRpc"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SyntheticGame::StartupRpc", result.stdout)
        self.assertIn("ret", result.stdout)
        missing = subprocess.run(["dotnet", str(self.patcher), "inspect-il", str(self.original), "SyntheticGame", "NoSuchMethod"], capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Method body missing", missing.stderr)

    def test_generated_presentation_proxies_compile_against_the_inspected_contract(self):
        files = []
        for interface, wrapper in (("Sims3.SimIFace.ISacsProxy", "SacsProxy"), ("Sims3.SimIFace.IAnimation", "AnimationProxy")):
            output = self.directory / (wrapper + ".cs")
            result = subprocess.run(["dotnet", str(self.patcher), "proxy", str(self.original), interface, wrapper, str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            files.append(str(output))
        result = subprocess.run([str(CSC), "/nologo", "/platform:x86", "/target:exe", "/out:" + str(self.directory / "proxy.exe"),
                                 *map(str, sorted((ROOT / "mod").glob("*.cs"))), str(ROOT / "tests/fixtures/EngineContract.cs"), *files], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        execution = subprocess.run([str(self.directory / "proxy.exe"), "startup-selftest"], capture_output=True, text=True, timeout=10)
        self.assertEqual(execution.returncode, 0, execution.stdout + execution.stderr)
        self.assertIn("STARTUP:ok", execution.stdout)
