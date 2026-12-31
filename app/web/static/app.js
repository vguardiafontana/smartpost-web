const $=id=>document.getElementById(id);
let currentJobId=localStorage.getItem('smartpost_last_job')||null,pollTimer=null,currentReportJobId=localStorage.getItem('smartpost_last_report_job')||null,reportPollTimer=null,lastSearchRows=[],searchPhotoSortMode=0,sendingBatch=false;

async function api(path,options={}){
  const res=await fetch(path,{credentials:'same-origin',headers:{'Content-Type':'application/json',...(options.headers||{})},...options});
  if(res.status===401){showLogin();const error=new Error('Sesión vencida');error.status=401;throw error;}
  let data={};try{data=await res.json();}catch{}
  if(!res.ok){const error=new Error(data.detail||`Error HTTP ${res.status}`);error.status=res.status;throw error;}
  return data;
}
function toast(msg){$('toast').textContent=msg;$('toast').classList.remove('hidden');setTimeout(()=>$('toast').classList.add('hidden'),2600)}
function showLogin(){window.resetOperations?.();resetEpresis();$('workspaceNav').classList.add('hidden');document.body.classList.remove('authenticated');$('loginView').classList.remove('hidden');$('appView').classList.add('hidden');$('logoutBtn').classList.add('hidden');$('pageTitle').textContent='SmartPost'}
function showApp(){$('workspaceNav').classList.remove('hidden');document.body.classList.add('authenticated');$('loginView').classList.add('hidden');$('appView').classList.remove('hidden');$('logoutBtn').classList.remove('hidden')}
function step(name){document.querySelectorAll('[data-step]').forEach(b=>{const active=b.dataset.step===name||(name==='jobStep'&&b.dataset.step==='composeStep');b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')});['homeStep','composeStep','jobStep','searchStep','reportsStep','visitPhotosStep','driverMessagesStep','denunciasStep','etiquetasStep','settingsStep',...Array.from(document.querySelectorAll('.ops[data-title]'),el=>el.id)].forEach(id=>$(id).classList.toggle('hidden',id!==name));$('pageTitle').textContent=name==='composeStep'||name==='jobStep'?'Cambio de estado v2':name==='searchStep'?'Búsqueda de guías':name==='reportsStep'?'Reportes y Visitas':name==='visitPhotosStep'?'Visitas sin foto':name==='driverMessagesStep'?'Mensajes a choferes':name==='denunciasStep'?'Denuncias':name==='etiquetasStep'?'Creación de etiquetas':name==='settingsStep'?'Configuración':'SmartPost';if($(name)?.dataset.title)$('pageTitle').textContent=$(name).dataset.title;window.showOperations?.(name);if(name==='settingsStep')loadEpresis();else if(typeof resetEpresis==='function')resetEpresis()}
function esc(v){return String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]))}
function safeUrl(v){const s=String(v||'');return /^https:\/\//i.test(s)?s:''}

let epresisVersion=0;
function resetEpresis(){
  epresisVersion++;
  $('epresisForm').reset();
  $('epresisStatus').textContent='';
  $('saveEpresis').disabled=true;
}
async function loadEpresis(){
  resetEpresis();
  const version=epresisVersion;
  const user=$('epresisUser'), password=$('epresisPassword'), status=$('epresisStatus');
  user.disabled=password.disabled=true;
  status.textContent='Consultando la configuración…';
  try{
    const saved=await api('/api/settings/epresis',{cache:'no-store'});
    if(version!==epresisVersion)return;
    user.value=saved.user;
    password.value='';
    status.textContent=saved.configured?'Ya hay una clave guardada. Dejá el campo vacío para conservarla.':'Ingresá los datos de Epresis para iniciar sesión automáticamente.';
    user.disabled=password.disabled=$('saveEpresis').disabled=false;
  }catch(err){
    if(version===epresisVersion)status.textContent=err.message;
  }
}
$('epresisForm').addEventListener('submit',async event=>{
  event.preventDefault();
  const button=$('saveEpresis'), user=$('epresisUser'), password=$('epresisPassword'), status=$('epresisStatus');
  if(button.disabled)return;
  const version=epresisVersion, changed=Boolean(password.value);
  button.disabled=user.disabled=password.disabled=true;
  status.textContent='Verificando el acceso a Epresis…';
  try{
    await api('/api/settings/epresis',{method:'POST',body:JSON.stringify({user:user.value.trim(),password:password.value})});
    if(version!==epresisVersion)return;
    status.textContent=changed?'Acceso verificado y guardado. Ya podés usar Epresis.':'Conservé la contraseña guardada.';
  }catch(err){
    if(version===epresisVersion)status.textContent=err.message;
  }finally{
    if(version===epresisVersion){
      password.value='';
      button.disabled=user.disabled=password.disabled=false;
    }
  }
});

async function init(){
  if('serviceWorker' in navigator){navigator.serviceWorker.register('/static/sw.js').catch(()=>{})}
  try{const session=await api('/api/session');applyBusinessDate(session.today);showApp();await loadStates();await resumeBatch()}catch{showLogin()}
}
async function loadStates(){const d=await api('/api/states');$('stateSelect').innerHTML=d.states.map(s=>`<option value="${s.id}">${esc(s.label)}</option>`).join('')}

$('loginForm').addEventListener('submit',async e=>{e.preventDefault();$('loginError').textContent='';try{await api('/api/auth/login',{method:'POST',body:JSON.stringify({pin:$('pinInput').value})});$('pinInput').value='';const session=await api('/api/session');applyBusinessDate(session.today);showApp();await loadStates();await resumeBatch()}catch(err){$('loginError').textContent=err.message}})
$('logoutBtn').addEventListener('click',async()=>{try{await api('/api/auth/logout',{method:'POST'})}catch{}clearTimeout(pollTimer);clearTimeout(etiquetasTimer);localStorage.removeItem('smartpost_last_job');localStorage.removeItem('smartpost_pending_batch');currentJobId=null;showLogin()})
document.querySelectorAll('[data-step]').forEach(button=>button.addEventListener('click',()=>{clearTimeout(pollTimer);clearTimeout(reportPollTimer);clearTimeout(visitPhotoTimer);const target=button.dataset.step;step(target);if(target==='jobStep'&&currentJobId)pollJob(currentJobId);if(target==='reportsStep'&&currentReportJobId)pollReportJob(currentReportJobId);if(target==='visitPhotosStep'&&visitPhotoJobId)pollVisitPhotos(visitPhotoJobId);if(target==='etiquetasStep'&&localStorage.getItem('smartpost_label_job'))pollEtiquetas(localStorage.getItem('smartpost_label_job'))}));
$('openV2Btn').addEventListener('click',()=>step('composeStep'));
$('openSearchBtn').addEventListener('click',()=>step('searchStep'));
$('openDriverMessagesBtn').addEventListener('click',()=>step('driverMessagesStep'));
$('openDenunciasBtn').addEventListener('click',()=>step('denunciasStep'));
$('openEtiquetasBtn').addEventListener('click',()=>{step('etiquetasStep');const id=localStorage.getItem('smartpost_label_job');if(id)pollEtiquetas(id)});
$('openReportsBtn').addEventListener('click',()=>{step('reportsStep');if(currentReportJobId)pollReportJob(currentReportJobId)});
document.querySelectorAll('[data-home]').forEach(b=>b.addEventListener('click',()=>{clearTimeout(pollTimer);clearTimeout(reportPollTimer);step('homeStep')}));

function pendingBatch(){try{return JSON.parse(localStorage.getItem('smartpost_pending_batch')||'null')}catch{localStorage.removeItem('smartpost_pending_batch');return null}}
async function resumeBatch(){const pending=pendingBatch();if(pending){await submitBatch(pending)}else if(currentJobId){step('jobStep');pollJob(currentJobId)}else step('homeStep')}
async function submitBatch(batch){
  if(sendingBatch)return;
  sendingBatch=true;clearTimeout(pollTimer);$('startBtn').disabled=true;
  currentJobId=batch.request_id;localStorage.setItem('smartpost_last_job',currentJobId);
  step('jobStep');$('summaryCard').classList.add('hidden');$('retrySendBtn').classList.add('hidden');
  $('jobTitle').textContent='Enviando lote…';$('progressBar').style.width='0%';
  $('progressText').textContent='Guardando el lote en el servidor…';$('jobReceipt').textContent='Enviando los números, el estado y la fecha elegidos.';
  try{
    const job=await api('/api/jobs/start',{method:'POST',body:JSON.stringify(batch),keepalive:true});
    localStorage.removeItem('smartpost_pending_batch');currentJobId=job.id;localStorage.setItem('smartpost_last_job',job.id);
    renderJob(job);pollJob(job.id);
  }catch(err){
    if([400,409,422].includes(err.status)){
      localStorage.removeItem('smartpost_pending_batch');localStorage.removeItem('smartpost_last_job');currentJobId=null;step('composeStep');toast(err.message);
    }else if(err.status!==401){
      $('jobTitle').textContent='Envío pendiente';$('progressText').textContent='No pudimos confirmar la recepción del lote.';
      $('jobReceipt').textContent='Al volver a abrir SmartPost se reintentará el mismo envío, sin duplicar el lote.';$('retrySendBtn').classList.remove('hidden');
    }
  }finally{sendingBatch=false;$('startBtn').disabled=false}
}
$('retrySendBtn').addEventListener('click',()=>{const batch=pendingBatch();if(batch)submitBatch(batch)});
$('addStateGroup').addEventListener('click',()=>{
  if(document.querySelectorAll('.extra-state-group').length>=24)return toast('Podés agregar hasta 25 estados.');
  const group=document.createElement('div');group.className='extra-state-group stack';
  const label=document.createElement('label');label.textContent='Pedidos para otro estado';
  const input=document.createElement('textarea');input.rows=4;input.placeholder='Pegá las guías o remitos para este estado';input.className='extra-state-input';
  const select=document.createElement('select');select.className='extra-state-select';select.innerHTML=$('stateSelect').innerHTML;select.setAttribute('aria-label','Estado de estos pedidos');
  const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='Quitar este estado';remove.addEventListener('click',()=>group.remove());
  group.append(label,input,select,remove);$('extraStateGroups').append(group);
});
$('startBtn').addEventListener('click',async()=>{
  if(sendingBatch)return;
  const groups=[{text:$('bulkInput').value.trim(),state_id:Number($('stateSelect').value)},
    ...[...document.querySelectorAll('.extra-state-group')].map(group=>({text:group.querySelector('.extra-state-input').value.trim(),state_id:Number(group.querySelector('.extra-state-select').value)}))].filter(group=>group.text);
  if(!groups.length)return toast('Pegá al menos una guía o remito.');
  const date=$('stateDate').value;if(!date)return toast('Elegí la fecha de la planilla y del cambio.');
  const batch={text:groups[0].text,state_id:groups[0].state_id,date,request_id:Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('')};
  if(groups.length>1)batch.groups=groups;
  localStorage.setItem('smartpost_pending_batch',JSON.stringify(batch));await submitBatch(batch);
});

function statusBadge(row){
  if(row.resolution_status==='resolved'&&row.change_status==='ok')return ['Realizada','ok'];
  if(row.resolution_status==='resolved'&&row.change_status==='already_assigned')return ['Estado ya asignado','same'];
  if(row.resolution_status==='resolved'&&row.change_status==='warning')return ['Advertencia','warn'];
  if(row.resolution_status==='duplicate')return ['Duplicada','warn'];
  return ['Error','bad'];
}
function renderJob(job){
  $('jobReceipt').textContent='Lote recibido en el servidor. Podés bloquear el celular o cerrar esta página.';$('retrySendBtn').classList.add('hidden');
  const p=job.progress||{},total=Number(p.total||job.identifiers?.length||0),cur=Number(p.current||0),pct=total?Math.min(100,Math.round(cur/total*100)):0;
  $('progressBar').style.width=`${job.status==='completed'?100:pct}%`;$('progressText').textContent=(job.selected_date?job.selected_date.split('-').reverse().join('/')+' · ':'')+(p.message||job.status);$('jobTitle').textContent=job.status==='completed'?'Terminado':job.status==='failed'||job.status==='interrupted'?'Interrumpido':'Procesando…';
  if(['completed','failed','interrupted'].includes(job.status)){
    $('summaryCard').classList.remove('hidden');const s=job.summary||{};
    $('summaryGrid').innerHTML=[['Realizadas',s.success||0],['Estado ya asignado',s.already_assigned||0],['Errores',(s.errors||0)+(s.unresolved||0)],['Advertencias',s.warnings||0]].map(([l,n])=>`<div class="summary-item"><span class="summary-num">${n}</span><span class="summary-label">${l}</span></div>`).join('');
    $('resultRows').innerHTML=(job.results||[]).map(r=>{const [txt,cls]=statusBadge(r);const reason=r.change_message||r.message||'';return `<div class="row"><div class="row-top"><strong>${esc(r.input_value||r.retiro_id||'')}</strong><span class="badge ${cls}">${txt}</span></div>${r.target_state?`<div class="row-detail">Estado: ${esc(r.target_state)}</div>`:''}${reason?`<div class="row-detail">${esc(reason)}</div>`:''}</div>`}).join('');
    const hasErrors=job.status!=='completed'||((s.errors||0)+(s.unresolved||0)>0);$('retryBtn').classList.toggle('hidden',!hasErrors);
  }
}
async function pollJob(id){clearTimeout(pollTimer);try{const job=await api(`/api/jobs/${id}`);renderJob(job);if(['queued','running'].includes(job.status)){pollTimer=setTimeout(()=>pollJob(id),1000)}}catch(err){toast(err.message);pollTimer=setTimeout(()=>pollJob(id),3000)}}
$('retryBtn').addEventListener('click',async()=>{if(!currentJobId)return;try{const job=await api(`/api/jobs/${currentJobId}/retry`,{method:'POST'});currentJobId=job.id;localStorage.setItem('smartpost_last_job',job.id);$('summaryCard').classList.add('hidden');pollJob(job.id)}catch(err){toast(err.message)}})
$('newBatchBtn').addEventListener('click',()=>{localStorage.removeItem('smartpost_last_job');localStorage.removeItem('smartpost_pending_batch');currentJobId=null;$('bulkInput').value='';step('composeStep')})

let etiquetasRows=[], etiquetasTimer=null, etiquetasBusy=false;
async function solicitarEtiquetas(path, body, onRetry){
  const options={method:'POST',body:JSON.stringify(body)};
  if(path==='/api/etiquetas'&&new Blob([options.body]).size<=60*1024)options.keepalive=true;
  try{return await api(path,options)}
  catch(err){
    if(!(err instanceof TypeError)&&![502,503,504].includes(err.status))throw err;
    onRetry();
    await new Promise(resolve=>setTimeout(resolve,1500));
    return api(path,options);
  }
}
async function esperarBusquedaEtiquetas(job){
  const status=$('etiquetasSearchStatus');
  let failures=0;
  while(job.status==='running'){
    status.textContent=failures?'Se cortó la conexión. Volviendo a consultar la misma búsqueda…':job.message;
    await new Promise(resolve=>setTimeout(resolve,failures?4000:1500));
    try{
      job=await api(`/api/etiquetas/buscar/${encodeURIComponent(job.id)}`,{cache:'no-store'});
      failures=0;
    }catch(err){
      if(!(err instanceof TypeError)&&![502,503,504].includes(err.status))throw err;
      if(++failures>=5)throw new Error('Se perdió la conexión con SmartPost. Volvé a buscar cuando se restablezca.');
    }
  }
  if(job.status==='failed')throw new Error(job.message);
  return job;
}
const etiquetasFields=[['cliente','Cliente'],['remito','Remito original'],['cantidad','Cantidad de etiquetas'],['destinatario','Destinatario'],['calle','Calle'],['altura','Altura'],['piso','Piso'],['dpto','Departamento'],['localidad','Localidad'],['provincia','Provincia'],['codigo_postal','Código postal'],['telefono','Teléfono'],['email','Email']];
$('etiquetasSearch').addEventListener('click',async()=>{
  const text=$('etiquetasInput').value.trim();if(!text)return toast('Pegá al menos un pedido.');
  $('etiquetasSearch').disabled=true;$('etiquetasCreate').classList.add('hidden');$('etiquetasOrders').innerHTML='';$('etiquetasSearchStatus').textContent='Buscando pedidos…';
  const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  try{
    const job=await solicitarEtiquetas('/api/etiquetas/buscar',{text,request_id},()=>{
      $('etiquetasSearchStatus').textContent='SmartPost no confirmó la recepción. Volviendo a enviar la misma búsqueda…';
    });
    const data=await esperarBusquedaEtiquetas(job);
    etiquetasRows=(data.rows||[]).filter(row=>!row.error).map(row=>({...row,cantidad:1}));
    $('etiquetasOrders').innerHTML=etiquetasRows.map((row,i)=>`<div class="row etiqueta-order" data-index="${i}"><strong>Pedido ${esc(row.entrada||row.guia||'')}</strong>${etiquetasFields.map(([key,label])=>`<label>${esc(label)}<input data-label-field="${key}" type="${key==='cantidad'?'number':'text'}" ${key==='cantidad'?'min="1" max="100"':''} value="${esc(row[key]??'')}"></label>`).join('')}</div>`).join('');
    const missing=(data.rows||[]).filter(row=>row.error).map(row=>`${row.entrada||'Pedido'}: ${row.error}`);
    $('etiquetasSearchStatus').textContent=`${etiquetasRows.length} pedido(s) encontrado(s).`+(missing.length?' '+missing.join(' · '):'');
    $('etiquetasCreate').classList.toggle('hidden',!etiquetasRows.length);
  }catch(err){$('etiquetasSearchStatus').textContent=[502,503,504].includes(err.status)||err instanceof TypeError?'No pude comunicarme con SmartPost. Volvé a tocar Buscar pedidos.':err.message}finally{$('etiquetasSearch').disabled=false}
});
$('etiquetasCreate').addEventListener('click',async()=>{
  if(etiquetasBusy)return;
  const pedidos=[...document.querySelectorAll('.etiqueta-order')].map((element,i)=>{
    const row={...etiquetasRows[i]};element.querySelectorAll('[data-label-field]').forEach(input=>row[input.dataset.labelField]=input.value.trim());
    if(row.cliente!==String(etiquetasRows[i].cliente||''))row.cliente_id='';return row;
  });
  const required=new Set(['cliente','remito','destinatario','calle','localidad','provincia','codigo_postal']);
  for(const [index,row] of pedidos.entries()){
    const missing=etiquetasFields.filter(([key])=>required.has(key)&&!row[key]).map(([,label])=>label.toLowerCase());
    if(missing.length)return toast(`Completá ${missing.join(', ')} en el pedido ${index+1}.`);
    if(!/^\d{1,3}$/.test(row.cantidad)||Number(row.cantidad)<1||Number(row.cantidad)>100)return toast(`Ingresá una cantidad de 1 a 100 en el pedido ${index+1}.`);
    if(row.altura&&!/^[0-9]+[a-zA-Z]?$/.test(row.altura))return toast(`Revisá la altura en el pedido ${index+1}.`);
  }
  if(!pedidos.length)return;
  if(pedidos.reduce((sum,row)=>sum+Number(row.cantidad),0)>100)return toast('Podés crear hasta 100 etiquetas por lote.');
  const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  etiquetasBusy=true;$('etiquetasCreate').disabled=true;localStorage.setItem('smartpost_label_job',request_id);
  $('etiquetasResults').replaceChildren();$('etiquetasAll').classList.add('hidden');
  $('etiquetasJob').classList.remove('hidden');$('etiquetasProgress').textContent='Enviando la solicitud…';
  try{
    const job=await solicitarEtiquetas('/api/etiquetas',{request_id,pedidos},()=>{
      $('etiquetasProgress').textContent='El servidor no respondió. Reintentando la misma solicitud…';
    });
    pollEtiquetas(job.id);
  }
  catch(err){if([400,409,422].includes(err.status)){localStorage.removeItem('smartpost_label_job');etiquetasBusy=false;$('etiquetasCreate').disabled=false;$('etiquetasProgress').textContent=err.message}else{$('etiquetasProgress').textContent='No pude confirmar la recepción. Consultando el proceso; no vuelvas a crear las guías todavía.';pollEtiquetas(request_id)}}
});
async function pollEtiquetas(id, notFound=0){
  clearTimeout(etiquetasTimer);
  etiquetasTimer=null;
  etiquetasBusy=true;
  $('etiquetasCreate').disabled=true;
  try{
    const job=await api(`/api/etiquetas/${id}`);$('etiquetasJob').classList.remove('hidden');
    $('etiquetasProgress').textContent=(job.message||'')+(job.error?' '+job.error:'');
    $('etiquetasResults').innerHTML=(job.results||[]).map(row=>`<div class="row"><strong>Guía ${esc(row.guia)}${row.existente?' · Existente':''}</strong><div class="row-detail">Remito ${esc(row.remito)}</div><div class="row-actions">${row.artifact_id?`<a class="link-btn" href="/api/etiquetas/${encodeURIComponent(id)}/archivos/${encodeURIComponent(row.artifact_id)}">Descargar PNG</a>`:''}${safeUrl(row.url)?`<a class="link-btn" target="_blank" rel="noopener noreferrer" href="${esc(row.url)}">Abrir etiqueta</a>`:''}</div>${row.png_error?`<p class="error">${esc(row.png_error)}</p>`:''}</div>`).join('');
    const all=$('etiquetasAll');const url=safeUrl(job.url_todas);all.classList.toggle('hidden',!url);if(url)all.href=url;
    etiquetasBusy=['queued','running'].includes(job.status);$('etiquetasCreate').disabled=etiquetasBusy;
    $('etiquetasScreenLock').classList.toggle('hidden',!etiquetasBusy);
    if(etiquetasBusy)etiquetasTimer=setTimeout(()=>pollEtiquetas(id),1500);
  }catch(err){
    $('etiquetasJob').classList.remove('hidden');
    if(err.status===404&&notFound>=2){
      if(localStorage.getItem('smartpost_label_job')===id)localStorage.removeItem('smartpost_label_job');
      etiquetasBusy=false;
      $('etiquetasCreate').disabled=false;
      $('etiquetasScreenLock').classList.add('hidden');
      $('etiquetasProgress').textContent='El servidor no encontró esta solicitud. Podés volver a enviarla.';
      return;
    }
    $('etiquetasProgress').textContent='Esperando respuesta del servidor para consultar el proceso…';
    if(err.status!==401)etiquetasTimer=setTimeout(()=>pollEtiquetas(id,err.status===404?notFound+1:0),5000)
  }
}
document.addEventListener('visibilitychange',()=>{
  if(document.hidden||!etiquetasTimer||$('appView').classList.contains('hidden')||
     $('etiquetasStep').classList.contains('hidden'))return;
  const id=localStorage.getItem('smartpost_label_job');
  if(id)pollEtiquetas(id);
});

function searchRow(r){
  if(r.error){return `<div class="row"><div class="row-top"><strong>${esc(r.entrada||'')}</strong><span class="badge bad">Error</span></div><div class="row-detail">${esc(r.error)}</div></div>`}
  const guide=safeUrl(r.show_url),dist=safeUrl(r.distribuidor_url);
  const parts=[
    ['Guía',r.guia],['Guía agente',r.guia_agente],['Remito',r.remito],['Cliente',r.cliente],['Servicio',r.servicio],
    ['Destinatario',r.destinatario],['Domicilio',r.domicilio],['Localidad',r.localidad],['Provincia',r.provincia],['CP',r.codigo_postal],
    ['Teléfono',r.telefono],['Foto',r.foto||'No'],['Fecha de ingreso',r.fecha_ingreso],['Estado',r.estado],['Fecha de último estado',r.fecha_ultimo_estado],['Distribuidor',r.distribuidor_nombre||r.distribuidor_raw],['DNI distribuidor',r.distribuidor_dni],['Tel. distribuidor',r.distribuidor_telefono]
  ].filter(([,v])=>String(v||'').trim());
  return `<div class="row"><div class="row-top"><strong>${esc(r.guia||r.entrada||'Envío')}</strong><span class="badge ok">Encontrado</span></div><div class="detail-grid">${parts.map(([k,v])=>`<div><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join('')}</div><div class="row-actions">${guide?`<a class="link-btn" target="_blank" rel="noopener" href="${esc(guide)}">Abrir guía</a>`:''}${dist?`<a class="link-btn secondary-link" target="_blank" rel="noopener" href="${esc(dist)}">Distribuidor</a>`:''}</div></div>`
}
function showNotices(container,items){
  const box=$(container);
  box.querySelector('.prior-notice')?.remove();
  if(items===undefined||items?.length===0)return;
  const notice=document.createElement('div');
  notice.className='prior-notice';
  if(items===null)notice.textContent='No pude verificar los avisos previos de Devoluciones.';
  else notice.innerHTML='<details><summary>Ya se avisó al distribuidor · '+items.map(r=>esc(r.guide)).join(', ')+'</summary>'+
    items.map(r=>'<p style="white-space:pre-wrap">'+esc([r.guide,r.driver,r.sent_at].filter(Boolean).join(' · ')+'\n'+r.message)+'</p>').join('')+'</details>';
  box.prepend(notice);
}
function renderSearchRows(){
  const rows=[...lastSearchRows];
  if(searchPhotoSortMode){
    const yesFirst=searchPhotoSortMode===1;
    rows.sort((a,b)=>{
      if(a.error&&!b.error)return 1;if(!a.error&&b.error)return -1;if(a.error&&b.error)return (a._searchIndex||0)-(b._searchIndex||0);
      const av=String(a.foto||'No').toLowerCase().startsWith('s')?1:0,bv=String(b.foto||'No').toLowerCase().startsWith('s')?1:0;
      if(av!==bv)return yesFirst?bv-av:av-bv;
      return (a._searchIndex||0)-(b._searchIndex||0);
    });
  }
  renderGuideTable('searchRows',rows,true);
  $('searchPhotoSort').textContent=searchPhotoSortMode===1?'Foto · Sí primero':searchPhotoSortMode===2?'Foto · No primero':'Foto ↕';
}
$('searchPhotoSort').addEventListener('click',()=>{if(!lastSearchRows.length)return;searchPhotoSortMode=searchPhotoSortMode===1?2:1;renderSearchRows()});

let driverRows=[];
function driverMessage(row,template){
  const fields=['guia','cliente','servicio','destinatario','domicilio','localidad','provincia','codigo_postal','estado'].map(k=>String(row[k]||'').trim()).filter(Boolean);
  const driver=[row.distribuidor_dni,row.distribuidor_nombre||row.distribuidor_raw].filter(Boolean).join(' - ');if(driver)fields.push(driver);
  const ending=window.driverEnding?.(template) || (template==='visita'?'El cliente indica que hubo una visita y estuvo todo el día en el domicilio y no lo llamaron. ¿Qué pasó con el pedido?':template==='entregado'?'Figura como entregado y el cliente no recibió. A quien entregaron?':'*Entregar con prioridad*');
  return `Buenas, te hablamos de smartpost por el pedido ${row.entrada||row.guia||''}\n${fields.join(' · ')}\n${ending}`;
}
function updateDriverLink(card){
  const phone=card.dataset.phone||'',message=card.querySelector('.driver-message').value;
  const link=card.querySelector('.driver-link');
  link.classList.toggle('is-disabled',!phone||!message.trim());
  link.setAttribute('aria-disabled',String(!phone||!message.trim()));
  if(phone&&message.trim())link.href=`https://wa.me/${phone.replace(/\D/g,'')}?text=${encodeURIComponent(message)}`;
  else link.removeAttribute('href');
}
function renderDriverRows(){
  $('driverRows').innerHTML=driverRows.map((r,i)=>{
    if(r.error)return `<div class="row"><strong>${esc(r.entrada||'Pedido')}</strong><p class="error">${esc(r.error)}</p></div>`;
    return `<div class="row driver-card" data-index="${i}" data-phone="${esc(r.whatsapp_phone||'')}"><strong>${esc(r.guia||r.entrada||'Pedido')}</strong><div class="row-detail">Chofer: ${esc(r.distribuidor_nombre||r.distribuidor_raw||'Sin asignar')} ${r.distribuidor_dni?'· DNI '+esc(r.distribuidor_dni):''}</div><label for="driver-phone-${i}">Teléfono del chofer</label><input id="driver-phone-${i}" class="driver-phone" type="tel" value="${esc(r.distribuidor_telefono||'')}" placeholder="Código de área y celular"><p class="driver-phone-status muted small" role="status">${r.whatsapp_phone?(r.whatsapp_assumed_mobile?'Interpretado como celular con +54 9. Revisá el número.':'Número listo.'):'Completá o corregí el número para abrir WhatsApp.'}</p><label for="driver-message-${i}">Mensaje editable</label><textarea id="driver-message-${i}" class="driver-message">${esc(driverMessage(r,$('driverTemplate').value))}</textarea><a class="link-btn driver-link" target="_blank" rel="noopener">Abrir en WhatsApp</a></div>`;
  }).join('');
  $('driverRows').querySelectorAll('.driver-card').forEach(card=>{
    updateDriverLink(card);
    card.querySelector('.driver-link').addEventListener('click',event=>{if(event.currentTarget.getAttribute('aria-disabled')==='true'){event.preventDefault();toast('Revisá el teléfono y el mensaje para abrir WhatsApp.')}});
    card.querySelector('.driver-message').addEventListener('input',()=>updateDriverLink(card));
    const input=card.querySelector('.driver-phone'),status=card.querySelector('.driver-phone-status');let timer,revision=0;
    input.addEventListener('input',()=>{
      const current=++revision;card.dataset.phone='';updateDriverLink(card);clearTimeout(timer);
      status.textContent='Revisando el número…';
      timer=setTimeout(async()=>{try{const data=await api('/api/driver-phone',{method:'POST',body:JSON.stringify({phone:input.value})});if(current!==revision)return;card.dataset.phone=data.phone;status.textContent=data.assumed_mobile?'Interpretado como celular con +54 9. Revisá el número.':'Número listo.'}catch(err){if(current!==revision)return;status.textContent=err.message}updateDriverLink(card)},350);
    });
  });
}
$('driverTemplate').addEventListener('change',()=>{
  $('driverRows').querySelectorAll('.driver-card').forEach(card=>{card.querySelector('.driver-message').value=driverMessage(driverRows[Number(card.dataset.index)],$('driverTemplate').value);updateDriverLink(card)});
});
$('driverSearchBtn').addEventListener('click',async()=>{
  const text=$('driverSearchInput').value.trim();if(!text)return toast('Pegá al menos una guía, remito o guía agente.');
  const btn=$('driverSearchBtn');btn.disabled=true;btn.textContent='Buscando…';$('driverResults').classList.add('hidden');
  try{const data=await api('/api/search-guides',{method:'POST',body:JSON.stringify({text})});driverRows=data.rows;renderDriverRows();showNotices("driverResults",data.notices);$('driverResults').classList.remove('hidden')}catch(err){toast(err.message)}finally{btn.disabled=false;btn.textContent='Buscar pedidos'}
});
$('searchBtn').addEventListener('click',async()=>{
  const text=$('searchInput').value.trim();if(!text)return toast('Pegá al menos una guía, remito o guía agente.');
  $('searchBtn').disabled=true;$('searchBtn').textContent='Buscando…';$('searchResultsCard').classList.add('hidden');
  try{const d=await api('/api/search-guides',{method:'POST',body:JSON.stringify({text})});$('searchSummary').innerHTML=`<strong>${d.found}</strong> encontrado(s) · <strong>${d.errors}</strong> sin resolver/error(es)`;showNotices("searchResultsCard",d.notices);lastSearchRows=d.rows.map((r,i)=>({...r,_searchIndex:i}));searchPhotoSortMode=0;renderSearchRows();$('searchResultsCard').classList.remove('hidden')}catch(err){toast(err.message)}finally{$('searchBtn').disabled=false;$('searchBtn').textContent='Buscar'}
});


function localDateISO(){const p=new Intl.DateTimeFormat('en-US',{timeZone:'America/Montevideo',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()),v=t=>p.find(x=>x.type===t).value;return `${v('year')}-${v('month')}-${v('day')}`}
let previousBusinessDate=localDateISO();
document.querySelectorAll('input[type="date"]').forEach(input=>{input.value=previousBusinessDate});
function applyBusinessDate(today){
  if(!/^\d{4}-\d{2}-\d{2}$/.test(today||''))return;
  if(today!==previousBusinessDate){
    document.querySelectorAll('input[type="date"]').forEach(input=>{if(!input.value||input.value===previousBusinessDate)input.value=today});
    previousBusinessDate=today;
  }
}
async function refreshDefaultDates(){
  try{const r=await fetch('/api/session',{credentials:'same-origin',cache:'no-store'});if(r.ok){const session=await r.json();applyBusinessDate(session.today)}}catch{}
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshDefaultDates()});
window.addEventListener('focus',refreshDefaultDates);
setInterval(refreshDefaultDates,60000);

$('routeOnly').addEventListener('click',()=>startReports(true));
$('generateReportsBtn').addEventListener('click',()=>startReports(false));
async function startReports(routeOnly){
  const date=$('reportsDate').value;if(!date)return toast('Elegí una fecha.');
  $('generateReportsBtn').disabled=true;$('generateReportsBtn').textContent='Iniciando…';
  try{const job=await api('/api/report-jobs',{method:'POST',body:JSON.stringify(routeOnly?{date,route_only:true}:{date})});currentReportJobId=job.id;localStorage.setItem('smartpost_last_report_job',job.id);$('reportsProgressCard').classList.remove('hidden');$('reportsResultsCard').classList.add('hidden');pollReportJob(job.id)}catch(err){toast(err.message)}finally{$('generateReportsBtn').disabled=false;$('generateReportsBtn').textContent='Generar reportes'}
}
function reportArtifactRow(job,a){
  if(a.kind==='all')return `<div class="row report-all"><div class="row-top"><strong>Todos juntos</strong><span class="badge ok">ZIP</span></div><div class="row-actions"><a class="link-btn download-big" href="/api/report-jobs/${job.id}/artifacts/${a.id}">Descargar todo</a></div></div>`;
  const isVisits=a.kind==='visitas';
  return `<div class="row"><div class="row-top"><strong>${esc(isVisits?'VISITAS':a.seller)}</strong><span class="badge ok">Listo</span></div><div class="row-detail">${esc(a.filename)}</div><div class="row-actions"><a class="link-btn" href="/api/report-jobs/${job.id}/artifacts/${a.id}">Descargar</a></div>${a.message?`<label class="copy-label">Mensaje</label><textarea class="message-box" readonly>${esc(a.message)}</textarea><button class="copy-btn secondary full" data-copy="${encodeURIComponent(a.message)}">Copiar mensaje</button>`:''}</div>`
}
async function copyText(text){try{await navigator.clipboard.writeText(text);toast('Mensaje copiado')}catch{const ta=document.createElement('textarea');ta.value=text;document.body.appendChild(ta);ta.select();document.execCommand('copy');ta.remove();toast('Mensaje copiado')}}
function denunciaField(label,value,long=false){
  return `<div class="row denuncia-field"><label>${esc(label)}</label><textarea rows="${long?6:1}" placeholder="Completá este dato si corresponde">${esc(value||'')}</textarea><button type="button" class="secondary full denuncia-copy" ${String(value||'').trim()?'':'disabled'}>Copiar</button></div>`;
}
function renderDenuncia(data){
  const driver=data.driver||{}, incident=data.incident||{}, rows=data.shipments||[], messages=data.messages||[];
  const driverFields=[['Apellido',driver.surname],['Nombre',driver.name],['DNI',driver.dni],['Fecha de nacimiento',driver.birth_date],['Género',driver.gender],['Prefijo de teléfono',driver.phone_prefix],['Número de teléfono',driver.phone_number],['Email',driver.email]];
  const incidentFields=[['Fecha del hecho',incident.date],['Hora del hecho',incident.time],['Partido',incident.partido],['Localidad o barrio',incident.locality],['Calle',incident.street],['Número',incident.number],['Esquina más cercana',incident.corner],['Detalle de ubicación',incident.location_detail],['Violencia o daños',incident.violence]];
  const guides=rows.map(r=>`<details class="row"><summary>${esc(r.query||'Pedido')} ${r.seller?'· '+esc(r.seller):''}</summary>${[['Guía',r.guia],['Seller',r.seller],['Remito',r.remito],['Guía agente',r.sale_number],['Distribuidor',r.distributor],['Dirección',r.address],['Localidad',r.locality],['Provincia',r.province],['Código postal',r.postal_code]].map(([label,value])=>denunciaField(label,value)).join('')}</details>`).join('');
  $('denunciasResults').innerHTML=`<section class="card"><h2>Pedidos encontrados</h2>${guides}${(data.unresolved||[]).length?`<p class="error">Revisá los pedidos que faltan: ${esc(data.unresolved.join(', '))}</p>`:''}</section><section class="card"><h2>Datos del chofer</h2><p class="muted small">Revisá que el chofer corresponda a todos los pedidos. Completá los datos que falten.</p>${driverFields.map(([label,value])=>denunciaField(label,value)).join('')}</section><section class="card"><h2>Datos del hecho</h2><p class="muted small">La fecha y la dirección son sugerencias: revisalas antes de copiar.</p>${incidentFields.map(([label,value])=>denunciaField(label,value)).join('')}</section><section class="card"><h2>Relato</h2><p class="muted small">Revisá y editá el texto para que refleje lo ocurrido antes de presentarlo.</p>${denunciaField('Relato de los hechos',data.narrative,true)}</section><section class="card"><h2>Mensajes para sellers</h2>${messages.length?messages.map(m=>denunciaField(m.seller,m.message,true)).join(''):'<p class="muted">No hay mensajes para los pedidos encontrados.</p>'}</section>`;
  $('denunciasResults').classList.remove('hidden');
}
$('denunciasResults').addEventListener('input',e=>{const field=e.target.closest('.denuncia-field');if(field)field.querySelector('.denuncia-copy').disabled=!e.target.value.trim()});
$('denunciasResults').addEventListener('click',e=>{const button=e.target.closest('.denuncia-copy');if(button)copyText(button.closest('.denuncia-field').querySelector('textarea').value)});
$('buscarDenunciaBtn').addEventListener('click',async()=>{
  const text=$('denunciasInput').value.trim();if(!text)return toast('Pegá al menos un pedido.');
  $('buscarDenunciaBtn').disabled=true;$('denunciasStatus').textContent='Buscando datos en Epresis…';$('denunciasResults').classList.add('hidden');
  try{const data=await api('/api/denuncias/buscar',{method:'POST',body:JSON.stringify({text})});renderDenuncia(data);$('denunciasStatus').textContent='Revisá los datos y copiá lo que necesites.'}
  catch(err){$('denunciasStatus').textContent=err.message}
  finally{$('buscarDenunciaBtn').disabled=false}
});
function bindCopyButtons(){document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=()=>copyText(decodeURIComponent(b.dataset.copy||'')))}
function renderReportJob(job){
  const p=job.progress||{},total=Number(p.total||4),cur=Number(p.current||0),pct=total?Math.min(100,Math.round(cur/total*100)):0;
  $('reportsProgressBar').style.width=`${job.status==='completed'?100:pct}%`;$('reportsProgressText').textContent=p.message||job.status;$('reportsJobTitle').textContent=job.status==='completed'?'Terminado':job.status==='failed'||job.status==='interrupted'?'Interrumpido':'Generando…';
  if(['completed','failed','interrupted'].includes(job.status)){
    $('reportsResultsCard').classList.remove('hidden');
    if(job.status==='completed'){
      const reports=(job.artifacts||[]).filter(a=>a.kind==='report').length,vis=(job.artifacts||[]).some(a=>a.kind==='visitas');
      const nodata=(job.no_data||[]).length?` · ${(job.no_data||[]).length} cliente(s) sin guías`:'';
      const emptyFilters=(job.filter_no_data||[]).length?' · Sin resultados: '+job.filter_no_data.map(esc).join(', '):'';
      $('reportsMeta').innerHTML=`<strong>${reports}</strong> reporte(s)${vis?' · VISITAS listo':''}${nodata}${emptyFilters}`;
      $('reportsRows').innerHTML=(job.artifacts||[]).map(a=>reportArtifactRow(job,a)).join('');bindCopyButtons();$('retryReportsBtn').classList.add('hidden');
    }else{$('reportsMeta').textContent='La generación no terminó.';$('reportsRows').innerHTML='<div class="row"><div class="row-detail">Podés reintentar. El detalle técnico queda en los logs.</div></div>';$('retryReportsBtn').classList.remove('hidden')}
  }
}
async function pollReportJob(id){clearTimeout(reportPollTimer);try{const job=await api(`/api/report-jobs/${id}`);renderReportJob(job);if(['queued','running'].includes(job.status))reportPollTimer=setTimeout(()=>pollReportJob(id),1200)}catch(err){toast(err.message);reportPollTimer=setTimeout(()=>pollReportJob(id),3000)}}
$('retryReportsBtn').addEventListener('click',async()=>{if(!currentReportJobId)return;try{const job=await api(`/api/report-jobs/${currentReportJobId}/retry`,{method:'POST'});currentReportJobId=job.id;localStorage.setItem('smartpost_last_report_job',job.id);$('reportsResultsCard').classList.add('hidden');pollReportJob(job.id)}catch(err){toast(err.message)}})

// Mismo orden de columnas que Windows. Los identificadores siempre son texto.
const guideColumns=[
  ['guia','Nro Guía'],['guia_agente','Guía Agente'],['remito','Remito'],['cliente','Cliente'],
  ['servicio','Servicio'],['destinatario','Destinatario'],['domicilio','Domicilio'],['localidad','Localidad'],
  ['provincia','Provincia'],['codigo_postal','Código postal'],['telefono','Teléfono'],['foto','Foto'],
  ['fecha_ingreso','Fecha de ingreso'],['estado','Estado'],['fecha_ultimo_estado','Fecha de último estado'],['distribuidor_nombre','Distribuidor']
];
const visitColumns=[
  ...guideColumns.filter(([key])=>key!=='fecha_ingreso' && key!=='fecha_ultimo_estado'),
  ['fotos_resumen','Fotos / visitas'],['fotos_pendientes','Pendientes']
];
function guideValue(row,key){
  const value=key==='distribuidor_nombre'?(row.distribuidor_nombre||row.distribuidor_raw):row[key];
  return value===null||value===undefined||String(value).trim()===''?'—':String(value);
}
function guideTSV(rows,columns=guideColumns){return rows.map(row=>columns.map(([key])=>guideValue(row,key).replace(/[\t\r\n]+/g,' ')).join('\t')).join('\n')}
async function copyGuideText(text){
  try{await navigator.clipboard.writeText(text);toast('Guías copiadas')}
  catch{const ta=document.createElement('textarea');ta.value=text;document.body.appendChild(ta);ta.select();const ok=document.execCommand('copy');ta.remove();toast(ok?'Guías copiadas':'No se pudo copiar. Seleccioná el texto de la tabla.');}
}
function renderGuideTable(targetId,rows,contacts=false,page=0){
  const target=$(targetId),size=100,start=page*size,visible=rows.slice(start,start+size);
  const baseColumns=targetId.startsWith('visitPhotos')?visitColumns:guideColumns;
  const columns=contacts?[...baseColumns,['distribuidor_dni','DNI distribuidor'],['distribuidor_telefono','Tel. distribuidor']]:baseColumns;
  if(!rows.length){target.innerHTML='<p class="muted">No hay guías que coincidan con este filtro.</p>';target.onclick=null;return;}
  target.innerHTML=`<div class="guide-tools"><span>${start+1}–${Math.min(start+size,rows.length)} de ${rows.length} guías</span><button class="secondary" data-guide-action="copy-all">Copiar guías</button></div><p class="muted small">Deslizá la tabla hacia los costados para ver todas las columnas.</p><div class="guide-table-scroll" tabindex="0" role="region" aria-label="Resultados de guías"><table class="guide-table"><thead><tr>${columns.map(([,label])=>`<th scope="col">${esc(label)}</th>`).join('')}<th scope="col">Acción</th></tr></thead><tbody>${visible.map((row,i)=>{
    if(row.error)return `<tr><td>${esc(row.entrada||'—')}</td><td colspan="${columns.length}">${esc(row.error)}</td></tr>`;
    const url=safeUrl(row.show_url);
    return `<tr>${columns.map(([key])=>`<td>${key==='distribuidor_telefono'&&row.whatsapp_phone?`<a class="phone-link" target="_blank" rel="noopener" href="https://wa.me/${esc(row.whatsapp_phone.replace(/\D/g,''))}">${esc(guideValue(row,key))}</a>`:esc(guideValue(row,key))}</td>`).join('')}<td class="guide-actions"><button class="secondary" data-guide-action="copy" data-index="${start+i}">Copiar</button>${url?`<a class="link-btn" target="_blank" rel="noopener" href="${esc(url)}">Abrir guía</a>`:''}</td></tr>`;
  }).join('')}</tbody></table></div>${rows.length>size?`<div class="guide-tools"><button class="secondary" data-guide-action="prev" ${page===0?'disabled':''}>Anterior</button><span>Página ${page+1} de ${Math.ceil(rows.length/size)}</span><button class="secondary" data-guide-action="next" ${start+size>=rows.length?'disabled':''}>Siguiente</button></div>`:''}`;
  target.onclick=e=>{
    const button=e.target.closest('[data-guide-action]');if(!button)return;
    const action=button.dataset.guideAction;
    if(action==='copy')copyGuideText(guideTSV([rows[Number(button.dataset.index)]],columns));
    else if(action==='copy-all')copyGuideText(guideTSV(rows.filter(row=>!row.error),columns));
    else if(action==='prev'&&page>0)renderGuideTable(targetId,rows,contacts,page-1);
    else if(action==='next'&&start+size<rows.length)renderGuideTable(targetId,rows,contacts,page+1);
  };
}

let visitPhotoChoice='No',visitPhotoResult=null,visitPhotoTimer=null;
let visitPhotoJobId=localStorage.getItem('smartpost_visit_photos')||null;
function renderVisitPhotos(){
  if(!visitPhotoResult)return;
  const data=visitPhotoResult,rows=data.rows.filter(r=>r.foto===visitPhotoChoice),unknown=data.rows.filter(r=>r.foto==='Sin verificar');
  $('visitPhotosResults').classList.remove('hidden');
  $('visitPhotosSummary').textContent=`${data.date.split('-').reverse().join('/')} · ${rows.length} visitas ${visitPhotoChoice==='Sí'?'con fotos completas':'con fotos pendientes'} · ${data.rows.length} revisadas · ${unknown.length} sin verificar`;
  renderGuideTable('visitPhotosRows',rows);
  $('visitPhotosUnknown').classList.toggle('hidden',!unknown.length);
  $('visitPhotosUnknownTitle').textContent=`${unknown.length} guías sin verificar`;
  renderGuideTable('visitPhotosUnknownRows',unknown);
}
for(const [id,value] of [['visitPhotoYes','Sí'],['visitPhotoNo','No']]){
  $(id).addEventListener('click',()=>{
    visitPhotoChoice=value;
    for(const [button,choice] of [['visitPhotoYes','Sí'],['visitPhotoNo','No']]){
      $(button).className=choice===value?'primary':'secondary';$(button).setAttribute('aria-pressed',String(choice===value));
    }
    renderVisitPhotos();
  });
}
async function pollVisitPhotos(id,retries=0){
  clearTimeout(visitPhotoTimer);
  try{
    const job=await api(`/api/visit-photo-jobs/${id}`);
    if(visitPhotoJobId!==id)return;
    $('visitPhotosProgress').textContent=job.message;
    const active=['queued','running'].includes(job.status);
    $('queryVisitPhotos').disabled=active;
    if(active)visitPhotoTimer=setTimeout(()=>pollVisitPhotos(id),1500);
    else if(job.status==='completed'){visitPhotoResult=job;renderVisitPhotos();}
  }catch(err){
    if(visitPhotoJobId!==id)return;
    if((!err.status||[502,503,504].includes(err.status))&&retries<6){
      $('visitPhotosProgress').textContent='Reconectando con el servidor…';$('queryVisitPhotos').disabled=true;
      visitPhotoTimer=setTimeout(()=>pollVisitPhotos(id,retries+1),Math.min(2000*2**retries,15000));return;
    }
    if(err.status===404){visitPhotoJobId=null;localStorage.removeItem('smartpost_visit_photos');}
    $('visitPhotosProgress').textContent=err.message;$('queryVisitPhotos').disabled=false;
  }
}
$('openVisitPhotosBtn').addEventListener('click',()=>{step('visitPhotosStep');if(visitPhotoJobId)pollVisitPhotos(visitPhotoJobId)});
$('queryVisitPhotos').addEventListener('click',async()=>{
  $('queryVisitPhotos').disabled=true;$('visitPhotosResults').classList.add('hidden');visitPhotoResult=null;
  $('visitPhotosProgress').textContent='Iniciando consulta…';
  try{
    const job=await api('/api/visit-photo-jobs',{method:'POST'});visitPhotoJobId=job.id;
    localStorage.setItem('smartpost_visit_photos',job.id);pollVisitPhotos(job.id);
  }catch(err){$('visitPhotosProgress').textContent=err.message;$('queryVisitPhotos').disabled=false;}
});
$('logoutBtn').addEventListener('click',()=>{
  clearTimeout(visitPhotoTimer);visitPhotoJobId=null;visitPhotoResult=null;
  localStorage.removeItem('smartpost_visit_photos');$('visitPhotosRows').innerHTML='';$('visitPhotosUnknownRows').innerHTML='';
  $('visitPhotosResults').classList.add('hidden');$('visitPhotosProgress').textContent='';$('queryVisitPhotos').disabled=false;
});

init();

// Seller administration: only the configuration of report participants.
const sellerDayNames=['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'];
let sellerList=[],sellerOriginal=null,sellerBusy=false;
$('sellerDays').innerHTML=sellerDayNames.map((d,i)=>`<label><input type="checkbox" value="${i}">${d}</label>`).join('');
function sellerForm(s=null){
  sellerOriginal=s?s.seller:null;$('sellerName').value=s?s.seller:'';$('sellerClient').value=s?s.client:'';
  $('sellerDays').querySelectorAll('input').forEach((el,i)=>el.checked=(s?s.days:[0,1,2,3,4]).includes(i));
  $('sellerForm').classList.remove('hidden');$('sellerName').focus();
}
function renderSellers(data){
  sellerList=data.sellers;$('sellerStatus').textContent=`${sellerList.length} seller(s) configurados`;
  $('sellerRows').innerHTML=sellerList.map((s,i)=>`<div class="row"><strong>${esc(s.seller)}</strong><div class="row-detail">Precis: ${esc(s.client)}</div><div class="row-detail">${s.days.map(d=>sellerDayNames[d]).join(' · ')}${s.enabled?'':' · Deshabilitado'}</div><div class="row-actions"><button type="button" class="secondary" data-edit-seller="${i}">Editar</button><button type="button" class="danger" data-delete-seller="${i}">Eliminar</button></div></div>`).join('');
  $('sellerRows').querySelectorAll('[data-edit-seller]').forEach(b=>b.onclick=()=>{if(!sellerBusy)sellerForm(sellerList[Number(b.dataset.editSeller)])});
  $('sellerRows').querySelectorAll('[data-delete-seller]').forEach(b=>b.onclick=async()=>{
    if(sellerBusy)return;const s=sellerList[Number(b.dataset.deleteSeller)];if(!confirm(`¿Eliminar ${s.seller} de los próximos reportes?`))return;
    await sellerAction('/api/report-sellers/delete',{seller:s.seller});
  });
}
async function sellerAction(path,body){
  if(sellerBusy)return;sellerBusy=true;
  try{renderSellers(await api(path,{method:'POST',body:JSON.stringify(body)}));$('sellerForm').classList.add('hidden');toast('Configuración guardada')}catch(err){$('sellerStatus').textContent=err.message;toast(err.message)}finally{sellerBusy=false}
}
$('manageSellersBtn').onclick=async()=>{
  if(sellerBusy)return;const panel=$('sellerManagement');panel.classList.toggle('hidden');if(panel.classList.contains('hidden'))return;
  $('sellerForm').classList.add('hidden');$('sellerStatus').textContent='Cargando…';$('reportFilterControls').disabled=true;sellerBusy=true;
  try{const [sellers,filters]=await Promise.all([api('/api/report-sellers'),api('/api/report-filters')]);renderSellers(sellers);renderReportFilters(filters);$('reportFilterControls').disabled=false}catch(err){$('sellerRows').innerHTML='';$('sellerStatus').textContent=err.message}finally{sellerBusy=false}
};
$('addSellerBtn').onclick=()=>{if(!sellerBusy)sellerForm()};
$('cancelSellerBtn').onclick=()=>$('sellerForm').classList.add('hidden');
$('sellerForm').onsubmit=async e=>{
  e.preventDefault();const days=[...$('sellerDays').querySelectorAll('input:checked')].map(el=>Number(el.value));if(!days.length)return toast('Elegí al menos un día.');
  await sellerAction('/api/report-sellers',{original:sellerOriginal,seller:$('sellerName').value,client:$('sellerClient').value,days});
};

let reportFilterData={visitas:true,sameday:true,custom:[]}, editingFilter=-1, filtersBusy=false;
function renderReportFilters(data){
  reportFilterData=data;$('filterVisits').checked=data.visitas;$('filterSameday').checked=data.sameday;
  $('filterRows').innerHTML=(data.custom||[]).map((item,i)=>`<div class="row"><strong>${esc(item.name)}</strong><div class="row-detail">${esc(item.service||'Todos los servicios')} · ${item.enabled?'Activo':'Inactivo'}</div><div class="row-actions"><button class="secondary" data-filter-edit="${i}">Editar</button><button class="secondary" data-filter-delete="${i}">Eliminar</button></div></div>`).join('');
  $('filterRows').querySelectorAll('[data-filter-edit]').forEach(button=>button.onclick=()=>editReportFilter(Number(button.dataset.filterEdit)));
  $('filterRows').querySelectorAll('[data-filter-delete]').forEach(button=>button.onclick=async()=>{const i=Number(button.dataset.filterDelete);if(confirm(`¿Eliminar ${reportFilterData.custom[i].name}?`)){const custom=reportFilterData.custom.filter((_,n)=>n!==i);await saveReportFilters({...reportFilterData,custom})}});
  $('filterStatus').textContent='';
}
function editReportFilter(index=-1){
  editingFilter=index;const item=index<0?{}:reportFilterData.custom[index];$('filterName').value=item.name||'';$('filterService').value=item.service||'';$('filterEnabled').checked=item.enabled!==false;
  $('filterStates').innerHTML=[...$('stateSelect').options].map(option=>`<label><input type="checkbox" value="${esc(option.value)}" ${(item.states||[]).includes(Number(option.value))?'checked':''}> ${esc(option.textContent)}</label>`).join('');
  $('filterForm').classList.remove('hidden');
}
async function saveReportFilters(data){
  if(filtersBusy)return;filtersBusy=true;
  try{renderReportFilters(await api('/api/report-filters',{method:'POST',body:JSON.stringify(data)}));$('filterForm').classList.add('hidden');toast('Opciones guardadas')}
  catch(err){$('filterStatus').textContent=err.message;toast(err.message)}finally{filtersBusy=false}
}
$('saveFilterSwitches').onclick=()=>saveReportFilters({...reportFilterData,visitas:$('filterVisits').checked,sameday:$('filterSameday').checked});
$('addFilterBtn').onclick=()=>editReportFilter();$('cancelFilterBtn').onclick=()=>$('filterForm').classList.add('hidden');
$('filterForm').onsubmit=async e=>{e.preventDefault();const states=[...$('filterStates').querySelectorAll('input:checked')].map(el=>Number(el.value));if(!states.length)return toast('Elegí al menos un estado.');const custom=[...reportFilterData.custom],old=editingFilter<0?{}:custom[editingFilter];const value={...old,name:$('filterName').value,service:$('filterService').value,enabled:$('filterEnabled').checked,states};if(editingFilter<0)custom.push(value);else custom[editingFilter]=value;await saveReportFilters({...reportFilterData,visitas:$('filterVisits').checked,sameday:$('filterSameday').checked,custom})};
