"use strict";
const $ = (id) => document.getElementById(id);
const statuses = {queued:"排队中",planning:"故事规划",storyboarding:"分镜编排",reviewing:"审核中",ready:"分镜就绪",generating:"正在生成",needs_attention:"需要处理",completed:"已完成",error:"运行出错",paused:"已暂停",pending:"待生成",downloaded:"图片已下载",rejected:"审核未通过",approved:"审核通过",demo:"演示占位图"};
const state = {jobs:[],projects:[],documents:new Map(),current:null,settings:{},polling:false,panelDrafts:new Map(),toastTimer:null};
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function toast(message,error=false){$("toast").textContent=message;$("toast").className=error?"error":"";$("toast").hidden=false;clearTimeout(state.toastTimer);state.toastTimer=setTimeout(()=>$("toast").hidden=true,7000)}
async function api(path,options={}){const response=await fetch(path,{...options,headers:options.body instanceof FormData?{}:{"Content-Type":"application/json",...options.headers}});let data;try{data=await response.json()}catch{throw new Error("服务返回了无法解析的响应，请检查本地服务日志。")}if(!response.ok)throw new Error(typeof data.detail==="string"?data.detail:JSON.stringify(data.detail||"请求失败"));return data}
async function busy(button,fn){if(button.disabled)return;button.disabled=true;const original=button.textContent;button.textContent="处理中…";try{await fn()}catch(e){toast(e.message||"操作失败，请重试。",true)}finally{button.disabled=false;button.textContent=original}}
function json(method,body){return {method,body:JSON.stringify(body)}}
function safeURL(value){try{const u=new URL(value,location.origin);if(["http:","https:"].includes(u.protocol))return u.href}catch{}return null}
function image(url,alt){const i=el("img");const src=safeURL(url);if(src)i.src=src;i.alt=alt;i.loading="lazy";return i}
function showView(name){$("create-view").hidden=name!=="create";$("settings-view").hidden=name!=="settings";$("page-title").textContent=name==="create"?"让故事，跃然成画。":"连接你的创作引擎。";document.querySelectorAll(".nav").forEach(b=>b.classList.toggle("active",b.dataset.view===name))}
document.querySelectorAll(".nav").forEach(b=>b.addEventListener("click",()=>showView(b.dataset.view)));
const composerFields=["title","novel","style","panels","project-id","episode-number","medium","reading-direction","target-pages","adaptation-notes"];
function persistComposer(){
  const draft=Object.fromEntries(composerFields.map(id=>[id,$(id).value]));
  draft.mode=document.querySelector('[name="mode"]:checked').value;
  draft.text_only=$("text-only").checked;
  try{localStorage.setItem("muse-composer",JSON.stringify(draft))}catch{}
  $("word-count").textContent=`${draft.novel.length.toLocaleString()} 字`;
  updateWarning();
}
function restoreComposer(){
  try{
    const draft=JSON.parse(localStorage.getItem("muse-composer")||"null");
    if(draft){
      for(const id of composerFields)if(draft[id]!==undefined){
        if(id==="style")ensureStyle(draft[id]);
        $(id).value=draft[id];
      }
      $("text-only").checked=draft.text_only!==false;
      document.querySelector(`[name="mode"][value="${draft.mode==="live"?"live":"demo"}"]`).checked=true;
    }
  }catch{}
  syncSelectedProject();persistComposer();
}
function ensureStyle(value){
  if(value&&![...$("style").options].some(o=>o.value===value))$("style").append(new Option(value,value));
}
async function loadProjects(persist=true){
  const selected=$("project-id").value;
  const result=await api("/api/projects");state.projects=result.projects||[];
  $("project-id").replaceChildren(new Option("新建作品",""),...state.projects.map(p=>new Option(`${p.title} · 下一话 ${p.next_episode_number||1}`,p.id)));
  if(state.projects.some(p=>p.id===selected))$("project-id").value=selected;
  syncSelectedProject();if(persist)persistComposer();
}
function updateProjectHint(){
  const p=state.projects.find(p=>p.id===$("project-id").value);
  for(const id of ["title","style","medium","reading-direction"])$(id).disabled=!!p;
  $("project-hint").textContent=p?`沿用《${p.title}》的风格圣经、角色和场景道具；媒介、阅读方向沿用作品配置。请粘贴本话的新正文；不会自动复用上话正文。${p.next_episode?" 下一话建议："+displayValue(p.next_episode):""}`:"新作品将建立独立的风格圣经与设定档案。";
}
function syncSelectedProject(){
  const project=state.projects.find(p=>p.id===$("project-id").value);
  if(project){
    $("title").value=project.title;
    $("episode-number").value=project.next_episode_number||1;
    ensureStyle(project.style);$("style").value=project.style||$("style").value;
    $("medium").value=project.medium||"color";
    $("reading-direction").value=project.reading_direction||"ltr";
  }
  updateProjectHint();
}
$("project-id").addEventListener("change",()=>{
  if(!$("project-id").value)$("episode-number").value=1;
  syncSelectedProject();persistComposer();
});
$("create-form").addEventListener("input",persistComposer);
$("novel-file").addEventListener("change",async e=>{const f=e.target.files[0];if(!f)return;try{if(f.size>5*1024*1024)throw new Error("TXT 文件过大，请选择 5 MB 以内的片段。");$("novel").value=await f.text();if(!$("title").value)$("title").value=f.name.replace(/\.txt$/i,"");persistComposer();toast("已导入正文，请检查文字编码与内容。")}catch(e){toast(e.message,true)}finally{e.target.value=""}});
$("example").addEventListener("click",()=>{if($("novel").value.trim()&&!confirm("用原创示例替换当前输入的正文？"))return;$("title").value="月台上的最后一盏灯";$("novel").value="雨后的旧车站，只剩一盏灯还亮着。修灯学徒阿禾背着工具箱，听见废弃月台上传来一声轻轻的铃响。\n\n一只纸做的白鹿站在铁轨中央，鹿角挂着星星般的灯。它回过头，胸口露出一道烧焦的裂缝。“最后一班车快来了。”白鹿说，“可我的灯熄了。”\n\n阿禾蹲下来，将祖父留下的铜线绕成小小的圆环，接进白鹿胸口。指尖碰到纸面的瞬间，他看见许多年前的祖父，也站在这个月台上。\n\n远处的雾亮了起来。一列没有轮子的列车缓缓驶来，车窗里坐满了提灯的旅人。白鹿低下头，把一枚温热的纸星放进阿禾掌心。“这次，换你为归来的人留灯。”\n\n天快亮了。阿禾把纸星挂在车站门前，旧灯罩里，亮起了一团柔软的金光。";persistComposer()});
const modelRoles={a:"A 故事规划",b:"B 分镜创作",c:"C 脚本与视觉审核"};
function missingModelRoles(){return Object.entries(modelRoles).filter(([r])=>!state.settings[`${r}_configured`]).map(([,name])=>name)}
function updateWarning(){const live=document.querySelector('[name="mode"]:checked').value==="live";$("key-warning").textContent=!live?($("text-only").checked?"演示模式不调用外部模型。先完成文字分镜与确定性质检；不会自动出图。":"演示模式不调用外部模型，画格为标注“演示”的占位图。"):missingModelRoles().length===0?($("text-only").checked?"真实模式将调用已配置的模型生成文字稿；确认分镜与质检后，可手动启动 Muse 出图。":"真实模式将使用已配置的 API，并通过 Muse 浏览器生成画面。首次使用请先在浏览器完成登录。"):`尚未完整配置：${missingModelRoles().join("、")}。请到「模型与设置」分别保存 API URL、密钥和模型。`}
$("create-form").addEventListener("submit",event=>{
  event.preventDefault();
  busy(event.submitter,async()=>{
    const mode=document.querySelector('[name="mode"]:checked').value;
    if(mode==="live"&&missingModelRoles().length)throw new Error(`请先完整保存 ${missingModelRoles().join("、")} 的 API URL、密钥和模型。`);
    const novel=$("novel").value.trim();
    if(!novel)throw new Error("请先输入小说正文。");
    const payload={
      title:$("title").value.trim()||"未命名故事",novel,style:$("style").value,
      panels_per_scene:Number($("panels").value),mode,project_id:$("project-id").value||null,
      episode_number:Number($("episode-number").value),medium:$("medium").value,
      reading_direction:$("reading-direction").value,target_pages:Number($("target-pages").value),
      text_only:$("text-only").checked,adaptation_notes:$("adaptation-notes").value.trim()
    };
    const job=await api("/api/jobs",json("POST",payload));
    selectJob(job);await loadJobs();await loadProjects();
    toast("任务已创建，正在整理你的故事。");
  });
});
function renderJobs(){const root=$("job-list");root.replaceChildren();$("job-count").textContent=state.jobs.length;if(!state.jobs.length)root.append(el("p","muted","尚无任务，开始你的第一个故事。"));for(const job of state.jobs){const b=el("button",`job-item${state.current?.id===job.id?" selected":""}`);b.type="button";const d=el("div");d.append(el("div","",job.title||"未命名故事"),el("small","",`${job.mode==="demo"?"演示":"真实"} · ${job.created_at?new Date(job.created_at).toLocaleString("zh-CN"):""}`));b.append(d,el("span","badge",statuses[job.status]||job.status));b.addEventListener("click",()=>busy(b,async()=>selectJob(await api(`/api/jobs/${encodeURIComponent(job.id)}`))));root.append(b)}}
async function loadJobs(){const result=await api("/api/jobs");state.jobs=result.jobs||[];renderJobs()}
function selectJob(job){state.current=job;try{localStorage.setItem("muse-selected-job",job.id)}catch{}renderJobs();renderProject()}
function draftKey(panelId){return `${state.current.id}:${panelId}`}
function getDraft(p){
  const key=draftKey(p.id);
  const origin=JSON.stringify([p.prompt,p.dialogue,p.inner_monologue,p.narration,p.sfx,p.reference_images]);
  let current=state.panelDrafts.get(key);
  if(!current){try{current=JSON.parse(localStorage.getItem(`muse-panel-${key}`)||"null")}catch{}}
  if(!current||(!current._dirty&&current._origin!==origin)){
    current={prompt:p.prompt||"",dialogue:p.dialogue||"",inner_monologue:p.inner_monologue||"",narration:p.narration||"",sfx:p.sfx||"",reference_images:[...(p.reference_images||[])],_origin:origin,_dirty:false};
  }
  for(const field of ["inner_monologue","narration","sfx"])if(current[field]===undefined)current[field]=p[field]||"";
  state.panelDrafts.set(key,current);
  return current;
}
function saveDraft(p,d){d._dirty=true;const key=draftKey(p.id);state.panelDrafts.set(key,d);try{localStorage.setItem(`muse-panel-${key}`,JSON.stringify(d))}catch{}}
function renderExports(files){$("export-files").replaceChildren();for(const file of files||[]){const url=safeURL(file.url);if(!url)continue;const a=el("a","",`↓ ${file.name}`);a.href=url;a.download=file.name;a.target="_blank";a.rel="noopener";$("export-files").append(a)}}
function renderProject(){const j=state.current;$("empty-project").hidden=!!j;$("project").hidden=!j;if(!j)return;$("project-title").textContent=j.title;$("project-mode").textContent=`${j.mode==="demo"?"演示内容 · 未调用真实模型":"真实模式任务 · 画面以实际结果为准"} · 第 ${j.episode_number||1} 话 · ${{color:"彩色页漫",bw:"黑白页漫",webtoon:"全彩条漫"}[j.medium]||"页漫"} · ${j.reading_direction==="rtl"?"右→左":"左→右"}`;$("project-status").textContent=statuses[j.status]||j.status;const stages=[["故事规划",["queued","planning"]],["分镜编排",["storyboarding"]],["审核",["reviewing","ready"]],["画面生成",["generating","needs_attention"]],["完成",["completed"]]];let current=stages.findIndex(s=>s[1].includes(j.status));if(current<0)current=stages.findIndex(s=>s[1].includes(j.stage));$("stage-progress").replaceChildren(...stages.map((s,i)=>el("div",`stage ${i<current?"done":i===current?"current":""}`,`${String(i+1).padStart(2,"0")} ${s[0]}`)));$("project-error").hidden=!j.error;$("project-error").textContent=j.error||"";$("generate").disabled=["queued","planning","storyboarding","reviewing","generating"].includes(j.status);$("pause").disabled=["completed","paused","error","ready"].includes(j.status);$("resume").disabled=!["paused","error","needs_attention"].includes(j.status);renderExports(j.exports);renderSettings(j);renderQC(j.qc);renderDocuments(state.documents.get(j.id));$("references").replaceChildren(...(j.references||[]).map(r=>{const d=el("div","reference");d.append(image(r.url,r.name),el("div","",r.name));return d}));if(!j.references?.length)$("references").append(el("p","muted small","上传角色或场景参考图，然后在画格中选择引用。"));
const root=$("panel-list");const focused=document.activeElement;const editing=root.contains(focused)&&["TEXTAREA","INPUT","SELECT"].includes(focused?.tagName);if(!editing){renderPages(j,root)}$("panel-count").textContent=`${j.panels?.length||0} 格`;$("logs").replaceChildren(...(j.logs||[]).slice(-150).map(l=>el("p","",`${l.time?`[${new Date(l.time).toLocaleString("zh-CN")}] `:""}${l.message||""}`)))}
function invalidateDocuments(jobId){
  state.documents.delete(jobId);
  if(state.current?.id===jobId)renderDocuments(undefined);
}
function renderPanel(p){
  const card=el("article","panel");
  const top=el("div","panel-top");
  top.append(el("h3","",`${p.id} · ${p.shot||"分镜"}`),el("span","badge",statuses[p.status]||p.status));
  card.append(top,el("p","panel-description",p.description||""));
  const scene=state.current.scenes?.find(s=>s.id===p.scene_id);
  if(scene)card.append(el("div","small muted",`场景：${scene.title} · ${p.aspect_ratio||""}`));
  const body=el("div","panel-body");
  const preview=el("div","panel-image");
  if(p.image_url)preview.append(image(p.image_url,p.description||"画格"));
  else preview.append(el("span","",p.status==="generating"?"画面生成中…":state.current.text_only?"文字分镜 · 尚未出图":"等待画面"));
  if(p.status==="demo"||state.current.mode==="demo")preview.append(el("span","demo-mark","演示占位 · 非真实生成"));
  body.append(preview);
  const editor=el("div");const draft=getDraft(p);
  for(const [field,label,rows] of [["prompt","画面提示词",5],["dialogue","对白",2],["inner_monologue","内心",2],["narration","旁白",2],["sfx","拟声",2]]){
    const input=el("textarea");input.value=draft[field]||"";input.rows=rows;
    input.setAttribute("aria-label",`${p.id} ${label}`);
    input.addEventListener("input",()=>{draft[field]=input.value;saveDraft(p,draft)});
    const wrapper=el("label","",label);wrapper.append(input);editor.append(wrapper);
  }
  const options=el("div","reference-options");
  for(const ref of state.current.references||[]){
    const label=el("label");const check=el("input");check.type="checkbox";
    check.checked=draft.reference_images.includes(ref.path);
    check.addEventListener("change",()=>{
      draft.reference_images=check.checked?[...new Set([...draft.reference_images,ref.path])]:draft.reference_images.filter(x=>x!==ref.path);
      saveDraft(p,draft);
    });
    label.append(check,document.createTextNode(ref.name));options.append(label);
  }
  editor.append(options);
  const actions=el("div","actions");const save=el("button","secondary","保存画格文字与提示词");
  save.addEventListener("click",()=>busy(save,async()=>{
    const jobId=state.current.id;const key=draftKey(p.id);
    const payload=Object.fromEntries(["prompt","dialogue","inner_monologue","narration","sfx","reference_images"].map(field=>[field,draft[field]]));
    const job=await api(panelPath(p),json("PUT",payload));
    state.panelDrafts.delete(key);
    try{localStorage.removeItem(`muse-panel-${key}`)}catch{}
    invalidateDocuments(jobId);
    if(state.current.id===jobId){state.current=job;renderProject();}
    toast("画格文字、提示词与参考图已保存；文字稿预览需重新获取。审核未通过时保留你的改动，等待处理。");
  }));
  const upload=el("button","secondary","↑ 手动导入图片");const file=el("input");
  file.type="file";file.accept="image/*";file.hidden=true;
  upload.addEventListener("click",()=>file.click());
  file.addEventListener("change",()=>{
    const selected=file.files[0];
    if(selected)busy(upload,async()=>{
      const form=new FormData();form.append("file",selected);
      state.current=await api(`${panelPath(p)}/image`,{method:"POST",body:form});
      renderProject();toast("图片已导入，等待审核。");
    });
    file.value="";
  });
  actions.append(save,upload,file);
  if(["needs_attention","rejected"].includes(p.status)){
    const retry=el("button","secondary","确认重新生成");
    retry.addEventListener("click",()=>busy(retry,async()=>{
      if(!confirm("确认重新生成这一画格？先前的请求可能已经产生结果；重新提交可能再次消耗额度。"))return;
      state.current=await api(`${panelPath(p)}/retry`,{method:"POST"});
      renderProject();toast("该画格已重置，可点击「生成画面」继续。");
    }));
    actions.append(retry);
  }
  editor.append(actions);body.append(editor);card.append(body);
  if(p.review)card.append(el("p","review",p.review.approved?"✓ 视觉审核通过":`审核意见：${(p.review.issues||[]).join("；")}`));
  return card;
}
function panelPath(p){return `/api/jobs/${encodeURIComponent(state.current.id)}/panels/${encodeURIComponent(p.id)}`}
const renderPanelBase=renderPanel;
renderPanel=function(p){
  const card=renderPanelBase(p);
  renderPanelMetadata(card,p);
  const review=card.querySelector(".review");
  if(review&&p.review?.approved){
    review.textContent=state.current.mode==="demo"?"✓ 演示检查通过（未调用模型）":p.review.manual?"✓ 人工审核通过":"✓ 视觉审核通过";
  }
  if(["downloaded","rejected"].includes(p.status)&&p.image_path){
    const approve=el("button","secondary","✓ 人工确认通过");
    approve.addEventListener("click",()=>busy(approve,async()=>{
      if(!confirm("已检查此画格的角色、动作与剧情，确认通过审核？"))return;
      state.current=await api(`${panelPath(p)}/approve`,{method:"POST"});
      renderProject();toast("画格已通过人工审核。");
    }));
    card.querySelector(".actions").append(approve);
  }
  return card;
};
$("panel-list").addEventListener("focusout",()=>setTimeout(renderProject,0));
async function jobAction(action){if(!state.current)throw new Error("请先选择任务。");const id=state.current.id;const result=await api(`/api/jobs/${encodeURIComponent(id)}/${action}`,{method:"POST"});if(action==="export"){renderExports(result.files);toast(result.message||"导出完成，请点击文件下载。")}else if(action==="automanga"){toast(result.message||"已导入 TT 工作台");const url=safeURL(result.url);if(url){const a=el("a","", "打开 TT 工作台 ↗");a.href=url;a.target="_blank";a.rel="noopener";$("export-files").append(a)}}else{if(action==="resume")invalidateDocuments(id);state.current=result;renderProject();await loadJobs();if(["ready","completed"].includes(result.status))await loadProjects()}}
for(const action of ["generate","resume","pause","export","automanga"])$(action).addEventListener("click",()=>busy($(action),async()=>{if(action==="generate"&&state.current?.mode==="live"&&!confirm("将把提示词及选中的参考图发送到 Muse，并消耗已配置模型 API 额度。确认开始生成？"))return;await jobAction(action)}));
$("reference-file").addEventListener("change",async e=>{const f=e.target.files[0];if(!f||!state.current)return;const input=e.target;input.disabled=true;try{const form=new FormData();form.append("file",f);await api(`/api/jobs/${encodeURIComponent(state.current.id)}/references`,{method:"POST",body:form});state.current=await api(`/api/jobs/${encodeURIComponent(state.current.id)}`);renderProject();toast("参考图已上传，可在画格下方选择引用并保存。")}catch(e){toast(e.message,true)}finally{input.disabled=false;input.value=""}});
const settingFields={"a-api-base":"a_api_base","b-api-base":"b_api_base","c-api-base":"c_api_base","a-model":"a_model","b-model":"b_model","c-model":"c_model","browser-model":"browser_model","browser-base":"browser_api_base","muse-url":"muse_url","automanga-url":"automanga_url","review-rounds":"max_review_rounds","browser-steps":"browser_max_steps","browser-timeout":"browser_timeout"};
for(const [id,min,max] of [["review-rounds",1,5],["browser-steps",5,100],["browser-timeout",60,1800]]){
  $(id).min=String(min);$(id).max=String(max);
}
$("title").maxLength=100;
function populateSettings(settings){state.settings=settings;for(const[id,key]of Object.entries(settingFields))$(id).value=settings[key]??"";$("vision-enabled").checked=!!settings.vision_enabled;updateSettingsState()}
async function loadSettings(){populateSettings(await api("/api/settings"))}
function updateSettingsState(){
  $("key-state").textContent=missingModelRoles().length?`待完善 ${missingModelRoles().length} 个角色`:"A / B / C 均已配置";
  for(const r of Object.keys(modelRoles))$(`${r}-key-state`).textContent=state.settings[`${r}_configured`]?"已完整配置":state.settings[`${r}_api_key_configured`]?"密钥已保存 · URL 或模型待完善":"尚未保存密钥";
  $("browser-key-state").textContent=state.settings.browser_configured?(state.settings.browser_api_key_configured?"已就绪 · 独立密钥":"已就绪 · 使用 A 的配置"):"尚未就绪 · 请检查浏览器配置与 A";
  updateWarning();
}
$("settings-form").addEventListener("input",()=>{$("settings-result").textContent="有未保存修改；测试仍使用已保存配置。"});
$("settings-form").addEventListener("submit",e=>{e.preventDefault();busy(e.submitter,async()=>{
  const payload={};for(const[id,key]of Object.entries(settingFields))payload[key]=$(id).type==="number"?Number($(id).value):$(id).value.trim();
  for(const r of Object.keys(modelRoles))payload[`${r}_api_key`]=$(`${r}-api-key`).value.trim();
  payload.browser_api_key=$("browser-key").value.trim();payload.vision_enabled=$("vision-enabled").checked;
  const saved=await api("/api/settings",json("PUT",payload));
  for(const r of Object.keys(modelRoles))$(`${r}-api-key`).value="";$("browser-key").value="";
  populateSettings(saved&&typeof saved.a_configured==="boolean"?saved:await api("/api/settings"));
  for(const r of Object.keys(modelRoles))$(`${r}-test-result`).textContent="";
  $("settings-result").textContent="设置已保存";toast("模型与浏览器设置已保存。");
})});
function showRoleTest(r,result){const target=$(`${r}-test-result`);target.textContent=`${result.ok?"✓":"✕"} ${result.message||(result.ok?"连接测试成功":"连接测试失败")}`;target.classList.toggle("test-failed",!result.ok)}
async function testRole(r){try{const result=await api(`/api/settings/test?role=${r}`,{method:"POST"});showRoleTest(r,result);return result}catch(error){const result={ok:false,message:error.message};showRoleTest(r,result);return result}}
for(const r of Object.keys(modelRoles))$(`test-${r}-settings`).addEventListener("click",()=>busy($(`test-${r}-settings`),()=>testRole(r)));
$("test-settings").addEventListener("click",()=>busy($("test-settings"),async()=>{const results=await Promise.all(Object.keys(modelRoles).map(testRole));const ok=results.every(r=>r.ok);$("settings-result").textContent=ok?"全部已保存配置测试成功":"部分配置测试失败，请查看各角色结果。";toast($("settings-result").textContent,!ok)}));
$("open-browser").addEventListener("click",()=>busy($("open-browser"),async()=>{const r=await api("/api/browser/open",{method:"POST"});toast(r.message||"浏览器窗口已打开，请在浏览器中完成登录。",r.ok===false);$("browser-status").textContent="登录窗口已请求打开；请在浏览器中确认登录。"}));
async function poll(){
  if(state.polling||document.hidden)return;
  state.polling=true;
  try{
    const result=await api("/api/jobs");
    const previous=new Map(state.jobs.map(job=>[job.id,job.status]));
    state.jobs=result.jobs||[];renderJobs();
    const projectFinished=state.jobs.some(job=>["ready","completed"].includes(job.status)&&previous.get(job.id)!==job.status);
    if(projectFinished)await loadProjects();
    if(state.current){
      const latest=await api(`/api/jobs/${encodeURIComponent(state.current.id)}`);
      if(latest.updated_at!==state.current.updated_at||latest.status!==state.current.status){
        invalidateDocuments(latest.id);state.current=latest;renderProject();
      }
    }
  }catch(error){$("health").textContent="服务连接中断 · 正在重试"}
  finally{state.polling=false}
}
async function init(){try{await loadProjects(false)}catch(e){toast(`作品列表暂不可用：${e.message}`,true)}restoreComposer();try{await loadSettings();const health=await api("/api/health");$("health").textContent=`服务已连接 · ${health.version||"本地模式"}`;await loadJobs();let selected;try{selected=localStorage.getItem("muse-selected-job")}catch{}if(selected&&state.jobs.some(j=>j.id===selected))selectJob(await api(`/api/jobs/${encodeURIComponent(selected)}`));else if(state.jobs.length)selectJob(await api(`/api/jobs/${encodeURIComponent(state.jobs[0].id)}`));try{const browser=await api("/api/browser/status");$("browser-status").textContent=browser.message||(browser.open?"浏览器窗口已打开；登录请在浏览器确认":"尚未打开浏览器登录窗口")}catch{}}catch(e){$("health").textContent="服务暂未连接";toast(`无法初始化工作台：${e.message}`,true)}setInterval(poll,2000)}
function displayValue(value){
  if(value===null||value===undefined||value==="")return "—";
  if(Array.isArray(value))return value.map(displayValue).join("；");
  if(typeof value==="object")return Object.entries(value).map(([key,v])=>`${fieldLabels[key]||key}：${displayValue(v)}`).join("\n");
  return String(value);
}
const fieldLabels={character:"角色",outfit_version:"服装版本",condition:"状态",held_props:"持有道具",location:"位置",last_seen:"上次出场",version:"版本",anchor:"风格锚点",palette:"色板",linework:"线条",lighting:"光线",negative_prompt:"负面约束",name:"名称",title:"标题",description:"描述",id:"编号",source_basis:"原文依据",visual_anchor:"外形锚点",outfit:"服装",outfit_anchor:"服装锚点",forbidden:"禁用元素",state:"连续状态",sheet_prompt:"设定图提示词",appearance:"外貌",number:"话数",status:"状态",reason:"理由",recommendation:"推荐",recommended:"推荐方案",rationale:"适合原因",risk:"风险",style:"画面风格",episode_number:"话数",characters:"角色",locations:"场景",props:"道具",next_episode:"下一话",summary:"概述",notes:"备注",content:"内容",genre:"题材",tone:"基调",target_audience:"目标读者",world:"世界观",source:"原文",medium:"媒介",reading_direction:"阅读方向",continuity:"连续性",proportions:"人物比例",coloring:"上色",background:"背景",expressiveness:"表情夸张度",prompt:"提示词",changes:"变化",next_episode_number:"下一话号"};
function detailsBlock(title,value,open=false){
  const block=el("details","setting-detail");block.open=open;
  block.append(el("summary","",title),el("pre","readable",displayValue(value)));
  return block;
}
function renderSettings(job){
  const root=$("world-settings");root.replaceChildren();
  for(const [key,title] of [["work_profile","作品档案"],["style_options","风格方案"],["style_bible","风格圣经"],["locations","场景设定"],["props","道具设定"],["continuity","连续性记录"],["next_episode","下一话建议"]]){
    const value=job[key];
    if(value&&(!Array.isArray(value)||value.length))root.append(detailsBlock(title,value,key==="style_bible"));
  }
  if(!root.childNodes.length)root.append(el("p","small muted","规划完成后显示作品风格与连续性设定。"));
  $("characters").replaceChildren(...(job.characters||[]).map(c=>{
    const card=el("div","character");card.append(el("strong","",c.name),el("p","",c.appearance));
    const fields={};for(const key of ["id","source_basis","visual_anchor","outfit","outfit_anchor","forbidden","state","sheet_prompt"])if(c[key])fields[key]=c[key];
    if(Object.keys(fields).length)card.append(detailsBlock("服装、锚点与连续状态",fields));
    return card;
  }));
  if(!job.characters?.length)$("characters").append(el("p","small muted","角色设定会在规划完成后显示。"));
}
function renderPages(job,root){
  root.replaceChildren();
  if(!job.pages?.length){root.append(...(job.panels||[]).map(renderPanel));return;}
  const byId=new Map((job.panels||[]).map(p=>[p.id,p]));const shown=new Set();
  const layouts={L02:"上大下小",L03:"主大格及小格",L08:"整页",L10:"多小格",L14:"交错对话",W01:"条漫纵排"};
  for(const page of [...job.pages].sort((a,b)=>a.number-b.number)){
    const section=el("section","story-page");
    section.append(el("h3","page-heading", `第 ${page.number} ${job.medium==="webtoon"?"段":"页"} · ${layouts[page.layout]||page.layout||"版式待定"}`));
    section.append(el("p","small muted",`${page.function||"页功能待补充"} · 情绪强度：${page.emotional_intensity??"—"} · ${job.reading_direction==="rtl"?"右→左、上→下":"左→右、上→下"}`));
    const panels=(page.panel_ids||[]).map(id=>byId.get(id)).filter(Boolean);
    for(const panel of panels.sort((a,b)=>(a.reading_order||0)-(b.reading_order||0))){shown.add(panel.id);section.append(renderPanel(panel));}
    root.append(section);
  }
  const rest=(job.panels||[]).filter(p=>!shown.has(p.id));
  if(rest.length){root.append(el("h3","page-heading","尚未归页的画格"),...rest.map(renderPanel));}
}
function renderPanelMetadata(card,panel){
  const data={"阅读顺序":panel.reading_order,"尺寸":panel.size,"叙事目的":panel.purpose,"镜头角度":panel.angle,"构图与视线":panel.composition,"动作与表情":panel.action,"背景":panel.background,"光线":panel.lighting,"内心":panel.inner_monologue,"旁白":panel.narration,"拟声":panel.sfx,"气泡位置":panel.bubble_position,"转场":panel.transition};
  const scene=state.current.scenes?.find(s=>s.id===panel.scene_id);
  if(scene){data["原文场景"]=scene.title||scene.id;data["原文内容"]=scene.source||scene.source_text||scene.content||scene.text;data["场景概述"]=scene.summary;data["原文段落编号"]=scene.paragraph_ids;data["场景节拍"]=scene.beat;data["改编说明"]=scene.adaptation_note;}
  const list=el("dl","panel-metadata");
  for(const [label,value] of Object.entries(data))if(value!==undefined&&value!==null&&value!==""&&(!Array.isArray(value)||value.length))list.append(el("dt","",label),el("dd","",displayValue(value)));
  const detail=el("details","setting-detail");detail.append(el("summary","","分镜细节与原文追溯"),list);
  card.insertBefore(detail,card.querySelector(".panel-body"));
}
function renderQC(qc){
  const root=$("qc-result");root.replaceChildren();
  if(!qc){root.append(el("p","small muted","尚无确定性质检结果，可在文字分镜完成后运行。"));return;}
  root.append(el("p","qc-summary",`确定性质检：${qc.error_count??qc.errors?.length??0} 个错误，${qc.warning_count??qc.warnings?.length??0} 个提醒`));
  for(const [key,title,cls] of [["errors","错误","qc-error"],["warnings","提醒","qc-warning"]]){
    for(const item of qc[key]||[])root.append(el("p",cls,`${title} · ${item.code||""}${item.page_number?" · 第"+item.page_number+"页":""}${item.panel_id?" · "+item.panel_id:""}：${item.message||displayValue(item)}`));
  }
  if(qc.checks?.length){const list=el("ul","qc-checks");for(const check of qc.checks){const status={passed:"通过",pass:"通过",ok:"通过",failed:"未通过",fail:"未通过",warning:"提醒",skipped:"未执行",demo:"演示",approved:"通过",pending:"待审"}[check.status]||check.status;list.append(el("li","",`${check.name} · ${status||"待检查"}：${check.detail||""}`));}const block=el("details","setting-detail");block.append(el("summary","","查看确定性检查明细"),list);root.append(block);}
}
function renderDocuments(result){
  const root=$("documents");
  // Preserve expanded document previews during polling and editing.
  if(root.dataset.job===state.current?.id&&root._result===result)return;
  root.dataset.job=state.current?.id||"";root._result=result;root.replaceChildren();
  for(const file of result?.files||[]){
    const block=el("details","document-preview");block.append(el("summary","",file.name));
    if(file.content!==undefined&&file.content!==null)block.append(el("pre","readable",String(file.content)));
    const url=safeURL(file.url);if(url){const link=el("a","download-link",`↓ 下载 ${file.name}`);link.href=url;link.download=file.name;link.target="_blank";link.rel="noopener";block.append(link);}
    root.append(block);
  }
}
async function loadDocuments(method){
  if(!state.current)throw new Error("请先选择任务。");
  const id=state.current.id;
  const result=await api(`/api/jobs/${encodeURIComponent(id)}/documents`,{method});
  state.documents.set(id,result);
  if(state.current.id===id){
    if(result.source_updated_at)state.current.updated_at=result.source_updated_at;
    renderDocuments(result);if(result.qc){state.current.qc=result.qc;renderQC(result.qc);}
  }
  toast("文字稿已准备，可展开预览并逐项下载或下载打包文件。");
}
$("documents-preview").addEventListener("click",()=>busy($("documents-preview"),()=>loadDocuments("GET")));
$("documents-refresh").addEventListener("click",()=>busy($("documents-refresh"),()=>loadDocuments("POST")));
$("qc-run").addEventListener("click",()=>busy($("qc-run"),async()=>{
  if(!state.current)throw new Error("请先选择任务。");
  const id=state.current.id;const job=await api(`/api/jobs/${encodeURIComponent(id)}/qc`,{method:"POST"});
  if(state.current.id===id){state.current=job;renderProject();}
  toast("确定性质检已更新；这不代表已完成模型语义审核。");
}));
init();
