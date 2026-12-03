import sqlite3
import json
import time
import functools
from types import MappingProxyType
from datetime import datetime, timezone

DB_PATH = "brain_memory.db"
STATE_PATH = "brain_state.json"

# Layer 1 Lock: Immutable In-Memory Configuration
_RAW_LIVE_CONFIG = {
    "mode": "OBSERVE_ONLY",
    "champion_version": "V1.0-Audit",
    "challenger_version": "V1.1-ExitGuard-Shadow",
    "max_risk_per_trade_pct": 0.5,
    "max_daily_loss_pct": 1.0,
    "unfilled_expiry_hours": 4,
    "active_horizon_hours": 24,
    "allow_live_rule_mutation": False
}
IMMUTABLE_LIVE_CONFIG = MappingProxyType(_RAW_LIVE_CONFIG)


def db_retry(max_attempts: int = 5, base_delay: float = 0.15):
    """Exponential backoff retry decorator for SQLite concurrency locks."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_attempts):
                try:
                    return func(*args, **kwargs)
                except sqlite3.OperationalError as e:
                    if "locked" in str(e).lower() and attempt < max_attempts - 1:
                        time.sleep(base_delay * (2 ** attempt))
                        continue
                    raise
        return wrapper
    return decorator


class RiskGuardian:
    """Defense-in-Depth Permission & Safety Guard."""
    def __init__(self, config=IMMUTABLE_LIVE_CONFIG):
        self._config = config

    @property
    def config(self):
        return self._config

    def assert_read_only_mode(self):
        if self._config.get("mode") != "OBSERVE_ONLY" or self._config.get("allow_live_rule_mutation"):
            raise PermissionError("RiskGuardian Violation: Live rule mutation is strictly prohibited.")

    def mutate_live_strategy(self, *args, **kwargs):
        """Explicitly blocked mutation endpoint."""
        raise PermissionError("RiskGuardian Lock: AI Brain cannot modify live strategy, SL, TP, or risk limits.")


class FXPulseAIBrain:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self.guardian = RiskGuardian()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @db_retry()
    def _init_db(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            # 1. Main Trades Memory Table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trades (
                    signal_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    asset_class TEXT,
                    direction TEXT NOT NULL,
                    strategy TEXT,
                    regime TEXT,
                    session TEXT,
                    score REAL,
                    entry REAL NOT NULL,
                    sl REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    invalidation_level REAL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    entry_filled INTEGER DEFAULT 0,
                    post_exit_watch INTEGER DEFAULT 0,
                    realized_r REAL DEFAULT 0.0,
                    mfe_r REAL DEFAULT 0.0,
                    mae_r REAL DEFAULT 0.0,
                    missed_tp1 INTEGER DEFAULT 0,
                    missed_tp2 INTEGER DEFAULT 0,
                    exit_decision TEXT DEFAULT 'HOLD',
                    created_at TEXT NOT NULL,
                    filled_at TEXT,
                    closed_at TEXT
                )
            """)

            # 2. Deduplicated Structural Exit Events
            conn.execute("""
                CREATE TABLE IF NOT EXISTS exit_events (
                    event_id TEXT PRIMARY KEY,
                    signal_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    unrealized_r REAL,
                    reasons_json TEXT,
                    trigger_candle_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (signal_id) REFERENCES trades(signal_id)
                )
            """)

            # 3. Transactional Outbox for At-Least-Once Telegram Delivery
            conn.execute("""
                CREATE TABLE IF NOT EXISTS telegram_outbox (
                    event_id TEXT PRIMARY KEY,
                    signal_id TEXT NOT NULL,
                    payload_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    retry_count INTEGER DEFAULT 0,
                    max_retries INTEGER DEFAULT 3,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # 4. Post-Trade Learning & Mistake Reports
            conn.execute("""
                CREATE TABLE IF NOT EXISTS learning_reports (
                    signal_id TEXT PRIMARY KEY,
                    outcome_category TEXT NOT NULL,
                    mistake_tags_json TEXT,
                    summary TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (signal_id) REFERENCES trades(signal_id)
                )
            """)

            # 5. Layer 2 Lock: Database-Level Read-Only Live Config Table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS live_config (
                    config_key TEXT PRIMARY KEY,
                    config_value TEXT NOT NULL,
                    locked INTEGER NOT NULL DEFAULT 1
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO live_config (config_key, config_value, locked)
                VALUES ('mode', 'OBSERVE_ONLY', 1), ('champion_version', 'V1.0-Audit', 1)
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS prevent_live_config_update
                BEFORE UPDATE ON live_config
                BEGIN
                    SELECT RAISE(ABORT, 'RiskGuardian DB Lock: UPDATE on live_config is forbidden');
                END;
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS prevent_live_config_delete
                BEFORE DELETE ON live_config
                BEGIN
                    SELECT RAISE(ABORT, 'RiskGuardian DB Lock: DELETE on live_config is forbidden');
                END;
            """)
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @db_retry()
    def record_new_signal(self, sig: dict):
        self.guardian.assert_read_only_mode()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("""
                INSERT OR IGNORE INTO trades (
                    signal_id, symbol, asset_class, direction, strategy, regime,
                    session, score, entry, sl, tp1, tp2, invalidation_level,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """, (
                sig["id"], sig["symbol"], sig.get("category", "Forex"),
                sig["direction"], sig.get("strategy", "Strategy A"),
                sig.get("regime", "Trending"), sig.get("session", "Unknown"),
                float(sig.get("score", 70)), float(sig["entry"]), float(sig["sl"]),
                float(sig["tp1"]), float(sig["tp2"]),
                float(sig.get("invalidation_level", sig["sl"])),
                sig.get("timestamp", datetime.now(timezone.utc).isoformat())
            ))
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @db_retry()
    def record_exit_event_with_outbox(self, signal_id: str, event_type: str, exit_eval: dict, telegram_msg: str | None = None):
        """
        Atomically writes to exit_events and telegram_outbox in a single BEGIN IMMEDIATE transaction.
        Duplicate event_ids are safely ignored via INSERT OR IGNORE.
        """
        event_id = f"{signal_id}:{event_type}"
        now = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute("""
                INSERT OR IGNORE INTO exit_events (
                    event_id, signal_id, event_type, decision, unrealized_r,
                    reasons_json, trigger_candle_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event_id, signal_id, event_type, exit_eval["decision"],
                float(exit_eval.get("unrealized_r", 0.0)),
                json.dumps(exit_eval.get("reasons", [])),
                json.dumps(exit_eval.get("trigger_candle", {})),
                now
            ))

            # Queue Telegram message ONLY if this specific event_id was newly inserted
            if cur.rowcount == 1 and telegram_msg:
                conn.execute("""
                    INSERT OR IGNORE INTO telegram_outbox (
                        event_id, signal_id, payload_text, status, retry_count, max_retries, created_at, updated_at
                    ) VALUES (?, ?, ?, 'PENDING', 0, 3, ?, ?)
                """, (event_id, signal_id, telegram_msg, now, now))

            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @db_retry()
    def update_trade_lifecycle(self, signal_id: str, updates: dict, report: dict | None = None):
        """Updates MFE, MAE, status, missed TP flags, and optional post-trade learning report."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            fields = ", ".join(f"{k} = ?" for k in updates.keys())
            values = list(updates.values()) + [signal_id]
            conn.execute(f"UPDATE trades SET {fields} WHERE signal_id = ?", values)

            if report:
                conn.execute("""
                    INSERT OR REPLACE INTO learning_reports (
                        signal_id, outcome_category, mistake_tags_json, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                """, (
                    signal_id,
                    report["outcome_category"],
                    json.dumps(report.get("tags", [])),
                    report.get("summary", ""),
                    datetime.now(timezone.utc).isoformat()
                ))
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @db_retry()
    def claim_pending_outbox_messages(self) -> list[dict]:
        """Transitions PENDING/retryable FAILED rows to SENDING before external Telegram API call."""
        now = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            rows = conn.execute("""
                SELECT event_id, signal_id, payload_text, retry_count
                FROM telegram_outbox
                WHERE status IN ('PENDING', 'FAILED') AND retry_count < max_retries
            """).fetchall()
            for r in rows:
                conn.execute("""
                    UPDATE telegram_outbox
                    SET status = 'SENDING', retry_count = retry_count + 1, updated_at = ?
                    WHERE event_id = ?
                """, (now, r["event_id"]))
            conn.execute("COMMIT;")
            return [dict(r) for r in rows]
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @db_retry()
    def mark_outbox_result(self, event_id: str, success: bool, error_msg: str = ""):
        now = datetime.now(timezone.utc).isoformat()
        status = "SENT" if success else "FAILED"
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("""
                UPDATE telegram_outbox
                SET status = ?, last_error = ?, updated_at = ?
                WHERE event_id = ?
            """, (status, error_msg[:300], now, event_id))
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def export_dashboard_state(self):
        conn = self._connect()
        try:
            trades = conn.execute("SELECT * FROM trades").fetchall()
            reports = conn.execute("SELECT * FROM learning_reports").fetchall()
        finally:
            conn.close()

        closed = [t for t in trades if t["status"] in ("TP1_HIT", "TP2_HIT", "SL_HIT", "EXIT_RECOMMENDED", "TIME_EXIT_RECOMMENDED")]
        mistakes = [r for r in reports if r["outcome_category"] in ("LOSS", "PREMATURE_EXIT")]

        strat_perf = {}
        session_perf = {}
        for t in closed:
            st = t["strategy"] or "Unknown"
            sess = t["session"] or "Unknown"
            r_val = float(t["realized_r"] or 0.0)
            strat_perf.setdefault(st, {"trades": 0, "total_r": 0.0, "avg_mfe": 0.0, "avg_mae": 0.0})
            strat_perf[st]["trades"] += 1
            strat_perf[st]["total_r"] = round(strat_perf[st]["total_r"] + r_val, 2)

            session_perf.setdefault(sess, {"trades": 0, "total_r": 0.0})
            session_perf[sess]["trades"] += 1
            session_perf[sess]["total_r"] = round(session_perf[sess]["total_r"] + r_val, 2)

        state = {
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "learning_mode": self.guardian.config["mode"],
            "champion_version": self.guardian.config["champion_version"],
            "challenger_version": self.guardian.config["challenger_version"],
            "metrics": {
                "total_memorized": len(trades),
                "closed_analyzed": len(closed),
                "mistakes_investigated": len(mistakes),
                "missed_tp1_count": sum(int(t["missed_tp1"] or 0) for t in trades),
                "missed_tp2_count": sum(int(t["missed_tp2"] or 0) for t in trades)
            },
            "strategy_performance": strat_perf,
            "session_performance": session_perf,
            "recent_reports": [dict(r) for r in reports[-6:]]
        }
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        return state
