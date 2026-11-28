"""Versioned genre templates for editorial planning."""

from unicodedata import normalize

from novel_factory.domain.errors import DomainError


def _template(template_id, version, title, fields, checks):
    return {"template_id": template_id, "version": version, "title": title,
            "fields": {key: {"label": label, "prompt": prompt} for key, label, prompt in fields},
            "checks": list(checks)}


_CLUES = (
    ("clues", "线索", "登记线索以及读者首次可见的章节。"),
    ("alibi", "不在场证明", "记录声称的行程、真实行程和可核对依据。"),
    ("misdirection", "误导项", "记录误导的来源和可推翻它的证据。"),
    ("reveal", "揭示章节", "记录揭晓的章场和知情者。"),
)
_HORROR = (
    ("rules", "规则原文", "保留规则的准确措辞、来源和版本。"),
    ("trigger", "触发条件", "写明地点、时段、对象和实际触发信号。"),
    ("exceptions", "例外条款", "记录明示例外、授权范围和失效条件。"),
    ("cost", "违背代价", "记录一次违规的直接后果与可见证据。"),
)

TEMPLATES = (
    _template("mystery", 1, "悬疑", _CLUES, ("推理前是否已经向读者给出必要线索？",)),
    _template("rules_horror", 1, "规则怪谈", _HORROR, ("情节是否使用当时有效的规则版本？",)),
    _template("rules_horror", 2, "规则怪谈", (*_HORROR, ("provenance", "规则作用范围", "登记规则发布者、作用区域和可能的上位条款。")),
              ("情节是否使用当时有效的规则版本？", "读者能否在破例前查到证据？")),
    _template("fantasy", 1, "奇幻与玄幻", (
        ("mechanism", "超自然原理", "记录能力如何生效与练成的门槛。"),
        ("limits", "能力边界", "记录失效条件以及战力、境界的可比范围。"),
        ("cost", "修炼消耗", "记录资源来源、反噬与恢复条件。"),
    ), ("战力和资源变化是否符合此前的设定？",)),
    _template("science_fiction", 1, "科幻", (
        ("mechanism", "技术原理", "记录技术依赖、原型和启用条件。"),
        ("limits", "技术边界", "记录环境、能耗和基础设施限制。"),
        ("era", "技术出现年代", "记录研发、普及和具体场景的时间顺序。"),
    ), ("技术是否早于相应的研发或传播记录出现？",)),
    _template("romance", 1, "爱情", (
        ("relationship", "关系阶段", "记录双方起点、关系变化和对应章节。"),
        ("motivation", "情感转折动机", "分别记录双方的选择及其成本。"),
    ), ("双方的情感转折是否各有足够动机？",)),
    _template("historical", 1, "历史", (
        ("provenance", "史料出处", "区分史料、存疑记载和小说改写。"),
        ("era", "称谓与时代器物", "记录称谓、制度、器物的适用年代。"),
    ), ("时代器物与人物称谓是否符合该时段？",)),
)
_REGISTRY = {(item["template_id"], item["version"]): item for item in TEMPLATES}

AXES = ("secondary", "subgenres", "forms", "media", "audiences", "styles", "content_notes")


def empty_profile():
    return {"classification": {"primary": None, **{axis: [] for axis in AXES}}, "templates": [], "fields": {}}


def _classification(value):
    primary = value["primary"].strip() if value["primary"] is not None else None
    result = {axis: list(dict.fromkeys(item.strip() for item in value[axis])) for axis in AXES}
    if primary and primary in result["secondary"]:
        raise DomainError("INVALID_ARGUMENT", "A primary genre cannot also be secondary")
    return {"primary": primary, **result}


def compose(previous, change):
    refs = change["templates"]
    if len({ref["template_id"] for ref in refs}) != len(refs):
        raise DomainError("INVALID_ARGUMENT", "Select one version of each genre template")
    options = {}
    for ref in refs:
        template = _REGISTRY.get((ref["template_id"], ref["version"]))
        if template is None:
            raise DomainError("INVALID_ARGUMENT", "Unknown genre template version")
        for field_id, definition in template["fields"].items():
            options.setdefault(field_id, []).append({**definition, "source": ref})

    old = previous["fields"]
    detach = set(change.get("detach", ()))
    remove = set(change.get("remove", ()))
    custom = change.get("custom_fields", {})
    values = change.get("values", {})
    if (not detach <= {key for key, field in old.items() if field["source"]}
            or not remove <= {key for key, field in old.items() if field["source"] is None}
            or remove & (custom.keys() | values.keys())):
        raise DomainError("INVALID_ARGUMENT", "Select an existing field of the appropriate kind")
    old_refs = {(ref["template_id"], ref["version"]) for ref in previous["templates"]}
    fields, conflicts = {}, {}
    for key in sorted(options.keys() | old.keys() | custom.keys()):
        prior = old.get(key)
        inherited = options.get(key, [])
        choice = change.get("choices", {}).get(key)
        if key in remove:
            prior = None
        value = values.get(key, prior["value"] if prior else "")
        if key in custom and inherited and not (key in detach or prior and prior["source"] is None):
            raise DomainError("INVALID_ARGUMENT", "Detach the inherited field before editing its definition")
        if key in custom or key in detach or (prior and prior["source"] is None) or (not inherited and value and prior):
            fields[key] = {"label": custom[key].strip() if key in custom else prior["label"],
                           "prompt": "", "source": None, "value": value}
        elif inherited:
            if len({(field["label"], field["prompt"]) for field in inherited}) == 1:
                selected = inherited[0]
            else:
                prior_source = prior["source"] if prior else None
                sources = {(item["source"]["template_id"], item["source"]["version"]) for item in inherited}
                old_sources = {ref for ref in old_refs if key in _REGISTRY[ref]["fields"]}
                preferred = choice or (prior_source["template_id"] if prior_source and sources == old_sources else None)
                selected = next((field for field in inherited if field["source"]["template_id"] == preferred), None)
                if not selected:
                    conflicts[key] = inherited
                    continue
            fields[key] = {**selected, "value": value}
    if values.keys() - fields.keys() - conflicts.keys() or len(fields) + len(conflicts) > 40:
        raise DomainError("INVALID_ARGUMENT", "Use existing field IDs and keep at most 40 fields")
    return {"classification": _classification(change["classification"]), "templates": refs, "fields": fields}, conflicts


def restore_profile(target, current):
    fields = {key: dict(field) for key, field in target["fields"].items()}
    for key, field in current["fields"].items():
        if field["source"] is None or (key not in fields and field["value"]):
            fields[key] = {**field, "source": None, "prompt": ""}
        elif key in fields:
            fields[key]["value"] = field["value"]
    if len(fields) > 40:
        raise DomainError("INVALID_ARGUMENT", "Remove unused custom fields before restoring the profile")
    return {**target, "fields": fields}


def label_conflicts(profile):
    labels = {}
    for key, field in profile["fields"].items():
        label = field["label"]
        normalized = " ".join(normalize("NFKC", label).casefold().split())
        labels.setdefault(normalized, []).append({"field_id": key, "label": label})
    return [entries for entries in labels.values() if len(entries) > 1]


def compare(before, after):
    return {"classification": [axis for axis in before["classification"]
                               if before["classification"][axis] != after["classification"][axis]],
            "templates": before["templates"] != after["templates"],
            "fields": [{"field_id": key, "before": before["fields"].get(key), "after": after["fields"].get(key)}
                       for key in sorted(before["fields"].keys() | after["fields"].keys())
                       if before["fields"].get(key) != after["fields"].get(key)]}
