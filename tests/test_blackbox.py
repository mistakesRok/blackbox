import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "blackbox" / "scripts" / "blackbox.py"
SPEC = importlib.util.spec_from_file_location("blackbox", SCRIPT)
blackbox = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(blackbox)


def incident(session_id, *, anomalous):
    return {
        "session_id": session_id,
        "session_name": "Synthetic trajectory failure" if anomalous else "Synthetic clean session",
        "date": "2026-01-01",
        "workspace": "/tmp/example",
        "semantic_tags": ["trajectory", "verification"],
        "files_touched": ["AGENTS.md"] if anomalous else [],
        "raw_size": 4096,
        "turns": 3,
        "tools": 2,
        "errors": 1 if anomalous else 0,
        "thrash": 0,
        "user_requests": ["Continue the established task trajectory."],
        "anomalies": ([{
            "error": "[USER_REBUKE]",
            "steps": [12],
            "trace": "The execution drifted from the established objective.",
        }] if anomalous else []),
        "final_resolution": "The agent reoriented to the active objective.",
    }


class LedgerWorkflowTests(unittest.TestCase):
    def test_record_search_retrieve_and_verify(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "blackbox.json"
            results = blackbox.record_sessions(
                [incident("incident-session", anomalous=True), incident("clean-session", anomalous=False)],
                ledger_file=str(ledger),
            )

            self.assertTrue(all(result[2] for result in results))
            data = blackbox.load_ledger(str(ledger))
            entries, clean = blackbox._split_index_entries(data["index"])
            self.assertEqual(len(entries), 1)
            self.assertEqual(len(clean), 1)
            self.assertEqual(entries[0]["session_id"], "incident-session")

            matches = blackbox.search_index("trajectory", ledger_file=str(ledger))
            self.assertEqual(matches[0]["block"]["session_id"], "incident-session")

            report = blackbox.get_incident_report("incident-session", ledger_file=str(ledger))
            self.assertEqual(report["anomalies"][0]["error"], "[USER_REBUKE]")
            self.assertTrue(blackbox.verify_chain(str(ledger)))

    def test_recording_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = str(Path(directory) / "blackbox.json")
            first = blackbox.record_session(incident("same-session", anomalous=True), ledger_file=ledger)
            second = blackbox.record_session(incident("same-session", anomalous=True), ledger_file=ledger)
            self.assertTrue(first[2])
            self.assertFalse(second[2])
            self.assertEqual(blackbox.load_ledger(ledger)["total_blocks"], 1)


if __name__ == "__main__":
    unittest.main()
