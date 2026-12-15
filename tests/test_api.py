from http.client import HTTPConnection
from http.server import HTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from api import Handler


def generate(history, count, stats, cancelled):
    assert history == [("user", "Hi")]
    assert not cancelled()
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

    def start_request(self, auth="test-token"):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if auth is not None:
            headers["Authorization"] = f"Bearer {auth}"
        conn.request("POST", "/v1/chat/completions", json.dumps(self.body), headers)
        return conn

    def post(self, auth="test-token"):
        conn = self.start_request(auth)
        try:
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
        self.assertEqual(self.post(None)[0], 401)
        self.assertEqual(self.post("wrong")[0], 401)
        self.body["max_tokens"] = 5000
        self.assertEqual(self.post()[0], 400)
        self.body["max_tokens"] = 32
        self.body["messages"] = [{}]
        self.assertEqual(self.post()[0], 400)

    def test_interrupt_and_retry(self):
        for stream, first_token in [(False, False), (True, False), (True, True)]:
            with self.subTest(stream=stream, first_token=first_token):
                self.check_interrupt(stream, first_token)

    def check_interrupt(self, stream, first_token):
        entered = threading.Event()
        interrupted = threading.Event()
        stop = threading.Event()

        def waiting(history, count, stats, cancelled):
            entered.set()
            if first_token:
                yield "start"
            while not stop.wait(0.01):
                if cancelled():
                    interrupted.set()
                    raise ConnectionAbortedError
            raise ValueError("Test timed out")

        self.body["stream"] = stream
        with patch("api.engine.generate", waiting):
            conn = self.start_request()
            try:
                self.assertTrue(entered.wait(2))
                if first_token:
                    with conn.getresponse() as res:
                        self.assertEqual(res.status, 200)
                        self.assertIn(b"start", res.readline())
                conn.close()
                self.assertTrue(interrupted.wait(2))
            finally:
                stop.set()
                conn.close()
        with patch("api.engine.generate", generate):
            self.assertEqual(self.post()[0], 200)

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
