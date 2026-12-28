const $ = id => document.getElementById(id)
const labels = {overheat:'过温',overload:'过载',vibration:'异常振动',leak:'泄漏',sensor_failure:'传感器失效'}
let fleet = [], selected = null, editing = false, busy = false, requestVersion = 0
async function api(path, method='GET', body) {
  const response = await fetch('/api/v1'+path, {method, headers:body?{'Content-Type':'application/json'}:{}, body:body?JSON.stringify(body):undefined})
  if (!response.ok) throw Error((await response.json().catch(()=>({}))).detail || '设备接口请求失败')
  return response.status===204?null:response.json()
}
function el(tag, text, className) {
  const node=document.createElement(tag); if(text!==undefined) node.textContent=text; if(className) node.className=className; return node
}
function renderFleet() {
  const list=$('devices'), search=$('search').value.trim().toLowerCase()
  const scroll=list.scrollTop
  list.replaceChildren()
  for(const d of fleet.filter(d=>[d.code,d.name,d.workshop,d.type].join(' ').toLowerCase().includes(search))) {
    const button=el('button',undefined,'device'+(d.code===selected?' selected':''))
    button.append(el('i',undefined,'lamp '+(d.fault?'fault':d.status==='online'?'on':'')))
    const desc=el('div'); desc.append(el('strong',d.name),el('small',d.code+' / '+d.workshop)); button.append(desc,el('span',d.fault?'故障':d.status==='online'?'运行':'停止'))
    button.onclick=()=>select(d.code); list.append(button)
  }
  list.scrollTop=scroll
  $('summary').replaceChildren(...[['设备',fleet.length],['运行',fleet.filter(d=>d.status==='online').length],['停止',fleet.filter(d=>d.status==='offline').length],['故障',fleet.filter(d=>d.fault).length]].map(([name,num])=>{const node=el('span',name+' ');node.append(el('strong',num));return node}))
}
function select(code) { selected=code; editing=false; requestVersion++; renderFleet(); refreshDetail() }
function plot(points, key) {
  const canvas=$('chart'), ctx=canvas.getContext('2d'), values=points.map(p=>p.metrics[key]?.mean).filter(Number.isFinite)
  const w=canvas.width,h=canvas.height;ctx.clearRect(0,0,w,h);ctx.strokeStyle='#dce6eb'
  for(let i=0;i<5;i++){const y=12+i*(h-24)/4;ctx.beginPath();ctx.moveTo(8,y);ctx.lineTo(w-8,y);ctx.stroke()}
  if(!values.length)return
  const lo=Math.min(...values),hi=Math.max(...values),span=Math.max(hi-lo,Math.abs(hi)*.03,.001)
  ctx.strokeStyle='#136b99';ctx.lineWidth=2;ctx.beginPath()
  values.forEach((v,i)=>{const x=8+i*(w-16)/Math.max(1,values.length-1),y=h-12-(v-lo)/span*(h-24);i?ctx.lineTo(x,y):ctx.moveTo(x,y)})
  ctx.stroke();ctx.fillStyle='#62778a';ctx.font='12px sans-serif';ctx.fillText(hi.toFixed(2),12,13);ctx.fillText(lo.toFixed(2),12,h-5)
}
async function refreshDetail() {
  if(!selected)return
  const code=selected,version=++requestVersion
  try {
    const [d,history,alarms,events]=await Promise.all([api('/devices/'+code),api('/devices/'+code+'/telemetry'),api('/devices/'+code+'/alarms'),api('/devices/'+code+'/events')])
    if(version!==requestVersion || code!==selected)return
    $('name').textContent=d.name;$('identity').textContent=d.code+' / '+d.workshop
    const state=$('state');state.textContent=d.fault?'故障 · '+labels[d.fault]:d.status==='online'?'运行中':'已停止';state.className='state'+(d.fault?' fault':'')
    $('sample-time').textContent=new Date(d.updated_at).toLocaleTimeString()
    $('metrics').replaceChildren(...Object.entries(d.metrics).map(([key,val])=>{const box=el('div',undefined,'metric');box.append(el('span',key),el('strong',Number(val).toFixed(2)));return box}))
    const metric=$('metric'), names=Object.keys(d.metrics), old=metric.value
    if(Array.from(metric.options).map(o=>o.value).join()!==names.join()) {metric.replaceChildren(...names.map(name=>new Option(name,name)));if(names.includes(old))metric.value=old}
    plot(history.points,metric.value); metric.onchange=()=>plot(history.points,metric.value)
    const faultSelect=$('fault'), selectedFault=faultSelect.value
    if(Array.from(faultSelect.options).map(o=>o.value).join()!==d.supported_faults.join()){
      faultSelect.replaceChildren(...d.supported_faults.map(f=>new Option(labels[f],f)))
      if(d.supported_faults.includes(selectedFault))faultSelect.value=selectedFault
    }
    $('target-label').textContent=d.target_label+' ('+d.target_unit+')'
    if(!editing){$('target').value=d.parameters.target;$('load').value=d.parameters.load_pct}
    $('target').min=d.target_min;$('target').max=d.target_max
    $('alarm').textContent=alarms.length?labels[alarms[0].fault]+(alarms[0].acknowledged?' · 已确认':' · 待确认'):'无活动告警'
    $('alarm').className='alarm'+(alarms.length?' active':'')
    $('ack').disabled=busy||!alarms.length||alarms[0]?.acknowledged; $('clear').disabled=busy||!alarms.length
    $('events').replaceChildren(...(events.length?events.map(e=>{const row=el('div',undefined,'event');row.append(el('time',new Date(e.time).toLocaleString()),el('span',e.action),el('strong',e.message));return row}):[el('div','暂无操作记录','event')]))
  } catch(e) {if(version===requestVersion)$('notice').textContent=e.message}
}
async function refresh() {if(busy)return;try{fleet=await api('/devices');if(!selected)selected=fleet[0]?.code;renderFleet();$('connection').className='connection';$('connection').textContent='● API 在线';await refreshDetail()}catch(e){$('connection').className='connection bad';$('connection').textContent='● 连接失败';$('notice').textContent=e.message}}
async function mutate(path,method='POST',body) {if(busy||!selected)return;busy=true;$('notice').textContent='';try{await api('/devices/'+selected+path,method,body);editing=false}catch(e){$('notice').textContent=e.message}finally{busy=false;await refresh()}}
$('search').oninput=renderFleet;$('refresh').onclick=refresh
api('/profiles').then(profiles=>{$('new-kind').replaceChildren(...Object.entries(profiles).map(([kind,name])=>new Option(name,kind)))}).catch(e=>{$('notice').textContent=e.message})
$('provision').onclick=async()=>{if(busy||!$('new-kind').value)return;busy=true;try{const d=await api('/devices','POST',{kind:$('new-kind').value});selected=d.code;editing=false;requestVersion++;$('search').value='';$('notice').textContent='已创建设备 '+d.code}catch(e){$('notice').textContent=e.message}finally{busy=false;await refresh()}}
for(const button of document.querySelectorAll('[data-command]'))button.onclick=()=>mutate('/commands/'+button.dataset.command)
$('parameters').oninput=()=>editing=true
$('parameters').onsubmit=e=>{e.preventDefault();mutate('/parameters','PUT',{target:Number($('target').value),load_pct:Number($('load').value)})}
$('inject').onclick=()=>mutate('/faults/'+$('fault').value)
$('ack').onclick=()=>mutate('/alarms/ack')
$('clear').onclick=()=>mutate('/faults','DELETE')
refresh();setInterval(refresh,2000)
