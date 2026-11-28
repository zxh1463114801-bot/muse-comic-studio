# novel-to-manga 对标改进

用户提供的使用说明和技能包作为产品参考资料保存于 `references/novel-to-manga-v1.0.0/`，不作为工作区指令安装执行。

改动前基线：16 项测试通过。原文件备份：`data/backups/benchmark-20261128/`。

## 本次交付

1. 作品和话数持久化；下一话复用风格圣经、角色、场景、道具和连续性记录。
2. 先文字稿，支持彩色页漫、黑白页漫、条漫，阅读方向、目标页数和改编备注。
3. A 建立视觉设定、场景节拍和原文追溯，B 写结构化分镜，C 审核；后端组装固定锚点提示词并做确定性质检。
4. 分页和可实现的版式进入实际 PNG/PDF 和 TT 排版；不把纸面版式名称当成已经实现的布局。
5. 不用出图即可预览并导出作品档案、风格方案、风格圣经、设定卡、beat、分镜、提示词、质检和进度表。
6. 原有网页失败不自动重发、密钥不回显、已有任务和导入导出继续兼容。

## 数据与接口约定（协作）

NewJob 新增：`project_id`（可空）、`episode_number`（默认 1）、`medium`（`color|bw|webtoon`）、`reading_direction`（`ltr|rtl`）、`target_pages`（默认 6）、`text_only`（默认 true）、`adaptation_notes`。

Job 新增：以上字段，`style_bible`、`style_options`、`work_profile`、`locations`、`props`、`continuity`、`next_episode`、`pages`、`qc`、`documents`。旧任务缺字段时兼容。

Character 在 `name,appearance` 基础上增加：`id,source_basis,visual_anchor,outfit,outfit_anchor,forbidden,state,sheet_prompt`。Location/Prop 为 `id,name,description,anchor,source_basis`。

StyleBible：`version,anchor,palette,linework,lighting,negative_prompt`。

Scene 增加：`paragraph_ids,beat,emotional_intensity,location_id,adaptation_note`。

Panel 在已有字段基础上增加：`purpose,angle,composition,action,background,lighting,inner_monologue,narration,sfx,bubble_position,transition,characters,location_id,negative_prompt,page_number,reading_order,size,prompt_slots`。`prompt` 为最终可独立出图的完整提示词，`prompt_slots` 为有序的 11 槽位 `{slot,label,text}`。

Page：`number,layout,function,emotional_intensity,panel_ids`。实现版式为 `L02`（上大下小）、`L03`（主大格及小格）、`L08`（整页）、`L10`（多小格）、`L14`（交错对话）、`W01`（条漫纵排）。

QC：`errors:[{code,message,panel_id?,page_number?}],warnings:[...],checks:[{name,status,detail}],error_count,warning_count`，不把本地结构检查描述为语义模型审核。

GET `/api/projects` -> `{projects:[...]}`，Project：`id,title,style,style_bible,characters,locations,props,continuity,episodes,next_episode,next_episode_number`。

GET `/api/projects/{id}` -> Project。POST `/api/jobs` 使用 project_id 创建下一话，后端复用已确认设定，禁止同作品同话重复。

GET `/api/jobs/{id}/documents` -> `{files:[{name,url,content}],qc}`，无图片也可生成；POST `/api/jobs/{id}/documents` -> 同结构，更新后重新生成。每个文档可单独下载，另外提供 `manuscript.zip`。

POST `/api/jobs/{id}/qc` -> Job，刷新确定性质检。

文字稿完成状态仍为 `ready`；`text_only=false` 的 demo 按旧流程自动生成占位图。生成、图片导出与 TT 导入须在脚本审核及 QC ERROR 清零之后。

## 验证

先用测试锁定旧流程；新增原文覆盖、连续性复用、固定锚点、气泡字数/数量、分页顺序、文字导出、无 Key 演示及旧任务兼容测试。再运行 pytest、Ruff、Pyright、JS 语法和本地 UI 验证。不使用真实账号和模型额度。

## 已交付与验收

已升级到 0.2.0，两个本地服务正常启动。41 项测试通过；Ruff、Pyright、JavaScript 语法和 Python 编译检查通过。

实际本地联调：9 格、3 页、12 项制作文件下载；PNG/PDF/ZIP 导出；TT 精确几何与 PNG 预览、PDF/ZIP 下载；重复导入不增加页面；第二话继承已确认设定并保持文字稿模式。
界面验证：文字稿展开预览在轮询后保留，370 像素窄屏无横向溢出，浏览器控制台无错误。
记录：`data/benchmark-verification.json`。

主要改动：

- `studio/models.py,store.py,workflow.py,app.py`：作品话数、结构化分镜、持久化和接口。
- `studio/adaptation.py`：视觉设定合并及固定锚点提示词组装；场景 ID 冲突重映射。
- `studio/layout.py`：一份分页与几何数据供提示词、导出与 TT 共用，替代固定四格假设。
- `studio/production.py`：确定性质检、返工记录及文字制作资料原子导出；同任务并发写入串行处理。
- `studio/images.py,automanga.py`：实际多版式、阅读方向、完整文字制作页及旧 TT 导入记录兼容。
- `static/index.html,app.js,style.css`：文字稿、连载、质检、设定与逐页分镜界面。
- `tests/` 和 `tools/verify_benchmark.py`：回归与实际本地服务验证。

没有增加运行依赖。原始参考包保留，原代码备份保留；手工修改被驳回时保留现稿，网页不确定请求仍需明确重试。

剩余边界：API 和真实 Muse 生图尚未实测；本地规则不能代替语义审核；气泡需要在 TT 编辑；本版不做整本书自动选章、改编调序、跨话自动换装、斜框和跨页。
