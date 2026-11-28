"""Story-driven continuation on the exact accepted manuscript and approved plans.

This is an editorial judgment, never a word-count calculation or world effect.
The ordinary editorial approval and independent final blind readings still apply.
"""

from ..contracts.registry import validate_contract
from ..domain.canonical import canonical_bytes, fingerprint
from .authorization import Principal
from .kernel import require
from .planning import PlanningService
from .production_pipeline import _artifact, _current_owner
from .volume_successor import _selected

INLINE_PRIOR_MAX_BYTES = 64 * 1024

def _key(branch):
    return "STORY_COMPLETION:" + branch


def intake_source(kernel, repo, owner, cursor):
    return kernel._prior(repo, owner, cursor["world_ref"]["work_id"], "P6_IDEA_PROVENANCE", "initial", {})


def plan_commitments(kernel, repo, work, plan_ref):
    plan = kernel.artifact(repo, plan_ref, work, kind="PLAN_REVISION")["payload"]
    contract_ref = plan["volume_contract_ref"]
    contract = kernel.artifact(repo, contract_ref, work, kind="VOLUME_CONTRACT")["payload"]
    return [
        *({"source_ref": plan_ref, "source_path": f"/nodes/{i}/goal", "commitment": node["goal"]}
          for i, node in enumerate(plan["nodes"])),
        *({"source_ref": contract_ref, "source_path": f"/protected_commitments/{i}/description",
           "commitment": item["description"]} for i, item in enumerate(contract["protected_commitments"])),
    ]


def _selected_release(kernel, repo, wr, release_ref):
    from .release import manifest_digest

    work = wr["work_id"]
    record = kernel.artifact(repo, release_ref, work, kind="RELEASE_RECORD")["payload"]
    require(_selected(repo, work, "RELEASE:" + record["volume_id"]) == release_ref,
            "RELEASE_SELECTION_CONFLICT", "An earlier story volume release changed")
    manifest = kernel.artifact(repo, record["manifest_ref"], work, kind="RELEASE_MANIFEST")["payload"]
    require(manifest["world_ref"]["branch_id"] == wr["branch_id"]
            and repo.ancestor(manifest["world_ref"], wr)
            and manifest["release_id"] == record["release_id"]
            and manifest["manifest_sha256"] == manifest_digest(manifest)
            and fingerprint(record) == release_ref["sha256"]
            and fingerprint(manifest) == record["manifest_ref"]["sha256"],
            "INVALID_EVIDENCE", "Earlier release is outside this story cut or its digest changed")
    return record, manifest


def _historical_volume_read(kernel, repo, work, release_ref, record, manifest):
    """Use the exact approved full-volume reading as live completion context."""
    approval_ref = record["editorial_approval_ref"]
    approval = kernel.artifact(repo, approval_ref, work, kind="EDITORIAL_APPROVAL")["payload"]
    binding = approval["binding"]
    require(fingerprint(approval) == approval_ref["sha256"]
            and approval["approval"]["subject_sha256"] == fingerprint(binding)
            and approval["approval"]["disposition"] == "ACCEPTED"
            and binding["world_ref"] == manifest["world_ref"]
            and binding["plan_ref"] == record["plan_ref"]
            and binding["ordered_draft_refs"] == record["ordered_draft_refs"]
            and binding["ordered_acceptance_refs"] == record["ordered_acceptance_refs"],
            "INVALID_EVIDENCE", "Earlier prose requires approval of its exact released edition")
    text_refs = [item["artifact_ref"] for item in manifest["ordered_artifacts"]]
    drafts = [kernel.artifact(repo, ref, work, kind="NARRATIVE_DRAFT")["payload"]
              for ref in record["ordered_draft_refs"]]
    require(text_refs == [draft["text_ref"] for draft in drafts],
            "INVALID_EVIDENCE", "Earlier release differs from the approved original text")
    for report_ref in approval["review_refs"]:
        report = kernel.artifact(repo, report_ref, work, kind="REVIEW_REPORT")["payload"]
        submission = report["submission"]
        if submission["scale"] != "VOLUME" or submission["dimension"] != "LITERARY":
            continue
        reviewer = Principal(report["grant_id"], report["principal_id"])
        require(report["coverage_complete"] and submission["coverage_refs"]
                and submission["scope_draft_refs"] == record["ordered_draft_refs"]
                and submission["binding"] == binding and report["binding_sha256"] == fingerprint(binding)
                and fingerprint(report) == report_ref["sha256"]
                and kernel._prior(repo, reviewer, work, "REVIEW_SUBMIT",
                                  submission["idempotency_key"], submission) == report_ref,
                "READING_COVERAGE_INCOMPLETE", "Earlier release lacks a complete signed reading")
        return {"release_ref": release_ref, "manifest_ref": record["manifest_ref"], "approval_ref": approval_ref,
                "report_ref": report_ref, "scene_count": len(text_refs), "summary": submission["summary"]}
    require(False, "READING_COVERAGE_INCOMPLETE", "Earlier release lacks a full-volume literary review")


def source_packet(kernel, repo, owner, cursor, binding):
    """Freeze approved commitments and the exact evidence for preceding releases."""
    wr = binding["world_ref"]
    source = intake_source(kernel, repo, owner, cursor)
    require(source, "VIEW_DENIED", "Story continuation requires the registered native story design")
    plan_ref = binding["plan_ref"]
    design_ref = source["design_ref"]
    design = kernel.artifact(repo, design_ref, wr["work_id"], kind="INITIAL_STORY_DESIGN")["payload"]
    commitments = [{"source_ref": design_ref, "source_path": "/storyline", "commitment": design["storyline"]}]
    commitments += [{"source_ref": design_ref, "source_path": f"/chapter_goals/{index}", "commitment": goal}
                    for index, goal in enumerate(design["chapter_goals"])]
    plans = set()

    def include_plan(ref):
        if ref["artifact_revision_id"] in plans:
            return
        plans.add(ref["artifact_revision_id"])
        commitments.extend(plan_commitments(kernel, repo, wr["work_id"], ref))

    include_plan(plan_ref)
    earlier = []
    previous_size = 0
    for release_ref in cursor["release_refs"]:
        record, manifest = _selected_release(kernel, repo, wr, release_ref)
        include_plan(record["plan_ref"])
        earlier.append((release_ref, record, manifest))
        for item in manifest["ordered_artifacts"]:
            obj = repo.one("objects", {"hash": item["artifact_ref"]["sha256"]})
            require(obj, "INVALID_EVIDENCE", "Earlier release text object is unavailable")
            previous_size += obj["size"]
    packet = {"version": 1, "run_id": cursor["run_id"], "checkpoint_ref": cursor["last_checkpoint"],
              "binding": binding, "commitments": commitments, "previous_passages": []}
    inline_limit = min(INLINE_PRIOR_MAX_BYTES, int(cursor["allowance"]["token_reservation"]) // 8)
    if previous_size <= inline_limit:
        for release_ref, _, manifest in earlier:
            for item in manifest["ordered_artifacts"]:
                ref = item["artifact_ref"]
                kernel.artifact(repo, ref, wr["work_id"], kind="TEXT")
                packet["previous_passages"].append({"release_ref": release_ref, "text_ref": ref,
                                                    "text": kernel.objects.read(ref["sha256"]).decode("utf-8")})
    if earlier and (previous_size > inline_limit or len(canonical_bytes(packet["previous_passages"])) > inline_limit):
        packet.update(version=2, previous_passages=[],
                      previous_volume_readings=[_historical_volume_read(kernel, repo, wr["work_id"], ref, record, manifest)
                                                for ref, record, manifest in earlier])
    packet["instruction"] = (
        "逐篇阅读本次全部原稿，并按版本核对前卷材料和已批准的剧情承诺。历史阅读记录保留该卷原文清单和完整阅读回执。"
        "判断核心冲突、人物选择与结局承诺是否落实。允许成立的开放结局。"
    )
    return packet


def record(kernel, repo, owner, cursor, state, task, evidence, output):
    """Only the normal, audited task delivery can create a completion decision."""
    validate_contract("StoryCompletionAdvice", output, "production_profile")
    wr = state["binding"]["world_ref"]
    packet_ref = state["jobs"][state["index"]]["story_sources_ref"]
    packet = kernel.artifact(repo, packet_ref, wr["work_id"], kind="STORY_COMPLETION_SOURCES")["payload"]
    require(packet["binding"] == state["binding"] and packet["run_id"] == cursor["run_id"]
            and packet["checkpoint_ref"] == cursor["last_checkpoint"]
            and task["role_id"] == "chief_editor" and task["task_kind"] == "editorial_decision"
            and kernel.artifact(repo, evidence["output_ref"], wr["work_id"], kind="AGENT_CANDIDATE")["payload"] == output,
            "INVALID_EVIDENCE", "Story judgment belongs to another frozen manuscript")
    if packet["version"] == 2:
        readings = packet["previous_volume_readings"]
        require([item["release_ref"] for item in readings] == cursor["release_refs"],
                "RELEASE_SELECTION_CONFLICT", "Earlier story release inputs changed")
        for item in readings:
            _selected_release(kernel, repo, wr, item["release_ref"])
    findings = output["unfulfilled_commitments"]
    require(bool(findings) == (output["decision"] == "CONTINUE"), "INVALID_EVIDENCE",
            "Continuation requires an evidenced unfinished story commitment")
    seen = set()
    for finding in findings:
        source = {key: finding[key] for key in ("source_ref", "source_path", "commitment")}
        require(source in packet["commitments"] and finding["draft_ref"] in state["binding"]["ordered_draft_refs"],
                "INVALID_EVIDENCE", "Continuation is not grounded in this approved plan and manuscript")
        draft = kernel.artifact(repo, finding["draft_ref"], wr["work_id"], kind="NARRATIVE_DRAFT")["payload"]
        prose = kernel.objects.read(draft["text_ref"]["sha256"]).decode("utf-8")
        require(prose.count(finding["quote"]) == 1 and fingerprint(source) not in seen,
                "INVALID_EVIDENCE", "Unfinished story evidence must locate one original passage without repetition")
        seen.add(fingerprint(source))
    data = {"version": 1, "run_id": cursor["run_id"], "checkpoint_ref": cursor["last_checkpoint"],
            "binding": state["binding"], "sources_ref": packet_ref, "task_id": task["task_id"],
            "generation": task["generation"], "attempt_id": evidence["attempt_id"],
            "candidate_ref": evidence["output_ref"], "advice": output}
    ref = _artifact(kernel, repo, wr["work_id"], owner, "STORY_COMPLETION_DECISION", data)
    PlanningService(kernel)._select(repo, wr, _key(wr["branch_id"]), ref)
    kernel._receipt(repo, owner, wr, "STORY_COMPLETION", task["task_id"],
                    {"candidate_ref": evidence["output_ref"], "sources_ref": packet_ref}, {"decision_ref": ref})
    repo.outbox("story.completion.decided", "artifact", ref["artifact_revision_id"],
                {"world_ref": wr, "decision_ref": ref, "decision": output["decision"]},
                "story-completion:" + ref["artifact_revision_id"])
    return ref


def current_decision(kernel, repo, cursor):
    """A judgment expires when its accepted chapter prefix or actual edition changes."""
    wr = cursor["world_ref"]
    ref = _selected(repo, wr["work_id"], _key(wr["branch_id"]))
    if not ref:
        return None
    data = kernel.artifact(repo, ref, wr["work_id"], kind="STORY_COMPLETION_DECISION")["payload"]
    if data["run_id"] != cursor["run_id"] or data["checkpoint_ref"] != cursor["last_checkpoint"]:
        return None
    from .frozen_editing import _state

    state = _state(kernel, repo, wr["work_id"], wr["branch_id"])
    if not state or state["binding"] != data["binding"]:
        return None
    require(state.get("story_completion_ref") == ref,
            "INVALID_EVIDENCE", "Story decision is not selected for the exact accepted edition")
    task = repo.one("tasks", {"task_id": data["task_id"], "work_id": wr["work_id"], "branch_id": wr["branch_id"]})
    owner = _current_owner(kernel, repo, cursor)
    receipt = kernel._prior(repo, owner, wr["work_id"], "STORY_COMPLETION", data["task_id"],
                            {"candidate_ref": data["candidate_ref"], "sources_ref": data["sources_ref"]})
    require(task and task["role_id"] == "chief_editor" and task["task_kind"] == "editorial_decision"
            and task["state"] == "ACCEPTED" and task["generation"] == data["generation"]
            and kernel.artifact(repo, data["candidate_ref"], wr["work_id"], kind="AGENT_CANDIDATE")["payload"] == data["advice"]
            and receipt == {"decision_ref": ref}, "INVALID_EVIDENCE", "Story judgment lacks formal accepted delivery")
    return {"decision_ref": ref, **data}


def require_complete(kernel, repo, cursor):
    owner = _current_owner(kernel, repo, cursor)
    if intake_source(kernel, repo, owner, cursor):
        decision = current_decision(kernel, repo, cursor)
        require(decision and decision["advice"]["decision"] == "COMPLETE", "STORY_COMPLETION_REQUIRED",
                "The exact final manuscript needs an independent, source-backed story-completion judgment")
