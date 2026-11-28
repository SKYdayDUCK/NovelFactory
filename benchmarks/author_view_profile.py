"""Profile author subject lookup and a one-hop graph on isolated PostgreSQL 17.

Run from the repository root with the project's Python environment and ``src``
on PYTHONPATH:

    python scripts/with_postgres.py --migrate -- python -m benchmarks.author_view_profile \
        --entities 5000 --repeats 7 --output /tmp/nf-author-view.json

This fixture has no accepted events. The output contains service timings, not
browser measurements or the full workload defined in the GUI planning document.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import tempfile
from hashlib import sha256
from inspect import getfile
from pathlib import Path
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError

from novel_factory.application.author_projection import AuthorProjectionCache
from novel_factory.application.kernel import Kernel
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.fixtures import entity_value, point
from novel_factory.infrastructure.database import Database
from novel_factory.infrastructure.objects import ObjectStore
from novel_factory.infrastructure.repository import KernelRepository

FIXTURE_NAMESPACE = "nf-author-view-profile-v1"
RELATIONS_PER_ITEM = 4


def make_world(kernel, count):
    owner = str(uuid5(NAMESPACE_URL, FIXTURE_NAMESPACE + ":holder"))
    items = [
        str(uuid5(NAMESPACE_URL, f"{FIXTURE_NAMESPACE}:item:{index}")) for index in range(count)
    ]
    entities = {
        item: {
            "entity_id": item,
            "entity_kind": "ITEM",
            "name": f"Entity {index}",
            "created_at": point(0),
        }
        for index, item in enumerate(items)
    }
    entities[owner] = {
        "entity_id": owner,
        "entity_kind": "CHARACTER",
        "name": "Holder",
        "created_at": point(0),
    }
    relations = [
        {
            "subject_id": item,
            "predicate": "legal_owner",
            "object_value": entity_value(owner),
            "valid_time": {
                "start": point(2 * segment),
                "end": point(2 * segment + 2),
                "bounds": "[)",
            },
        }
        for item in items
        for segment in range(RELATIONS_PER_ITEM)
    ]
    world = kernel.bootstrap_work(
        "TEST_ONLY:author-view-profile",
        {"entities": entities, "relations": relations},
        frontiers={entity: point(2 * RELATIONS_PER_ITEM + 1) for entity in entities},
    )
    return world, items[0], owner


def summarize(samples):
    ordered = sorted(samples)
    return {
        "samples_ms": samples,
        "median_ms": round(statistics.median(samples), 3),
        "sample_p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
    }


def source_hashes():
    paths = [Path(__file__)] + [
        Path(getfile(source))
        for source in (
            AuthorProjectionCache,
            Kernel,
            WorldQueryService,
            WorldDraftService,
            KernelRepository,
        )
    ]
    return {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}


def cpu_model():
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8").splitlines():
            label, _, value = line.partition(":")
            if label.strip() == "model name":
                return value.strip()
    return platform.processor() or platform.machine()


def extend_bootstrap_timeout(connection):
    connection.exec_driver_sql("SET LOCAL statement_timeout = '180s'")


def measure(kernel, world, seed, holder, repeats, direction, item_count):
    world_ref = world["world_ref"]
    work_id, branch_id = world_ref["work_id"], world_ref["branch_id"]
    principal = kernel.issue_grant(
        world["principal"],
        work_id,
        role_id="human_editor",
        branch_ids=[branch_id],
        capabilities=["READ", "GRAPH_READ"],
        planes=["PLAN", "WORLD"],
        max_story_time=FULL_STORY,
    )["principal"]
    # A fresh Kernel has no verified snapshot or author projection cache.
    desk = WorldDraftService(Kernel(kernel.db, kernel.objects), principal, work_id, branch_id)
    query = {
        "world_ref": world_ref,
        "knowledge_cut": {"plane": "WORLD"},
        "subject_time": {"kind": "POINT", "at": point(1)},
        "query": {
            "kind": "NEIGHBORHOOD",
            "seed_ids": [holder if direction == "BOTH" else seed],
            "predicates": ["legal_owner"],
            "direction": direction,
            "max_hops": 1,
            "max_edges": 50,
        },
        "page_size": 30,
    }
    search = {"search": "Entity", "world_ref": world_ref}
    start = perf_counter()
    initial = desk.world_subjects(**search)
    cold_ms = round((perf_counter() - start) * 1000, 3)
    if (
        initial["world_ref"] != world_ref
        or not initial["subjects"]
        or initial["subjects"][0]["entity_id"] != seed
    ):
        raise RuntimeError("Subject lookup did not return the expected first match")
    samples = {"subjects": [], "graph": [], "subjects_then_graph": []}
    for _ in range(repeats):
        start = perf_counter()
        subjects = desk.world_subjects(**search)
        middle = perf_counter()
        graph = desk.world_query(**query)
        end = perf_counter()
        samples["subjects"].append(round((middle - start) * 1000, 3))
        samples["graph"].append(round((end - middle) * 1000, 3))
        samples["subjects_then_graph"].append(round((end - start) * 1000, 3))
        if subjects != initial or graph["world_ref"] != world_ref:
            raise RuntimeError("Author read changed its fixed cut")
        edges = graph["payload"]["relations"]
        expected = min(item_count, query["page_size"]) if direction == "BOTH" else 1
        if (len(edges) != expected or any(edge["object_value"] != entity_value(holder) for edge in edges)
                or (direction == "OUTGOING" and edges[0]["subject_id"] != seed)):
            raise RuntimeError("Graph did not return the expected active relation")
    return {
        "cold_application_subjects_ms": cold_ms,
        "paired_repeated_reads": {name: summarize(values) for name, values in samples.items()},
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--entities", type=int, default=5000, help="Item count, plus one shared holder"
    )
    parser.add_argument("--repeats", type=int, default=7, help="Measured subject/graph pairs")
    parser.add_argument("--direction", choices=("OUTGOING", "BOTH"), default="OUTGOING",
                        help="BOTH uses the shared holder as the seed for incoming edges")
    parser.add_argument("--output", type=Path, required=True, help="Write the JSON report here")
    args = parser.parse_args()
    if not 1 <= args.entities <= 50_000 or not 1 <= args.repeats <= 100:
        parser.error("Expected 1–50,000 items and 1–100 repeats")
    url = os.environ.get("NF_TEST_DATABASE_URL")
    if not url:
        parser.error(
            "Run inside scripts/with_postgres.py or supply an isolated NF_TEST_DATABASE_URL"
        )

    hashes = source_hashes()
    stage = "environment inspection"
    try:
        db = Database(url, pool_size=5)
        try:
            with db.engine.connect() as conn:
                if int(conn.scalar(text("SHOW server_version_num"))) // 10_000 != 17:
                    parser.error("This profile requires PostgreSQL 17")
                postgres = conn.scalar(text("SELECT version()"))
                settings = {
                    name: conn.scalar(text(f"SHOW {name}"))
                    for name in (
                        "statement_timeout",
                        "lock_timeout",
                        "shared_buffers",
                        "fsync",
                        "synchronous_commit",
                    )
                }
            with tempfile.TemporaryDirectory(prefix="nf-author-view-profile-") as objects:
                kernel = Kernel(db, ObjectStore(objects))
                stage = "synthetic world bootstrap"
                event.listen(db.engine, "begin", extend_bootstrap_timeout)
                try:
                    start = perf_counter()
                    world, seed, holder = make_world(kernel, args.entities)
                    bootstrap_ms = round((perf_counter() - start) * 1000, 3)
                finally:
                    event.remove(db.engine, "begin", extend_bootstrap_timeout)
                stage = "author reads"
                timings = measure(kernel, world, seed, holder, args.repeats, args.direction, args.entities)
                with db.engine.connect() as conn:
                    snapshot_bytes = conn.scalar(
                        text("""
                        SELECT octet_length(snapshot::text) FROM nf_revisions
                        WHERE work_id = :work_id AND branch_id = :branch_id
                          AND world_revision_id = :world_revision_id
                    """),
                        world["world_ref"],
                    )
        finally:
            db.close()
    except SQLAlchemyError as exc:
        # SQLAlchemy exception strings can include the complete bootstrap payload.
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        detail = f" (SQLSTATE {sqlstate})" if sqlstate else ""
        raise SystemExit(f"PostgreSQL failed during {stage}{detail}.") from None

    report = {
        "execution_kind": "SYNTHETIC_IN_PROCESS_AUTHOR_READS_REAL_POSTGRESQL",
        "source_sha256": hashes,
        "synthetic_bootstrap_ms": bootstrap_ms,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_model": cpu_model(),
            "logical_cpus": os.cpu_count(),
            "postgres": postgres,
            "settings": settings,
            "connection_pool_size": 5,
        },
        "workload": {
            "fixture_namespace": FIXTURE_NAMESPACE,
            "entities": args.entities + 1,
            "relations": args.entities * RELATIONS_PER_ITEM,
            "accepted_events": 0,
            "world_revisions": 1,
            "snapshot_json_bytes": snapshot_bytes,
            "graph_seeds": 1,
            "graph_hops": 1,
            "graph_direction": args.direction,
            "graph_edges_returned": min(args.entities, 30) if args.direction == "BOTH" else 1,
            "external_model_calls": 0,
        },
        "cache_note": (
            "Cold is a fresh application cache. PostgreSQL and OS buffers were not reset. "
            "Repeated pairs target the same exact world revision. Large cuts can bypass "
            "the application projection cache."
        ),
        "within_projection_cache_source_limit": snapshot_bytes
        <= AuthorProjectionCache.MAX_SOURCE_BYTES,
        "scope_note": (
            "Single-process sequential author calls. Fixture setup, HTTP, browser rendering "
            "and concurrency are outside the measurement. This is not an SLO test."
        ),
        **timings,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"output": str(args.output), "workload": report["workload"], **timings}, indent=2
        )
    )


if __name__ == "__main__":
    main()
