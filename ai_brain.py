import sqlite3
import json
import os
from datetime import datetime, timezone

DB_PATH = "brain_memory.db"
STATE_PATH = "brain_state.json"

# HARD-CODED RISK GUARDIAN (AI cannot modify these)
RISK_GUARDIAN_LIMITS = {
    "mode": "OBSERVE_ONLY",          # Locked for initial 30-day data collection
    "human_approval_required": True,
    "max_risk_per_trade_pct": 0.5,
    "max_daily_loss_pct": 1.0,
    "allow_martingale": False,
    "allow_live_rule_mutation": False,
    "champion_version": "V1.0-Audit",
    "challenger_version": "V1.1-ExitGuard-Shadow"
}

class FXPulseAIBrain:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trade_memory (
                    signal_id TEXT PRIMARY KEY,
                    symbol TEXT,
                    asset_class TEXT,
                    direction TEXT,
                    strategy TEXT,
                    regime TEXT,
                    session TEXT,
                    score REAL,
                    entry REAL,
                    sl REAL,
                    tp1 REAL,
                    tp2 REAL,
                    status TEXT,
                    realized_r REAL DEFAULT 0.0,
                    mfe_r REAL DEFAULT 0.0,
                    mae_r REAL DEFAULT 0.0,
                    exit_decision TEXT DEFAULT 'HOLD',
                    exit_reasons TEXT,
                    mistake_tags TEXT,
                    mistake_summary TEXT,
                    created_at TEXT,
                    closed_at TEXT
                )
            """)
            conn.commit()

    def record_signal(self, sig: dict):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR IGNORE INTO trade_memory (
                    signal_id, symbol, asset_class, direction, strategy, regime,
                    session, score, entry, sl, tp1, tp2, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                sig.get("id"),
                sig.get("symbol"),
                sig.get("category", "Forex"),
                sig.get("direction"),
                sig.get("strategy", "Strategy A"),
                sig.get("regime", "Trending"),
                sig.get("session", "Unknown"),
                float(sig.get("score", 70)),
                float(sig.get("entry", 0)),
                float(sig.get("sl", 0)),
                float(sig.get("tp1", 0)),
                float(sig.get("tp2", 0)),
                sig.get("status", "PENDING"),
                sig.get("timestamp", datetime.now(timezone.utc).isoformat())
            ))
            conn.commit()

    def update_excursion_and_status(self, sig: dict):
        """Updates MFE, MAE, status, and runs post-trade mistake analysis when closed."""
        sig_id = sig.get("id")
        status = sig.get("status", "ACTIVE")
        realized_r = float(sig.get("realized_r", 0.0))
        mfe_r = float(sig.get("mfe_r", 0.0))
        mae_r = float(sig.get("mae_r", 0.0))
        exit_decision = sig.get("exit_decision", "HOLD")
        exit_reasons = json.dumps(sig.get("exit_reasons", []))

        mistake_tags = []
        mistake_summary = ""
        closed_at = None

        if status in ("TP1_HIT", "TP2_HIT", "SL_HIT", "EXPIRED", "CLOSED_EARLY"):
            closed_at = datetime.now(timezone.utc).isoformat()
            mistake_tags, mistake_summary = self.analyze_completed_trade(sig, mfe_r, mae_r, realized_r)

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE trade_memory
                SET status = ?, realized_r = ?, mfe_r = ?, mae_r = ?,
                    exit_decision = ?, exit_reasons = ?, mistake_tags = ?,
                    mistake_summary = ?, closed_at = COALESCE(closed_at, ?)
                WHERE signal_id = ?
            """, (
                status, realized_r, mfe_r, mae_r, exit_decision, exit_reasons,
                json.dumps(mistake_tags), mistake_summary, closed_at, sig_id
            ))
            conn.commit()

    def analyze_completed_trade(self, sig: dict, mfe_r: float, mae_r: float, realized_r: float):
        """Deterministic Post-Trade Mistake Analyzer (Zero AI token cost)."""
        tags = []
        notes = []
        status = sig.get("status")
        session = sig.get("session", "")

        if status == "SL_HIT":
            if mfe_r >= 1.0:
                tags.append("REVERSAL_BEFORE_TP")
                notes.append(f"Reached +{round(mfe_r, 2)}R before reversing to SL; candidate for partial/BE protection.")
            elif mfe_r < 0.2:
                tags.append("IMMEDIATE_REJECTION_OR_LATE_ENTRY")
                notes.append("Minimal favorable move (<0.2R); entry likely chased or false BOS.")
            if "Asian" in session:
                tags.append("ASIAN_SESSION_CHOP")
                notes.append("Loss occurred during low-liquidity Asian session.")
            if sig.get("exit_decision") == "EXIT_RECOMMENDED":
                tags.append("EARLY_EXIT_SIGNAL_VALIDATED")
                notes.append("Smart Exit Protection warned before full SL hit.")

        elif status in ("TP1_HIT", "TP2_HIT"):
            if sig.get("exit_decision") == "EXIT_RECOMMENDED":
                tags.append("PREMATURE_EXIT_WARNING")
                notes.append("Early exit triggered on a trade that eventually reached TP.")
            else:
                tags.append("CLEAN_EXECUTION")
                notes.append(f"Clean structural follow-through (MAE: -{round(mae_r, 2)}R).")

        elif status == "EXPIRED":
            tags.append("UNFILLED_PULLBACK")
            notes.append("Price did not retrace to entry zone within 4h window.")

        return tags, " ".join(notes) if notes else "Standard trade outcome logged."

    def export_dashboard_state(self):
        """Generates brain_state.json for the FXPulse AI Brain dashboard section."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM trade_memory").fetchall()

        total_tracked = len(rows)
        closed_trades = [r for r in rows if r["status"] in ("TP1_HIT", "TP2_HIT", "SL_HIT", "CLOSED_EARLY")]
        mistakes_investigated = sum(1 for r in closed_trades if r["status"] == "SL_HIT")

        # Strategy & Session Aggregation
        strat_stats = {}
        session_stats = {}
        mistake_counts = {}

        for r in closed_trades:
            st = r["strategy"] or "Unknown"
            sess = r["session"] or "Unknown"
            r_val = float(r["realized_r"] or 0.0)
            win = 1 if r_val > 0 else 0

            strat_stats.setdefault(st, {"trades": 0, "wins": 0, "total_r": 0.0})
            strat_stats[st]["trades"] += 1
            strat_stats[st]["wins"] += win
            strat_stats[st]["total_r"] = round(strat_stats[st]["total_r"] + r_val, 2)

            session_stats.setdefault(sess, {"trades": 0, "wins": 0, "total_r": 0.0})
            session_stats[sess]["trades"] += 1
            session_stats[sess]["wins"] += win
            session_stats[sess]["total_r"] = round(session_stats[sess]["total_r"] + r_val, 2)

            for tag in json.loads(r["mistake_tags"] or "[]"):
                mistake_counts[tag] = mistake_counts.get(tag, 0) + 1

        best_strat = max(strat_stats.items(), key=lambda x: x[1]["total_r"])[0] if strat_stats else "Collecting Data (30d)"
        weakest_strat = min(strat_stats.items(), key=lambda x: x[1]["total_r"])[0] if strat_stats else "Collecting Data (30d)"

        state = {
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "learning_mode": RISK_GUARDIAN_LIMITS["mode"],
            "guardian": RISK_GUARDIAN_LIMITS,
            "metrics": {
                "total_signals_memorized": total_tracked,
                "closed_trades_analyzed": len(closed_trades),
                "mistakes_investigated": mistakes_investigated,
                "best_strategy": best_strat,
                "weakest_strategy": weakest_strat,
                "target_sample_size": 100
            },
            "strategy_performance": strat_stats,
            "session_performance": session_stats,
            "mistake_breakdown": mistake_counts,
            "recent_lessons": [
                {
                    "symbol": r["symbol"],
                    "direction": r["direction"],
                    "status": r["status"],
                    "realized_r": r["realized_r"],
                    "summary": r["mistake_summary"]
                }
                for r in reversed(closed_trades[-6:])
            ]
        }

        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        return state
