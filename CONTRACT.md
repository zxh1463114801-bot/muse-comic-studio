# 本地漫画工作台接口约定

主服务 http://127.0.0.1:8765，FastAPI，静态页面放 static/。所有 API 返回 JSON，失败返回 detail。
不需要前端构建工具。设置和密钥由后端保存，GET 不返回密钥。

## 设置
GET /api/settings:
a_api_base, a_model, a_api_key_configured(bool), a_configured(bool),
b_api_base, b_model, b_api_key_configured(bool), b_configured(bool),
c_api_base, c_model, c_api_key_configured(bool), c_configured(bool),
browser_model, browser_api_base, browser_api_key_configured(bool), browser_configured(bool),
muse_url, vision_enabled(bool), max_review_rounds(int), browser_max_steps(int),
browser_timeout(int), automanga_url
PUT /api/settings: 上述可写字段 + a_api_key、b_api_key、c_api_key、browser_api_key（空字符串保留对应原密钥）。
clear_a_api_key、clear_b_api_key、clear_c_api_key、clear_browser_api_key 为 true 时只清除对应密钥。
旧字段 api_base、api_key 仍兼容；旧文件缺少独立字段时继承到 A/B/C，已保存的独立字段优先。
所有 Key 均不通过 GET/PUT 响应回显，Windows 下保存为 DPAPI 密文。
POST /api/settings/test -> {ok,message,results:[{role,ok,message}]}，分别测试 A、B、C。
POST /api/settings/test?role=a|b|c -> 相同结构，仅测试所选智能体，使用已保存配置。
文字测试不验证视觉与浏览器工具能力；失败只返回对应角色的安全错误提示。
浏览器接口未独立配置时沿用 A；指定独立 browser_api_base 时必须提供 browser_api_key。
GET /api/health -> {status,version,graph_available,browser_use_available,automanga_available}
POST /api/browser/open -> {ok,message}
GET /api/browser/status -> {open,message}

## 任务
GET /api/jobs -> {jobs:[Job...]}
POST /api/jobs -> Job，body:
{title,novel,style,panels_per_scene:3,mode:"demo"|"live"}
GET /api/jobs/{id} -> Job
POST /api/jobs/{id}/resume -> Job（继续脚本阶段）
POST /api/jobs/{id}/generate -> Job（开始或继续出图，跳过已完成和结果不确定的画格）
POST /api/jobs/{id}/pause -> Job（当前步骤完成后暂停）
POST /api/jobs/{id}/export -> {files:[{name,url}],message}
POST /api/jobs/{id}/automanga -> {url,message}
POST /api/jobs/{id}/references multipart file -> {name,path,url}
PUT /api/jobs/{id}/panels/{panel_id} -> Job，body {prompt,dialogue,reference_images:[path]}
POST /api/jobs/{id}/panels/{panel_id}/image multipart file -> Job（导入图片，待审核）
POST /api/jobs/{id}/panels/{panel_id}/retry -> Job（明确重试不确定或拒绝画格）

Job:
id,title,novel,style,panels_per_scene,mode,status,stage,characters,scenes,panels,
references,logs,error,pause_requested,created_at,updated_at,exports,automanga_project_id
status: queued/planning/storyboarding/reviewing/ready/generating/needs_attention/completed/error/paused
Character: {name,appearance}
Scene: {id,title,summary,source,characters:[name]}
Panel: {id,scene_id,description,shot,prompt,dialogue,aspect_ratio,reference_images:[path],
status,attempts,image_path,image_url,review}
Panel status: pending/generating/needs_attention/downloaded/rejected/approved/demo
reference: {name,path,url}
log: {time,message}
review: {approved:bool,issues:[string]} 或 null
image_url 是本地 /assets/{job_id}/...，无需前端拼接路径。
exports: [{name,url}]

演示模式使用内置规则和标有“演示”的画格占位图，不调用外部模型，不宣称真实漫画。
真实模式需要 API 设置，Muse 首次登录通过“打开 Muse 登录窗口”，不能展示未验证的登录成功。
设置、运行按钮与错误提示用中文，状态轮询每2秒。
生成前确认提示“将把提示词及选中的参考图发送到 Muse，并消耗已配置模型 API 额度”。
不确定任务只有用户明确点击该画格“确认重新生成”才重置，避免重复提交。

## 0.2 制作资料扩展

`POST /api/jobs` 额外接受：

```json
{
  "project_id": null,
  "episode_number": 1,
  "medium": "color",
  "reading_direction": "ltr",
  "target_pages": 6,
  "text_only": true,
  "adaptation_notes": ""
}
```

`medium` 可为 `color|bw|webtoon`；`reading_direction` 可为 `ltr|rtl`；目标页数为 1～60，实际不足或超预算会提示。
演示的 `text_only=false` 会自动生成占位画格；真实出图始终由“生成画面”按钮明确启动。

`GET /api/projects -> {projects:[Project]}`；`GET /api/projects/{id} -> Project`。
同作品后续任务必须使用下一话号，上一话脚本须已审核完成；同正文哈希拒绝重复改编。
作品保存已审核的人物、风格、连续性和历话摘要；每话在创建时保存前情快照。

新版 Job 带 `schema_version:2`，增加：
`source_paragraph_count,source_paragraphs,style_bible,style_options,work_profile,locations,props,continuity,previous_continuity,previous_progress,next_episode,pages,qc,documents`。
场景保留零起始 `paragraph_ids`、`beat,emotional_intensity,location_id,adaptation_note,review_history`。
画格增加 `purpose,angle,composition,action,background,lighting,inner_monologue,narration,sfx,bubble_position,transition,characters,location_id,prompt_slots,page_number,reading_order,size`。
`characters` 是角色名数组；`prompt_slots` 为按 1～11 编号的 `{slot,label,text}`。
分页结构为 `{number,layout,function,emotional_intensity,panel_ids}`，layout 支持 `L02|L03|L08|L10|L14|W01`。

`PanelEdit` 同时接受 `inner_monologue,narration,sfx`。
手改场景被 C 或本地检查拒绝时保留修改并停止，用户修订后再续审。

`GET|POST /api/jobs/{id}/documents -> {files:[{name,url,content}],qc,source_updated_at}`。
文字稿无需成图即可导出；未成稿显示真实质检状态。内容未变时预览不会更改任务时间戳。
ZIP 包含 10 份 Markdown 与 production.json。可移交快照移除图片绝对路径、参考图路径和配置密钥。
`.md/.json` 下载只允许当前任务的 production 子目录。

`POST /api/jobs/{id}/qc -> Job`。
QC 包含 `errors,warnings,checks,error_count,warning_count`；
本地结构检查与 C 的模型审核分开记录，演示模式明确标为未调用模型。新任务有 ERROR 时禁止出图、图片导出与 TT 导入。
旧任务缺少扩展字段时保留兼容，规则检查以 WARN 提示，不伪造缺失的设定资料。

PNG/PDF/TT 使用同一份分页几何；台词在独立文字制作页，气泡需人工编排。
TT 仅替换本任务记录的页面，保留已有人工画格和页面。黑白转换以本地导出为准。
