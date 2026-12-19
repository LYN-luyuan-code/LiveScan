const $ = id => document.getElementById(id)
const img = $('scene')
const local=['127.0.0.1','localhost'].includes(location.hostname)
let pcAtOpen=local && new URLSearchParams(location.search).get('input')==='1'
const pairAtOpen=local && new URLSearchParams(location.search).get('pair')==='1'
const storageKey='livescan.pairing'
let key = new URLSearchParams(location.hash.slice(1)).get('key') || sessionStorage.getItem(storageKey) || ''
let ws,url,yaw=0,pitch=0,zoom=1.4,retry,camera='follow'
let last=performance.now(),received=0
const api = (path,method='GET') => fetch('/api/'+path,{method,headers:{'X-Scan-Key':key},cache:'no-store'})
// A burst of JPEGs must not keep replacing a frame before it can decode.
// Keep one active decode and only the newest waiting blob.
let decoding=false,nextFrame=null
async function displayFrame(blob){
 if(decoding){nextFrame=blob;return}
 decoding=true
 const previous=url
 img.src=url=URL.createObjectURL(blob)
 try{
   await img.decode()
 }catch{
   // A damaged JPEG must not block the next valid image.
 }finally{
   if(previous)URL.revokeObjectURL(previous)
   decoding=false
   if(nextFrame){
     const latest=nextFrame
     nextFrame=null
     displayFrame(latest)
   }
 }
}
function needKey(reason){
 hideSettings()
 $('status').textContent='等待配对'
 $('login').hidden=false
 $('error').textContent=reason
 $('hint').textContent='请输入配对码'
 $('tip').textContent='在电脑工作台点「连接手机」查看配对码'
 $('demo').hidden=true
}
function reconnect(){
 nextFrame=null
 hideSettings()
 $('filters').hidden=true
 $('status').textContent='连接断开'
 $('error').textContent='正在重连，请确认电脑服务已启动'
 clearTimeout(retry)
 retry=setTimeout(connect,2200)
}
async function connect(){
 clearTimeout(retry)
 try{
   if(local){
     const r=await fetch('/api/local-pairing',{method:'POST',headers:{'X-Workbench':'local'},cache:'no-store'})
     if(r.ok)key=(await r.json()).key
   }
   if(!key)return needKey('请填写电脑上的配对码')
   const status=await api('status')
   if(status.status===401){
     sessionStorage.removeItem(storageKey)
     key=''
     return needKey('配对码不正确，请重新输入')
   }
   if(!status.ok)return reconnect()
 }catch{return reconnect()}
 ws=new WebSocket('ws://'+location.host+'/ws/view?key='+encodeURIComponent(key))
 ws.onopen=()=>{
   sessionStorage.setItem(storageKey,key)
   history.replaceState(null,'','/')
   if(pairAtOpen && !filterStatus)$('pair').click()
   $('login').hidden=true
   $('error').textContent=''
   view()
 }
 ws.onclose=reconnect
 ws.onmessage=e=>{
   if(typeof e.data!=='string'){
     displayFrame(e.data)
     received++
     return
   }
   const s=JSON.parse(e.data)
   if(s.type==='error'){
     if(settingPending){
       finishSetting(s.message||'设置失败，请核对后再试。')
       updateSettings(filterStatus)
       return
     }
     filterWarning=s.message
     updateFilters()
     return
   }
   if(s.type!=='status')return
   if(s.next_quality!==filterStatus?.next_quality)qualityWarning=''
   filterStatus=s
   updateSettings(s)
   const now=performance.now()
   if(now-last>=1000){
     $('rate').textContent=received>1?(received*1000/(now-last)).toFixed(1)+' fps · 回传':''
     received=0
     last=now
   }
   const computer = s.source==='usb' || s.source==='rtmp'
   updatePc(s)
   $('status').textContent=computer?(s.source==='usb'?'USB 摄像头':'RTMP 输入'):s.scanner?'手机已连接':'服务器在线'
   $('phoneState').textContent=s.scanner?'✓ 手机已连接'+(s.state==='scanning'?' · 扫描中':' · 点开始采集'):'等待手机连接'
   if($('pairing').open)showLink()
   $('empty').hidden=s.points>0 || (s.frames>0 && camera==='follow' && s.alignment!=='hold')
   $('save').disabled=!s.points
   updateSurface(s)
   $('hint').textContent=s.frames?'等待有效深度':computer?'等待视频画面':'等待手机开始扫描'
   $('tip').textContent=s.frames?'请缓慢平移相机，保持充足光照':computer?'点「电脑输入」检查取景与采集状态':'连接同一局域网，在手机端点击开始'
   $('source').textContent=s.surface_state==='ready'?'纹理模型 · 精修完成':({demo:'模拟数据',phone:'手机采集',usb:'USB 摄像头',rtmp:'RTMP 采集',none:'三维视图',loading:'正在模拟'})[s.source]+(camera==='follow'?' · 跟随我':' · 自由视角')
   $('state').textContent=({idle:'待机',scanning:'扫描中',paused:'暂停',stopped:'已停止'})[s.state]
   $('count').textContent=s.points.toLocaleString()
   $('capacity').max=s.capacity
   $('limit').textContent='容量 '+s.capacity.toLocaleString()
   const stored=s.map_points??s.points
   $('countLabel').textContent=s.radius_m?'选区高斯':'已融合高斯'
   $('usage').textContent=(s.radius_m?'全图 '+stored.toLocaleString()+' · ':'地图')+'容量占用 '+(100*stored/s.capacity).toFixed(1)+'%'
   $('usage').title='已使用的地图点数容量，和房间的扫描完成度无关'
   $('capacity').value=stored
   const rigGuide = {sync:'等待前后摄同步，暂用后摄',calibrating:'缓慢转身，让前摄看到已扫区域',hold:'前摄待定位，请重新对准已扫区域',fused:'双摄已融合 · 前摄累计 '+s.front_frames+' 帧'}[s.front_state]
   const visual = (s.front_state==='fused'?'双摄融合':s.level_source==='gravity'||s.level_source==='accel'?'视觉定位 · 已校平':'相机视觉定位')+(s.imu_state==='active'?' · IMU 校正':'')
   $('lock').textContent=s.surface_state==='ready'?'纹理模型已就绪':s.surface_state==='refining'?'正在精修':({none:'等待定位',vision:visual,anchor:'锚点定位',features:'特征对齐',legacy:'仅相机位姿',hold:'已暂停融合'})[s.alignment]
   const finishing=s.surface_state==='ready'||s.surface_state==='refining'
   $('tracking').classList.toggle('warning',!finishing && s.alignment==='hold')
   $('guide').textContent=finishing?(s.surface_state==='ready'?'切到自由视角，双击物体后放大查看':'完成后两端自动更新，请勿重置'):({dark:'光线过暗，可开启手机补光',texture:'纹理不足，请对准有细节的物体',motion:'移动过快，请放慢移动',lost:'请缓慢移回已扫描的区域'})[s.reason] || s.reason || rigGuide || (s.mode==='vision'?'单目估计，尺寸和范围仅供参考':!s.frames?'等待相机画面':s.source==='demo'||s.source==='loading'?'模拟场景仅用于查看':'rgb'===s.mode?'暂无同步深度，请缓慢横移':s.alignment==='legacy'?'旧版相机数据':s.alignment==='anchor'?'由固定锚点保持坐标':'特征残差中位值 '+s.residual_mm+' mm')
   const rows=values=>Object.entries(values).map(([k,v])=>'<dt>'+k+'</dt><dd>'+v+'</dd>').join('')
   $('live').hidden=false
   $('fps').textContent=s.fps+' fps'
   $('processing').textContent=s.process_ms+' ms'
   for(const id of ['removed','expired']){
     $(id+'Row').hidden=(id==='removed' && s.mode==='vision') || !Number.isFinite(s[id])
     $(id).textContent=Number.isFinite(s[id])?s[id].toLocaleString():'—'
   }
   $('metrics').innerHTML=rows({'深度来源':({none:'—',vision:s.depth_model==='metric3d-v2'?'Metric3D · 焦距校准':'单目估计',depth:'Depth API',raw:'Raw Depth',hybrid:'Raw + 平滑',rgb:'仅 RGB'})[s.mode],
     '匹配 / 特征点':s.matches+' / '+s.features,'焦距 fx · fy':s.focal_px?s.focal_px.join(' · ')+' px':'—',
     '体素边长':s.voxel_mm+' mm','本帧入图样本':s.samples.toLocaleString(),'融合 / 收到帧':s.integrated+' / '+s.frames,'拒融帧':s.rejected,
     ...(s.filter_controls?{'本帧关联 / 滤除':s.merged.toLocaleString()+' / '+s.filtered.toLocaleString()}:{}),
     ...(s.mode==='vision'?{'视觉特征':s.feature_engine==='xfeat'?'XFeat + 光流':'光流 + ORB','AI 匹配 / 多视角':(s.ai_matches??0)+' / '+(s.coview_matches??0),'已有表面合并':(s.map_matches??0).toLocaleString()}:{}),
     ...(s.mode==='vision'&&Number.isFinite(s.loop_events)?{'回环校正次数 / 合并点':s.loop_events.toLocaleString()+' / '+(s.loop_merged_total??0).toLocaleString(),'本帧深度校验':s.depth_partial?'仅融合多视角支持区域':'按全幅校验'}:{}),
     '本帧待确认':(s.pending??0).toLocaleString(),'预览采样点':s.preview_points.toLocaleString(),
     '进程内存':s.rss_mb+' MiB','查看端':s.viewers,
     ...(s.observed_sides?{'预览可见面':'仅已扫方向'}:{})})
   $('gpu').textContent=s.gpu
   $('gpuClean').hidden=s.mode==='vision' || typeof s.gpu_clean!=='boolean'
   $('gpuClean').classList.toggle('enabled',s.gpu_clean===true)
   $('gpuClean').textContent=s.gpu_clean?'GPU 全图复扫已启用':'GPU 全图复扫未启用'
   $('ai').textContent=[s.gpu_filter?'GPU 降噪':'CPU 降噪',s.gpu_order?'GPU 排序':'CPU 排序',s.ai?'CUDA 深度':s.mode==='vision'?'CPU 深度':''].filter(Boolean).join(' · ')
   $('demo').hidden=s.scanner||s.source==='phone'||computer
   $('error').textContent=!s.live_mode&&stored>=s.capacity?'已达地图上限，请导出后重置':''
 }
}
let filterStatus,filterWarning=''
let settingPending=null,settingTimer,confirmation=null,qualityWarning=''
const qualityButtons=document.querySelectorAll('#qualityOptions button')
const qualityNames=new Map([...qualityButtons].map(button=>[button.value,button.firstChild.textContent]))
function updateQuality(s){
 const panel=$('qualityPanel'),hint=$('qualityHint')
 panel.hidden=s.quality_controls!==1 || !qualityNames.has(s.quality) ||
   !qualityNames.has(s.next_quality) || !Number.isFinite(s.voxel_mm)
 if(panel.hidden)return
 const current=qualityNames.get(s.quality),next=qualityNames.get(s.next_quality)
 const queued=s.quality!==s.next_quality,loading=s.source==='loading'
 const sending=settingPending?.field==='next_quality'
 $('qualityCurrent').textContent='当前 '+current+' · '+s.voxel_mm+' mm'
 for(const button of qualityButtons){
   button.disabled=!!settingPending || loading
   button.setAttribute('aria-pressed',String(button.value===s.next_quality))
 }
 hint.classList.toggle('warning',!!qualityWarning)
 hint.classList.toggle('queued',queued && !sending && !loading)
 const text=qualityWarning || (sending?'正在确认'+qualityNames.get(settingPending.value)+'档…'
   : loading?'正在生成模拟图，请稍候。'
   : queued?'下次清图用'+next+'，选「'+current+'」取消预设。'
   : s.map_points===0?'空图立即生效。初始体素越小越占容量。'
   : '保留当前地图，选档后下次清图生效。')
 if(hint.textContent!==text)hint.textContent=text
}
for(const button of qualityButtons){
 button.onclick=()=>{
   if($('qualityPanel').hidden || button.disabled)return
   sendSetting('next_quality',button.value,{type:'quality',preset:button.value})
 }
}
const legacyRadii=[1,1.5,2,3,5,8]
function radiusChoices(s){
 const options=s?.live_radius_options_m
 if(!Array.isArray(options) || !legacyRadii.every(r=>options.includes(r)))return legacyRadii
 return [...legacyRadii,12,16].filter(r=>options.includes(r))
}
function radiusOf(s){
 return s?.live_radius_controls===1 && radiusChoices(s).includes(s.live_radius_m)?s.live_radius_m:null
}
function finishSetting(message=''){
 clearTimeout(settingTimer)
 if(settingPending?.field==='next_quality')qualityWarning=message
 else $('modeWarning').textContent=message
 settingPending=null
}
function hideSettings(){
 $('surfacePanel').hidden=true
 finishSetting()
 qualityWarning=''
 $('qualityPanel').hidden=true
 hideMode()
}
function updateSettings(s){
 // A periodic status for the old setting can arrive before the reply.
 if(settingPending && s[settingPending.field]===settingPending.value)finishSetting()
 updateMode(s)
 updateQuality(s)
 updateFilters()
}
function sendSetting(field,value,command){
 if(ws?.readyState!==WebSocket.OPEN || settingPending || filterStatus?.[field]===value)return
 settingPending={field,value}
 if(field==='next_quality')qualityWarning=''
 $('modeWarning').textContent=''
 updateSettings(filterStatus)
 // These settings affect all viewers. Never retry or replay them on reconnect.
 ws.send(JSON.stringify(command))
 settingTimer=setTimeout(()=>{
   finishSetting('未收到确认，请核对当前设置。')
   updateSettings(filterStatus)
 },6000)
}
function hideMode(){
 $('modePanel').hidden=true
 $('liveRadiusRow').hidden=true
 $('liveMode').disabled=true
 if($('liveConfirm').open)$('liveConfirm').close()
}
function updateMode(s){
 if(s.live_controls!==1 || typeof s.live_mode!=='boolean')return hideMode()
 const on=s.live_mode,radius=radiusOf(s)
 // A peer can change the terms of the confirmation while the dialog is open.
 if($('liveConfirm').open && (on!==confirmation.mode || radius!==confirmation.radius ||
    (confirmation.smaller===null && s.next_quality!==confirmation.nextQuality))){
   $('liveConfirm').close()
   $('modeWarning').textContent='另一端已更改设置，请核对后再操作。'
 }
 $('modePanel').hidden=false
 $('liveMode').disabled=!!settingPending
 $('liveMode').setAttribute('aria-checked',String(on))
 $('liveMode').title=on?'关闭后从保留的点继续累积，已淘汰的点不恢复':'开启前会提示清空当前地图和选区'
 $('modeState').textContent=!on?'正常累积':radius===null?'实时 · 最近约 1 秒':'跟随手机 · '+radius+' 米'
 $('liveRadiusRow').hidden=radius===null
 $('liveRadius').disabled=!!settingPending
 if(radius!==null){
   const menu=$('liveRadius'), choices=radiusChoices(s)
   if(menu.dataset.options!==choices.join(',')){
     menu.replaceChildren(...choices.map(r=>new Option(r+' 米',String(r))))
     menu.dataset.options=choices.join(',')
   }
   menu.value=String(radius)
   $('radiusHint').textContent=!on?'实时模式预设':Number.isFinite(s.live_reach_m)
     ? '最远点 '+s.live_reach_m.toFixed(1)+' 米':'范围外会删除'
 }
}
function sendMode(field,value){
 if($('modePanel').hidden)return
 const radius=field==='live_radius_m'
 if(radius && (radiusOf(filterStatus)===null || !radiusChoices(filterStatus).includes(value)))return
 sendSetting(field,value,radius?{type:'live_radius',radius_m:value}:{type:'live',enabled:value})
}
function confirmMode(smaller=null){
 const radius=radiusOf(filterStatus)
 confirmation={radius,mode:filterStatus.live_mode,smaller,nextQuality:filterStatus.next_quality}
 $('modeWarning').textContent=''
 if(smaller!==null){
   $('liveQuestion').textContent='缩小实时半径？'
   $('liveImpact').textContent='实时半径将从 '+radius+' 米缩小到 '+smaller+' 米。下一帧有效深度到达时，会删除手机周围 '+smaller+' 米以外的点。'
   $('liveExplain').textContent='两端同步生效。扩大半径无法恢复已删除的点。'
   $('liveEnable').textContent='缩小并清除'
 }else{
   $('liveQuestion').textContent='开启实时模式？'
   $('liveImpact').textContent='电脑和手机会同步切换。开启后会清空当前地图和选区，未导出的点无法恢复。'
   if(!$('qualityPanel').hidden && filterStatus.next_quality!==filterStatus.quality){
     $('liveImpact').textContent+='新地图将使用「'+qualityNames.get(filterStatus.next_quality)+'」档。'
   }
   $('liveExplain').textContent=(radius===null
     ? '扫描时只保留最近约 1 秒的有效深度。'
     : '扫描时只保留手机周围 '+radius+' 米内的点。范围随手机移动，超出范围的点会被删除。')
     +'暂停或停止后保留最后画面。关闭后从保留的点继续累积。'
   $('liveEnable').textContent='清空并开启'
 }
 $('liveConfirm').showModal()
}
$('liveMode').onclick=()=>{
 if(filterStatus?.live_mode)sendMode('live_mode',false)
 else confirmMode()
}
$('liveRadius').onchange=()=>{
 const before=radiusOf(filterStatus),after=Number($('liveRadius').value)
 if(before===null)return
 $('liveRadius').value=String(before)
 if(!radiusChoices(filterStatus).includes(after) || after===before)return
 if(filterStatus.live_mode && after<before)confirmMode(after)
 else sendMode('live_radius_m',after)
}
$('liveCancel').onclick=()=>$('liveConfirm').close()
$('liveEnable').onclick=()=>{
 if(!$('liveConfirm').open)return
 $('liveConfirm').close()
 if(confirmation.smaller!==null)sendMode('live_radius_m',confirmation.smaller)
 else sendMode('live_mode',true)
}
function updateFilters(){
 const s=filterStatus
 $('filters').hidden=s?.filter_controls!==1
 if($('filters').hidden)return
 const canLock=camera==='orbit' && s.points>0
 const region=$('region')
 region.disabled=!!settingPending || (!canLock && !s.radius_m)
 $('distance').disabled=!!settingPending
 for(const option of region.options)option.disabled=Number(option.value)>0 && !canLock
 region.value=String(s.radius_m)
 $('distance').value=String(s.far_m)
 $('filterNote').classList.toggle('warning',!!filterWarning)
 $('filterNote').textContent=filterWarning || (s.radius_m
   ? '两端仅预览、采集和导出选区。选全图可显示尚未删除的点。'
   : s.live_mode && radiusOf(s)!==null
     ? '单帧采集上限 '+s.far_m+' 米。走动可累积沿途的点，超出手机周围 '+s.live_radius_m+' 米会删除。'
     : '采集距离只限制新点。自由视角双击目标后，可设置选区半径。')
}
for(const [id,field] of [['distance','far_m'],['region','radius_m']]){
 $(id).onchange=()=>{
   if(ws?.readyState!==WebSocket.OPEN)return
   filterWarning=''
   ws.send(JSON.stringify({type:'filter',[field]:Number($(id).value)}))
 }
}
function view(extra={}){
 if(ws?.readyState===WebSocket.OPEN){
   ws.send(JSON.stringify({type:'view',yaw,pitch,zoom,camera,...extra}))
 }
}
const poses={orbit:{yaw:0,pitch:0,zoom:1.4},follow:{yaw:0,pitch:0,zoom:1.4}}
let picking=false, reticleTimer
const gestures=matchMedia('(pointer:coarse)').matches
 ? '单指旋转 · 双指平移或缩放 · 双击选中心'
 : '左键旋转 · 右键平移 · 滚轮缩放 · 双击选中心'
const followHint=matchMedia('(pointer:coarse)').matches
 ? '单指拖动调视角 · 双指缩放 · 继续跟随'
 : '左键拖动调视角 · 滚轮缩放 · 继续跟随'
function pickMode(active){
 picking=active && camera==='orbit'
 $('pick').setAttribute('aria-pressed',String(picking))
 img.classList.toggle('picking',picking)
 $('gestures').textContent=picking?'点选模型表面作为旋转中心，按 Esc 取消':camera==='follow'?followHint:gestures
}
function showPivot(){
 $('reticle').hidden=false
 clearTimeout(reticleTimer)
 reticleTimer=setTimeout(()=>{$('reticle').hidden=true},750)
}
function selectMode(name){
 pointers.clear()
 lastTap=null
 poses[camera]={yaw,pitch,zoom}
 camera=name
 filterWarning=''
 updateFilters()
 const free=camera==='orbit'
 yaw=poses[name].yaw
 pitch=poses[name].pitch
 zoom=poses[name].zoom
 img.classList.remove('panning')
 for(const mode of ['follow','orbit'])$(mode).setAttribute('aria-pressed',String(camera===mode))
 $('pick').hidden=!free
 $('reticle').hidden=true
 pickMode(false)
 view()
}
$('home').onclick=()=>{
 pointers.clear()
 lastTap=null
 img.classList.remove('panning')
 yaw=pitch=0
 zoom=1.4
 pickMode(false)
 view(camera==='orbit'?{fit:true}:{})
}
$('follow').onclick=()=>selectMode('follow')
$('orbit').onclick=()=>selectMode('orbit')
$('pick').onclick=()=>pickMode(!picking)
window.addEventListener('keydown',e=>{if(e.key==='Escape')pickMode(false)})
$('login').onsubmit=e=>{
 e.preventDefault()
 key=$('key').value.trim()
 if(!/^[A-Za-z0-9]{8,}$/.test(key))return needKey('请检查配对码，只填写字母和数字')
 $('login').hidden=true
 connect()
}
$('demo').onclick=async()=>{const r=await api('demo','POST');if(!r.ok)$('error').textContent=await r.text()}
function updateSurface(s){
 const active=s.surface_state
 $('surfacePanel').hidden=!active || active==='off'
 $('saveMesh').hidden=active!=='ready'
 if($('surfacePanel').hidden)return
 const n=s.surface_views
 const [title,hint]=({
   collecting:['纹理重建 · '+n+' 个视角','缓慢绕物体移动，回到起点多拍几帧。点「停止」后自动精修。'],
   refining:['正在精修 · '+n+' 个视角','正在校正轨迹、融合表面和贴图。完成后两端自动切换。'],
   insufficient:['视角不足','点「开始」继续扫，向侧面移动，再从不同角度拍摄。'],
   failed:['保留高斯预览','未能生成连续表面。请增加重叠视角后再次停止。'],
   ready:['纹理模型 · '+(s.surface_triangles??0).toLocaleString()+' 个面',
     n+' 个视角 · '+s.surface_loops+' 条跨段约束 · '+s.surface_seconds+' 秒。继续扫描前请先导出。']
 })[active]||['纹理重建','']
 $('surfaceTitle').textContent=title
 $('surfaceHint').textContent=hint

}
$('save').onclick=()=>downloadModel('ply')
$('saveMesh').onclick=()=>downloadModel('glb')
async function downloadModel(extension){
 const resp=await api('model.'+extension)
 if(!resp.ok){$('error').textContent='导出失败，检查模型是否为空';return}
 const a=document.createElement('a')
 a.href=URL.createObjectURL(await resp.blob())
 a.download='scan-'+Date.now()+'.'+extension
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),10000)
}
let qrMode='apk',qrSerial=0,linkTimer,linkInfo=null
function showLink(){
 const link=linkInfo
 const online=filterStatus?.scanner
 const errors={
   unauthorized:'APP 已到达电脑，配对码不匹配。请断开后按上表重新输入，注意大小写。',
   busy:'上传通道已占用或正在加载模拟图。关闭重复连接，等待自动重试。',
   full:'查看端已满。请关闭多余的工作台网页，稍候重试。',
   forbidden:'电脑拒绝了非局域网请求。请检查手机 Wi-Fi 和 VPN。',
   failed:'APP 已到达电脑，握手失败。请重新连接并查看手机提示。',
   closed:'手机上传通道已断开。返回 APP，重新点「连接」并留在前台。'
 }
 const issue=errors[link?.event]
 const probe=link?.probe_s!=null
 const note=$('linkNote')
 note.classList.toggle('warning',!!issue&&!online)
 note.textContent=online?'上传已接通。保持 APP 在前台，点击「开始」后缓慢横移。':
   issue || (probe?'已收到局域网测试。回到 APP 核对地址、端口和 WLAN 权限，再点「连接」。':
     qrMode==='health'?'请用手机浏览器扫码，看到 ok 后返回 APP 点「连接」。':
     '尚未收到 APP 连接。请核对上表，若一直重连，点「测试网络」。')
}
async function showQr(mode){
 const serial=++qrSerial
 qrMode=mode
 const test=mode==='health'
 $('apkMode').setAttribute('aria-pressed',String(!test))
 $('healthMode').setAttribute('aria-pressed',String(test))
 $('qr').textContent='加载中…'
 showLink()
 try{
   const answer=await api(test?'install-qr?mode=health':'install-qr')
   if(!answer.ok)throw Error()
   const blob=await answer.blob()
   if(serial!==qrSerial)return
   const qr=new Image()
   qr.src=URL.createObjectURL(blob)
   const src=qr.src
   qr.onload=qr.onerror=()=>URL.revokeObjectURL(src)
   $('qr').replaceChildren(qr,test?'扫码仅测试手机与电脑是否互通':'扫码下载 APK，支持覆盖安装')
 }catch{
   if(serial===qrSerial)$('qr').textContent='二维码加载失败，请检查电脑服务'
 }
}
$('apkMode').onclick=()=>showQr('apk')
$('healthMode').onclick=()=>showQr('health')
$('pairing').onclose=()=>{ clearInterval(linkTimer); qrSerial++; $('code').textContent='' }
$('pair').onclick=async()=>{
 try{
 const resp=await api('desktop')
 if(!resp.ok){needKey('请先在电脑工作台查看配对码');$('key').focus();return}
 const info=await resp.json()
 linkInfo=info.link
 const [ip,port]=(info.address||'').split(':')
 $('address').textContent=ip||'仅本机访问'
 $('port').textContent=port||'—'
 $('code').textContent=key
 $('qr').textContent=''
 if(!$('pairing').open)$('pairing').showModal()
 $('qrModes').hidden=!info.address
 $('healthMode').hidden=!info.link
 $('apkMode').disabled=!info.apk
 clearInterval(linkTimer)
 if(info.address && (info.apk||info.link))showQr(info.apk?'apk':'health')
 if(info.link){
   linkTimer=setInterval(async()=>{
     try{
       const r=await api('desktop')
       if(r.ok && $('pairing').open){linkInfo=(await r.json()).link;showLink()}
     }catch{}
   },1100)
 }
 }catch{
   if($('pairing').open)$('qr').textContent='二维码加载失败，可用 builds/LiveScan.apk 安装'
   else reconnect()
 }
}
// Convert from page coordinates to the contained JPEG, excluding letterbox bars.
function frameBox(){
 const box=img.getBoundingClientRect()
 const w=Math.min(box.width,box.height*1.5), h=w/1.5
 return {left:box.x+(box.width-w)/2,top:box.y+(box.height-h)/2,w,h}
}
function uv(p,b){
 const u=(p.x-b.left)/b.w, v=(p.y-b.top)/b.h
 if(u>=0 && u<=1 && v>=0 && v<=1)return [u,v]
}
const pointers=new Map()
let lastTap
const length=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y)
function pinch(){
 const [a,b]=pointers.values()
 return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,span:length(a,b)}
}
const clampZoom=value=>Math.min(6,Math.max(.2,value))
function focusPoint(point){
 if(!point || camera!=='orbit')return
 pickMode(false)
 view({focus:point})
 showPivot()
}
img.oncontextmenu=e=>e.preventDefault()
img.onpointerdown=e=>{
 if(e.button>2 || pointers.size>=2)return
 if(!uv({x:e.clientX,y:e.clientY},frameBox()))return
 img.setPointerCapture(e.pointerId)
 const pan=e.button!==0 || e.shiftKey
 pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY,pan,tap:!pan})
 if(pointers.size===2)for(const p of pointers.values())p.tap=false
 if(camera==='orbit' && (pan||pointers.size===2))img.classList.add('panning')
}
img.onpointermove=e=>{
 const p=pointers.get(e.pointerId)
 if(!p)return
 const b=frameBox()
 if(!b.w)return
 const free=camera==='orbit'
 const before=pointers.size===2?pinch():null
 const dx=e.clientX-p.x,dy=e.clientY-p.y
 if(Math.hypot(e.clientX-p.startX,e.clientY-p.startY)>3)p.tap=false
 p.x=e.clientX
 p.y=e.clientY
 if(before){
   const after=pinch()
   if(before.span>4 && after.span>4)zoom=clampZoom(zoom*after.span/before.span)
   view(free?{pan:[(after.x-before.x)/b.w,(after.y-before.y)/b.h],cursor:uv(before,b)}:{})
 }else if(free && p.pan){
   view({pan:[dx/b.w,dy/b.h]})
 }else if(!p.pan && !picking && !p.tap){
   yaw=(yaw-dx*180/b.w)%360
   pitch=Math.max(free?-89:-14,Math.min(free?89:60,pitch+dy*180/b.w))
   if(free)showPivot()
   view()
 }
}
function endPointer(e){
 const p=pointers.get(e.pointerId)
 pointers.delete(e.pointerId)
 img.classList.remove('panning')
 if(e.type!=='pointerup'||!p?.tap||camera!=='orbit')return
 const point=uv(p,frameBox())
 if(!point)return
 const now=performance.now()
 if(picking || (lastTap && now-lastTap.time<360 && length(lastTap,p)<18)){
   focusPoint(point)
   lastTap=null
 }else lastTap={...p,time:now}
}
img.onpointerup=img.onpointercancel=img.onlostpointercapture=endPointer
img.onwheel=e=>{
 e.preventDefault()
 const unit=e.deltaMode===1?16:e.deltaMode===2?img.clientHeight:1
 zoom=clampZoom(zoom*Math.exp(-e.deltaY*unit*.0015))
 view(camera==='orbit'?{cursor:uv({x:e.clientX,y:e.clientY},frameBox())}:{})
}
pickMode(false)

// Local controls use a separate same-origin endpoint. Never store a pull URL.
const pcModes=[...document.querySelectorAll('#pcModes button')]
const pcDialog=$('pcDialog')
let pcKind='usb', pcInfo=null, pcSettings=null, pcBusy=false, pcIssue='', pcPreviewUrl=null, pcLoading=false
const pcLabels={usb:'USB 摄像头',listen:'RTMP 接收',pull:'RTMP 拉流'}
const pcPhases={idle:'待机',waiting:'等待视频',running:'采集中',paused:'已暂停入图',stopping:'正在停止',stopped:'已停止',error:'输入中断'}
const pcActive=()=>['waiting','running','paused','stopping'].includes(pcInfo?.phase)
async function pcRequest(action,data={}){
 const response=await fetch('/api/pc-input',{method:'POST',cache:'no-store',
  headers:{'Content-Type':'application/json','X-Scan-Key':key,'X-Workbench':'local'},
  body:JSON.stringify({action,...data})})
 if(!response.ok)throw new Error(response.status===403?'请在电脑本机打开工作台':(await response.text()).slice(0,110))
 if(action==='preview')return response.status===204?null:response.blob()
 return response.json()
}
function pcPicture(blob){
 if(pcPreviewUrl)URL.revokeObjectURL(pcPreviewUrl)
 pcPreviewUrl=null
 if(blob)$('pcPicture').src=pcPreviewUrl=URL.createObjectURL(blob)
 else $('pcPicture').removeAttribute('src')
 $('pcPicture').hidden=!blob
 $('pcEmpty').hidden=!!blob
}
async function previewPc(){
 if(!pcDialog.open || pcLoading || !pcActive() || document.hidden)return
 const id=pcInfo.id
 pcLoading=true
 try{
  const frame=await pcRequest('preview',{id})
  if(pcDialog.open && pcActive() && pcInfo.id===id)pcPicture(frame)
 }catch{pcPicture(null)}
 finally{pcLoading=false}
}
function showPcAddress(){
 const host=$('pcHost').value||'127.0.0.1'
 $('pcAddress').textContent='rtmp://'+host+':'+$('pcPort').value+'/live'
 $('pcScope').textContent=host==='127.0.0.1'?'仅本机可推流，建议 H.264。':'仅在可信局域网使用。此端口无鉴权，一次只接收一路。'
}
function paintPc(){
 if(!pcInfo || !pcDialog.open)return
 const active=pcActive(), s=filterStatus
 const demo=s?.source==='demo'
 const pcMap=['usb','rtmp'].includes(s?.source)
 const locked=active || pcBusy
 const conflict=s?.scanner?'手机正在连接，请先在手机端断开。':
   s?.source==='phone'?'请先保存手机地图，在手机端手动重置后断开。':
   s?.source==='loading'?'正在生成模拟场景，请稍候。':
   demo?'请先清空模拟场景，再选择电脑输入。':
   pcMap && !active?'已保留电脑地图。导出后可手动清图，再开始其他输入。':''
 for(const b of pcModes){
  b.setAttribute('aria-pressed',String(b.dataset.kind===pcKind))
  b.disabled=locked
 }
 $('pcUsb').hidden=pcKind!=='usb'
 $('pcListen').hidden=pcKind!=='listen'
 $('pcPull').hidden=pcKind!=='pull'
 for(const control of $('pcSettings').querySelectorAll('input,select,button'))control.disabled=locked
 const deviceMissing=pcSettings && pcKind==='usb' && !pcSettings.devices.length
 $('pcStart').hidden=active||pcMap||demo
 $('pcStart').disabled=locked || !!conflict || !pcSettings?.ffmpeg || deviceMissing || !s?.frame_versions?.includes(3)
 $('pcStart').textContent=({usb:'开始采集',listen:'开始接收',pull:'开始拉流'})[pcKind]
 $('pcPause').textContent=pcInfo.phase==='paused'?'继续建模':'暂停'
 $('pcPause').hidden=$('pcStop').hidden=!active
 $('pcPause').disabled=$('pcStop').disabled=pcBusy||pcInfo.phase==='stopping'
 $('pcClear').hidden=active||(!pcMap&&!demo)||!!s?.scanner
 $('pcClear').textContent=demo?'清空模拟场景':'清空电脑地图'
 $('pcClear').disabled=pcBusy
 $('pcPhase').textContent=(pcLabels[pcInfo.kind]||pcLabels[pcKind])+' · '+(pcPhases[pcInfo.phase]||'待机')
 $('pcMetrics').textContent=pcInfo.size?pcInfo.size.join(' × ')+' · '+s.frames+' 帧 · 跳过 '+pcInfo.dropped+' 帧':''
 $('pcNote').textContent=pcIssue || pcInfo.message || conflict ||
    (!s?.frame_versions?.includes(3)?'请先运行 Start.cmd 安装视觉模型。':
    !pcSettings?'正在查询视频设备…':!pcSettings.ffmpeg?'找不到 FFmpeg。安装完整版并加入 PATH，或放入 builds 目录，再点刷新。':
    deviceMissing?'未发现视频设备。请接入 USB 摄像头并刷新。':'')
 if(!active && pcPreviewUrl)pcPicture(null)
 showPcAddress()
}
function updatePc(s){
 if(!local || s.pc_controls!==1 || !s.pc_input)return
 pcInfo=s.pc_input
 $('pcButton').hidden=false
 $('pcButton').dataset.active=String(pcActive())
 $('pcButton').textContent=pcActive()?(pcLabels[pcInfo.kind]+' · '+pcPhases[pcInfo.phase]):'电脑输入'
 if(pcActive())pcKind=pcInfo.kind
 if(pcAtOpen){pcAtOpen=false;$('pcButton').click()}
 paintPc()
}
async function pcDevices(){
 pcIssue=''
 try {
  pcSettings=await pcRequest('devices')
  $('pcDevice').replaceChildren(...pcSettings.devices.map((v,i)=>new Option((i+1)+' · '+v,i)))
  $('pcHost').replaceChildren(...pcSettings.hosts.map(h=>new Option(h==='127.0.0.1'?'仅本机':h,h)))
 }catch(e){pcIssue=e.message}
 paintPc()
}
async function pcAction(action){
 if(pcBusy||!pcInfo)return
 const data={id:pcInfo.id}
 if(action==='clear'){
  data.demo=filterStatus?.source==='demo'
  if(!confirm(data.demo?'清空模拟场景，准备电脑采集？':'清空当前电脑地图和纹理缓存？请先导出需要保留的模型。'))return
  data.confirm=true
 }
 if(action==='start'){
  const controls=[$('pcFov'),$('pcFps')]
  if(pcKind==='listen')controls.push($('pcPort'))
  if(controls.some(c=>!c.reportValidity()))return
  Object.assign(data,{kind:pcKind,fov:Number($('pcFov').value),fps:Number($('pcFps').value)})
  if(pcKind==='usb'){
   data.device=Number($('pcDevice').value)
   data.deviceName=pcSettings.devices[data.device]
  }
  if(pcKind==='listen')Object.assign(data,{host:$('pcHost').value,port:Number($('pcPort').value)})
  if(pcKind==='pull')data.url=$('pcUrl').value.trim()
 }
 pcBusy=true
 pcIssue=''
 paintPc()
 try{
  pcInfo=await pcRequest(action,data)
  if(action==='start')$('pcUrl').value=''
  const r=await api('status')
  if(r.ok){filterStatus=await r.json();updatePc(filterStatus)}
 }catch(e){pcIssue=e.message}
 finally{pcBusy=false;paintPc()}
}
let pcTimer
$('pcButton').onclick=()=>{
 if(!local||!pcInfo||pcDialog.open)return
 pcDialog.showModal()
 paintPc()
 if(!pcSettings)pcDevices()
 previewPc()
 pcTimer=setInterval(previewPc,330)
}
pcDialog.onclose=()=>{
 clearInterval(pcTimer)
 pcPicture(null)
 $('pcUrl').value=''
 pcIssue=''
}
for(const b of pcModes)b.onclick=()=>{pcKind=b.dataset.kind;pcIssue='';paintPc()}
$('pcRefresh').onclick=pcDevices
$('pcPort').oninput=$('pcHost').onchange=showPcAddress
$('pcStart').onclick=()=>pcAction('start')
$('pcPause').onclick=()=>pcAction(pcInfo.phase==='paused'?'resume':'pause')
$('pcStop').onclick=()=>pcAction('stop')
$('pcClear').onclick=()=>pcAction('clear')
connect()
