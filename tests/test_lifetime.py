"""Make post-close resource growth fail even if the process exits cleanly."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    from check_lifetime import LifetimeFailure, check_samples, failure_reason


class LifetimeTests(unittest.TestCase):
    def test_shareable_failure(self):
        self.assertEqual(failure_reason(ValueError("private body")), "ValueError")
        with self.assertRaises(LifetimeFailure) as caught:
            check_samples([], 8)
        self.assertEqual(failure_reason(caught.exception), "incomplete lifetime run")

    def test_post_close_accounting(self):
        rows = [
            dict(owners=0, acquired=n, consumed=n, fds=3, live_bytes=size)
            for n, size in zip(
                [5, 3, 4, 3, 4, 3, 4, 3], [10, 20, 22, 24, 22, 24, 22, 24], strict=True
            )
        ]
        check_samples(rows, 8)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check_samples(rows[:-1], 8)
        for column in ["owners", "acquired", "consumed", "fds", "live_bytes"]:
            with self.subTest(column=column):
                altered = [row.copy() for row in rows]
                altered[6][column] += 1
                with self.assertRaises(ValueError):
                    check_samples(altered, 8)
