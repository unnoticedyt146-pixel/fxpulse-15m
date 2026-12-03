import os
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


class FXPulseAIBrain:
    """
    FXPulse 15M Self-Learning Brain & Transactional Outbox (V1.1).
    Operates in OBSERVE_ONLY mode during initial 30-day observation window.
    """

    def __init__(
        self,
        db_path: str = "fxpulse_brain.db",
        state_path: str = "brain_state.json",
        learning_mode: str = "OBSERVE_ONLY",
        max_outbox_retries: int = 4,
    ):
        self.db_path = db_path
        self.state_path = state_path
        self.learning_mode = learning_mode
        self.max_outbox_retries = max_outbox_retries
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS signals_memory (
                    id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'FOREX',
                    direction TEXT NOT NULL DEFAULT 'BUY',
                    strategy TEXT NOT NULL DEFAULT 'Strategy A',
                    regime TEXT NOT NULL DEFAULT 'Trending',
                    session TEXT NOT NULL DEFAULT 'Unknown',
                    score REAL NOT NULL DEFAULT 70.0,
                    entry REAL NOT NULL DEFAULT 0.0,
                    sl REAL NOT NULL DEFAULT 0.0,
                    tp1 REAL NOT NULL DEFAULT 0.0,
                    tp2 REAL NOT NULL DEFAULT 0.0,
                    invalidation_level REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    exit_decision TEXT NOT NULL DEFAULT 'HOLD',
                    realized_r REAL NOT NULL DEFAULT 0.0,
                    mfe_r REAL NOT NULL DEFAULT 0.0,
                    mae_r REAL NOT NULL DEFAULT 0.0,
                    missed_tp1 INTEGER NOT NULL DEFAULT 0,
                    missed_tp2 INTEGER NOT NULL DEFAULT 0,
                    post_exit_watch INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    closed_at TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mistake_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id TEXT NOT NULL,
                    outcome_category TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (signal_id) REFERENCES signals_memory(id)
                );

                CREATE TABLE IF NOT EXISTS exit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    unrealized_r REAL NOT NULL DEFAULT 0.0,
                    reasons_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(signal_id, event_type),
                    FOREIGN KEY (signal_id) REFERENCES signals_memory(id)
                );

                CREATE TABLE IF NOT EXISTS telegram_outbox (
                    event_id TEXT PRIMARY KEY,
                    signal_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    sent_at TEXT,
                    FOREIGN KEY (signal_id) REFERENCES signals_memory(id)
                );
                """
            )

    def record_new_signal(self, sig: dict) -> None:
        if not isinstance(sig, dict):
            return

        symbol = sig.get("symbol") or sig.get("pair")
        if not symbol:
            raise KeyError("Missing 'symbol' or 'pair' in signal payload")
        direction = sig.get("direction") or sig.get("type") or "BUY"

        sig_id = str(sig.get("id") or f"{str(symbol).replace('/', '')}_{_utc_now_str()}")
        now_str = _utc_now_str()
        created_at = str(sig.get("created_at") or sig.get("timestamp") or now_str)

        entry = _safe_float(sig.get("entry"))
        sl = _safe_float(sig.get("sl"))
        tp1 = _safe_float(sig.get("tp1"))
        tp2 = _safe_float(sig.get("tp2"))
        inv_level = _safe_float(sig.get("invalidation_level") or sig.get("invalidation_price"), sl)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO signals_memory (
                    id, symbol, category, direction, strategy, regime, session, score,
                    entry, sl, tp1, tp2, invalidation_level, status, exit_decision,
                    realized_r, mfe_r, mae_r, missed_tp1, missed_tp2, post_exit_watch,
                    created_at, closed_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    symbol = COALESCE(excluded.symbol, signals_memory.symbol),
                    direction = COALESCE(excluded.direction, signals_memory.direction),
                    updated_at = excluded.updated_at
                """,
                (
                    sig_id,
                    str(symbol),
                    str(sig.get("category") or "FOREX"),
                    str(direction),
                    str(sig.get("strategy") or "Strategy A"),
                    str(sig.get("regime") or "Trending"),
                    str(sig.get("session") or "Unknown"),
                    _safe_float(sig.get("score"), 70.0),
                    entry,
                    sl,
                    tp1,
                    tp2,
                    inv_level,
                    str(sig.get("status") or "ACTIVE"),
                    str(sig.get("exit_decision") or "HOLD"),
                    _safe_float(sig.get("r_multiple") or sig.get("realized_r"), 0.0),
                    _safe_float(sig.get("mfe_r"), 0.0),
                    _safe_float(sig.get("mae_r"), 0.0),
                    int(sig.get("missed_tp1") or 0),
                    int(sig.get("missed_tp2") or 0),
                    int(sig.get("post_exit_watch") or 0),
                    created_at,
                    sig.get("exit_time") or sig.get("closed_at"),
                    now_str,
                ),
            )

    def update_trade_lifecycle(self, signal_id: str, updates: dict, report: dict | None = None) -> None:
        if not signal_id or not isinstance(updates, dict):
            return

        allowed_cols = {
            "status",
            "exit_decision",
            "realized_r",
            "mfe_r",
            "mae_r",
            "missed_tp1",
            "missed_tp2",
            "post_exit_watch",
            "closed_at",
        }
        set_clauses = []
        params: list[Any] = []

        for k, v in updates.items():
            if k in allowed_cols:
                set_clauses.append(f"{k} = ?")
                if k in ("realized_r", "mfe_r", "mae_r"):
                    params.append(_safe_float(v, 0.0))
                elif k in ("missed_tp1", "missed_tp2", "post_exit_watch"):
                    params.append(int(bool(v)))
                else:
                    params.append(v)

        now_str = _utc_now_str()
        set_clauses.append("updated_at = ?")
        params.append(now_str)
        params.append(signal_id)

        with self._connect() as conn:
            conn.execute(
                f"UPDATE signals_memory SET {', '.join(set_clauses)} WHERE id = ?",
                params,
            )

            if report and isinstance(report, dict):
                existing = conn.execute(
                    "SELECT id FROM mistake_reports WHERE signal_id = ? AND outcome_category = ?",
                    (signal_id, str(report.get("outcome_category") or "UNKNOWN")),
                ).fetchone()
                if not existing:
                    conn.execute(
                        """
                        INSERT INTO mistake_reports (
                            signal_id, outcome_category, tags_json, summary, created_at
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            signal_id,
                            str(report.get("outcome_category") or "UNKNOWN"),
                            json.dumps(report.get("tags") or []),
                            str(report.get("summary") or signal_id),
                            now_str,
                        ),
                    )

    def record_exit_event_with_outbox(
        self,
        signal_id: str,
        event_type: str,
        exit_eval: dict,
        telegram_text: str | None = None,
    ) -> bool:
        now_str = _utc_now_str()
        decision = str(exit_eval.get("decision") or event_type)
        unrealized_r = _safe_float(exit_eval.get("unrealized_r"), 0.0)
        reasons_json = json.dumps(exit_eval.get("reasons") or [])
        event_id = f"{signal_id}:{event_type}"

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO exit_events (
                    signal_id, event_type, decision, unrealized_r, reasons_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (signal_id, event_type, decision, unrealized_r, reasons_json, now_str),
            )
            inserted = cur.rowcount > 0
            if inserted and telegram_text:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO telegram_outbox (
                        event_id, signal_id, event_type, payload_text, status, attempts, created_at
                    ) VALUES (?, ?, ?, ?, 'PENDING', 0, ?)
                    """,
                    (event_id, signal_id, event_type, telegram_text, now_str),
                )
            return inserted

    def claim_pending_outbox_messages(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, signal_id, event_type, payload_text, attempts
                FROM telegram_outbox
                WHERE status = 'PENDING' AND attempts < ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (self.max_outbox_retries, limit),
            ).fetchall()

            claimed = []
            for r in rows:
                conn.execute(
                    """
                    UPDATE telegram_outbox
                    SET status = 'SENDING', attempts = attempts + 1
                    WHERE event_id = ?
                    """,
                    (r["event_id"],),
                )
                claimed.append(dict(r))
            return claimed

    def mark_outbox_result(self, event_id: str, success: bool, error_msg: str = "") -> None:
        now_str = _utc_now_str()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT attempts FROM telegram_outbox WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            attempts = int(row["attempts"]) if row else 1

            if success:
                conn.execute(
                    """
                    UPDATE telegram_outbox
                    SET status = 'SENT', sent_at = ?, last_error = NULL
                    WHERE event_id = ?
                    """,
                    (now_str, event_id),
                )
            else:
                next_status = "FAILED" if attempts >= self.max_outbox_retries else "PENDING"
                conn.execute(
                    """
                    UPDATE telegram_outbox
                    SET status = ?, last_error = ?
                    WHERE event_id = ?
                    """,
                    (next_status, error_msg[:240], event_id),
                )

    def export_dashboard_state(self) -> dict:
        with self._connect() as conn:
            total_mem = conn.execute("SELECT COUNT(*) AS c FROM signals_memory").fetchone()["c"]
            closed_rows = conn.execute(
                """
                SELECT * FROM signals_memory
                WHERE status IN ('TP1_HIT', 'TP2_HIT', 'SL_HIT', 'EXIT_RECOMMENDED', 'TIME_EXIT_RECOMMENDED')
                """
            ).fetchall()
            missed_tp = conn.execute(
                "SELECT COALESCE(SUM(missed_tp1), 0) AS m1, COALESCE(SUM(missed_tp2), 0) AS m2 FROM signals_memory"
            ).fetchone()
            mistake_cnt = conn.execute("SELECT COUNT(*) AS c FROM mistake_reports").fetchone()["c"]
            recent_reports = [
                dict(r)
                for r in conn.execute(
                    "SELECT signal_id, outcome_category, tags_json, summary, created_at FROM mistake_reports ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]

        state = {
            "engine_version": "V1.1",
            "learning_mode": self.learning_mode,
            "updated_at": _utc_now_str(),
            "metrics": {
                "total_memorized": int(total_mem),
                "closed_analyzed": len(closed_rows),
                "mistakes_investigated": int(mistake_cnt),
                "missed_tp1_count": int(missed_tp["m1"] or 0),
                "missed_tp2_count": int(missed_tp["m2"] or 0),
            },
            "recent_reports": recent_reports,
        }

        if self.state_path:
            parent = os.path.dirname(self.state_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)

        return state
