"""납품 전 보안·표시 점검: 웹 서버 공개 범위, 장비 검증 단계, 기본 장면 이름."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402
from consoles import CONSOLE_REGISTRY, VERIFIED_CONSOLES  # noqa: E402
from video_switcher import SUPPORTED_SWITCHERS, UnsupportedSwitcher, create_switcher_driver  # noqa: E402


class TestPublicPath(unittest.TestCase):
    def test_screen_files_are_served(self):
        for p in ("/", "/index.html", "/panel.html?token=abc", "/app.js", "/style.css", "/logo.png"):
            self.assertTrue(server._is_public_path(p), p)

    def test_source_config_and_folders_are_hidden(self):
        for p in ("/server.py", "/hub_config.json", "/install.sh", "/requirements.txt",
                  "/docs/LLM.md", "/tests/test_strip.py", "/.git/config", "/..%2fserver.py",
                  "/%2e%2e/etc/passwd", "/.env"):
            self.assertFalse(server._is_public_path(p), p)


class TestVerificationStatus(unittest.TestCase):
    def test_every_switcher_has_status(self):
        for key, info in SUPPORTED_SWITCHERS.items():
            self.assertIn(info.get("status"), {"verified", "protocol", "planned"}, key)

    def test_only_atem_mini_is_verified(self):
        verified = {k for k, v in SUPPORTED_SWITCHERS.items() if v["status"] == "verified"}
        self.assertEqual(verified, {"atem_mini"})

    def test_planned_switchers_send_nothing(self):
        # 전용 드라이버가 없는 기종에 AVMatrix 명령을 잘못 보내지 않는다
        for key in ("panasonic_hs50", "vmix", "roland_v8hd"):
            drv = create_switcher_driver(key)
            self.assertIsInstance(drv, UnsupportedSwitcher, key)
            self.assertFalse(drv.connect("192.0.2.1"))
            self.assertFalse(drv.set_program(1))

    def test_verified_consoles_are_registered(self):
        self.assertTrue(VERIFIED_CONSOLES <= set(CONSOLE_REGISTRY))


class TestNeutralDefaults(unittest.TestCase):
    WORDS = ("설교", "찬양", "성찬", "예배", "강단")

    def test_default_scenes_have_no_religious_terms(self):
        text = ""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("server.py", "app.js", "panel.js", "index.html", "nlu.py"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                text += f.read()
        for w in self.WORDS:
            self.assertNotIn(w, text, w)


class TestNoDefaultIp(unittest.TestCase):
    """현장마다 다른 장비 IP 는 기본값이 없고, 비어 있으면 명령을 보내지 않는다."""

    def test_config_has_no_preset_device_ips(self):
        for key in ("AUDIO_IP", "SWITCHER_IP", "LIGHT_IP", "POWER_IP"):
            self.assertEqual(server.CONFIG[key], "", key)
        for cam in server.CONFIG["PTZ_CAMERAS"].values():
            self.assertEqual(cam["ip"], "")

    def test_empty_ip_sends_nothing(self):
        from unittest import mock
        fake = mock.MagicMock()
        with mock.patch.object(server, "aux_sock", fake):
            server.send_lighting_cue(1)
            server.send_power_relay(1, 1)
        fake.sendto.assert_not_called()
        self.assertFalse(server.init_switcher_driver("atem_mini", ""))
        self.assertIsNone(server.active_switcher)


class TestHubConfigExample(unittest.TestCase):
    def test_example_has_no_site_data(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "hub_config.example.json"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("192.168.", text)

    def test_first_run_copies_example(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "hub_config.json")
            with mock.patch.object(server, "MACRO_FILE", target):
                data = server.load_hub_data()
                self.assertTrue(os.path.exists(target))
                self.assertIn("macros", data)


if __name__ == "__main__":
    unittest.main()
