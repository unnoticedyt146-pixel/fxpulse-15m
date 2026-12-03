import os
import sqlite3
import unittest
from ai_brain import FXPulseAIBrain, IMMUTABLE_LIVE_CONFIG


class TestV11AcceptanceCriteria(unittest.TestCase):
    def setUp(self):
        self.test_db = "test_brain_temp.db"
        if os.path.exists(self.test_db):
            os.remove(self.test_db)
        self.brain = FXPulseAIBrain(db_path=self.test_db)

    def tearDown(self):
        if os.path.exists(self.test_db):
            os.remove(self.test_db)

    def test_in_memory_config_is_immutable(self):
        with self.assertRaises(TypeError):
            IMMUTABLE_LIVE_CONFIG["mode"] = "AUTONOMOUS_LIVE"

    def test_brain_mutation_method_raises_permission_error(self):
        with self.assertRaises(PermissionError):
            self.brain.guardian.mutate_live_strategy(risk=2.0)

    def test_database_live_config_trigger_blocks_update_and_delete(self):
        conn = sqlite3.connect(self.test_db)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("UPDATE live_config SET config_value = 'LIVE' WHERE config_key = 'mode'")
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM live_config WHERE config_key = 'mode'")
        conn.close()

    def test_outbox_idempotency_prevents_duplicate_events(self):
        sig = {
            "id": "EURUSD_BUY_001", "symbol": "EUR/USD", "direction": "BUY",
            "entry": 1.0850, "sl": 1.0830, "tp1": 1.0890, "tp2": 1.0910
        }
        self.brain.record_new_signal(sig)
        eval_res = {"decision": "EXIT_RECOMMENDED", "unrealized_r": -0.35, "reasons": ["Bearish CHoCH"]}

        # Insert same event twice
        self.brain.record_exit_event_with_outbox("EURUSD_BUY_001", "FIRST_EXIT_ALERT", eval_res, "Alert 1")
        self.brain.record_exit_event_with_outbox("EURUSD_BUY_001", "FIRST_EXIT_ALERT", eval_res, "Alert 1 Duplicate")

        pending = self.brain.claim_pending_outbox_messages()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["event_id"], "EURUSD_BUY_001:FIRST_EXIT_ALERT")


if __name__ == "__main__":
    unittest.main()
