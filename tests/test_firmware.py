import shutil
import subprocess
import unittest
from pathlib import Path

from tests.helpers import ROOT, cleanup, make_video, tmpdir


class HostFirmwareParser(unittest.TestCase):
    """Compiles firmware/include/video_format.h with g++ and runs it on real containers."""

    @classmethod
    def setUpClass(cls):
        cls.gxx = shutil.which("g++") or shutil.which("c++")
        cls.d = tmpdir()
        if not cls.gxx:
            return
        r = subprocess.run([cls.gxx, "-std=c++11", "-Wall", "-Wextra", "-Werror",
                            str(ROOT / "tests/host/test_format.cpp"), "-o", str(cls.d / "tf")],
                           capture_output=True, text=True)
        cls.build_err = r.stderr
        cls.built = r.returncode == 0
        if cls.built:
            import copy
            from converter import config as cm, pipeline
            from tools import flash_manager
            c = copy.deepcopy(cm.load())
            v = make_video(cls.d / "v.mp4", 8)
            p = flash_manager.plan_storage(c, c["hardware"]["flash_size_bytes"], ROOT)
            pipeline.convert(v, c, p, cls.d / "v.dfv", log=lambda *_: None)

    @classmethod
    def tearDownClass(cls):
        cleanup(cls.d)

    def test_parser_compiles_and_passes(self):
        if not self.gxx:
            self.skipTest("no C++ compiler available")
        self.assertTrue(self.built, self.build_err)
        r = subprocess.run([str(self.d / "tf"), str(self.d / "v.dfv")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("RESULT PASS", r.stdout)


class FirmwareCompile(unittest.TestCase):
    def test_platformio_build(self):
        from tools import flash_manager
        if not flash_manager.pio_cmd():
            self.skipTest("PlatformIO not installed here - firmware NOT compiled in this environment")
        if not (ROOT / "firmware/include/config.h").exists():
            self.skipTest("run.py has not generated firmware/include/config.h yet")
        r = flash_manager.build(ROOT / "firmware", "esp32c3")
        self.assertTrue(r.ok, r.tail)


if __name__ == "__main__":
    unittest.main()
