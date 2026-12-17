"""로컬 LLM 요청 형식과 자연어 명령 기록(audit) 테스트. 실제 Ollama 는 띄우지 않는다."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import audit  # noqa: E402
import nlu  # noqa: E402

CATALOG = {"macros": [{"idx": 0, "name": "스피치", "desc": ""}], "aliases": {}, "switcher_channels": 4, "cams": [1, 2]}


class TestOllamaPayload(unittest.TestCase):
    def test_qwen3_turns_thinking_off(self):
        p = nlu._ollama_payload("qwen3:4b", [], {})
        self.assertIs(p["think"], False)
        self.assertEqual(p["keep_alive"], -1)
        self.assertEqual(p["options"]["num_predict"], 256)

    def test_other_models_omit_think(self):
        # 생각 모드가 없는 모델에 think 를 보내면 Ollama 가 오류를 낸다
        self.assertNotIn("think", nlu._ollama_payload("kanana-1.5-2.1b", [], {}))

    def test_think_override_and_keep_alive_string(self):
        p = nlu._ollama_payload("kanana", [], {"LLM_THINK": "false", "LLM_KEEP_ALIVE": "30m"})
        self.assertIs(p["think"], False)
        self.assertEqual(p["keep_alive"], "30m")

    def test_llm_parse_sends_payload(self):
        sent = {}

        def fake_post(url, payload, timeout):
            sent.update(url=url, payload=payload)
            return {"message": {"content": json.dumps({"actions": [{"action": "run_macro", "macro": "스피치"}]})}}

        cfg = {"LLM_URL": "http://127.0.0.1:11434", "LLM_MODEL": "qwen3:4b"}
        with mock.patch.object(nlu, "_http_post_json", fake_post):
            intents, clarify = nlu.llm_parse("스피치 준비", CATALOG, cfg)
        self.assertEqual(sent["url"], "http://127.0.0.1:11434/api/chat")
        self.assertIs(sent["payload"]["think"], False)
        self.assertEqual(intents[0]["macro"], "스피치")

    def test_warm_up_only_for_ollama(self):
        with mock.patch.object(nlu, "_http_post_json", return_value={}) as m:
            self.assertTrue(nlu.warm_up({"LLM_URL": "http://127.0.0.1:11434", "LLM_MODEL": "qwen3:4b"}))
            self.assertEqual(m.call_args[0][0], "http://127.0.0.1:11434/api/generate")
            self.assertNotIn("prompt", m.call_args[0][1])
            self.assertFalse(nlu.warm_up({"LLM_URL": "http://x:8081", "LLM_API": "openai"}))
            self.assertFalse(nlu.warm_up({}))

    def test_make_plan_strips_control_chars(self):
        plan = nlu.make_plan("스피치\x00\x1b[31m 준비" + "가" * 500, CATALOG, {})
        self.assertNotIn("\x00", plan["text"])
        self.assertNotIn("\x1b", plan["text"])
        self.assertLessEqual(len(plan["text"]), 300)


class TestAudit(unittest.TestCase):
    def test_record_and_rotate(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"AVL_AUDIT_DIR": d, "AVL_AUDIT_MAX_BYTES": "300"}):
            for i in range(6):
                audit.record("preview", text=f"명령 {i}", steps=["매크로 실행: 스피치"])
            lines = open(audit.path(), encoding="utf-8").read().splitlines()
            self.assertTrue(lines)
            last = json.loads(lines[-1])
            self.assertEqual(last["event"], "preview")
            self.assertEqual(last["text"], "명령 5")
            self.assertTrue(os.path.exists(audit.path() + ".1"))
            self.assertEqual(os.stat(audit.path()).st_mode & 0o777, 0o600)

    def test_failure_does_not_raise(self):
        with mock.patch.dict(os.environ, {"AVL_AUDIT_DIR": "/proc/forbidden-avl"}):
            audit.record("preview", text="x")  # 경고만 출력


if __name__ == "__main__":
    unittest.main()
