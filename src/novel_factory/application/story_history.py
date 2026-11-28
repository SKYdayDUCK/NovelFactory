"""Read the longitudinal writing history from committed production events."""

from ..domain.temporal import point_key

SETTING_IMPACT_TOPICS = {
    "author.branch_setting_adopted": ("从分支采纳设定条目", None),
    "author.setting_usage_recorded": ("登记设定引用段落", None),
    "author.setting_impacts_opened": ("登记采纳新版的受影响段落", None),
    "author.setting_impact_assign": ("分派设定核对", None),
    "author.setting_impact_recheck": ("复核设定引用段落", None),
    "author.setting_impact_close": ("关闭设定核对", None),
}

CONTINUITY_TOPICS = {
    "continuity.prepared": ("登记卷间连续性候选", "candidate_ref"),
    "continuity.reviewed": ("审阅卷间连续性", "review_ref"),
    "continuity.published": ("采用经审阅的卷间连续性", "snapshot_ref"),
    "canon.promoted": ("采用修订后的正史", None),
}
CONTINUITY_EVIDENCE = {
    "continuity.prepared": "CONTINUITY_CANDIDATE",
    "continuity.reviewed": "CONTINUITY_REVIEW",
    "continuity.published": "CONTINUITY_SNAPSHOT",
}

TOPICS = {
    **SETTING_IMPACT_TOPICS,
    **CONTINUITY_TOPICS,
    "world.initialized": ("创建作品世界", None),
    "story.design.saved": ("保存完整故事方案", "design_ref"),
    "author.draft_submitted": ("提交作者草稿", "revision_ref"),
    "author.genre_profile_saved": ("保存作品类型配置", "profile_ref"),
    "author.import_staged": ("准备旧稿批次", None),
    "author.import_applied": ("提交旧稿分批", None),
    "author.import_rebased": ("核对旧稿剩余场次的世界版本", None),
    "author.import_withdrawn": ("撤回可安全移除的导入场次", None),
    "author.import_extraction_proposed": ("登记旧稿设定候选", "extraction_ref"),
    "author.import_extraction_reviewed": ("审阅旧稿设定候选", "extraction_ref"),
    "author.publication_scheduled": ("登记渠道排期", "publication_ref"),
    "author.publication_reported": ("登记渠道发表回执", "publication_ref"),
    "author.replacement_applied": ("批量替换正文", None),
    "author.replacement_undone": ("撤销正文替换批次", None),
    "author.scene_restructured": ("调整章场结构", "structure_ref"),
    "author.branch_scene_adopted": ("采纳另一分支的场次草稿", "revision_ref"),
    "author.branch_created": ("建立试稿分支", None),
    "author.branch_archive_changed": ("调整分支归档状态", None),
    "production.queue_intake_changed": ("调整分支任务领取", None),
    "production.task_priority_changed": ("调整任务优先级", None),
    "planning.candidate": ("保存规划候选", "artifact_ref"),
    "planning.world_reviewed": ("审阅世界设定", "review_ref"),
    "planning.selected": ("采纳卷纲", "plan_ref"),
    "planning.replanned": ("重新规划", "plan_ref"),
    "release.batch_planned": ("登记写作批次", "batch_ref"),
    "narrative.scene_planned": ("登记章场规划", "scene_ref"),
    "world.accepted": ("接受世界事件", None),
    "narrative.draft": ("提交正式流程中的正文草稿", "draft_ref"),
    "narrative.assertions_extracted": ("提取正文事实与认知", "extraction_ref"),
    "narrative.reconciled": ("核对正文和世界状态", "reconciliation_ref"),
    "narrative.accepted": ("采纳正文", "acceptance_ref"),
    "editorial.review_submitted": ("提交审稿报告", "review_ref"),
    "editorial.session_started": ("开启编辑会话", "session_ref"),
    "editorial.decision_recorded": ("记录编辑决定", "decision_ref"),
    "editorial.approved": ("批准正文定稿", "approval_ref"),
    "literary.review.changed": ("更新全书审读", "round_ref"),
    "story.completion.decided": ("作出完结判定", "decision_ref"),
    "story.external_completion.assigned": ("登记整书审读清单", "assignment_ref"),
    "story.external_completion.decided": ("登记外部整书判定", "decision_ref"),
    "release.frozen": ("冻结定稿版本", "release_ref"),
}
PLAN_LABELS = {
    "WORLD_DOSSIER": "保存世界设定候选",
    "VOLUME_CONTRACT": "保存卷契约",
    "PLAN_REVISION": "保存卷纲候选",
}
PLANNING_EVIDENCE = {
    "story.design.saved": "INITIAL_STORY_DESIGN",
    "planning.world_reviewed": "DOSSIER_REVIEW",
    "planning.selected": "PLAN_REVISION",
    "planning.replanned": "PLAN_REVISION",
    "release.batch_planned": "WRITING_BATCH",
    "narrative.scene_planned": "SCENE_PLAN",
}
MANUSCRIPT_EVIDENCE = {
    "narrative.draft": "NARRATIVE_DRAFT",
    "narrative.accepted": "NARRATIVE_ACCEPTANCE",
    "literary.review.changed": "BOOK_REVIEW_ROUND",
    "story.completion.decided": "STORY_COMPLETION_DECISION",
    "release.frozen": "RELEASE_RECORD",
}
CHECK_EVIDENCE = {
    "narrative.assertions_extracted": "ASSERTION_EXTRACTION",
    "narrative.reconciled": "RECONCILIATION_REPORT",
}
EDITORIAL_EVIDENCE = {
    "editorial.review_submitted": "REVIEW_REPORT",
    "editorial.session_started": "EDITORIAL_SESSION",
    "editorial.decision_recorded": "EDITORIAL_DECISION",
    "editorial.approved": "EDITORIAL_APPROVAL",
    "story.external_completion.assigned": "EXTERNAL_BOOK_COMPLETION_ASSIGNMENT",
    "story.external_completion.decided": "EXTERNAL_BOOK_COMPLETION_DECISION",
}
GENRE_PROFILE_KIND = "AUTHOR_GENRE_PROFILE"
MANUSCRIPT_TOPICS = {
    *PLANNING_EVIDENCE, *MANUSCRIPT_EVIDENCE, *CHECK_EVIDENCE, *EDITORIAL_EVIDENCE,
    *SETTING_IMPACT_TOPICS, *CONTINUITY_TOPICS,
    "author.draft_submitted", "author.import_staged", "author.import_applied", "author.import_rebased", "author.import_withdrawn",
    "author.import_extraction_proposed", "author.import_extraction_reviewed",
    "author.publication_scheduled", "author.publication_reported",
    "author.replacement_applied", "author.replacement_undone",
    "author.scene_restructured",
    "author.branch_scene_adopted",
    "planning.candidate",
}
EDIT_PHASE = {"STRUCTURE": "结构编辑", "SEAM": "核对章间接缝", "LANGUAGE": "语言编辑"}
WORLD_EVIDENCE = {"WORLD_DOSSIER", "DOSSIER_REVIEW", "RELEASE_RECORD", "WRITING_BATCH"}


def evidence_kind(topic, payload):
    if topic == "author.draft_submitted":
        return "AUTHOR_SCENE_DRAFT" if payload.get("scene_id") else "AUTHOR_WORLD_DRAFT"
    if topic == "author.genre_profile_saved":
        return GENRE_PROFILE_KIND
    if topic == "author.branch_scene_adopted":
        return "AUTHOR_SCENE_DRAFT"
    if topic == "planning.candidate" and payload.get("kind") in PLAN_LABELS:
        return payload["kind"]
    return (PLANNING_EVIDENCE.get(topic) or MANUSCRIPT_EVIDENCE.get(topic)
            or CHECK_EVIDENCE.get(topic) or EDITORIAL_EVIDENCE.get(topic) or CONTINUITY_EVIDENCE.get(topic))


def can_read_evidence(kind, grant, payload=None, history_grants=None):
    for source in (payload or {}).get("historical_sources", ()):
        world = source["world_ref"]
        historical = (history_grants or {}).get((world["work_id"], world["branch_id"]))
        through = source["through"]
        if not historical or not can_read_evidence(kind, historical) or (
            through is not None and point_key(through) > point_key(historical["max_story_time"])
        ):
            return False
    if kind in {"AUTHOR_SCENE_DRAFT", "AUTHOR_WORLD_DRAFT", GENRE_PROFILE_KIND}:
        return "READ" in grant["capabilities"] and "PLAN" in grant["planes"]
    if kind in CONTINUITY_EVIDENCE.values():
        return ("PLAN_READ" in grant["capabilities"] and {"PLAN", "WORLD"} <= set(grant["planes"])
                and grant["actor_id"] is None)
    if kind in CHECK_EVIDENCE.values() or kind in EDITORIAL_EVIDENCE.values() or kind == "SCENE_PLAN":
        return (
            "PLAN_READ" in grant["capabilities"]
            and {"WORLD", "BELIEF"} <= set(grant["planes"])
            and grant["actor_id"] is None
        )
    return (
        kind is not None
        and "PLAN_READ" in grant["capabilities"]
        and (kind not in WORLD_EVIDENCE or "WORLD" in grant["planes"])
        and (kind not in MANUSCRIPT_EVIDENCE.values() and kind != "WRITING_BATCH" or grant["actor_id"] is None)
    )


def entry(row, grant, history_grants=None):
    payload = row["payload"]
    topic = row["topic"]
    label, ref_key = TOPICS[topic]
    detail = {}
    if topic == "author.genre_profile_saved" and payload["restored"]:
        label = "回滚作品类型配置"
    elif topic == "author.draft_submitted":
        detail = {
            key: payload[key]
            for key in ("scene_id", "revision_number", "role", "findings", "checked", "import_source")
            if key in payload
        }
        detail.update(
            {key: value for key, value in (row["draft_fields"] or {}).items() if value is not None}
        )
        if "annotation_change" in detail:
            label = {"add": "添加段落批注", "resolve": "解决段落批注"}[
                detail["annotation_change"]["action"]
            ]
    elif topic in {"author.import_staged", "author.import_applied", "author.import_rebased", "author.import_withdrawn"}:
        detail = {key: payload[key] for key in ("batch_id", "source_sha256", "total", "next_index")}
    elif topic in {"author.publication_scheduled", "author.publication_reported"} and can_read_evidence("RELEASE_RECORD", grant):
        detail = {key: payload[key] for key in ("entry_id", "channel", "unit", "status")}
    elif topic in {"author.import_extraction_proposed", "author.import_extraction_reviewed"}:
        detail = {key: payload[key] for key in ("batch_id", "candidate_id", "title", "category", "status")}
    elif topic in {"author.replacement_applied", "author.replacement_undone"}:
        detail = {key: payload[key] for key in ("batch_id", "scene_count")}
    elif topic == "author.scene_restructured":
        detail = {key: payload[key] for key in ("operation_id", "action")}
    elif topic == "author.branch_scene_adopted":
        detail["scene_id"] = payload["scene_id"]
        source = payload["source_world_ref"]
        source_grant = (history_grants or {}).get((source["work_id"], source["branch_id"]))
        if source_grant is not None and can_read_evidence("AUTHOR_SCENE_DRAFT", grant):
            detail["source_draft_ref"] = payload["source_revision_ref"]
    elif topic in SETTING_IMPACT_TOPICS:
        record = payload.get("receipt", payload)
        detail = {key: record[key] for key in ("setting_id", "scene_id", "impact_count", "status") if key in record}
    elif topic == "author.branch_archive_changed":
        label = "归档试稿分支" if payload["archived"] else "解除试稿分支归档"
        detail["version"] = payload["version"]
    elif topic == "production.queue_intake_changed":
        label = "暂停分支任务领取" if payload["paused"] else "开放分支任务领取"
        detail["version"] = payload["version"]
    elif topic == "production.task_priority_changed":
        detail = {key: payload[key] for key in ("task_id", "generation", "priority", "version")}
    elif topic == "planning.candidate":
        label = PLAN_LABELS.get(payload.get("kind"), label)
    elif topic == "narrative.scene_planned":
        detail["scene_id"] = payload["scene_id"]
    elif topic == "narrative.reconciled" and can_read_evidence(CHECK_EVIDENCE[topic], grant):
        detail["status"] = payload["status"]
    elif topic in CONTINUITY_TOPICS:
        detail.update({key: payload[key] for key in ("operation", "volume_count", "selection_epoch", "epoch")
                       if key in payload})
    elif topic == "editorial.decision_recorded":
        label = EDIT_PHASE.get(payload["phase"], label)
    elif topic in {"story.completion.decided", "story.external_completion.decided"}:
        label = "判定仍需续写" if payload["decision"] == "CONTINUE" else "通过故事完结判定"
    if ref_key and ref_key in payload:
        detail["revision_ref"] = payload[ref_key]
        if can_read_evidence(evidence_kind(topic, payload), grant, payload, history_grants):
            detail["can_read_evidence"] = True
            if topic == "narrative.draft" and "author_draft_ref" in payload:
                detail["author_draft_ref"] = payload["author_draft_ref"]
    if "decision" in payload:
        detail["decision"] = payload["decision"]
    if "review_state" in payload:
        detail["review_state"] = payload["review_state"]
    return {
        "event_id": row["outbox_id"],
        "created_at": row["created_at"].isoformat(),
        "topic": topic,
        "label": label,
        "world_ref": payload["world_ref"],
        **detail,
    }
