"""Reject unsupported claims even when another local scenario passed."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools/compatibility.py"
spec = importlib.util.spec_from_file_location("compatibility", SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.document = tool.DOCUMENT.read_text()
        self.results = {
            case: {"status": "passed", "evidence": "simulated"}
            for _, _, cases in tool.INVENTORY.values()
            for case in cases or ()
        }

    def test_missing_and_failed_observation_then_corrected_result(self):
        case = self.results.pop("lost-ack")
        with self.assertRaisesRegex(ValueError, "lost-ack"):
            tool.validate(self.document, self.results)
        self.results["lost-ack"] = {**case, "status": "failed"}
        with self.assertRaisesRegex(ValueError, "lost-ack"):
            tool.validate(self.document, self.results)
        self.results["lost-ack"] = case
        self.assertEqual(tool.validate(self.document, self.results), 27)
        self.assertEqual(sum(len(lines) for _, lines, _ in tool.INVENTORY.values()), 57)

    def test_duplicate_id_unknown_evidence_and_incomplete_inventory(self):
        for old, new in [
            ("| close |", "| open |"),
            ("| limited |", "| supported |"),
            ("| deferred |", "| limited |"),
            ("| supported |", "| deferred |"),
            ("| simulated |", "| cloud |"),
            ("| 82, 95,", "| 95,"),
            ("| 283, 291 |", "| 283, 283 |"),
            ("| unverified | - |", "| simulated | forward |"),
            ("| forward, overflow |", "| forward, twins |"),
        ]:
            bad = self.document.replace(old, new, 1)
            self.assertNotEqual(bad, self.document)
            with self.subTest(change=new), self.assertRaises(ValueError):
                tool.validate(bad, self.results)
