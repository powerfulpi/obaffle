"""Exercise job visibility with the same locking used by the HTTP handlers."""
import threading
import time
import unittest
from unittest.mock import patch

import app


class SessionTests(unittest.TestCase):
    def test_admin_visibility_inside_job_lock(self):
        handler = object.__new__(app.Handler)
        handler.headers = {"Cookie": "tubedrop_session=test", "X-TubeDrop-Admin": "1"}
        results = []

        def check():
            with app.LOCK:
                admin = handler.admin_request()
                results.extend([admin, handler.visible({"admin": True}, admin),
                                handler.visible({"admin": False}, admin)])

        with patch.object(app, "PASSWORD", "test"), patch.object(app, "SESSIONS", {"test": time.time() + 60}), \
                patch.object(app, "LOCK", type(app.LOCK)()):
            worker = threading.Thread(target=check, daemon=True)
            worker.start()
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive(), "Admin session check blocked the job queue")
            self.assertEqual(results, [True, True, False])
            app.SESSIONS.clear()
            self.assertFalse(handler.admin_request())
