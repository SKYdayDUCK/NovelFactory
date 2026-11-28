"""Share verified author projections and a bounded number of large-world pages."""
from collections import OrderedDict, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock

from novel_factory.domain.canonical import canonical_bytes, fingerprint


@dataclass(frozen=True)
class AuthorProjection:
    cut: tuple[str, ...]
    witness: tuple[str, bytes]
    snapshot: Mapping
    relations_by_subject: Mapping
    relations_by_target: Mapping | None = None


class AuthorProjectionCache:
    # Keep small cuts in memory and bound the serialized pages of larger cuts.
    MAX_SOURCE_BYTES = 24 * 1024 * 1024
    MAX_PAGE_BYTES = 4 * 1024 * 1024
    MAX_PAGES = 64
    MAX_TIMELINE_BYTES = 16 * 1024 * 1024
    MAX_TIMELINE_ENTITIES = 100_000
    MAX_TIMELINE_RELATIONS = 10_000
    MAX_EVENT_COGNITIONS = 10_000

    def __init__(self):
        self._latest = None
        self._timeline = None
        self._pages = OrderedDict()
        self._page_bytes = 0
        self._page_lock = Lock()

    @staticmethod
    def _cut(world_ref):
        return tuple(world_ref[key] for key in ("work_id", "branch_id", "world_revision_id"))

    @staticmethod
    def _metadata(row):
        return fingerprint({key: row[key] for key in ("frontiers", "provenance", "manifest_hash")})

    def sample_page(self, repo, world_ref, key):
        cache_key = (self._cut(world_ref), key)
        with self._page_lock:
            entry = self._pages.get(cache_key)
        if entry is None:
            return None
        live = repo.author_projection_witness(world_ref)
        witness, metadata, page = entry
        if not live or witness != (live["state_hash"], live["snapshot_sha"]):
            return None
        return page if self._metadata(live) == metadata else None

    def remember_page(self, world_ref, key, revision, page):
        witness = revision.get("author_page_witness")
        if witness is None or len(page) > self.MAX_PAGE_BYTES:
            return
        cache_key = (self._cut(world_ref), key)
        entry = (witness, self._metadata(revision), page)
        with self._page_lock:
            previous = self._pages.pop(cache_key, None)
            self._page_bytes += len(page) - (len(previous[2]) if previous is not None else 0)
            self._pages[cache_key] = entry
            while self._page_bytes > self.MAX_PAGE_BYTES or len(self._pages) > self.MAX_PAGES:
                self._page_bytes -= len(self._pages.popitem(last=False)[1][2])

    def sample(self, kernel, repo, world_ref, *, timeline_subjects=None, include_cognitions=False):
        cut = self._cut(world_ref)
        latest = self._latest
        compact = self._timeline
        if (latest is None or latest.cut != cut) and timeline_subjects is not None and compact is not None:
            subjects, cached = compact
            if ((not timeline_subjects or subjects.issuperset(timeline_subjects))
                    and (not include_cognitions or "cognitions" in cached.snapshot)):
                latest = cached
        if latest is not None and latest.cut == cut:
            meta = repo.author_projection_witness(world_ref)
            if meta and latest.witness == (meta["state_hash"], meta.pop("snapshot_sha")):
                return cut, meta, latest
        return cut, kernel._sample_revision(repo, world_ref), None

    def finish(self, kernel, sample):
        cut, row, cached = sample
        if cached is not None:
            from .simulation import verify_schedule_revision

            verify_schedule_revision(row)
            return {**row, "snapshot": cached.snapshot, "relations_by_subject": cached.relations_by_subject,
                    "relations_by_target": cached.relations_by_target}
        revision, witness, source_bytes = kernel._verify_revision(row)
        if witness is not None and source_bytes <= self.MAX_SOURCE_BYTES:
            adjacency = defaultdict(list)
            incoming = defaultdict(list)
            for relation in revision["snapshot"]["relations"]:
                adjacency[relation["subject_id"]].append(relation)
                value = relation["object_value"]
                if relation["plane"] == "WORLD" and value["kind"] == "ENTITY":
                    incoming[value["entity_id"]].append(relation)

            def sorted_groups(groups):
                return {key: tuple(sorted(rows, key=lambda row: row["relation_id"])) for key, rows in groups.items()}

            grouped, targets = sorted_groups(adjacency), sorted_groups(incoming)
            self._latest = AuthorProjection(cut, witness, revision["snapshot"], grouped, targets)
            revision["relations_by_subject"] = grouped
            revision["relations_by_target"] = targets
        elif witness is not None:
            revision["author_page_witness"] = witness
        return revision

    def remember_world_timeline(self, world_ref, revision, assertion_subjects):
        witness = revision.get("author_page_witness")
        if witness is None:
            return
        source = revision["snapshot"]
        if len(source["entities"]) > self.MAX_TIMELINE_ENTITIES:
            return
        grouped = defaultdict(list)
        if assertion_subjects:
            subjects = set(assertion_subjects)
            count = 0
            for relation in source["relations"]:
                if (relation["subject_id"] in subjects and relation["plane"] == "WORLD"
                        and relation["origin"]["kind"] == "RECORD"):
                    count += 1
                    if count > self.MAX_TIMELINE_RELATIONS:
                        return
                    grouped[relation["subject_id"]].append(relation)
        entities = {key: {field: value[field] for field in ("entity_id", "name", "entity_kind", "scope_id") if field in value}
                    for key, value in source["entities"].items()}
        size = len(canonical_bytes([entities, dict(grouped)]))
        if size > self.MAX_TIMELINE_BYTES:
            return
        snapshot = {"entities": entities}
        cognitions = source.get("cognitions", [])
        remaining = self.MAX_TIMELINE_BYTES - size - 2
        if remaining >= 0 and len(cognitions) <= self.MAX_EVENT_COGNITIONS:
            for cognition in cognitions:
                remaining -= len(canonical_bytes(cognition)) + 1
                if remaining < 0:
                    break
            else:
                snapshot["cognitions"] = cognitions
        # Event details still read the exact selected event and filter cognition by grant.
        self._timeline = (frozenset(assertion_subjects), AuthorProjection(
            self._cut(world_ref), witness, snapshot, dict(grouped),
        ))
