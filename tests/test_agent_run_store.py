from __future__ import annotations

import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.agent_run_store import AgentRunConflictError, AgentRunStore


FINGERPRINT = "a" * 64


class AgentRunStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "agent-runs.sqlite3"
        self.store = AgentRunStore(self.path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_claim_is_unique_and_same_request_reuses_original_run(self):
        key = str(uuid.uuid4())
        first, created = self.store.claim(key, FINGERPRINT, run_id="run-1")
        second, created_again = self.store.claim(key, FINGERPRINT, run_id="run-2")
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertEqual(second["status"], "running")

    def test_key_reuse_with_different_request_is_rejected(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        with self.assertRaises(AgentRunConflictError):
            self.store.claim(key, "b" * 64, run_id="run-2")

    def test_completed_result_is_durable_and_retrievable(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        result = {"run_id": "run-1", "status": "completed", "drafts": []}
        self.store.complete(key, result)
        reopened = AgentRunStore(self.path)
        record = reopened.get(key)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["response"], result)

    def test_failed_run_is_terminal_and_not_reexecuted(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        self.store.fail(key, "provider_failed")
        record, created = self.store.claim(key, FINGERPRINT, run_id="run-2")
        self.assertFalse(created)
        self.assertEqual(record["run_id"], "run-1")
        self.assertEqual(record["status"], "failed")

    def test_unstarted_claim_can_be_released(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        self.assertTrue(self.store.release_unstarted(key))
        self.assertFalse(self.store.release_unstarted(key))

    def test_stale_run_becomes_interrupted_and_is_not_retried(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        connection = self.store._connect()
        try:
            old = (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()
            connection.execute(
                "UPDATE agent_runs SET created_at=?, updated_at=? WHERE idempotency_key=?",
                (old, old, key),
            )
        finally:
            connection.close()
        record = self.store.get(key)
        self.assertEqual(record["status"], "interrupted")
        self.assertEqual(record["error_code"], "agent_run_interrupted")

    def test_invalid_key_and_fingerprint_are_rejected(self):
        with self.assertRaises(ValueError):
            self.store.get("not-a-uuid")
        with self.assertRaises(ValueError):
            self.store.claim(str(uuid.uuid4()), "not-a-sha256", run_id="run-1")

    def test_response_size_limit_is_enforced(self):
        key = str(uuid.uuid4())
        self.store.claim(key, FINGERPRINT, run_id="run-1")
        with self.assertRaises(ValueError):
            self.store.complete(key, {"content": "x" * 2_000_100})


if __name__ == "__main__":
    unittest.main()
