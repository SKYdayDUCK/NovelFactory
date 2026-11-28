from types import SimpleNamespace

import pytest

from novel_factory.application.book_review import _require_edition_lineage
from novel_factory.domain.errors import DomainError


def test_changed_final_volume_requires_assessed_checkpoint_in_same_run_and_branch():
    old = {"work_id": "book", "branch_id": "main", "revision": 1}
    wr = {**old, "revision": 2}
    first, revised, last = [{"artifact_revision_id": i} for i in ("first", "revised", "last")]
    base = {"run_id": "run", "series_id": "series", "world_ref": wr}
    history = {"first": {**base, "world_ref": old}, "revised": {**base, "parent_checkpoint": first},
               "last": {**base, "previous": revised}}
    kernel = SimpleNamespace(artifact=lambda repo, ref, work, kind: {"payload": history[ref["artifact_revision_id"]]})
    repo = SimpleNamespace(ancestor=lambda a, b: a == old and b == wr)
    prior = {"world_ref": old, "final_volume_id": "vol1", "last_checkpoint": first}
    request = {"world_ref": wr, "volume_id": "vol2"}
    cursor = {**base, "last_checkpoint": last}
    _require_edition_lineage(kernel, repo, prior, request, cursor)
    for separate in ({"run_id": "other"}, {"series_id": "other"}, {"world_ref": {**wr, "branch_id": "parallel"}},
                     {"previous": None}):
        history["last"] = {**base, "previous": revised, **separate}
        with pytest.raises(DomainError) as error:
            _require_edition_lineage(kernel, repo, prior, request, cursor)
        assert error.value.code == "REVIEW_SELECTION_CONFLICT"
