# 作者工作台与章场草稿

主创 Agent 和人工编辑使用同一草稿服务。配置 MCP 绑定时，将 `binding.mode` 设为 `author_desk`，并填入作品和分支 ID。凭据由可信管理端签发。服务要求 `author_agent` 或 `human_editor` 角色、单分支、`PLAN` 查询面及完整故事范围。有 `READ` 可列出和读取草稿，有 `ARTIFACT_WRITE` 可提交。角色和权限由服务端读取。

| 操作 | MCP 工具 | HTTP POST 路径尾段 |
| --- | --- | --- |
| 按卷、章、场读取标题和版次 | `nf_scene_draft_list` | `/scene-draft/list` |
| 读取某场当前或历史正文 | `nf_scene_draft_read` | `/scene-draft/read` |
| 新建、移动、改名、改正文或编辑说明 | `nf_scene_draft_submit` | `/scene-draft/submit` |
| 读取作品级草稿 | `nf_world_draft_read` | `/world-draft/read` |
| 修改作品级草稿 | `nf_world_draft_submit` | `/world-draft/submit` |
| 查看近期主创 MCP 调用 | `nf_world_draft_activity` | `/world-draft/activity` |
| 查阅系统自动生成的创作日志 | `nf_world_draft_history` | `/world-draft/history` |
| 从日志打开世界、规划、正式稿或定稿的原始版本 | `nf_world_draft_evidence` | `/world-draft/evidence` |
| 读取正式世界时间线、关系与已获知内容 | `nf_world_draft_query` | `/world-draft/query` |
| 在固定世界版本查找实体 | `nf_world_draft_subjects` | `/world-draft/subjects` |
| 浏览实际接受的世界修订 | `nf_world_draft_atlas_versions` | `/world-draft/atlas_versions` |
| 查阅某个实体的生效历史 | `nf_world_draft_atlas_entity` | `/world-draft/atlas_entity` |
| 查阅固定世界版本内某个实体的已收录直接关系 | `nf_world_draft_atlas_neighbors` | `/world-draft/atlas_neighbors` |
| 查阅正式发生、认知条目及其来源 | `nf_world_draft_atlas_event` | `/world-draft/atlas_event` |
| 读取和保存本分支的私有工作台 | `nf_world_draft_workspace_read`、`nf_world_draft_workspace_save` | `/world-draft/workspace_read`、`/world-draft/workspace_save` |
| 对照同一草稿的两份修订 | `nf_scene_draft_compare`、`nf_world_draft_compare` | `/scene-draft/compare`、`/world-draft/compare` |
| 保存、列出、读取本人的私有章场恢复点 | `nf_scene_draft_checkpoint_save`、`nf_scene_draft_checkpoint_list`、`nf_scene_draft_checkpoint_read` | `/scene-draft/checkpoint_save`、`/scene-draft/checkpoint_list`、`/scene-draft/checkpoint_read` |
| 按候选冻结世界检查规划 | `nf_world_draft_plan_preview` | `/world-draft/plan_preview` |
| 预检并提交规划候选 | `nf_world_draft_plan_submit` | `/world-draft/plan_submit` |
| 预览旧稿、调整位置并准备导入 | `nf_world_draft_import_preview`、`nf_world_draft_import_stage` | `/world-draft/import_preview`、`/world-draft/import_stage` |
| 检查批次或原文、续跑、复核世界版本 | `nf_world_draft_import_status`、`nf_world_draft_import_apply`、`nf_world_draft_import_rebase` | `/world-draft/import_status`、`/world-draft/import_apply`、`/world-draft/import_rebase` |
| 预览及确认撤回可移除的导入场次 | `nf_world_draft_import_withdraw_preview`、`nf_world_draft_import_withdraw` | `/world-draft/import_withdraw_preview`、`/world-draft/import_withdraw` |
| 提交、查阅和审读旧稿设定候选 | `nf_world_draft_import_extractions_submit`、`nf_world_draft_import_extractions`、`nf_world_draft_import_extraction_review` | `/world-draft/import_extractions_submit`、`/world-draft/import_extractions`、`/world-draft/import_extraction_review` |
| 搜索当前稿件、设定草案和批注 | `nf_world_draft_search`、`nf_library_search` | `/world-draft/search`、`/api/v1/library/search` |
| 按场、卷或章预览、提交和撤销批量替换 | `nf_scene_draft_replace_preview`、`nf_scene_draft_replace_apply`、`nf_scene_draft_replace_undo` | `/scene-draft/replace_preview`、`/scene-draft/replace_apply`、`/scene-draft/replace_undo` |
| 收藏、浏览和移除本人的精确阅读位置 | `nf_scene_draft_bookmark_save`、`nf_scene_draft_bookmark_list`、`nf_scene_draft_bookmark_remove` | `/scene-draft/bookmark_save`、`/scene-draft/bookmark_list`、`/scene-draft/bookmark_remove` |
| 拆并草稿并查阅源稿和批注定位 | `nf_scene_draft_structure_preview`、`nf_scene_draft_structure_apply`、`nf_scene_draft_structure_read` | `/scene-draft/structure_preview`、`/scene-draft/structure_apply`、`/scene-draft/structure_read` |
| 渠道排期、导出及实际发表登记 | `nf_world_draft_publication_list`、`publication_read`、`publication_schedule`、`publication_export`、`publication_record`，省略重复前缀 | `/world-draft/publication_list`、`publication_read`、`publication_schedule`、`publication_export`、`publication_record`，省略重复路径 |
| 查看真实制作队列、阻塞原因和待裁决数 | `nf_world_draft_workflow` | `/world-draft/workflow` |
| 查阅或恢复本分支制作任务 | `nf_project_status`、`nf_resume_project` | `/production/status`、`/production/resume` |
| 分支管理员取消指定任务代际、批准者采纳已核对卷纲 | `nf_project_task_cancel`、`nf_project_plan_adopt` | `/production/task_cancel`、`/production/plan_adopt` |
| 暂停或开放分支领取，调整尚未领取的任务优先级 | `nf_project_queue_intake`、`nf_project_task_priority` | `/production/queue_intake`、`/production/task_priority` |
| 以当前世界和稿件建立试稿分支 | `nf_project_branch_fork` | `/production/branch_fork` |
| 归档或重新打开试稿分支 | `nf_project_branch_archive` | `/production/branch_archive` |
| 查阅有权限的试稿分支、对照共同基线并选择性提交正文 | `nf_library_branch_scene_scopes`、`nf_library_branch_scene_compare`、`nf_library_branch_scene_apply` | `/api/v1/library/branch_scene_scopes`、`branch_scene_compare`、`branch_scene_apply`（后两项省略前缀） |

HTTP 路径统一从 `/api/v1/works/{work_id}/branches/{branch_id}` 开始，通过 Bearer 凭据访问。浏览器从 `/author/world-draft` 进入。请求结构以运行时工具目录为准。[输入 Schema](../src/novel_factory/application/tool_catalog.py)

暂停领取和调整优先级由绑定分支的管理员操作，提交时带调度台返回的版本号。暂停期间已在运行的任务可交付结果，现有期限继续计时。优先级只用于同一调度类别内的排序，依赖、配额、分支间公平和当前授权仍优先。恢复领取后，普通排队任务按原约束继续调度；需要恢复过期租约或重新检查前提时，另用分支调度恢复入口。设置变更会自动追加到创作日志。

从 `0028_unicode_author_search` 升到 `0029_author_queue_controls` 会给分支和任务增加默认开启、常规优先级的控制字段。PostgreSQL 17 上添加常量默认值无需重写历史表。迁移期间两张表需短暂取得 DDL 锁，并检查任务优先级约束。回退前可从控制回执和创作日志复核已发生的设置变更。

试稿分支建立时封存当前稿件引用。操作员给两侧分支分别签发作者或编辑授权，并将它们加入书库绑定后，可在稿件页打开三方对照。对照从初次分叉或最近一次采纳的正文出发。目标已独立改稿、已删除场次或预览后发生变化时，服务会报冲突。采纳可将指定场次的正文登记为目标工作稿，并保留原有批注的历史锚点。正式世界和发布版本分别通过各自审批流程变更。迁移 `0030_author_branch_baseline` 新建基线表，从后续候选分支开始保留快照。缺少真实分叉基线的历史分支可以对照正文，需要手工合并。

在试稿分支的调度台可暂时归档该分支，已进入交付或审阅的任务先处理完。归档后可以查阅并对照历史，也可明确选择从该分支引入候选正文。重新打开后可恢复编写，任务领取另行开放。迁移 `0031_author_branch_archive` 增加分支归档标识，历史分支默认可继续编写。

为主创或外部审读 Agent 签发绑定时，可用 `scripts/provision_author.py --agent-label "AGY Neon High"` 配置活动窗口显示名。系统显示授权分支内实际发生的 MCP 调用和结果，模型在两次调用之间的工作没有系统访问记录。

使用服务的命令行入口时，把浏览器访问的地址加入 `NF_ALLOWED_ORIGINS`，例如 `http://127.0.0.1:8000`。试演脚本自动配置试演端口的访问来源。

## 恢复工作台

从桌面的工作台设置保存或恢复布局。全屏面板的标题栏也可以直接保存。恢复时带回页面、导航栏、世界时点、面板停靠和正常尺寸。全屏后再还原可回到保存的尺寸和位置，换到另一个窗口尺寸时按可用空间调整。打开了普通阅读窗或全屏阅读窗时，可回到对应世界版本下选中的世界事件、角色认知或实体。

MCP 的 `workspace_read` 返回 `epoch` 和 `state`。用这一代次调用 `workspace_save`，在 `patch` 里更新需要修改的顶层字段。`panels` 以面板名为键，每个值给出停靠方式、显示状态及可选的正常态矩形。面板值传 `null` 恢复默认，`location` 传 `null` 清除查阅位置。过期代次需要重新读取。默认停靠使用各面板的桌面位置，例如编辑抽屉在右侧，手动移出的面板使用 `floating`。

保存只影响当前身份和作品分支。恢复时会重新检查世界版本及实体、事件或认知的查阅权限。旧位置不可访问时仍可恢复布局。稿件的精确修订与段落可通过独立的章场收藏入口查看。

## 写作顺序

1. 给新场生成一个 UUID。用 `read` 读取该 `scene_id`，取得 `world_ref`。新场的草稿和修订引用均为 `null`。已有场次用 `list` 找到 `scene_id`。
2. 提交 `scene_id`、`world_ref`、`expected_ref`、`changes`、`reason` 与 `idempotency_key`。初次提交用 `expected_ref: null`，并在 `changes` 中包含如 `"placement": {"volume": 1, "chapter": 2, "position": 3, "title": "取证"}` 的位置和标题。正文和编辑说明可分别通过 `scene_text` 与 `editor_note` 随同提交。移动或改名沿用同一个 `scene_id`。
3. 保存回执中的 `revision_ref` 和 `revision_number`。用 `read` 同时传入 `scene_id`、`revision_ref` 可以查看历史稿。从相同世界版本修改两个不同场次，各自比较本场源版本。同一场的旧版提交收到 `DRAFT_VERSION_CONFLICT`。
4. 正式世界发生变化时，旧的 `world_ref` 会返回 `HEAD_CONFLICT`。重读后，如果 `world_changed` 为真，核对草稿与当前世界，将草稿中的 `draft.world_ref` 作为 `reviewed_draft_world_ref` 一起回传。原样重试提交使用原幂等键，另一次章场提交使用新键。

改术语或替换定点原文时，`changes.scene_text_replacement` 可提交 `find`、`replace` 和预期匹配数 `occurrences`。服务在本场 `expected_ref` 对应的原稿中逐字匹配，按普通正文修订登记新版本。匹配数有变化时保留原稿并报告 `TEXT_REPLACEMENT_MISMATCH`。一次提交可选择全文或精确替换。

批量替换的预览可限定卷、章或明确的一组场次。提交时逐场校验原修订和匹配数，一批最多 20 场，同一提交事务生成新修订与日志。撤销前核对这些场次仍停在替换产生的修订。任一场已继续修改时，保留整批现行内容。撤销成功后仍可查看替换时的历史稿。

拆分按原始换行和字符偏移进行。合并把第二场正文接到第一场，原修订可回读。预览会标出仍被引用的来源，并列出各条批注在新正文的候选位置。无法唯一定位的批注等待编辑选定段落。合并引入的原稿、编辑备注和批注可从自动日志打开。

`list` 可直接传空对象。默认 50 条，至多 100 条。响应中的 `next_cursor` 非空时，把它完整传回下次 `list`。分页按卷、章、场序号和场 UUID 排序，支持同一位置保留多个草稿。列表每页读取当前状态，重新编排时从第一页刷新。`has_prose` 区分已有正文与只登记了位置的待写场次。正文按需加载。

章场编辑备注最多 16,000 字符，以便保留独立审稿的逐条结论与原文引句。

桌面在本机保存已输入的章场修改，按作品、分支及编辑身份恢复最近场次、改稿和编辑位置。「保存恢复点」还可在服务端保留一份私有副本，支持由同一身份通过 MCP 或另一台设备打开。副本绑定原 `base_ref` 和 `world_ref`，可包含正文、备注、理由，以及编辑器的 UTF-16 光标位置和滚动像素。即使现行场次已更新，恢复点也能保存和读取。在界面恢复后先核对现行稿和改稿，再决定是否更新基线与提交。两个不同的副本各有 ID，相同输入重试沿用原 ID。恢复点保存后仍需走正常修订提交。

## 旧稿接管

桌面在「稿件与审核 → 接管旧稿」选择 UTF-8 文件或粘贴正文。系统识别单独一行的编号卷、章、场标题。无编号标题的内容保留原样。单批最多 500,000 个 Unicode 字符、200 场，单场至多 8,000 字符。稿件较长时按卷拆批。预览可修正卷、章、场和标题，并提示目标位置冲突。卷章场标题之外的正文按原文件字符区间保存。

1. 带当前 `world_ref`、`source`，以及可选的起始卷、起始章和场次位置调整调用 `import_preview`。位置调整按返回的零起点条目索引指明。
2. 确认预览后带原参数及 `preview_sha256` 调用 `import_stage`，取得 `batch_id`。预览无写入，准备批次保存不可变的原文与切片清单。
3. 用 `import_status` 读进度。传 `entry_index` 时会同时得到该场原文和半开字符跨度。桌面也可从导入后的场景通过「查阅旧稿原文」打开。
4. 用 `import_apply` 提交下一批，填写进度返回的 `world_ref` 和 `next_index`，后者作为 `expected_index`。每次最多 8 场，场次、进度、自动日志一同提交。目标场已被别人占用时整批停下，移开后可以续跑。已导入场次后来新增的修订可继续编辑。
5. 世界版本在两批间更新时，先核对变化，调用 `import_rebase` 明确确认剩余场次改用新的世界版本。填写当前批次版本 `prior_world_ref`、待复核 `world_ref` 和检查点。先前的场次与原始出处保留。
6. 撤回前调用 `import_withdraw_preview`。曾修改的场次、已被任务或世界资料引用的原版、以及关联私有恢复点的场次会保留。确认精确预览摘要后只从当前列表撤出其余场次，并封存批次进度。原文和历史修订仍可查。

主创 Agent 可以按场读取原稿并提交人物、场所、关系、规则等抽取候选，附精确引文和字符偏移。通过 GUI 或 MCP 可按批次审核同一份候选。候选获确认后可作为设定参考。正式世界事实仍经世界提案流程。

## 书稿检索与渠道交付

在稿件页搜索当前分支，或在书架选宇宙与系列后搜索授权作品。查询返回现行工作副本的匹配摘要、修订和 Unicode 码点跨度。索引涵盖正文、设定草稿和批注文本。跨作品结果用 `nf_library_search_read` 或 `/api/v1/library/search_read` 打开命中的精确修订，并重新检查分支授权。数据库迁移 `0028_unicode_author_search` 为三字及以上的查询建立字符索引，中文检索可在 PostgreSQL 默认 `C` 排序规则下使用该索引。

桌面稿件页的「渠道交付」可针对已冻结稿件登记排期。每项保存精确的冻结版本、选中的场次序号和稿件清单摘要。同一个交付单元在不同渠道各有独立记录。每次调整留有旧排期可回看。定稿导出只包含该排期选中的正文，可选 TXT 或 Markdown。

发表后可提供外部章号、实际时间、人工核验说明、排期修订和导出摘要，登记发表回执。系统核对摘要和排期修订，日志自动记录排期及实际发表登记。向外部渠道发布仍由编辑通过渠道自己的工具完成。

## 分支选用

同一作品、同一卷的正式规划选用按分支保存。旧的作品级选用记录通过规划自身的作品、分支和卷信息确认归属。未来场次清单还须和该规划的指纹匹配。原采纳回执仍可重放，旧的任务按其固定规划与所属分支核对。

调度台的批准入口使用分支批准凭据。采纳事务重新核对候选的确切世界版本、当前选用和硬前提。取消任务使用分支管理员凭据和精确代际。已接受任务不可取消，已经发出的外部模型调用沿原有对账流程处理。

## 段落批注与 Agent 写作上下文

- `nf_scene_draft_read` 返回 `paragraphs` 和 `annotations`。按正文里非空的行确定段落，编号从零开始，正文保留原有空行与缩进。批注保存原稿引用、原段号码、引文和提交者。
- 新增批注时提交 `changes.annotation = {"action":"add","paragraph":0,"message":"请交代她如何认出笔迹。"}`，并用正在查阅的修订做 `expected_ref`。新增批注与改正文分开提交，避免编号指向另一段。解决时传 `{"action":"resolve","annotation_id":"…"}` 且填写理由。MCP 可在同一提交中修正文并解决批注。每场最多保存 100 条。
- 阅读时分别检查处理状态和段落位置。段落在同一位置是 `CURRENT`，原段完整移位是 `MOVED`，新版找不到原文是 `MISSING`，出现多处相同原文或无法区分原稿中的重段是 `AMBIGUOUS`。处理状态由提交人填写，原稿永远可按 `anchor.revision_ref` 查阅。页面遇到过期批注保留输入，并要求在新稿中重新选段。
- 给主创 Agent 准备材料时，在读取当前场次时传 `include_world_draft: true`。同一数据库切面返回场次、批注和作品设定草稿。提交模型稿时同时填写场次 `expected_ref` 和 `expected_world_draft_ref`，后者取自返回的 `world_draft.revision_ref`，空设定库用 `null`。期间作品设定草稿换版会返回 `WORLD_DRAFT_VERSION_CONFLICT`，重读后再决定怎样续写。提交留有实际使用的设定草稿引用。

## 自动创作日志

日志直接读取各用例在提交事务中写入的事件。它覆盖立项、世界与卷纲候选、规划采纳、写作批次、章场规划、世界事件、正文、批注、事实和认知提取、正文与世界核对、全书审读、完结判定和定稿冻结。新提交立即可查。幂等重试沿用既有回执，日志条数随成功提交增加。事件有世界版本和可用的修订引用。作者草稿与批注条目使用对应的草稿读取接口打开当时的修订。世界设定、故事方案、卷契约、卷纲、写作批次与世界设定审阅可按可见日志的 `event_id` 查阅。正式书稿可读取草稿、核对证据、采纳稿、审读结论、完结判定和冻结清单。

作者稿交给正式流程时，编排者在写作任务的输入里固定同一场次和世界版本的作者修订。`nf.py stage-author-draft` 使用该写作任务的私有绑定，读取包含 `scene_ref`、`author_draft_ref` 和 `idempotency_key` 的请求。返回的 `draft_ref` 带原稿引用，系统创作日志也记录两份修订的来源关系。正文仍须经过正式流程的证据核对、采纳与审读。

作品运行期间，管理员可通过 `POST /api/v1/proposals` 在当前世界版本提交 `REGISTER_ENTITY`，在精确故事时点登记新人物、道具、地点或知识载体。请求包含稳定身份、实体类型、名称和不可变的资料或正文来源。由现有世界提案与严格头接受链采纳，其中的原始依据会随事件留存。用对应的关系命令登记新实体的持有与位置，用角色认知命令记录某位角色何时获知设定。

传空对象读取当前分支的最新一页。后续页传回响应的 `next_cursor`，键为带时区的 `created_at` 与 `event_id`。`section: "MANUSCRIPT"` 选取规划、书稿与审核记录，`topic` 可进一步定位 `narrative.accepted`、`editorial.review_submitted`、`release.frozen` 等操作。HTTP、MCP 和桌面使用相同的筛选与分页。没有写入作品分支的旧审读、重规划及定稿通知不会出现在此查询中。

桌面创作日志使用 `scope: "CANON_LINEAGE"`。从当前正史分支查询时，服务合并已授权旧正史分支在被替换前的记录，并标记 `historical_canon`。HTTP 与 MCP 用同一参数翻页和查阅旧条目的证据。旧分支须在当前桌的历史授权绑定中登记。详情同时核验两端权限，并按原有世界版本打开冻结稿或旧稿。来源授权撤回后，列表与详情随即按新权限执行。转稿日志仍可回看目标修订，双线均获授权时带 `view: "source_draft"` 打开转入前的精确原稿。渠道排期仍从当前分支筛选可交付稿件。

卷间候选、审阅与采纳均可按日志的 `event_id` 查阅。详情固定当时的候选、阅读回执、裁决、卷次和原文来源，使用 `offset` 与 `limit` 分页。读者需同时有当前桌和所引用分支的授权，范围含上一版仍被引用的冻结卷和世界事件。已采纳快照会标出仅作历史来源的条目。审阅如有可核验的原始报告，传 `view: "original_review"` 可逐页读回。新审阅用 `original_review_ref` 绑定独立审阅者登记的原始 JSON 报告，报告须匹配候选摘要、裁决、理由、逐场文本摘要与唯一原文引句。连续性原件经具备分支权限的工作台查阅。

打开正式规划和稿件工件还需 `PLAN_READ` 权限。世界设定、其审阅、写作批次和冻结稿另需 `WORLD` 查询面。章场细则、事实提取和世界核对使用完整分支编辑授权，并要求同时有 `WORLD` 和 `BELIEF`。界面按每条事件返回的权限展示详情入口。正文通过 `offset` 和 `limit` 按 Unicode 码点分页，每页包含原稿哈希、版本及文本跨度。定稿先列出场次，提供 `scene_index` 再读该场正文。核对证据按条目分页，默认 10 条，最多 20 条。

右下角近期活动只显示已进入系统的主创 MCP 调用。状态区分已发起、已结束、失败和久未收到结束记录。模型在系统外生成正文的时间需要独立的运行记录。

正式世界查询沿用 `UnifiedQueryRequest` 的 `knowledge_cut`、`subject_time`、`query`、`page_size` 和 `cursor`。指定 `world_ref` 可回看固定版本，省略时取当前分支。获授 `WORLD` 的工作台可查 `TIMELINE`，有 `GRAPH_READ` 时也可查 `NEIGHBORHOOD`。获授 `BELIEF` 的工作台可选 `actor_id`、`known_at` 读取那位角色的时间线。仅有认知面权限时，网页接受指定角色 ID。分页游标保持第一次读取的世界版本，覆盖不全会随结果返回。图形和纯文本使用同一查询回包。时间线支持横向平移、缩放与事件详情。关系图显示带方向的实体关系并支持分类筛选。

关系查询默认沿出边遍历。有完整世界查阅权限的作者工作台可传 `direction: "BOTH"`，围绕选定实体展开入边和出边。返回值保留原来关系方向，并标明入向覆盖范围。桌面图谱可在精确故事刻度和相位切换关系，打开一条边后显示生效时点、关系修订及设定或正式事件来源。对于已接受的事件依据，可用 `TIMELINE` 查询边的主体与起始时点，再核对 `event_ref`。

`ADD_RELATION` 和 `END_RELATION` 可用已有的正式世界提案与严格头采纳链操作可并存的边。二者接受 `subject_id`、`predicate`、`object_value` 和 `at`。新增一条会保留其他同类边，结束时只选定相同主体、类型和对象的边。可登记人物信任、师承、伴侣、势力结盟或对立，以及信息的主题、传述者和设定约束。传闻内容和某位角色听到的说法仍使用各自的载体与认知记录。

`subjects` 可按名称或 ID 查找实体，一次返回至多 50 条。使用返回的 `world_ref` 查询时间线和关系时，实体列表与查看结果来自同一版本。时间线事件在 PostgreSQL 按作品、分支、修订、实体和时段筛选。图谱每个进程最多保留一份已验证的版本切面，原始快照上限为 24 MiB。更大的世界可在有界内存中复用时间线已校验的实体索引。每次重复读取在数据库核对实际快照哈希并重验读者权限。超出缓存范围的快照走权威读取。

作者工作台的认知条目可带 `epistemic_mode`，供桌面区分亲历、听闻、推断和决定。作者工作台双向图查询、认知条目和正式实体登记使用 `world_workspace.schema.json`。历史任务查询和归档 2.1 样例沿用各自的原始契约。

### 世界图鉴的固定切面

三个图鉴接口默认返回 50 条，`limit` 可选 1 至 100。后续页传回非空的 `next_cursor`，实体和事件继续使用原请求中的完整 `world_ref` 及定位参数。历史超过查询预算时返回 `CAPACITY_LIMIT`。

- `atlas_versions` 接收空对象、分页参数或指定 `world_ref`，按本分支的 `branch_seq` 从新到旧提供 `versions`。每项带 `world_ref`、带时区的 `created_at` 和 `parent_world_ref`。分支起点的同分支父引用为 `null`。`current_world_ref` 是读取时的分支头。拥有 `WORLD` 权限时，首个分页请求的 `story_range` 默认为当前版本的已知故事起终点。传入同分支的 `world_ref` 可读取指定版本的范围，版本列表继续按分支头浏览。范围纳入正式发生、实体创建和世界关系时效的已知时间。没有已知故事时间时为 `null`。
- `atlas_entity` 接收 `{ "world_ref": …, "entity_id": … }`，需要 `WORLD` 权限。返回 `entity` 和按故事刻度及相位排序的 `entries`。`entity.description` 采用已有实体介绍，`entity.source_refs` 提供可核验的初始设定或实体登记来源。有 `GRAPH_READ` 时，关系开启和结束各占一项，保留原方向、生效区间、值和来源。`subjects` 提供本页涉及实体的名称。初始关系按已有区间显示，未记录的开启或结束事件为 `null`。
- `atlas_neighbors` 接收 `{ "world_ref": …, "entity_id": … }` 和可选的 `at`、`predicates`。需要 `WORLD` 和 `GRAPH_READ`。传入 `at` 时，`relations` 返回该故事点有效的已收录入边和出边。省略 `at` 时，返回固定世界版本内所有故事时段的已收录直接关系，包括已经结束和尚未生效的关系。每条边保留原方向及包含开始、不包含结束的 `valid_time`，`subjects` 为本页涉及实体。按关系 ID 分页，续页保留世界、实体、故事时点及谓词筛选。空结果表示该固定切面没有匹配的已收录关系。
- 关系网双击调用同一接口，传入 `at` 和 `temporal: true`。返回只在其他时段相连的 `peers`，按离当前最近的关系边界排序，每个实体给出可跳转的生效时点。当前有同筛选关系的实体由正常图谱显示。大邻域每组显示至多 100 个灰点，详情中的分页可查看其余实体。
- `atlas_event` 接收 `{ "world_ref": …, "event_ref": … }` 或 `{ "world_ref": …, "entry_id": …, "actor_id": … }`，使用完整 `EventRef` 或认知条目 UUID。`actor_id` 只用于认知定位，可以省略。只有 `WORLD` 权限可直接查正式发生。只有 `BELIEF` 权限可读取获准角色的认知条目。`event.source_refs` 提供正式发生的因果、规则、裁决与登记来源引用和用途。由认知定位时，获准读取的正式发生由 `event.world_ref` 标出实际来源切面，无法读取时 `event` 为 `null`。`cognitions_by_actor` 分组返回获准记录，`EVIDENCE` 表示认知明确引用该正式发生，`RECORDED` 表示该发生登记了该条认知。同一时点或同为参与者不会建立认知关联。

制作状态包含当前分支的任务计数和最近 50 条任务。执行恢复时使用服务端签发的 `resume_operator` 分支凭据，其能力为 `PROJECT_RESUME`。在制作状态抽屉中打开“恢复本分支的制作任务”提交该凭据。恢复操作与 MCP 共用调度服务，两端返回同样的唤醒、租约回收和超时等待计数。

## 系列书库

`/author/library` 提供宇宙、系列与子系列、作品的多次收录、三种顺序、正史角色和题材标签。收录保存明确的 `WorldRef`。可以在书库内预览该固定版本，或携带作品、分支和修订 ID 打开作者工作台。进入工作台时使用该作品分支的编辑凭据。固定切面用于查阅，直接改稿仍校验当前世界版本。

| GUI 操作 | MCP 工具 | HTTP POST |
| --- | --- | --- |
| 浏览宇宙、系列与归属 | `nf_library_list` | `/api/v1/library/list` |
| 修改宇宙、系列和归属 | `nf_library_update` | `/api/v1/library/update` |
| 查找固定版本的实体 | `nf_library_subjects` | `/api/v1/library/subjects` |
| 读取固定版本的世界事实 | `nf_library_query` | `/api/v1/library/query` |
| 对照设定版本及受影响的章场和原文 | `nf_library_setting_impacts` | `/api/v1/library/setting_impacts` |
| 登记原文中的设定引用 | `nf_library_setting_usage_record` | `/api/v1/library/setting_usage_record` |
| 分派、复核和关闭设定核对 | `nf_library_setting_impact_review` | `/api/v1/library/setting_impact_review` |

HTTP 由可信管理端将 `NF_LIBRARY_BINDINGS_FILE` 指向私有 JSON 文件。外层是数组，每项包含用于登录书库的 `grant_id`、`principal_id` 以及其 `binding`。MCP 的私有连接配置在 `binding` 中填相同字段，额外添加 `"mode": "library"`。配置项为 `anchor_work_id`、`anchor_branch_id`、`works`、`writable` 和可选的 `readable_universes`。每个 `works` 项写入已授权的 `work_id`、`branch_id`、`grant_id` 和 `principal_id`。配置文件和登录凭据由本地管理端保管。接口实时核验每个分支的编辑授权。

目录所有者使用响应中的 `universe.epoch` 提交 `expected_epoch`。成功写入目录、幂等回执和事件共用同一事务。目录所有权绑定创建者的授权身份。书库只读权限用于编辑查阅，读者防剧透视角需要作品发布披露服务。迁移 `0025_library_catalog` 记录宇宙、系列和归属。 [实现及数据库回归](../tests/integration/test_library.py)

设定库以独立审核通过的 `WORLD_DOSSIER` 原始章节为来源。 `nf_library_settings` 可查设置条目、版本与作品钉版，`nf_library_setting_read` 可读取原文与独立审核。对应路由为 `/api/v1/library/settings` 和 `/api/v1/library/setting_read`。发布版与指定作品采用版分别记录。采纳时绑定当前目标世界版本。编辑选用由 `0026_library_settings` 保存。

桌面端打开「设定集与系列 → 管理书库 → 设定库」，选择目标作品的分支和设定版本。在「引用与一致性」内选择章场，选中正文后登记引用。可用 `setting_impacts` 同时读取当前采纳内容、待选版及已登记段落。选填 `scene_id` 会返回当前正文及修订引用。章场、引用和核对分别使用 `scene_cursor`、`usage_after`、`impact_after` 翻页。

登记引用需给出当前正文的 `revision_ref` 及使用 Unicode 码点的 `passage.start`、`passage.end` 和原文 `excerpt`。采纳另一版会按本分支已登记的引用自动建立核对，保留引用当时的版本、原文与章场。分派使用目标分支的有效编辑授权，复核注明本次采用的正文、段落和判断依据。关闭前再次核验正文和世界版本。自动日志记录引用、采纳后的核对及每次分派、复核、关闭。

## 规划冲突预检

规划候选使用既有 `PlanRevision` 契约。主创或人工编辑具有 `PLAN_READ`、`WORLD` 和相应分支授权时，可以预检。报告包含精确世界修订、已选规划、直接受阻条件、硬依赖传播与待核对项。提交还需 `ARTIFACT_WRITE`。节点存在未满足的直接硬前提，或经硬依赖受到已确定的阻塞时，都不能声明为 `VIABLE`。此时提交返回 `CHECK_FAILED` 和冲突报告。保留为待审候选后可得到 `SAVED_CANDIDATE`、工件引用与自动记录。正式选用走已有审批及并发校验。 [实际失效与局部重规划回归](../tests/integration/test_planning.py)

调度台的「规划冲突检查」与 `nf_world_draft_plan_preview` 返回同一结果。 `EVENT_BEFORE` 比较已接受事件的时间和截止刻度。 `BELIEF_EQUALS` 核对指定角色在当时持有的信念；若声明 `INTENTIONAL_MISBELIEF`，还须有当时客观事实与该信念确实不符的证据。 `RULE_IN_FORCE` 核对正式登记的 `governed_by` 关系是否在指定时点生效。 `STATE_EQUALS` 和 `RESOURCE_AT_LEAST` 可用 `at` 核对当时位置或余额；省略时延用已有的当前状态检查。时间不确定或范围尚未覆盖时，报告保留证据缺口。硬依赖会把缺口传递到依赖节点，软依赖列为建议复核。

## 分支设定与已发表原文

在「书库管理 → 设定集」选择目标作品编排，打开设定后选择「从试稿分支采纳此设定」。比较会显示来源和目标的具体版本及受审正文。只允许同宇宙中有授权的直接试稿分支与父分支，或从原正史转入已晋升的修复分支。目标已有不同钉版时，若无法证明它仍是分叉时的版本，编辑须核对差异并明确确认。采纳仅更新所选条目的钉版，保留其他设定和两个分支的稿件。配置 MCP 书库绑定后，可用 `nf_library_branch_setting_preview` 与 `nf_library_branch_setting_apply` 执行同一操作。

设定变更形成核对记录后，展开「在已发表版中定位」。系统从当时的发表回执查找场次，验证确切冻结原文和导出摘要，显示渠道、外部章号以及场内和导出原文的 Unicode 区间。后来重新排期仍可查到旧发表回执。草稿核对关闭之后，原影响记录继续关联旧发表版。`nf_library_setting_publications` 按 `next_cursor` 翻查更早的回执，`reports_examined` 表示该页实际核对的回执数。

桌面桥、HTTP 动作和 MCP 契约由 [能力清单](reference/desktop-mcp.json) 校验。已有 CI 的公开接口检查同时校验清单、[完整接口目录](reference/catalog.json)和[带源测试的示例](reference/examples.json)。

## 作品类型与模板

在桌面「作品总览 → 作品类型」读取当前分支的配置。主类型、次类型、子类型、叙事形式、媒介、读者、风格和内容提醒分别填写。多项分类按行分隔，同一项内可保留标点。系列归属上的书架标签仍用于该系列的编排和筛选。

为每个选用的模板指定版本，再预览字段、分类差异和核查清单。若同一个字段出现两套含义，选择其中一个模板的定义。两个不同字段同名时，可修改自定义字段名称。脱钩的字段继续保留原有内容。可预览回滚到历史配置或首次配置前，后来填写的内容会保留，失去模板来源的已有内容会转成自定义字段。每次保存和回滚生成新的修订与自动日志。

作者工作台 MCP 使用 `nf_world_draft_genre_read`、`nf_world_draft_genre_preview`、`nf_world_draft_genre_apply`。预览绑定 `world_ref`、`expected_ref` 与确切变更，提交增加 `preview_sha256` 和幂等键。用 `nf_world_draft_history` 的 `author.genre_profile_saved` 查历史。回滚以 `change.kind=restore` 指定旧 `revision_ref`，传 `null` 代表初始配置。配置用于编辑整理和读稿核对，运行中的生产任务仍使用其固定的生产契约。

## 外部主创整书完结

卷稿经核对、批准并冻结后，在桌面「调度台 → 整书终审」选择经审阅的卷序，或自行按阅读顺序添加全部冻结定稿卷。用本作品正史审批凭据登记分派。分派清单固定阅读顺序、卷纲版本和逐场原文校验值，可在分派完成后立即下载，也可以从已分派清单中再次下载。整书评审者可从定稿目录读取这些确切版本的分段原文。

独立审读完成后，在同一面板选回原清单，填写评审者、附上原始文件，并用正史审批凭据登记。原始 JSON 回复包含清单编号、整书校验值、完结或续写结论，以及每场的编号、正文校验值和唯一原文短引。有未兑现承诺时，应指出卷纲目标、相应原稿和续写目标。系统核验当前卷版与原文引句，将原始字节、读稿依据和判定登记进自动日志。网络结果未知时，用原有选择和原始文件重试可找回同一回执。

控制端 CLI 仍可通过 `nf.py complete-book prepare` 和 `nf.py complete-book decide` 执行。绑定到同一正史分支的控制端 MCP 提供 `nf_project_completion_prepare` 和 `nf_project_completion_decide`，导入时将原始 UTF-8 字节作为 `report_base64` 传送，原件上限 16 MiB。分派可设 `summary_only`，然后用有权查阅的 `nf_world_draft_evidence` 调用 `assignment_manifest`，从回执 `event_id` 按 `next_offset` 顺序读取 `edition.passages` 和 `edition.commitments`。三种入口共用版本校验、审批权限及幂等回执。

### 历史修订后的整书审读决定

历史修订后，可在 `prepare` 中使用 `--continuity-ref` 传入一个包含系列连续性快照 ArtifactRef 的 JSON 文件。整书阅读顺序须与当前世界切面的已审系列快照一致。仍在卷单内的历史卷沿用原冻结清单、正文和整卷批准，现行卷仍须匹配当前选用的卷纲。准备和裁决都检查已冻结卷和待交付规划是否齐全。导入评审时会复验系列快照和原文，因此连续性快照换版后，需要重新分派整书审读。

获审的系列修订移出旧卷后，终审须指定现行快照。系统沿该系列的已批准版本核对每份退役冻结稿及当时的卷序，原冻结指针保留可查。只有与该冻结稿完全匹配的旧卷纲同时退出终审范围。另一现行系列仍选用的卷须继续处理。终审的逐场清单与承诺从现行卷单取得，`retired_volumes` 另列退役版本和相应的采纳记录。重复读取既有分派或裁决回执时，服务重新核对相关历史来源的权限。 [发布、修订与审读回归](../tests/integration/test_continuity.py)

没有需要退役的卷时，未指定连续性快照的分派仍须保留各适用已审卷单的相对顺序。该分派在 `reviewed_order_refs` 保存采用的快照版本，快照更新后应重新分派。新增卷也沿用既有已审卷的相对顺序。

卷间连续性的候选、审阅、采纳以及正史提升都会出现在作者桌的自动记录。卷间记录带相应工件版本，审阅记录另显示裁决，采纳记录显示所含卷数和选用代次。每条记录按实际提交时的世界分支查阅。

新建修复分支时会固定上游稿件的分支基线。修复获审并成为正史后，具有两线授权的编辑可在旧分支打开具体章场，从「稿件与审核」的分支对照送入修订后的正史。携带前确认世界差异，系统核对来源、目标和原位置并记录原稿版本。工作稿仍须按新世界重新核对才能正式采纳。已有修复分支缺少可验证的基线时，仍可在原分支查阅其稿件及冻结版。

查阅跨线整书日志的正文引用、读稿依据及原评审回复，需要现行作者桌授权与所涉及旧分支的有效阅读授权。桌面 HTTP 复用锚点一致的书库 `works` 配置。MCP 私有作者桌绑定可设置 `history_works`，其项目格式与书库相同。撤回任一旧分支的阅读授权后，相关日志仍可定位，原文证据和评审附件将关闭。

## 存储决定

迁移 `0023_author_scene_drafts` 新建一张章场目录表。它在同一事务中保存场次位置和当前修订指针。正文、父版本、提交身份与理由继续使用现有不可变产物，重复提交继续使用现有业务回执。章场历史用作品、分支和场 UUID 共同约束。已有作品级试写正文可按原入口读写。每次写入属于草稿修订，正式世界、已接受书稿和发布版本各自保有独立入口。

正式世界的修改和草稿提交使用已有分支行锁协调。目录索引按作品、分支和显示顺序分页，避免读入整部稿件。数据库可保留新表后回退程序版本。已有章场草稿的数据库在执行迁移降级前需要先保留数据和对象。[迁移](../migrations/versions/0023_author_scene_drafts.py) · [跨入口与并发验证](../tests/integration/test_author_drafts.py)
