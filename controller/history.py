
import json
import os
import sqlite3
import uuid

from datetime import datetime, timezone
from pathlib import Path

from collections import defaultdict
from statistics import mean, median

DEFAULT_DB_PATH = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "experiments.db"
)
def _percentile(values, percentile):
    """Calculate a linearly interpolated percentile."""
    if not values:
        return None

    values = sorted(values)

    if len(values) == 1:
        return values[0]

    position = (len(values) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower

    return (
        values[lower] * (1 - fraction)
        + values[upper] * fraction
    )


def get_experiment_stats(
    experiment=None,
    namespace=None,
    limit=100,
):
    """
    Aggregate the most recent experiment records.

    Recovery statistics include only recovered runs with a
    recorded recovery duration. Success rate includes all runs.
    """
    if limit < 1:
        raise ValueError("Statistics limit must be at least 1.")

    initialize_history()

    query = """
        SELECT experiment, namespace, result, recovery_seconds
        FROM experiments
        WHERE 1=1
    """
    parameters = []

    if experiment:
        query += " AND experiment = ?"
        parameters.append(experiment)

    if namespace:
        query += " AND namespace = ?"
        parameters.append(namespace)

    query += " ORDER BY completed_at DESC LIMIT ?"
    parameters.append(limit)

    with get_connection() as connection:
        rows = connection.execute(
            query,
            parameters,
        ).fetchall()

    groups = defaultdict(list)

    for row in rows:
        key = (row["experiment"], row["namespace"])
        groups[key].append(dict(row))

    summaries = []

    for (experiment_name, namespace_name), records in sorted(groups.items()):
        total_runs = len(records)

        recovered_runs = [
            record
            for record in records
            if record["result"] == "recovered"
        ]

        failed_runs = [
            record
            for record in records
            if record["result"] == "failed"
        ]

        durations = [
            record["recovery_seconds"]
            for record in recovered_runs
            if record["recovery_seconds"] is not None
        ]

        summaries.append({
            "experiment": experiment_name,
            "namespace": namespace_name,
            "total_runs": total_runs,
            "recovered_runs": len(recovered_runs),
            "failed_runs": len(failed_runs),
            "success_rate": (
                len(recovered_runs) / total_runs * 100
                if total_runs
                else 0
            ),
            "recovery_samples": len(durations),
            "mean": mean(durations) if durations else None,
            "median": median(durations) if durations else None,
            "p95": _percentile(durations, 0.95),
            "min": min(durations) if durations else None,
            "max": max(durations) if durations else None,
        })

    return summaries

def get_connection():
    db_path = Path(
        os.getenv("KRLAB_DB_PATH", str(DEFAULT_DB_PATH))
    )

    db_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(db_path, timeout=10)
    connection.row_factory = sqlite3.Row

    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")

    return connection


def initialize_history():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY,
                experiment TEXT NOT NULL,
                namespace TEXT NOT NULL,
                result TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT NOT NULL,
                recovery_seconds REAL,
                details TEXT NOT NULL,
                error TEXT
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_experiments_type_completed
            ON experiments(experiment, completed_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_experiments_namespace
            ON experiments(namespace)
        """)


def save_experiment_result(result):
    initialize_history()

    completed_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO experiments (
                id,
                experiment,
                namespace,
                result,
                started_at,
                completed_at,
                recovery_seconds,
                details,
                error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                result["experiment"],
                result.get("namespace", "krlab"),
                result.get("result", "unknown"),
                result.get("started_at"),
                completed_at,
                result.get("recovery_seconds"),
                json.dumps(result),
                None,
            ),
        )


def save_failed_experiment(
    experiment,
    namespace,
    error,
):
    initialize_history()

    completed_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO experiments (
                id,
                experiment,
                namespace,
                result,
                completed_at,
                details,
                error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                experiment,
                namespace,
                "failed",
                completed_at,
                json.dumps({"error": str(error)}),
                str(error),
            ),
        )


def get_experiment_history(
    experiment=None,
    namespace=None,
    limit=20,
):
    initialize_history()

    query = "SELECT * FROM experiments WHERE 1=1"
    parameters = []

    if experiment:
        query += " AND experiment = ?"
        parameters.append(experiment)

    if namespace:
        query += " AND namespace = ?"
        parameters.append(namespace)

    query += " ORDER BY completed_at DESC LIMIT ?"
    parameters.append(limit)

    with get_connection() as connection:
        rows = connection.execute(
            query,
            parameters,
        ).fetchall()

    return [dict(row) for row in rows]
