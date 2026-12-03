import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server


class MediaTests(unittest.TestCase):
    urls = ("/media/fixture.mp4", "/bench-media/fixture.mp4")

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (root / "fixture.mp4").write_bytes(b"0123456789")
        stack.enter_context(patch.object(server.kb, "WORKSPACE_ROOT", root))
        stack.enter_context(patch.object(server.remix, "BENCHMARKS_DIR", root))
        # Do not run the app lifespan: these routes only need the fixture file.
        self.client = TestClient(server.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def test_full_preview_and_single_ranges(self):
        cases = (
            (None, 200, None, b"0123456789"),
            ("bytes=3-5", 206, "bytes 3-5/10", b"345"),
            ("bytes=7-", 206, "bytes 7-9/10", b"789"),
            ("bytes=-3", 206, "bytes 7-9/10", b"789"),
        )
        for url in self.urls:
            for requested, status, served, content in cases:
                with self.subTest(url=url, requested=requested):
                    headers = {"Range": requested} if requested else {}
                    response = self.client.get(url, headers=headers)
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.headers.get("Content-Range"), served)
                    self.assertEqual(response.headers["Accept-Ranges"], "bytes")
                    self.assertEqual(response.headers["Content-Type"], "video/mp4")
                    self.assertEqual(response.content, content)

    def test_invalid_ranges_do_not_raise_server_errors(self):
        for url in self.urls:
            with self.subTest(url=url):
                malformed = self.client.get(url, headers={"Range": "bytes=abc-def"})
                self.assertEqual(malformed.status_code, 400)
                unsatisfied = self.client.get(url, headers={"Range": "bytes=20-"})
                self.assertEqual(unsatisfied.status_code, 416)
                self.assertEqual(unsatisfied.headers["Content-Range"], "bytes */10")
