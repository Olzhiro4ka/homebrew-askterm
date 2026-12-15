from http.client import HTTPConnection
from http.server import HTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from api import Handler


def generate(history, count, stats):
    assert history == [("user", "Hi")]
    stats["finish_reason"] = "stop"
    yield "При"
    yield "вет"


class LocalAPI(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.token = "test-token"
        self.worker = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        self.worker.start()
        self.body = {"messages": [{"role": "user", "content": "Hi"}]}

    def tearDown(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def post(self, auth="test-token"):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("POST", "/v1/chat/completions", json.dumps(self.body),
                         {"Authorization": f"Bearer {auth}", "Content-Type": "application/json"})
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    def test_model_name(self):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("GET", "/v1/models", headers={"Authorization": "Bearer test-token"})
            res = conn.getresponse()
            self.assertEqual(res.status, 200)
            self.assertEqual(json.load(res)["data"][0]["id"], "askterm")
        finally:
            conn.close()
        self.body["model"] = "unknown"
        self.assertEqual(self.post()[0], 400)

    def test_auth_and_limits(self):
        self.assertEqual(self.post("wrong")[0], 401)
        self.body["max_tokens"] = 5000
        self.assertEqual(self.post()[0], 400)
        self.body["max_tokens"] = 32
        self.body["messages"] = [{}]
        self.assertEqual(self.post()[0], 400)

    @patch("api.engine.generate", generate)
    def test_chat(self):
        self.body["model"] = "askterm"
        status, data = self.post()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["model"], "askterm")
        self.assertEqual(json.loads(data)["choices"][0]["message"]["content"], "Привет")
        self.body["stream"] = True
        status, data = self.post()
        self.assertEqual(status, 200)
        self.assertTrue(data.endswith(b"data: [DONE]\n\n"))
        chunks = [json.loads(line[6:])["choices"][0] for line in data.splitlines()
                  if line.startswith(b"data: {")]
        self.assertEqual("".join(c["delta"].get("content", "") for c in chunks), "Привет")
        self.assertEqual(chunks[-1]["finish_reason"], "stop")
