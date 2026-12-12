from time import perf_counter
from uuid import UUID

from prometheus_client import Histogram
from psycopg.types.json import Jsonb

from .context import StationGraph
from .db import event
from .retrieval import load_views

DATABASE_SECONDS = Histogram("retrace_match_database_seconds", "PostgreSQL ranking reads")
MATCH_SECONDS = Histogram("retrace_match_total_seconds", "Full match computation and writes")


class Matcher:
    def __init__(self, catalog, ranker, k):
        self.catalog = catalog
        self.ranker = ranker
        self.k = k
        self.last_ms = {}

    @MATCH_SECONDS.time()
    def forward(self, conn, report_id: UUID):
        start = perf_counter()
        report = load_views(conn, {report_id}).get(report_id)
        if not report:
            return
        candidates = self.catalog.candidates("found", report.vectors, self.k)
        started_db = perf_counter()
        items = list(load_views(conn, candidates).values())
        graph = StationGraph.from_db(conn)
        db_ms = (perf_counter() - started_db) * 1000
        DATABASE_SECONDS.observe(db_ms / 1000)
        started_rank = perf_counter()
        results = self.ranker.rank(report, items, graph)
        rank_ms = (perf_counter() - started_rank) * 1000
        # Preserve older rows so their claims retain referential integrity.
        conn.execute("""UPDATE candidate_matches SET state='no_reliable_match',probability=NULL WHERE report_id=%s
                        AND state<>'no_reliable_match'""", (report_id,))
        for place, row in enumerate(results[:20]):
            item_id = row.item.row["id"]
            diagnostics = dict(row.values)
            if reason := getattr(row, "decision_reason", None):
                diagnostics["decision_reason"] = reason
            conn.execute("""INSERT INTO candidate_matches
                (report_id,item_id,score,probability,state,features,contributions)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (report_id,item_id) DO UPDATE
                SET score=excluded.score,probability=excluded.probability,state=excluded.state,
                    features=excluded.features,contributions=excluded.contributions,generated_at=now()""",
                (report_id, item_id, row.score, row.probability, row.state, Jsonb(diagnostics), Jsonb(row.contributions)))
            if place == 0 and row.state != "no_reliable_match":
                event(conn, "candidate.matched", f"match:{report_id}:{item_id}",
                      {"report_id": str(report_id), "item_id": str(item_id)})
        self.last_ms = {**self.catalog.last_ms, "rank": rank_ms, "database_reads": db_ms,
                        "match_total": (perf_counter() - start) * 1000}

    def reverse(self, conn, found_id: UUID):
        item = load_views(conn, {found_id}).get(found_id)
        if item:
            for report_id in sorted(self.catalog.candidates("report", item.vectors, self.k)):
                # Reuse forward scoring and top-two ambiguity checks for each affected report.
                # Give it its own transaction and retry budget by enqueuing it.
                event(conn, "match.forward", f"reverse:{found_id}:{report_id}", {"entry_id": str(report_id)})
