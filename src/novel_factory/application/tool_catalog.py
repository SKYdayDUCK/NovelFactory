"""Argument contracts for tools on a server-provisioned NF binding."""
from jsonschema import Draft202012Validator, FormatChecker

from novel_factory.domain.creative_review import RUBRICS
from novel_factory.domain.genre_profiles import AXES as _GENRE_AXES

from .external_story_completion import MAX_REPORT_BASE64_CHARS
from .prompt_schema import inline_schema as _inline_schema
from .story_history import TOPICS as _HISTORY_TOPICS


def object_schema(*, optional=(), **properties):
    return {"type": "object", "properties": properties, "required": [key for key in properties if key not in optional],
            "additionalProperties": False}


_LOOKUP = object_schema(optional=("at", "plane", "actor_id", "known_at"),
                        subject_id={"type": "string", "format": "uuid"},
                        predicate={"type": "string", "minLength": 1, "maxLength": 128},
                        at=_inline_schema("StoryPoint", "2.0"), plane={"enum": ["WORLD", "BELIEF"]},
                        actor_id={"type": "string", "format": "uuid"},
                        known_at=_inline_schema("StoryPoint", "2.0"))
_UUID = {"type": "string", "format": "uuid"}
_ARTIFACT = object_schema(artifact_id=_UUID, artifact_revision_id=_UUID,
                          sha256={"type": "string", "pattern": "^[a-f0-9]{64}$"})
_EVENT = object_schema(occurrence_id=_UUID, event_version_id=_UUID)
_REASON = {"type": "string", "minLength": 1, "maxLength": 10000}
_KEY = {"type": "string", "minLength": 1, "maxLength": 96}
_SPAN_OFFSET = {"type": "integer", "minimum": 0}
_REVIEW_OBSERVATION = object_schema(
    optional=("severity", "disposition", "speakers"),
    pattern={"enum": sorted({pattern for layer in RUBRICS.values() for pattern in layer})},
    start=_SPAN_OFFSET, end=_SPAN_OFFSET,
    reason={"type": "string", "minLength": 1, "maxLength": 2000},
    counterinterpretation={"type": "string", "minLength": 1, "maxLength": 2000},
    narrative_function={"type": "string", "minLength": 1, "maxLength": 1000},
    requested_change={"anyOf": [{"type": "string", "minLength": 1, "maxLength": 1000}, {"type": "null"}]},
    related_spans={"type": "array", "maxItems": 32,
                   "items": object_schema(text_ref=_ARTIFACT, start=_SPAN_OFFSET, end=_SPAN_OFFSET)},
    speakers={"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "string", "minLength": 1}},
    severity={"enum": ["NOTE", "MINOR", "MAJOR", "BLOCKER"]},
    disposition={"enum": ["QUESTION", "PREFERENCE", "PRESERVE"]},
)

_WORLD = _inline_schema("WorldRef", "2.0")
_EPOCH = {"type": "integer", "minimum": 0}
_INSTRUCTION = {"type": "string", "minLength": 1, "maxLength": 200000}
_GENERATION = {"type": "integer", "minimum": 1}
_UNTIL = {"type": "string", "format": "date-time"}
_REVIEW_REFS = {"type": "array", "maxItems": 32, "uniqueItems": True, "items": _ARTIFACT}
_EVALUATION_REFS = {"candidate_ref": _ARTIFACT, "engineering_report_ref": _ARTIFACT, "run_manifest_ref": _ARTIFACT}
_VERDICT = {"enum": ["APPROVE", "REJECT"]}
TITLE_LIMIT = 128
_NAME = {"type": "string", "minLength": 1, "maxLength": TITLE_LIMIT}
_TOOLS = {
    "nf_harness_metrics": ("Read measured creative workflow activity in the bound work, branch and time window.",
        object_schema(optional=("since", "until", "limit"), world_ref=_WORLD, since=_UNTIL, until=_UNTIL,
                      limit={"type": "integer", "minimum": 1, "maximum": 5000})),
    "nf_harness_instruction_propose": ("Freeze a scoped instruction and comparison using signed manuscript reviews.",
        object_schema(optional=("instructions", "material_order", "evaluation_report_refs"), world_ref=_WORLD,
                      task_id=_UUID, generation=_GENERATION, failure_report_refs={**_REVIEW_REFS, "minItems": 1},
                      success_report_refs=_REVIEW_REFS, evaluation_report_refs={**_REVIEW_REFS, "minItems": 1},
                      change_kind={"enum": ["ROLE_INSTRUCTIONS", "SKILL_INSTRUCTIONS", "CONTEXT_RECIPE", "REVIEW_RUBRIC"]},
                      quota=_inline_schema("Quota", "harness"), order_seed={"type": "integer", "minimum": 0,
                      "maximum": 2147483647}, repetitions={"type": "integer", "minimum": 1, "maximum": 32},
                      instructions={"type": "string", "minLength": 1, "maxLength": 16000},
                      material_order={"type": "array", "minItems": 1, "maxItems": 11, "uniqueItems": True, "items": _NAME},
                      idempotency_key=_KEY)),
    "nf_harness_instruction_evaluate": ("Run every preregistered arm and retain outcomes for independent review.",
        object_schema(world_ref=_WORLD, candidate_ref=_ARTIFACT, idempotency_key=_KEY)),
    "nf_harness_instruction_case": ("Describe the exact participants and artifacts for an independent registrar.",
        object_schema(world_ref=_WORLD, **_EVALUATION_REFS, reviewer_task_id=_UUID, reviewer_generation=_GENERATION,
                      publisher_grant_id=_UUID)),
    "nf_harness_instruction_evidence": ("Read the assigned evaluation outcomes and scope.",
        object_schema(**_EVALUATION_REFS)),
    "nf_harness_instruction_review": ("Record an independent opinion on the assigned experiment.",
        object_schema(**_EVALUATION_REFS, publisher_grant_id=_UUID, verdict=_VERDICT, reason=_REASON,
                      valid_until=_UNTIL, idempotency_key=_KEY)),
    "nf_harness_instruction_decide": ("Decide whether to release independently reviewed instructions.",
        object_schema(optional=("route", "policy_ref"), **_EVALUATION_REFS, world_ref=_WORLD, review_ref=_ARTIFACT,
                      action=_VERDICT, expected_epoch=_EPOCH, reason=_REASON, valid_until=_UNTIL, idempotency_key=_KEY,
                      route={"enum": ["MANUAL", "POLICY_AUTOMATIC"]}, policy_ref=_ARTIFACT)),
    "nf_harness_instruction_policy": ("Authorize a scoped publisher under an expiring automatic promotion policy.",
        object_schema(optional=("dynamic_instance_ref",), world_ref=_WORLD, role_id=_NAME, task_kind=_NAME, skill_name=_NAME,
                      dynamic_instance_ref=_ARTIFACT, publisher_grant_id=_UUID, valid_until=_UNTIL, idempotency_key=_KEY)),
    "nf_harness_instruction_revoke_policy": ("Withdraw the scoped authority for subsequent automatic releases.",
        object_schema(world_ref=_WORLD, policy_ref=_ARTIFACT, reason=_REASON, idempotency_key=_KEY)),
    "nf_harness_instruction_monitor": ("Read NF attempts and settlement for a task that froze a specific release.",
        object_schema(world_ref=_WORLD, decision_ref=_ARTIFACT, task_id=_UUID, generation=_GENERATION, idempotency_key=_KEY)),
    "nf_harness_instruction_rollback": ("Restore the previous scoped selection at the expected release epoch.",
        object_schema(optional=("review_ref",), world_ref=_WORLD, decision_ref=_ARTIFACT, expected_epoch=_EPOCH,
                      reason=_REASON, review_ref=_ARTIFACT, idempotency_key=_KEY)),
    "nf_harness_agent_register": ("Register scoped profile and Skill text from a delegated source assignment.",
        object_schema(task_id=_UUID, generation={"type": "integer", "minimum": 1},
                      workshop_binding=_inline_schema("WorkshopBinding", "harness"),
                      profile_version={"type": "string", "minLength": 1, "maxLength": 80},
                      role_instructions=_INSTRUCTION, skill_instructions=_INSTRUCTION,
                      requested_tools={"type": "array", "maxItems": 64, "uniqueItems": True,
                                       "items": {"type": "string", "minLength": 1, "maxLength": 100}},
                      trigger={"enum": ["SKILL_GAP", "REVIEW_FINDING", "TASK_DEMAND"]},
                      evidence_refs={"type": "array", "minItems": 1, "maxItems": 32, "uniqueItems": True,
                                     "items": _ARTIFACT}, quota=_inline_schema("Quota", "harness"),
                      idempotency_key=_KEY)),
    "nf_harness_agent_select": ("Select a registered revision for new assignments, including a historical revision.",
        object_schema(world_ref=_WORLD, instance_ref=_ARTIFACT, revision_ref=_ARTIFACT,
                      expected_epoch=_EPOCH, idempotency_key=_KEY)),
    "nf_harness_agent_retire": ("Exit or archive the scoped dynamic agent at its expected version.",
        object_schema(world_ref=_WORLD, instance_ref=_ARTIFACT, action={"enum": ["EXIT", "ARCHIVE"]},
                      expected_epoch=_EPOCH, idempotency_key=_KEY)),
    "nf_harness_agent_history": ("Read the dynamic agent's authorized selection and lifecycle history.",
        object_schema(world_ref=_WORLD, instance_ref=_ARTIFACT)),
    "nf_harness_review_independence": ("Verify the named review assignment and manuscript against trusted subject records.",
        object_schema(task_id=_UUID, generation={"type": "integer", "minimum": 1}, manuscript_ref=_ARTIFACT)),
    "nf_harness_review_read": ("Read the exact assigned manuscript and obtain a coverage receipt.",
        object_schema(draft_ref=_ARTIFACT, idempotency_key=_KEY)),
    "nf_harness_review_submit": ("Report precisely located literary findings for the assigned manuscript.",
        object_schema(optional=("prior_report_ref", "related_independence_refs", "reader_position"), binding=_inline_schema("EditorialBinding", "editorial"),
                      target_ref=_ARTIFACT, independence_ref=_ARTIFACT,
                      related_independence_refs={"type": "array", "maxItems": 127, "items": _ARTIFACT},
                      scope_draft_refs={"type": "array", "minItems": 1, "maxItems": 128, "items": _ARTIFACT},
                      coverage_refs={"type": "array", "minItems": 1, "maxItems": 512, "items": _ARTIFACT},
                      layer={"enum": list(RUBRICS)},
                      reader_position={"enum": ["NO_OPINION", "NO_ISSUES"]},
                      observations={"type": "array", "maxItems": 64, "items": _REVIEW_OBSERVATION},
                      quota=_inline_schema("Quota", "harness"), rework_limit={"type": "integer", "minimum": 0, "maximum": 32},
                      prior_report_ref={"anyOf": [_ARTIFACT, {"type": "null"}]}, idempotency_key=_KEY)),
    "nf_harness_review_withdraw": ("Withdraw a review written by this assigned reviewer.",
        object_schema(report_ref=_ARTIFACT, reason=_REASON, idempotency_key=_KEY)),
    "nf_harness_review_decide": ("Record an authorized editorial response to the cited draft and review.",
        object_schema(optional=("native_decision",), task_id=_UUID, generation={"type": "integer", "minimum": 1}, report_ref=_ARTIFACT,
                      action={"enum": ["RETURN", "RETAIN", "ACCEPT_REVISION", "DEFER", "WITHDRAW"]},
                      reason=_REASON, native_decision=_inline_schema("EditDecisionRequest", "editorial"), idempotency_key=_KEY)),
    "nf_harness_revision_brief": ("Read the returned author-facing findings for the assigned manuscript.",
        object_schema(report_ref=_ARTIFACT)),
    "nf_harness_revise": ("Revise only the assigned finding spans and retain the source draft.",
        object_schema(report_ref=_ARTIFACT, scene_ref=_ARTIFACT,
                      replacements={"type": "array", "minItems": 1, "maxItems": 64,
                                    "items": object_schema(finding_id=_UUID, replacement={"type": "string", "maxLength": 32000})},
                      idempotency_key=_KEY)),
    "nf_harness_plan_propose": ("Derive bounded conditional alternatives from the assigned plan.",
        object_schema(optional=("horizon_scenes",), plan_ref=_ARTIFACT,
                      node_ids={"type": "array", "items": _UUID, "minItems": 1, "maxItems": 8, "uniqueItems": True},
                      trigger={"enum": ["ORDINARY", "MOTIVE_CONFLICT", "IRREVERSIBLE"]},
                      quota=_inline_schema("Quota", "harness"), horizon_scenes={"type": "integer", "minimum": 1, "maximum": 32},
                      idempotency_key=_KEY)),
    "nf_harness_simulate": ("Evaluate a frozen candidate using enrolled actors' fixed knowledge cuts.",
        object_schema(task_id=_UUID, generation={"type": "integer", "minimum": 1}, candidate_ref=_ARTIFACT,
                      actor_tasks={"type": "array", "minItems": 1, "maxItems": 16, "uniqueItems": True,
                                   "items": object_schema(task_id=_UUID, generation={"type": "integer", "minimum": 1})},
                      max_branches={"type": "integer", "minimum": 1, "maximum": 32},
                      max_steps_per_branch={"type": "integer", "minimum": 1, "maximum": 128},
                      seed={"type": "integer", "minimum": 0, "maximum": 2147483647}, idempotency_key=_KEY)),
    "nf_harness_plan_decide": ("Submit a plan decision to the existing adoption service, or decline every alternative.",
        object_schema(optional=("rolling_review_ref",), task_id=_UUID, generation={"type": "integer", "minimum": 1}, candidate_ref=_ARTIFACT,
                      option_id={"anyOf": [_UUID, {"type": "null"}]},
                      rolling_review_ref={"anyOf": [_ARTIFACT, {"type": "null"}]}, idempotency_key=_KEY)),
    "nf_change_point_request": ("Record evidence for a bounded revision to the volume plan.",
        object_schema(volume=_UUID, prior_plan_ref=_ARTIFACT,
                      event_refs={"type":"array","minItems":1,"maxItems":32,"items":_EVENT},
                      reason=_REASON, idempotency_key=_KEY)),
    "nf_rolling_window_submit": ("Submit a bounded future window for independent review.",
        object_schema(change_point_ref=_ARTIFACT, window={"type":"object"}, idempotency_key=_KEY)),
    "nf_change_point_review": ("Record an independent decision on the exact candidate and window.",
        object_schema(change_point_ref=_ARTIFACT, plan_ref=_ARTIFACT, window_ref=_ARTIFACT,
                      decision={"enum":["APPROVED","RETURNED"]}, reason=_REASON, idempotency_key=_KEY)),
    "nf_project_status": ("Read task counts for the configured project branch.", object_schema()),
    "nf_resume_project": ("Recover eligible work and wake satisfied waits in the configured branch.", object_schema()),
    "nf_project_task_cancel": ("Cancel one unpublished task generation in the configured branch with a branch administrator grant.",
                               object_schema(task_id=_UUID, generation=_EPOCH, idempotency_key=_KEY, reason=_REASON)),
    "nf_project_queue_intake": ("Pause or reopen worker intake in the configured branch. Running tasks keep their leases.",
        object_schema(paused={"type": "boolean"}, expected_version=_EPOCH, idempotency_key=_KEY)),
    "nf_project_task_priority": ("Set a waiting task's priority within its scheduling class and configured branch.",
        object_schema(task_id=_UUID, generation=_EPOCH, priority={"enum": [-1, 0, 1]},
                      expected_version=_EPOCH, idempotency_key=_KEY)),
    "nf_project_branch_fork": ("Create an editorial trial branch at the exact current world and manuscript baseline.",
        object_schema(world_ref=_WORLD, title={"type": "string", "minLength": 1, "maxLength": 120, "pattern": r"^[^\x00]+$"},
                      idempotency_key=_KEY)),
    "nf_project_branch_archive": ("Archive or reopen the bound candidate branch and retain its complete manuscript history.",
        object_schema(archived={"type": "boolean"}, expected_version=_EPOCH, idempotency_key=_KEY)),
    "nf_project_completion_prepare": ("Assign independent whole-book review of the current canonical edition in reading order.",
        object_schema(optional=("continuity_ref", "summary_only"), world_ref=_WORLD, continuity_ref=_ARTIFACT,
                      release_refs={"type": "array", "minItems": 1, "maxItems": 100, "items": _ARTIFACT},
                      summary_only={"type": "boolean"}, idempotency_key=_KEY)),
    "nf_project_completion_decide": ("Record the exact original independent review as Base64-encoded UTF-8 bytes.",
        object_schema(world_ref=_WORLD, assignment_ref=_ARTIFACT,
                      report_base64={"type": "string", "minLength": 4, "maxLength": MAX_REPORT_BASE64_CHARS},
                      reviewer={"type": "string", "minLength": 1, "maxLength": 80}, idempotency_key=_KEY)),
    "nf_project_plan_adopt": ("Approve one exact plan with its expected branch selection.",
        object_schema(optional=("rolling_review_ref", "preserve_independent", "independence_review_ref"),
                      world_ref=_WORLD, plan_ref=_ARTIFACT, expected_plan_ref={"anyOf": [_ARTIFACT, {"type": "null"}]},
                      idempotency_key=_KEY, rolling_review_ref=_ARTIFACT,
                      preserve_independent={"type": "boolean"}, independence_review_ref=_ARTIFACT)),
    "nf_task_get": ("Read the bound task's current execution identity.", object_schema()),
    "nf_context_get": ("Read the bound task's authorized context.", object_schema()),
    "nf_query_batch": (("Read fixed-version authorized values. Optional at selects an authorized story time. "
                       "A WORLD reviewer may request BELIEF only for an authorized actor with known_at; "
                       "each knowledge cut is checked and executed separately, without changing WorldRef."),
                       object_schema(lookups={"type": "array", "minItems": 1, "maxItems": 32, "items": _LOOKUP})),
    "nf_review_material": ("Read one exact assigned manuscript or report. Manuscript passages include exact Unicode spans for review citations.",
                           object_schema(artifact_ref=_ARTIFACT)),
    "nf_artifact_put": ("Store a task candidate with a stable idempotency key.",
                        object_schema(content={"type": "string", "minLength": 1, "maxLength": 32_768},
                                      idempotency_key={"type": "string", "minLength": 1, "maxLength": 96})),
}
_TOOLS["nf_change_point_request"][1]["properties"]["assessment"] = _inline_schema("DeviationAssessment", "agent")
_draft_text = {"not": {"pattern": r"\u0000"}}
SCENE_TEXT_LIMIT = 8000
_section = {"type": "string", "minLength": 1, "maxLength": SCENE_TEXT_LIMIT, **_draft_text}
_draft_name = {**_NAME, **_draft_text}
_quantity = {"type": "integer", "minimum": 0, "maximum": 1000000}
_budget = object_schema(resource=_draft_name, unit=_draft_name, opening=_quantity, uses={
    "type": "array", "maxItems": 100, "items": object_schema(scene=_draft_name, amount=_quantity)})
_draft_fields = {field: _section for field in (
    "premise", "geography", "history", "factions", "cultivation", "belief", "outline", "scene_text", "editor_note")}
_draft_fields["resource_plan"] = _budget
_draft_ref = {"anyOf": [_ARTIFACT, {"type": "null"}]}
_scene_order = {name: {"type": "integer", "minimum": 1, "maximum": 99999}
                for name in ("volume", "chapter", "position")}
_scene_fields = {"placement": object_schema(**_scene_order, title={**_draft_name, "pattern": r"\S"}),
                 "scene_text": _section, "editor_note": {**_section, "maxLength": 16000}}
_scene_fields["scene_text_replacement"] = object_schema(
    find=_section, replace={**_section, "minLength": 0},
    occurrences={"type": "integer", "minimum": 1, "maximum": SCENE_TEXT_LIMIT},
)
_scene_fields["annotation"] = {"oneOf": [
    object_schema(action={"const": "add"}, paragraph={"type": "integer", "minimum": 0, "maximum": 7999},
                  message={"type": "string", "minLength": 1, "maxLength": 1000,
                           "pattern": r"\S", **_draft_text}),
    object_schema(action={"const": "resolve"}, annotation_id=_UUID),
]}


def _draft_patch(fields, *, optional=(), **scope):
    return object_schema(optional=("reviewed_draft_world_ref", *optional), reviewed_draft_world_ref=_WORLD,
        world_ref=_WORLD, expected_ref=_draft_ref, changes={
        "type": "object", "properties": fields, "minProperties": 1, "additionalProperties": False},
        reason={**_REASON, **_draft_text}, idempotency_key={**_KEY, **_draft_text}, **scope)


_TOOLS["nf_world_draft_read"] = ("Read the current or referenced editorial world draft in the bound branch.",
    object_schema(optional=("revision_ref",), revision_ref=_draft_ref))
_TOOLS["nf_world_draft_submit"] = ("Submit a versioned editorial patch and check its declared resource budget.",
    _draft_patch(_draft_fields))
_TOOLS["nf_world_draft_activity"] = ("Read recent author and registered editorial Agent activity in the bound branch.", object_schema())
_TOOLS["nf_world_draft_workflow"] = ("Read the production queue and its recent tasks for the bound work branch.", object_schema())
_history_scope = {"const": "CANON_LINEAGE"}
_TOOLS["nf_world_draft_history"] = ("Page committed writing events for the bound branch, optionally including authorized former canon.",
    object_schema(optional=("cursor", "limit", "section", "topic", "scope"), scope=_history_scope,
                  cursor=object_schema(created_at={"type": "string", "format": "date-time"}, event_id=_UUID),
                  limit={"type": "integer", "minimum": 1, "maximum": 100},
                  section={"const": "MANUSCRIPT"}, topic={"enum": list(_HISTORY_TOPICS)}))
_TOOLS["nf_world_draft_evidence"] = ("Read exact planning, manuscript, review or release evidence from a history event.",
    object_schema(optional=("scene_index", "offset", "limit", "view", "scope"), event_id=_UUID, scope=_history_scope,
                  view={"enum": ["original_review", "source_draft", "assignment_manifest"]},
                  scene_index={"type": "integer", "minimum": 0, "maximum": 9007199254740991},
                  offset={"type": "integer", "minimum": 0, "maximum": 9007199254740991},
                  limit={"type": "integer", "minimum": 1, "maximum": 8000}))
_world_query_fields = _inline_schema("UnifiedQueryRequest", "2.1")["properties"]
_world_query_fields["query"]["oneOf"] = [
    _inline_schema("NeighborhoodQuery", "workspace")
    if variant["properties"]["kind"].get("enum") == ["NEIGHBORHOOD"] else variant
    for variant in _world_query_fields["query"]["oneOf"]
]
_TOOLS["nf_world_draft_query"] = ("Read accepted world timeline entries or relationship edges at an authorized cut.",
    object_schema(optional=("world_ref", "cursor"), world_ref=_WORLD,
                  **{name: _world_query_fields[name] for name in
                     ("knowledge_cut", "subject_time", "query", "page_size", "cursor")}))
_TOOLS["nf_world_draft_subjects"] = ("Find up to fifty matching subjects in the accepted world.",
    object_schema(optional=("search", "world_ref"), search={"type": "string", "maxLength": 120, **_draft_text},
                  world_ref=_WORLD))
_atlas_limit = {"type": "integer", "minimum": 1, "maximum": 100}
_atlas_offset = {"type": "integer", "minimum": 0, "maximum": 10000}
_atlas_row_offset = {"type": "integer", "minimum": 0, "maximum": 9007199254740991}
_TOOLS["nf_world_draft_atlas_versions"] = ("Page accepted revision references in the bound branch.",
    object_schema(optional=("world_ref", "cursor", "limit"), world_ref=_WORLD,
                  cursor={"type": "integer", "minimum": 1, "maximum": 9007199254740991},
                  limit=_atlas_limit))
_TOOLS["nf_world_draft_atlas_entity"] = ("Page one entity's lifecycle and relationship history at a fixed accepted revision.",
    object_schema(optional=("cursor", "limit"), world_ref=_WORLD, entity_id=_UUID,
                  cursor=_atlas_row_offset, limit=_atlas_limit))
_TOOLS["nf_world_draft_atlas_neighbors"] = ("Page direct relationships or peers connected only at other story points in a fixed revision.",
    object_schema(optional=("at", "predicates", "cursor", "limit", "temporal"), world_ref=_WORLD, entity_id=_UUID,
                  at=_inline_schema("StoryPoint", "2.0"),
                  temporal={"type": "boolean"},
                  predicates={"type": "array", "maxItems": 100,
                              "items": {"type": "string", "minLength": 1, "maxLength": 128}},
                  cursor=_atlas_row_offset, limit=_atlas_limit))
_TOOLS["nf_world_draft_atlas_event"] = ("Read one selected event or licensed cognition and page explicit event associations.",
    {**object_schema(optional=("event_ref", "entry_id", "actor_id", "cursor", "limit"),
                     world_ref=_WORLD, event_ref=_EVENT, entry_id=_UUID, actor_id=_UUID,
                     cursor=_atlas_offset, limit=_atlas_limit),
     "oneOf": [
         {"required": ["event_ref"], "not": {"anyOf": [{"required": ["entry_id"]}, {"required": ["actor_id"]}]}},
         {"required": ["entry_id"], "not": {"required": ["event_ref"]}},
     ]})
_TOOLS["nf_scene_draft_list"] = ("List chapter and scene titles in story order, without loading prose.",
    object_schema(optional=("cursor", "limit"), cursor=object_schema(**_scene_order, scene_id=_UUID),
                  limit={"type": "integer", "minimum": 1, "maximum": 100}))
_TOOLS["nf_scene_draft_read"] = ("Read one scene's current or historical draft, paragraphs, and editorial annotations.",
    object_schema(optional=("revision_ref", "include_world_draft"), scene_id=_UUID,
                  revision_ref=_draft_ref, include_world_draft={"type": "boolean"}))
_TOOLS["nf_scene_draft_submit"] = ("Submit a scene patch using full scene_text or one exact scene_text_replacement, or submit an annotation. Supply placement to create a scene.",
    _draft_patch(_scene_fields, optional=("expected_world_draft_ref",),
                 scene_id=_UUID, expected_world_draft_ref=_draft_ref))
_TOOLS["nf_scene_draft_compare"] = ("Compare two exact draft revisions of the same scene.",
    object_schema(scene_id=_UUID, left_ref=_ARTIFACT, right_ref=_ARTIFACT))
_TOOLS["nf_world_draft_compare"] = ("Compare two exact editorial world draft revisions in the bound branch.",
    object_schema(left_ref=_ARTIFACT, right_ref=_ARTIFACT))
_plan_candidate = _inline_schema("PlanRevision", "planning")
_TOOLS["nf_world_draft_plan_preview"] = ("Check a plan candidate's dependencies against its exact accepted world.",
    object_schema(plan=_plan_candidate))
_TOOLS["nf_world_draft_plan_submit"] = ("Check and store a plan candidate for independent editorial review.",
    object_schema(plan=_plan_candidate, idempotency_key={**_KEY, **_draft_text}))
_import_index = {"type": "integer", "minimum": 0, "maximum": 199}
_import_options = {
    "start_volume": _scene_order["volume"], "start_chapter": _scene_order["chapter"],
    "placements": {"type": "array", "maxItems": 200, "items": object_schema(
        optional=(*_scene_order, "title"), index=_import_index, **_scene_order,
        title={**_draft_name, "pattern": r"\S"})},
}
_import_source = {"type": "string", "minLength": 1, "maxLength": 500_000, **_draft_text}
_TOOLS["nf_world_draft_import_preview"] = ("Preview exact manuscript slices, placement and conflicts without writing.",
    object_schema(optional=tuple(_import_options), world_ref=_WORLD, source=_import_source, **_import_options))
_TOOLS["nf_world_draft_import_stage"] = ("Stage one approved preview as an immutable, branch-scoped import batch.",
    object_schema(optional=tuple(_import_options), world_ref=_WORLD, source=_import_source,
                  preview_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}, **_import_options))
_TOOLS["nf_world_draft_import_status"] = ("Read a batch checkpoint and optionally its exact original scene text.",
    object_schema(optional=("entry_index",), batch_id=_UUID, entry_index=_import_index))
_TOOLS["nf_world_draft_import_apply"] = ("Commit up to eight scenes atomically and advance the import checkpoint.",
    object_schema(optional=("limit",), batch_id=_UUID, world_ref=_WORLD,
                  expected_index={**_import_index, "maximum": 200},
                  limit={"type": "integer", "minimum": 1, "maximum": 8}))
_TOOLS["nf_world_draft_import_rebase"] = ("After editorial confirmation, bind the unchanged, remaining import slices to the new world head.",
    object_schema(batch_id=_UUID, expected_index={**_import_index, "maximum": 199},
                  prior_world_ref=_WORLD, world_ref=_WORLD))
_TOOLS["nf_world_draft_import_withdraw_preview"] = ("Check which imported current scenes can be withdrawn and which must be kept.",
    object_schema(batch_id=_UUID))
_TOOLS["nf_world_draft_import_withdraw"] = ("Close this batch and withdraw only the unchanged scenes with no recorded dependencies.",
    object_schema(batch_id=_UUID, preview_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}))
_source_offset = {"type": "integer", "minimum": 0, "maximum": 500_000}
_extraction_candidate = object_schema(
    entry_index=_import_index, start=_source_offset, end=_source_offset,
    quote={**_section, "maxLength": 800}, title={**_draft_name, "pattern": r"\S"},
    category={"enum": ["CHARACTER", "LOCATION", "FACTION", "ITEM", "RULE", "LORE", "RELATION", "OPEN_QUESTION"]},
    summary={**_section, "maxLength": 1000, "pattern": r"\S"},
)
_TOOLS["nf_world_draft_import_extractions"] = ("List editorial candidates and source quotes for one imported batch.",
    object_schema(optional=("after", "limit"), batch_id=_UUID, after=_UUID,
                  limit={"type": "integer", "minimum": 1, "maximum": 50}))
_TOOLS["nf_world_draft_import_extractions_submit"] = ("Store bounded Agent-extracted setting proposals with exact original quotations.",
    object_schema(batch_id=_UUID,
                  candidates={"type": "array", "minItems": 1, "maxItems": 24,
                              "uniqueItems": True, "items": _extraction_candidate}))
_TOOLS["nf_world_draft_import_extraction_review"] = ("Confirm or return one exact editorial candidate for the setting collection.",
    object_schema(batch_id=_UUID, candidate_id=_UUID, expected_ref=_ARTIFACT,
                  decision={"enum": ["CONFIRMED", "RETURNED"]}, reason={**_REASON, **_draft_text, "pattern": r"\S"}))
_checkpoint_cursor = {"type": "integer", "minimum": 0, "maximum": 2147483647}
_TOOLS["nf_scene_draft_checkpoint_save"] = ("Store a private recovery copy of one scene edit on its precise baseline.",
    object_schema(optional=("cursor",), scene_id=_UUID, base_ref=_ARTIFACT, world_ref=_WORLD,
                  body={**_section, "minLength": 0}, note={**_section, "minLength": 0, "maxLength": 16000},
                  reason={**_REASON, **_draft_text, "minLength": 0},
                  cursor=object_schema(start=_checkpoint_cursor, end=_checkpoint_cursor, scroll=_checkpoint_cursor)))
_TOOLS["nf_scene_draft_checkpoint_list"] = ("List the newest private recovery copies for this scene without carrying their text.",
    object_schema(optional=("limit",), scene_id=_UUID,
                  limit={"type": "integer", "minimum": 1, "maximum": 20}))
_TOOLS["nf_scene_draft_checkpoint_read"] = ("Read one of the caller's exact private recovery copies and its baseline.",
    object_schema(scene_id=_UUID, checkpoint_id=_UUID))
_draft_search = {
    "keyword": {**_draft_name, "pattern": r"\S", "maxLength": 100},
    "after": _UUID, "limit": {"type": "integer", "minimum": 1, "maximum": 50},
}
_TOOLS["nf_world_draft_search"] = ("Search current author manuscripts, editorial settings and annotation messages in this branch.",
    object_schema(optional=("after", "limit"), **_draft_search))
_replacement_scope = {
    "volume": _scene_order["volume"], "chapter": _scene_order["chapter"],
    "scene_ids": {"type": "array", "minItems": 1, "maxItems": 20, "uniqueItems": True, "items": _UUID},
}
_replacement_text = {"world_ref": _WORLD, "find": _section, "replace": {**_section, "minLength": 0}}
_replacement_reason = {**_REASON, **_draft_text, "pattern": r"\S"}
_TOOLS["nf_scene_draft_replace_preview"] = ("Preview exact text replacements by selected scene, volume or chapter.",
    object_schema(optional=tuple(_replacement_scope), **_replacement_scope, **_replacement_text))
_TOOLS["nf_scene_draft_replace_apply"] = ("Commit a checked group of at most twenty version-pinned scene edits atomically.",
    object_schema(optional=tuple(_replacement_scope), **_replacement_scope, **_replacement_text,
                  preview_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}, reason=_replacement_reason,
                  idempotency_key=_KEY))
_TOOLS["nf_scene_draft_replace_undo"] = ("Restore the original prose only if all current scene revisions match the batch results.",
    object_schema(batch_id=_UUID, world_ref=_WORLD, reason=_replacement_reason))
_structure_source = object_schema(scene_id=_UUID, revision_ref=_ARTIFACT)
_structure_options = {
    "second": _structure_source,
    "split_offset": {"type": "integer", "minimum": 1, "maximum": SCENE_TEXT_LIMIT - 1},
    "new_placement": _scene_fields["placement"],
}
_structure_input = {"action": {"enum": ["SPLIT", "MERGE"]}, "world_ref": _WORLD, "first": _structure_source}
_TOOLS["nf_scene_draft_structure_preview"] = ("Preview a scene split or merge with exact source and annotation locations.",
    object_schema(optional=tuple(_structure_options), **_structure_input, **_structure_options))
_TOOLS["nf_scene_draft_structure_apply"] = ("Apply a confirmed split or merge; keep original revisions and the annotation map.",
    object_schema(optional=tuple(_structure_options), **_structure_input, **_structure_options,
                  preview_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}, reason=_replacement_reason,
                  idempotency_key=_KEY))
_TOOLS["nf_scene_draft_structure_read"] = ("Read a committed split or merge and its source and annotation map.",
    object_schema(operation_id=_UUID))
_TOOLS["nf_scene_draft_bookmark_save"] = ("Bookmark an exact scene revision and optionally a paragraph for the caller.",
    object_schema(optional=("paragraph",), scene_id=_UUID, revision_ref=_ARTIFACT,
                  paragraph={"type": "integer", "minimum": 0, "maximum": SCENE_TEXT_LIMIT - 1}))
_TOOLS["nf_scene_draft_bookmark_list"] = ("Read the caller's own bookmarked draft locations.",
    object_schema(optional=("limit", "after"), after=_UUID, limit={"type": "integer", "minimum": 1, "maximum": 50}))
_TOOLS["nf_scene_draft_bookmark_remove"] = ("Remove a private bookmark while retaining the original scene revision.",
    object_schema(bookmark_id=_UUID))
_workspace_panels = ("lens", "records", "settings", "windows", "win-detail", "win-history", "win-version", "win-ai",
                     "win-catalog", "work-overview", "work-reader", "work-library", "work-manuscript", "work-queue")
_pixel = {"type": "integer", "minimum": 0, "maximum": 65535}
_extent = {**_pixel, "minimum": 1}
_switch = {"type": "boolean"}
_workspace_rect = object_schema(left=_pixel, top=_pixel, width=_extent, height=_extent,
                                viewport_width=_extent, viewport_height=_extent, rail=_pixel, auto_size=_switch)
_workspace_panel = object_schema(optional=("rect", "compact"), dock={"enum": ["default", "floating"]},
    state={"enum": ["normal", "fullscreen", "hidden", "closed"]}, rect=_workspace_rect, compact=_switch)
_workspace_location = object_schema(optional=("selection", "entity_id"), world_ref=_WORLD, entity_id=_UUID, selection={"oneOf": [
    object_schema(event_ref=_EVENT), object_schema(entry_id=_UUID, actor_id=_UUID),
]})
_workspace_fields = dict(
    panels={"type": "object", "propertyNames": {"enum": list(_workspace_panels)},
            "additionalProperties": {"anyOf": [_workspace_panel, {"type": "null"}]}},
    page={"enum": ["overview", "world", "reader", "library", "manuscript", "queue"]},
    reader_mode={"enum": ["events", "nodes", "canon", "books"]},
    display=object_schema(drag={"enum": ["direct", "alt"]}, rail_width={"type": "integer", "minimum": 160, "maximum": 390},
                          rail_folded=_switch, records_expanded=_switch, filters_open=_switch,
                          sync_time=_switch, node_names=_switch),
    timeline=object_schema(mode={"enum": ["time", "graph"]}, docked=_switch,
        start={"type": "integer", "minimum": -(2**53 - 1), "maximum": 2**53 - 1},
        span={"type": "integer", "minimum": 1, "maximum": 1_000_000_000},
        time_point=_inline_schema("StoryPoint", "2.0"), graph_point=_inline_schema("StoryPoint", "2.0")),
    location={"anyOf": [_workspace_location, {"type": "null"}]},
)
_TOOLS["nf_world_draft_workspace_read"] = ("Read the caller's private workspace for this branch, with its authorized reading location.",
    object_schema())
_TOOLS["nf_world_draft_workspace_save"] = ("Patch the caller's private layout. Panels merge by name; null clears a panel override or the location. Use the epoch from workspace_read.",
    object_schema(patch={**object_schema(optional=tuple(_workspace_fields), **_workspace_fields), "minProperties": 1},
                  expected_epoch=_EPOCH))
_channel_label = {**_draft_name, "pattern": r"\S"}
_publication_date = {"type": "string", "format": "date-time", "maxLength": 40,
                     "pattern": r"(?:[zZ]|[+-]\d{2}:\d{2})$"}
_publication_format = {"enum": ["TXT", "MARKDOWN"]}
_TOOLS["nf_world_draft_publication_list"] = ("List recent channel schedules for the exact author branch.",
    object_schema(optional=("limit",), limit={"type": "integer", "minimum": 1, "maximum": 60}))
_TOOLS["nf_world_draft_publication_read"] = ("Read the current or an exact historical revision of a channel schedule.",
    object_schema(optional=("revision_ref",), entry_id=_UUID, revision_ref=_ARTIFACT))
_TOOLS["nf_world_draft_publication_schedule"] = ("Schedule or revise one channel unit from an exact frozen manuscript.",
    object_schema(channel=_channel_label, unit=_channel_label, planned_at=_publication_date, release_ref=_ARTIFACT,
                  scene_indices={"type": "array", "minItems": 1, "maxItems": 12, "uniqueItems": True,
                                 "items": {"type": "integer", "minimum": 0, "maximum": 99999}},
                  expected_epoch=_EPOCH, idempotency_key=_KEY))
_TOOLS["nf_world_draft_publication_export"] = ("Export only the frozen prose of one exact channel revision. No external delivery.",
    object_schema(entry_id=_UUID, revision_ref=_ARTIFACT, format=_publication_format))
_TOOLS["nf_world_draft_publication_record"] = ("Record a supplied external publication receipt tied to the frozen export digest.",
    object_schema(entry_id=_UUID, revision_ref=_ARTIFACT, expected_epoch=_EPOCH, external_id=_channel_label, published_at=_publication_date,
                  evidence={"type": "string", "minLength": 1, "maxLength": 1000, "pattern": r"\S", **_draft_text},
                  format=_publication_format, export_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"},
                  idempotency_key=_KEY))

_genre_label = {**_draft_name, "pattern": r"^(?=[^\r\n]*\S)[^\r\n]+$", "maxLength": 48}
_genre_labels = {"type": "array", "maxItems": 12, "uniqueItems": True, "items": _genre_label}
_genre_key = r"^[a-z][a-z0-9_]{0,39}$"
_genre_field_ids = {"type": "array", "maxItems": 40, "uniqueItems": True,
                    "items": {"type": "string", "pattern": _genre_key}}


def _genre_fields(value):
    return {"type": "object", "maxProperties": 40, "propertyNames": {"pattern": _genre_key},
            "additionalProperties": value}


_genre_ref = object_schema(template_id={"type": "string", "pattern": _genre_key},
                           version={"type": "integer", "minimum": 1})
_genre_change = {"oneOf": [
    object_schema(optional=("custom_fields", "choices", "values", "detach", "remove"),
                  kind={"const": "edit"},
                  classification=object_schema(primary={"anyOf": [_genre_label, {"type": "null"}]},
                                               **{axis: _genre_labels for axis in _GENRE_AXES}),
                  templates={"type": "array", "maxItems": 8, "items": _genre_ref},
                  custom_fields=_genre_fields(_genre_label), choices=_genre_fields({"type": "string", "pattern": _genre_key}),
                  values=_genre_fields({**_section, "minLength": 0, "maxLength": 1000}),
                  detach=_genre_field_ids, remove=_genre_field_ids),
    object_schema(kind={"const": "restore"}, revision_ref=_draft_ref),
]}
_genre_input = {"world_ref": _WORLD, "expected_ref": _draft_ref, "change": _genre_change}
_TOOLS["nf_world_draft_genre_read"] = ("Read the branch's genre classification, immutable configuration, and template registry.",
    object_schema(optional=("revision_ref",), revision_ref=_ARTIFACT))
_TOOLS["nf_world_draft_genre_preview"] = ("Preview template composition, field conflicts, custom fields, or a historical rollback.",
    object_schema(**_genre_input))
_TOOLS["nf_world_draft_genre_apply"] = ("Apply a checked genre configuration and preserve earlier versions for rollback.",
    object_schema(**_genre_input, preview_sha256={"type": "string", "pattern": "^[a-f0-9]{64}$"},
                  idempotency_key={**_KEY, **_draft_text}))

AUTHOR_DRAFT_OPERATIONS = {
    "nf_world_draft_read": "read", "nf_world_draft_submit": "submit",
    "nf_world_draft_activity": "activity",
    "nf_world_draft_genre_read": "genre_read", "nf_world_draft_genre_preview": "genre_preview",
    "nf_world_draft_genre_apply": "genre_apply",
    "nf_world_draft_workflow": "workflow",
    "nf_world_draft_history": "history",
    "nf_world_draft_evidence": "evidence",
    "nf_world_draft_query": "world_query",
    "nf_world_draft_subjects": "world_subjects",
    "nf_world_draft_atlas_versions": "atlas_versions",
    "nf_world_draft_atlas_entity": "atlas_entity",
    "nf_world_draft_atlas_neighbors": "atlas_neighbors",
    "nf_world_draft_atlas_event": "atlas_event",
    "nf_world_draft_compare": "compare",
    "nf_world_draft_plan_preview": "plan_preview", "nf_world_draft_plan_submit": "plan_submit",
    "nf_world_draft_import_preview": "import_preview", "nf_world_draft_import_stage": "import_stage",
    "nf_world_draft_import_status": "import_status", "nf_world_draft_import_apply": "import_apply",
    "nf_world_draft_import_rebase": "import_rebase",
    "nf_world_draft_import_withdraw_preview": "import_withdraw_preview",
    "nf_world_draft_import_withdraw": "import_withdraw",
    "nf_world_draft_import_extractions": "import_extractions",
    "nf_world_draft_import_extractions_submit": "import_extractions_submit",
    "nf_world_draft_import_extraction_review": "import_extraction_review",
    "nf_scene_draft_list": "list_scenes", "nf_scene_draft_read": "read", "nf_scene_draft_submit": "submit",
    "nf_scene_draft_compare": "compare",
    "nf_scene_draft_checkpoint_save": "checkpoint_save", "nf_scene_draft_checkpoint_list": "checkpoint_list",
    "nf_scene_draft_checkpoint_read": "checkpoint_read",
    "nf_world_draft_search": "search",
    "nf_scene_draft_replace_preview": "replace_preview", "nf_scene_draft_replace_apply": "replace_apply",
    "nf_scene_draft_replace_undo": "replace_undo",
    "nf_scene_draft_structure_preview": "structure_preview", "nf_scene_draft_structure_apply": "structure_apply",
    "nf_scene_draft_structure_read": "structure_read",
    "nf_scene_draft_bookmark_save": "bookmark_save", "nf_scene_draft_bookmark_list": "bookmark_list",
    "nf_scene_draft_bookmark_remove": "bookmark_remove",
    "nf_world_draft_workspace_read": "workspace_read", "nf_world_draft_workspace_save": "workspace_save",
    "nf_world_draft_publication_list": "publication_list", "nf_world_draft_publication_read": "publication_read",
    "nf_world_draft_publication_schedule": "publication_schedule", "nf_world_draft_publication_export": "publication_export",
    "nf_world_draft_publication_record": "publication_record",
}

_library_title = {**_NAME, "pattern": r"\S", **_draft_text}
_library_category = {**_library_title, "maxLength": 48}
_dossier_section = {"enum": ["geography", "history", "institutions", "resources", "powers"]}
_library_order = {"type": ["integer", "null"], "minimum": 0, "maximum": 2147483647}
_parent_series = {"anyOf": [_UUID, {"type": "null"}]}
_library_changes = [
    object_schema(kind={"const": "create_universe"}, title=_library_title),
    object_schema(kind={"const": "rename_universe"}, title=_library_title),
    object_schema(kind={"const": "put_series"}, series_id=_UUID, parent_series_id=_parent_series, title=_library_title),
    object_schema(kind={"const": "put_membership"}, membership_id=_UUID, series_id=_UUID,
                  world_ref=_WORLD, canon_role={"enum": ["MAIN", "PREQUEL", "SPINOFF", "EXTRA", "PARALLEL", "CROSSOVER"]},
                  story_order=_library_order, publication_order=_library_order, reading_order=_library_order,
                  categories={"type": "array", "maxItems": 12, "uniqueItems": True, "items": _library_category}),
    object_schema(kind={"const": "remove_membership"}, membership_id=_UUID),
    object_schema(kind={"const": "publish_setting"}, setting_id=_UUID, setting_version_id=_UUID,
                  source_membership_id=_UUID, title=_library_title, category=_library_category,
                  section=_dossier_section, dossier_ref=_ARTIFACT, review_ref=_ARTIFACT),
    object_schema(kind={"const": "pin_setting"}, setting_id=_UUID, setting_version_id=_UUID,
                  target_membership_id=_UUID, target_world_ref=_WORLD),
]
LIBRARY_OPERATIONS = {
    "nf_library_list": "list",
    "nf_library_update": "update",
    "nf_library_subjects": "subjects",
    "nf_library_query": "query",
    "nf_library_settings": "settings",
    "nf_library_setting_read": "setting_read",
    "nf_library_setting_impacts": "setting_impacts",
    "nf_library_setting_publications": "setting_publications",
    "nf_library_setting_usage_record": "setting_usage_record",
    "nf_library_setting_impact_review": "setting_impact_review",
    "nf_library_search": "search",
    "nf_library_search_read": "search_read",
    "nf_library_branch_scene_compare": "branch_scene_compare",
    "nf_library_branch_scene_scopes": "branch_scene_scopes",
    "nf_library_branch_scene_apply": "branch_scene_apply",
    "nf_library_branch_setting_preview": "branch_setting_preview",
    "nf_library_branch_setting_apply": "branch_setting_apply",
}
LIBRARY_WRITE_OPERATIONS = {"update", "branch_scene_apply", "branch_setting_apply", "setting_usage_record", "setting_impact_review"}
_TOOLS["nf_library_list"] = ("Browse authorized universes and series by story, publication or reading order.",
    object_schema(optional=("universe_id", "series_id", "order_mode", "category", "cursor", "page_size"),
                  universe_id=_UUID, series_id=_UUID, category=_library_category,
                  order_mode={"enum": ["story", "publication", "reading"]},
                  cursor={"type": "string", "maxLength": 1024}, page_size={"type": "integer", "minimum": 1, "maximum": 100}))
_TOOLS["nf_library_update"] = ("Submit an owner edit to the library at the listed epoch.",
    object_schema(universe_id=_UUID, expected_epoch=_EPOCH, idempotency_key={**_KEY, **_draft_text},
                  change={"oneOf": _library_changes}))
_TOOLS["nf_library_subjects"] = ("Find world subjects at an authorized series membership's fixed revision.",
    object_schema(optional=("search",), membership_id=_UUID,
                  search={"type": "string", "maxLength": 120, **_draft_text}))
_TOOLS["nf_library_query"] = ("Read world events, beliefs or relations at a series membership's fixed revision.",
    object_schema(optional=("cursor",), membership_id=_UUID,
                  **{name: _world_query_fields[name] for name in
                     ("knowledge_cut", "subject_time", "query", "page_size", "cursor")}))
_TOOLS["nf_library_settings"] = ("Browse approved setting versions and a work's editorial selections.",
    object_schema(optional=("setting_id", "target_membership_id", "page_size", "cursor"),
                  universe_id=_UUID, setting_id=_UUID, target_membership_id=_UUID,
                  page_size={"type": "integer", "minimum": 1, "maximum": 100},
                  cursor={"type": "string", "maxLength": 1024}))
_TOOLS["nf_library_setting_read"] = ("Read a reviewed setting version from its exact dossier section.",
    object_schema(universe_id=_UUID, setting_id=_UUID, setting_version_id=_UUID))
_setting_target = {"universe_id": _UUID, "setting_id": _UUID, "target_membership_id": _UUID}
_setting_passage = object_schema(start=_SPAN_OFFSET, end=_SPAN_OFFSET,
                                excerpt={"type": "string", "minLength": 1, "maxLength": 2000, **_draft_text})
_TOOLS["nf_library_setting_impacts"] = ("Read exact setting passages and branch review status, with an optional version comparison.",
    object_schema(optional=("setting_version_id", "scene_id", "scene_cursor", "usage_after", "impact_after"),
                  **_setting_target, setting_version_id=_UUID, scene_id=_UUID,
                  scene_cursor=object_schema(**_scene_order, scene_id=_UUID), usage_after=_UUID, impact_after=_UUID))
_TOOLS["nf_library_setting_publications"] = ("Locate a setting citation in exact editions reported as published, including earlier channel revisions.",
    object_schema(optional=("cursor", "limit"), **_setting_target, impact_id=_UUID,
                  cursor=object_schema(created_at=_publication_date, event_id=_UUID),
                  limit={"type": "integer", "minimum": 1, "maximum": 20}))
_TOOLS["nf_library_setting_usage_record"] = ("Link an exact current manuscript passage to the adopted reviewed setting.",
    object_schema(**_setting_target, setting_version_id=_UUID, scene_id=_UUID, revision_ref=_ARTIFACT,
                  passage=_setting_passage, idempotency_key={**_KEY, **_draft_text}))
_TOOLS["nf_library_setting_impact_review"] = ("Assign, recheck or close an impact against the exact selected draft and world.",
    object_schema(**_setting_target, impact_id=_UUID, expected_epoch=_EPOCH, idempotency_key={**_KEY, **_draft_text},
                  change={"oneOf": [
                      object_schema(kind={"const": "ASSIGN"}, grant_id=_UUID),
                      object_schema(kind={"const": "RECHECK"}, revision_ref=_ARTIFACT, passage=_setting_passage,
                                    decision={"enum": ["CORRECTED", "COMPATIBLE"]}, reason={**_REASON, **_draft_text}),
                      object_schema(kind={"const": "CLOSE"}),
                  ]}))
_TOOLS["nf_library_search"] = ("Search author manuscripts, editorial settings and annotations in approved library works.",
    object_schema(optional=("after", "limit", "series_id"), universe_id=_UUID, series_id=_UUID, **_draft_search))
_TOOLS["nf_library_search_read"] = ("Read the exact draft revision cited by an authorized cross-work search result.",
    object_schema(optional=("scene_id",), universe_id=_UUID, world_ref=_WORLD, revision_ref=_ARTIFACT, scene_id=_UUID))
_branch_scene = {"work_id": _UUID, "source_branch_id": _UUID, "target_branch_id": _UUID, "scene_id": _UUID}
_TOOLS["nf_library_branch_scene_scopes"] = ("List the authorized direct manuscript forks or parent of a branch.",
    object_schema(work_id=_UUID, branch_id=_UUID))
_TOOLS["nf_library_branch_scene_compare"] = ("Compare one authorized candidate scene, its fork baseline and its parent's scene.",
    object_schema(**_branch_scene))
_TOOLS["nf_library_branch_scene_apply"] = ("Submit selected prose to the target working draft after rechecking both branches.",
    object_schema(**_branch_scene, preview_hash={"type": "string", "pattern": "^[a-f0-9]{64}$"},
                  acknowledge_world_difference={"type": "boolean"}, reason={**_REASON, **_draft_text},
                  idempotency_key={**_KEY, **_draft_text}))
_branch_setting = {**_setting_target, "source_branch_id": _UUID}
_TOOLS["nf_library_branch_setting_preview"] = ("Compare one reviewed setting across two related editorial branches.",
    object_schema(**_branch_setting))
_TOOLS["nf_library_branch_setting_apply"] = ("Adopt the reviewed source setting after rechecking both branches and the target pin.",
    object_schema(**_branch_setting, preview_sha256={"type": "string", "pattern": "^[a-f0-9]{64}$"},
                  acknowledge_conflict={"type": "boolean"}, reason=_replacement_reason,
                  idempotency_key={**_KEY, **_draft_text}))

PROJECT_TOOL_METHODS = {
    "nf_project_task_cancel": "cancel_project_task",
    "nf_project_plan_adopt": "adopt_project_plan",
    "nf_project_queue_intake": "change_queue_intake",
    "nf_project_task_priority": "change_task_priority",
    "nf_project_branch_fork": "create_project_fork",
    "nf_project_branch_archive": "archive_project_branch",
    "nf_project_completion_prepare": "prepare_project_completion",
    "nf_project_completion_decide": "decide_project_completion",
}
PROJECT_HTTP_TOOLS = {"status": "nf_project_status", "resume": "nf_resume_project",
                      **{name.removeprefix("nf_project_"): name for name in PROJECT_TOOL_METHODS}}

WORKSPACE_BACKUP_OPERATIONS = {
    "nf_workspace_backup_list": "list",
    "nf_workspace_backup_read": "read",
    "nf_workspace_backup_start": "start",
    "nf_workspace_backup_resume": "resume",
}
_TOOLS["nf_workspace_backup_list"] = ("List workspace backup, verification and isolated recovery receipts.",
    object_schema(optional=("limit", "archives_only", "after"), limit={"type": "integer", "minimum": 1, "maximum": 100},
                  archives_only={"type": "boolean"}, after=_UUID))
_TOOLS["nf_workspace_backup_read"] = ("Read the current status and receipt of a workspace backup job.",
    object_schema(job_id=_UUID))
_TOOLS["nf_workspace_backup_resume"] = ("Resume an interrupted backup or restore with its recorded scope.",
    object_schema(job_id=_UUID))
_restore_ids = {"type": "array", "items": _UUID, "maxItems": 500, "uniqueItems": True}
_TOOLS["nf_workspace_backup_start"] = ("Start an online backup, verification, isolated recovery or a reviewed scope selection.",
    object_schema(optional=("backup_job_id", "work_ids", "series_ids", "preview_job_id"),
                  operation={"enum": ["CREATE", "VERIFY", "RESTORE", "CATALOG", "PREVIEW", "RESTORE_SELECTION"]},
                  idempotency_key={**_KEY, **_draft_text}, backup_job_id=_UUID, work_ids=_restore_ids,
                  series_ids=_restore_ids, preview_job_id=_UUID))

_VALIDATORS = {name: Draft202012Validator(schema, format_checker=FormatChecker())
               for name, (_, schema) in _TOOLS.items()}
