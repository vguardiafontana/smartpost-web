(() => {
'use strict';
const tab=crypto.randomUUID(), root=k=>$(k+'Results'), status=(k,t)=>$(k+'Status').textContent=t;
const h=esc, headers=(list)=>list.map(x=>'<th>'+h(x)+'</th>').join('');
const line=content=>'<div class="ops-line">'+content+'</div>';
const card=content=>'<section class="card">'+content+'</section>';
const button=(id,label,style='secondary')=>'<button type="button" class="'+style+'" id="'+id+'">'+label+'</button>';
const send=(path,body)=>api('/api/'+path,{method:'POST',body:JSON.stringify(body)});
const wa=(phone,text)=>'https://wa.me/'+phone.replace(/\D/g,'')+'?text='+encodeURIComponent(text);
const dates=k=>line('<label>Desde<input type="date" id="'+k+'From"></label><label>Hasta<input type="date" id="'+k+'To"></label>');
const period=k=>({start:$(k+'From').value,end:$(k+'To').value});
const clip=(id,text)=>$(id).onclick=()=>copyText(typeof text==='function'?text():text);
const table=(title,body)=>'<div class="tablewrap"><table><thead><tr>'+headers(title)+'</tr></thead><tbody>'+body+'</tbody></table></div>';
const cells=values=>values.map(x=>'<td>'+h(x||'—')+'</td>').join('');
const today=()=>previousBusinessDate||new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Montevideo'}).format(new Date());
const next=d=>new Date(Date.parse(d+'T12:00:00Z')+86400000).toISOString().slice(0,10);
let current='',version=0;
const busy=new Set();
async function op(body){
  const {job}=await send('ops',{...body,tab});
  for(;;){
    await new Promise(resolve=>setTimeout(resolve,600));
    const result=await api('/api/ops/'+job);
    if(result.error)throw Error(result.error);
    if(!result.waiting)return result;
  }
}
async function run(k,fn){
  if(busy.has(k))return;
  busy.add(k);status(k,'Procesando…');
  const rev=version;
  try{await fn();if($(k+'Status').textContent==='Procesando…')status(k,'')}
  catch(e){status(k,e.message);toast(e.message)}
  finally{busy.delete(k);if(rev!==version)root(k).replaceChildren()}
}
function filter(id,fn){$(id).oninput=()=>fn($(id).value.trim().toLowerCase())}
function matches(query,fields){const text=fields.join(' ').toLowerCase();return query.split(/\s+/).every(w=>text.includes(w))}
function simpleTable(rows,columns){return table(columns.map(c=>c[1]),rows.map(row=>'<tr>'+cells(columns.map(([k])=>row[k]))+'</tr>').join(''))}
function contacts(k,items){
  root(k).innerHTML=items.map((m,i)=>card('<strong>'+h(m.name)+'</strong><label>WhatsApp<input type="tel" value="'+h(m.phone)+'"></label><label>Mensaje<textarea>'+h(m.text)+'</textarea></label>'+line(button('toWA'+i,'Abrir WhatsApp','primary')))).join('')||card('Sin resultados.');
  items.forEach((m,i)=>$('toWA'+i).onclick=async e=>{
    const panel=e.target.closest('section'),text=panel.querySelector('textarea').value.trim();
    if(!text)return toast('Escribí un mensaje.');
    try{const d=await send('driver-phone',{phone:panel.querySelector('input').value});
      location.href=wa(d.phone,text)}catch(err){toast(err.message)}
  });
}
const modules=['domicilio','devoluciones'];
for(const k of modules){
  const ret=k==='devoluciones';
  const storage='smartpost.team.template.'+k;
  $(k+'Panel').innerHTML='<h2>'+(ret?'Devoluciones':'Domicilio incorrecto')+'</h2><p class="muted">Historial compartido · Fecha de incidencia</p>'+dates(k)+
    line(button(k+'History','Ver historial')+button(k+'Refresh','Actualizar desde Epresis','primary'))+
    '<details><summary>Editar mensaje</summary><textarea id="'+k+'Template"></textarea><small>'+
    (ret?'Usá {pedidos}, {nombre} y {fecha_devolucion}. Cada pedido incluye guía, estado, seller y dirección.':'Usá {guia}, {nombre}, {direccion} y {seller}.')+'</small>'+line(button(k+'Save','Aplicar y guardar')+button(k+'Default','Restablecer'))+'</details>';
  const input=$(k+'Template');
  input.value=localStorage.getItem(storage)||'';
  $(k+'Save').onclick=()=>{localStorage.setItem(storage,input.value.trim());load(false)};
  $(k+'Default').onclick=()=>{localStorage.removeItem(storage);input.value='';load(false)};
  $(k+'History').onclick=()=>load(false);
  $(k+'Refresh').onclick=()=>load(true);
  for(const id of ['From','To'])$(k+id).onchange=()=>root(k).replaceChildren();
  function load(refresh){
    const dates=period(k);
    if(!dates.start||!dates.end||dates.start>dates.end||dates.end>today())return toast('Elegí fechas válidas hasta hoy.');
    run(k,async()=>{
      const data=await op({action:'incidents',module:k,...dates,refresh,template:input.value.trim()});
      if(JSON.stringify(period(k))!==JSON.stringify(dates))return;
      if(!input.value)input.value=data.template;
      showIncidents(k,data,dates,refresh,load);
      status(k,(refresh?'Epresis actualizado':'Historial compartido')+(data.unknown?' · Sin verificar: '+data.unknown:''));
    })
  }
}
function showIncidents(k,d,dates,live,reload){
  const ret=k==='devoluciones',rows=d.rows;
  const cols=[['guide','Guía'],['receipt','Remito'],['seller','Seller'],[ret?'driver':'customer',ret?'Distribuidor':'Cliente'],['phone','Teléfono'],['address','Dirección'],['motive','Motivo'],['status','En Epresis'],['result','WhatsApp'],['day','Incidencia']];
  let groups=[];
  const count=(title,subset)=>{const i=groups.push([title,subset])-1;return '<button data-group="'+i+'">'+subset.length+'</button>'};
  let summary='';
  if(ret){
    const stages=['Total','Con aviso','Por devolver','Sin iniciar','En proceso','Devueltos','Sin aviso'];
    const html=[[97,'Cancelados'],[51,'Rechazados'],[119,'Segunda visita'],[0,'Total']].map(([id,name])=>{
      const all=rows.filter(r=>!id||r.issue===id);
      const sets=[all,all.filter(r=>r.notified),all.filter(r=>['pending','started'].includes(r.stage)),...['pending','started','closed','not_managed'].map(key=>all.filter(r=>r.stage===key))];
      return '<tr><td>'+name+'</td>'+sets.map((set,i)=>'<td>'+count(name+' · '+stages[i],set)+'</td>').join('')+'</tr>';
    }).join('');
    summary='<h2>Seguimiento del equipo</h2><small>Tocá una cifra para ver las guías.</small>'+table(['Motivo',...stages],html)+'<details><summary>Resumen del período</summary><p class="summary">'+h(d.summary)+'</p>'+button('retCopy','Copiar resumen')+'</details>';
  }else{
    const sent=rows.filter(r=>r.notified);
    summary='<h2>Clientes contactados · '+new Set(sent.map(r=>r.phone)).size+'</h2><div class="tiles">'+[['Incidencias',rows],['Guías avisadas',sent],['Sin teléfono',rows.filter(r=>!r.phone)],['QR Flex',rows.filter(r=>r.image)]].map(([title,set])=>count(title,set).replace('>'+set.length+'<','><b>'+set.length+'</b>'+title+'<')).join('')+'</div>';
  }
  const previous=rows.filter(r=>r.notice);
  const attempts=JSON.parse(localStorage.getItem('sp.pending.'+k)||'[]');
  root(k).innerHTML=card(summary+line('<input type="search" id="'+k+'Filter" placeholder="Guía, seller, dirección…">'+button(k+'All','Ver todas')+button(k+'Copy','Copiar filas'))+'<strong id="'+k+'Title"></strong><div id="'+k+'Rows"></div>')+
    (previous.length?card('<details><summary>'+previous.length+' guías ya avisadas · Ver mensajes</summary>'+previous.map(r=>'<p class="summary">'+h(r.guide+' · '+r.notice.sent_at+'\n'+r.notice.message)+'</p>').join('')+'</details>'):'')+
    card('<h2>Avisos por WhatsApp</h2><div id="'+k+'Pending"></div><p class="muted">'+(live?'Abrí cada chat, enviá y confirmá al volver.':'Actualizá desde Epresis para preparar avisos de hoy.')+'</p><div id="'+k+'Messages"></div>');
  if(ret)clip('retCopy',d.summary);
  let chosen=rows,title='Todas',visible=[];
  function draw(q=''){
    visible=chosen.filter(r=>matches(q,cols.map(([id])=>r[id])));
    $(k+'Title').textContent=title+' · '+visible.length;
    $(k+'Rows').innerHTML=simpleTable(visible,cols)+visible.filter(r=>!r.phone).map(r=>r.image?'<details><summary>Escanear QR Flex · '+h(r.guide)+'</summary><img class="qr" alt="QR Flex" src="data:image/png;base64,'+r.image+'"></details>':'<p>'+h(r.guide)+' · '+h(r.qr||r.result)+'</p>').join('');
  }
  filter(k+'Filter',draw);draw();
  clip(k+'Copy',()=>visible.map(r=>cols.map(([id])=>r[id]).join('\t')).join('\n'));
  root(k).querySelectorAll('[data-group]').forEach(b=>b.onclick=()=>{
    [title,chosen]=groups[+b.dataset.group];$(k+'Filter').value='';draw();
    $(k+'Title').scrollIntoView({block:'nearest'});
  });
  $(k+'All').onclick=()=>{chosen=rows;title='Todas';$(k+'Filter').value='';draw()};
  function save(){localStorage.setItem('sp.pending.'+k,JSON.stringify(attempts))}
  function pending(){
    $(k+'Pending').innerHTML=attempts.map((a,i)=>'<div class="pending">Pendiente de confirmar · '+h(a.guides.join(', '))+line(button(k+'Yes'+i,'Ya lo envié','primary')+button(k+'No'+i,'No lo envié'))+'</div>').join('');
    attempts.forEach((a,i)=>['Yes','No'].forEach(v=>$(k+v+i).onclick=async()=>{
      if(v==='No'&&!confirm('¿Confirmás que no salió el mensaje? Las guías quedarán disponibles.'))return;
      try{
        await send('incidents/sync',{module:k,start:a.day,end:a.day,finish:{...a,status:v==='Yes'?'sent':'not_sent'}});
        attempts.splice(i,1);save();pending();reload(true)
      }catch(e){toast(e.message)}
    }))
  }
  pending();
  if(!live)return;
  $(k+'Messages').innerHTML=d.messages.map((m,i)=>'<article class="row"><strong>'+h(m.name)+' · '+h(m.phone)+'</strong><textarea rows="6" id="'+k+'Text'+i+'">'+h(m.text)+'</textarea>'+button(k+'Wa'+i,'Abrir WhatsApp','primary')+'</article>').join('')||'No hay nuevos avisos disponibles para hoy.';
  d.messages.forEach((m,i)=>$(k+'Wa'+i).onclick=async e=>{
    const b=e.currentTarget,message=$(k+'Text'+i).value.trim();
    if(!message)return toast('Escribí el mensaje.');
    const a={attempt:crypto.randomUUID().replaceAll('-',''),guides:m.guides,day:dates.start};
    b.disabled=true;
    try{
      await send('incidents/sync',{module:k,...dates,reserve:{...a,phone:m.phone,message}});
      attempts.push(a);save();pending();b.closest('article').remove();location.href=wa(m.phone,message)
    }catch(err){toast(err.message);b.disabled=false}
  })
}

$('arrivalPanel').innerHTML='<h2>Arribo de paquetes</h2><label>Nuevo estado<select id="v1Target"></select></label><label>Guías, remitos o guías agente<textarea id="v1Ids"></textarea></label>'+button('v1Search','Revisar pedidos','primary full');
$('v1Search').onclick=()=>run('arrival',async()=>{
  const ids=$('v1Ids').value,target=+$('v1Target').value;
  root('arrival').replaceChildren();
  const {rows}=await op({action:'arrival',ids,target});
  const cols=[['input_value','Pedido'],['guia','Guía'],['seller','Seller'],['current_state','Estado'],['message','Detalle']];
  const n=rows.filter(r=>r.resolution_status==='resolved').length;
  root('arrival').innerHTML=card(simpleTable(rows,cols)+(n?button('v1Apply','Aplicar a '+n+' pedidos','primary'):'No hay pedidos disponibles.'));
  if(n)$('v1Apply').onclick=()=>run('arrival',async()=>{
    if(ids!==$('v1Ids').value||target!==+$('v1Target').value)throw Error('Cambiaste los datos. Volvé a consultar.');
    if(!confirm('¿Cambiar '+n+' pedidos a '+$('v1Target').selectedOptions[0].text+'?'))return;
    $('v1Apply').disabled=true;
    const data=await op({action:'applyArrival',target});
    root('arrival').innerHTML=card(simpleTable(data.rows,[...cols,['change_status','Resultado'],['change_message','Respuesta']]))
  })
});
$('distributorPanel').innerHTML='<h2>Distribuidor</h2>'+line('<label>Apellido o DNI<input id="distQuery"></label>'+button('distFind','Buscar distribuidor','primary'));
$('distQuery').onkeydown=e=>{if(e.key==='Enter')$('distFind').click()};
$('distFind').onclick=()=>run('distributor',async()=>{
  const {rows}=await op({action:'distributor',query:$('distQuery').value});
  contacts('distributor',rows.map(r=>({name:r.name+' · '+r.dni,phone:r.phone,text:''})));
  rows.forEach((r,i)=>{
    if(r.phone_options?.length>1){
      const input=$('toWA'+i).closest('section').querySelector('input');
      const list=document.createElement('datalist');list.id='phones'+i;
      for(const v of r.phone_options)list.append(new Option(v.origen,v.numero));
      input.after(list);input.setAttribute('list',list.id)
    }
  })
});
const clover=()=>({email:$('clEmail').value.trim(),password:$('clPassword').value});
const nightData=()=>({...period('night'),...clover(),service:$('nightService').value});
$('nightPanel').innerHTML='<h2>Reportes nocturnos</h2><details id="clSetup"><summary>Vincular Clover BI</summary>'+line('<label>Correo<input id="clEmail" type="email"></label><label>Contraseña<input type="password" id="clPassword"></label>')+'<small>Solo durante esta sesión. Las etiquetas se consultan en Epresis.</small></details>'+
  dates('night')+line('<label>Servicio<select id="nightService"><option value="flex">FLEX</option><option value="ecommerce">Same Day</option><option value="ecommerce2448">24-48</option><option value="flex,ecommerce,ecommerce2448">Todos</option></select></label><label>Estado<select id="nightState"><option value="204">En la puerta</option><option value="70">En ruta</option><option value="204,70">Ambos</option></select></label>')+
  line(button('nightCounts','Ver contadores')+button('nightSearch','Buscar etiquetas','primary'))+'<div class="tiles" id="nightTotals"></div>'+
  line(button('n21','Exportar 21 · FLEX')+button('n23','Exportar 23 · FLEX')+button('nSD','Exportar Same Day'))+'<div id="nightFiles"></div>';
let counting=false,watch=false;
$('n21').disabled=true;
async function counts(){
  if(counting||document.hidden||current!=='nightStep'||busy.has('night'))return;
  if(!clover().password){$('clSetup').open=true;return toast('Ingresá el acceso de Clover BI.')}
  counting=true;
  const params=nightData();
  try{
    const d=await op({action:'counts',...params});
    if(current!=='nightStep'||JSON.stringify(params)!==JSON.stringify(nightData()))return;
    $('nightTotals').innerHTML='<button><b>'+Number(d.door)+'</b>En la puerta</button><button><b>'+Number(d.route)+'</b>En ruta</button>';
    $('n21').disabled=!(d.door===0&&params.service==='flex');watch=true;$('clSetup').open=false;
  }catch(e){watch=false;$('n21').disabled=true;toast(e.message)}
  finally{counting=false}
}
$('nightCounts').onclick=counts;
setInterval(()=>{if(watch)counts()},10000);
for(const id of ['nightService','nightFrom','nightTo','nightState','clEmail','clPassword'])$(id).onchange=()=>{
  root('night').replaceChildren();
  if(id!=='nightState'){$('nightTotals').replaceChildren();$('n21').disabled=true;if(watch)counts()}
};
function files(k,data){
  const host=k==='night'?$('nightFiles'):root(k);
  host.innerHTML=card('<p>'+h(data.info)+'</p><label>Mensaje del reporte<input value="'+h(data.caption)+'" id="'+k+'Caption"></label>'+line(button(k+'Share','Compartir imágenes','primary')+button(k+'CopyCaption','Copiar mensaje'))+
    data.files.map(f=>'<p><a class="link-btn" download="'+h(f.name)+'" href="data:'+(f.name.endsWith('.png')?'image/png':'application/octet-stream')+';base64,'+f.data+'">Descargar '+h(f.name)+'</a></p>').join(''));
  clip(k+'CopyCaption',()=>$(k+'Caption').value);
  $(k+'Share').onclick=async()=>{
    const imgs=data.files.filter(f=>f.name.endsWith('.png')).map(f=>new File([Uint8Array.from(atob(f.data),s=>s.charCodeAt(0))],f.name,{type:'image/png'}));
    if(!navigator.canShare?.({files:imgs}))return toast('Descargá las fotos y adjuntalas en WhatsApp.');
    try{await navigator.share({files:imgs,text:$(k+'Caption').value})}catch(e){if(e.name!=='AbortError')toast('Descargá las imágenes para compartirlas.')}
  }
}
for(const [id,hour,service] of [['n21',21,'flex'],['n23',23,'flex'],['nSD',23,'ecommerce']]){
  $(id).onclick=()=>run('night',async()=>{
    if(!clover().password){$('clSetup').open=true;throw Error('Ingresá el acceso de Clover BI.')}
    $('nightFiles').replaceChildren();
    files('night',await op({action:'exportNight',...nightData(),hour,service}))
  })
}
$('nightSearch').onclick=()=>run('night',async()=>{
  const data=await op({action:'night',...period('night'),service:$('nightService').value,states:$('nightState').value.split(',').map(Number)});
  const list=data.rows;
  root('night').innerHTML=card(line('<input type="search" id="nightQ" placeholder="Seller, guía, dirección…"><select id="qrType"><option value="">Todos los QR</option><option>Flex</option><option>Ecommerce</option><option>Sin verificar</option></select>')+
    line(button('qrView','Ver QR')+button('nightIds','Copiar guías'))+
    '<strong id="nightN"></strong><div id="nightGrid"></div>'+line(button('nightApply','Aplicar cambios visibles','primary'))+
    '<dialog id="qrDialog"><div id="qrContent"></div>'+line(button('qrPrev','←')+button('qrNext','→')+button('qrClose','Cerrar'))+'</dialog>');
  let shown=[],pos=0;
  const draw=()=>{
    shown=list.filter(r=>(!$('qrType').value||r.kind===$('qrType').value)&&matches($('nightQ').value.toLowerCase(),[r.guide,r.receipt,r.address,r.agent,r.seller,r.customer,r.state,r.kind]));
    $('nightN').textContent=shown.length+' de '+list.length+' guías';
    $('nightGrid').innerHTML=table(['Guía','QR','Nuevo estado','Seller','Estado','Remito','Dirección','Cliente'],shown.map((r,i)=>'<tr>'+cells([r.guide,r.kind])+'<td><select data-i="'+i+'" '+(r.editable?'':'disabled')+'><option value="">Sin cambio</option>'+Object.entries(data.targets).map(([v,n])=>'<option value="'+v+'" '+(+v===r.target?'selected':'')+'>'+h(n)+'</option>').join('')+'</select></td>'+cells([r.seller,r.state,r.receipt,r.address,r.customer])+'</tr>').join(''));
    $('nightGrid').querySelectorAll('select').forEach(el=>el.onchange=()=>shown[el.dataset.i].target=+el.value);
  };
  draw();$('nightQ').oninput=draw;$('qrType').onchange=draw;
  clip('nightIds',()=>shown.map(r=>r.guide).join('\n'));
  const display=delta=>{
    pos=(pos+delta+shown.length)%shown.length;
    const r=shown[pos];
    $('qrContent').innerHTML='<strong>'+h(r.guide)+' · '+(pos+1)+' / '+shown.length+'</strong>'+(r.image?'<img class="qr" src="data:image/png;base64,'+r.image+'" alt="QR">':'<p>'+h(r.detail||'Sin QR')+'</p>')
  };
  $('qrView').onclick=()=>{if(shown.length){pos=0;display(0);$('qrDialog').showModal()}};
  $('qrNext').onclick=()=>display(1);$('qrPrev').onclick=()=>display(-1);$('qrClose').onclick=()=>$('qrDialog').close();
  $('qrDialog').onkeydown=e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight')display(e.key==='ArrowLeft'?-1:1)};
  $('nightApply').onclick=()=>run('night',async()=>{
    const changes=Object.fromEntries(shown.filter(r=>r.editable&&r.target).map(r=>[r.guide,r.target]));
    const ids=Object.keys(changes);
    if(!ids.length)return toast('Elegí los estados.');
    if(!confirm('¿Aplicar estos cambios en Epresis?\n'+ids.map(id=>id+' · '+data.targets[changes[id]]).join('\n')))return;
    $('nightApply').disabled=true;
    const result=await op({action:'changeNight',changes});
    root('night').innerHTML=card(simpleTable(result.rows,[['input_value','Guía'],['change_status','Estado'],['change_message','Resultado']]))
  })
});

$('assistantPanel').innerHTML='<h2>Asistente IA</h2><details><summary>Acceso a Gemini y Groq</summary><p class="muted">Opcional para consultas operativas. Solo para esta sesión. Las consultas de IA usan el proveedor elegido y las fotos se comparten con Groq.</p>'+
 line('<label>Gemini<input type="password" autocomplete="off" id="geminiKey"></label><label>Groq<input type="password" autocomplete="off" id="groqKey"></label>')+'</details>'+
 '<div id="aiHistory" aria-live="polite"></div><label>Tu consulta<textarea rows="3" id="aiPrompt" placeholder="¿Qué guías FLEX están en ruta?"></textarea></label>'+
 line('<label>Adjuntar foto<input type="file" id="aiImage" accept="image/*"></label>'+button('aiVoice','Dictar')+button('aiAsk','Consultar','primary'))+'<div id="aiPlan"></div>';
function bubble(text,mine=false){const p=document.createElement('div');p.className='bubble'+(mine?' mine':'');p.textContent=text;$('aiHistory').append(p);p.scrollIntoView({block:'nearest'})}
$('aiVoice').onclick=()=>{
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Recognition)return toast('Usá el micrófono del teclado de tu celular.');
  const rec=new Recognition();rec.lang='es-AR';
  rec.onresult=e=>$('aiPrompt').value+=' '+e.results[0][0].transcript;
  rec.onerror=()=>toast('Revisá el permiso del micrófono o usá el dictado del teclado.');
  rec.start()
};
$('aiPrompt').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('aiAsk').click()}};
$('aiAsk').onclick=()=>ask(false);
function ask(confirmed){
 run('assistant',async()=>{
  const body={action:confirmed?'confirmAI':'assistant',prompt:$('aiPrompt').value.trim(),gemini:$('geminiKey').value.trim(),groq:$('groqKey').value.trim(),...clover()};
  if(!confirmed){
   const file=$('aiImage').files[0];
   if(file){
    if(!body.groq)throw Error('Para transcribir imágenes, configurá Groq.');
    const img=await createImageBitmap(file),scale=Math.min(1,1800/Math.max(img.width,img.height)),c=document.createElement('canvas');
    c.width=img.width*scale;c.height=img.height*scale;c.getContext('2d').drawImage(img,0,0,c.width,c.height);img.close();
    body.photo=c.toDataURL('image/jpeg',.9).split(',')[1];body.prompt||='Transcribí la foto';
   }
   if(!body.prompt)return;
   bubble(body.prompt,true);$('aiPrompt').value='';$('aiImage').value='';
  }
  $('aiPlan').replaceChildren();root('assistant').replaceChildren();
  const result=await op(body);
  if(result.proposal){
    $('aiPlan').innerHTML='<p class="summary">'+h(result.proposal)+'</p>'+line(button('aiCancel','Cancelar')+button('aiConfirm','Confirmar','primary'));
    $('aiCancel').onclick=()=>$('aiPlan').replaceChildren();$('aiConfirm').onclick=()=>ask(true);
    $('aiPlan').scrollIntoView({block:'nearest'})
  }
  if(result.text)bubble(result.text);
  if(result.messages)contacts('assistant',result.messages);
  if(result.files)files('assistant',result);
  if(result.open){
    const id={reportes:'reports',ruta_sd:'reports',denuncia:'denuncias',sitio:'denuncias',etiquetas:'etiquetas'}[result.open];
    if(id){step(id+'Step');if($(id+'Input'))$(id+'Input').value=result.ids.join('\n')}
    else bubble(result.open==='zona'?'Copiá el texto y elegí el grupo en WhatsApp.':'La carpeta de denuncias está en la PC de escritorio.')
  }
 })
}
const templatesKey='sp.driver.templates';
let templates=JSON.parse(localStorage.getItem(templatesKey)||'[]');
window.driverEnding=id=>templates.find(t=>t.id===id)?.text;
function setTemplates(id){
 const el=$('driverTemplate');el.querySelectorAll('[data-extra]').forEach(o=>o.remove());
 templates.forEach(t=>{const option=new Option(t.name,t.id);option.dataset.extra='1';el.append(option)});
 if(id)el.value=id;
 localStorage.setItem(templatesKey,JSON.stringify(templates));
 if(id)renderDriverRows()
}
setTemplates();
function saveTemplate(edit){
 const old=templates.find(t=>t.id===$('driverTemplate').value);
 if(edit&&!old)return toast('Elegí una plantilla propia.');
 const name=prompt('Nombre de la plantilla',edit?old.name:'')?.trim();
 if(!name)return;
 const text=prompt('Mensaje después de los datos del pedido',edit?old.text:'')?.trim();
 if(!text)return;
 const t={id:edit?old.id:crypto.randomUUID(),name,text};
 templates=templates.filter(x=>x.id!==t.id).concat(t);setTemplates(t.id)
}
$('newTemplate').onclick=()=>saveTemplate(false);
$('editTemplate').onclick=()=>saveTemplate(true);
$('deleteTemplate').onclick=()=>{
 const old=templates.find(t=>t.id===$('driverTemplate').value);
 if(!old)return toast('Elegí una plantilla propia.');
 if(confirm('¿Borrar '+old.name+'?')){templates=templates.filter(t=>t!==old);setTemplates('prioridad')}
};
window.showOperations=name=>{
 current=name;
 document.querySelectorAll('.ops input[type=date]').forEach(input=>{if(!input.value)input.value=today()});
 if(name==='arrivalStep')$('v1Target').innerHTML=$('stateSelect').innerHTML;
 if(name==='nightStep'&&$('nightTo').value===today())$('nightTo').value=next(today());
 for(const k of modules)if(name===k+'Step')$(k+'History').click();
};
window.resetOperations=()=>{
 version++;watch=false;current='';
 for(const id of ['geminiKey','groqKey','clPassword','clEmail','aiPrompt','aiImage','v1Ids','distQuery'])$(id).value='';
 for(const id of ['nightFiles','aiPlan','aiHistory','nightTotals'])$(id).replaceChildren();
 for(const k of [...modules,'night','assistant','distributor','arrival']){root(k).replaceChildren();status(k,'')}
};
$('logoutBtn').addEventListener('click',()=>send('ops',{tab,action:'reset'}).catch(()=>{}),true);
})();
// La selección se limita a la tabla visible y no interfiere con los campos editables.
(() => {
 const bar=document.createElement('div');
 bar.id='cellTools';
 bar.hidden=true;
 bar.innerHTML='<button class="primary">Copiar</button><button class="secondary">Todas</button><button class="secondary" aria-label="Cancelar selección">×</button>';
 document.body.append(bar);
 const [copy,all,close]=bar.children, selected=new Set();
 let anchor=null;
 function toggle(cell){
   if(selected.has(cell))selected.delete(cell);else selected.add(cell);
   cell.classList.toggle('cell-picked',selected.has(cell));
 }
 function clear(){
   for(const cell of selected)cell.classList.remove('cell-picked');
   selected.clear();anchor=null;bar.hidden=true;
 }
 function refresh(){
   if(!selected.size)return clear();
   bar.hidden=false;copy.textContent='Copiar ('+selected.size+')';
 }
 function usable(cell){return cell && !cell.querySelector('input,button,select,textarea') && cell.getClientRects().length}
 function pickAll(){
   if(!anchor)return;
   for(const cell of anchor.closest('table').querySelectorAll('tbody td')){
     if(usable(cell)&&!selected.has(cell))toggle(cell);
   }
   refresh();
 }
 function copyCells(){
   const grouped=new Map();
   for(const cell of anchor.closest('table').querySelectorAll('td.cell-picked')){
     const row=cell.parentElement;
     if(!grouped.has(row))grouped.set(row,[]);
     grouped.get(row).push(cell.innerText.trim());
   }
   copyText([...grouped.values()].map(row=>row.join('\t')).join('\n'));
 }
 copy.onclick=copyCells;all.onclick=pickAll;close.onclick=clear;
 document.addEventListener('click',e=>{
   if(bar.contains(e.target))return;
   const cell=e.target.closest('tbody td');
   if(!usable(cell)||e.target.closest('a')||!getSelection().isCollapsed)return clear();
   const table=cell.closest('table');
   const extend=e.ctrlKey||e.metaKey||e.pointerType==='touch';
   if(anchor?.closest('table')!==table)clear();
   if(e.shiftKey&&anchor){
      const start=anchor;
      if(!extend)clear();
      const row=start.parentElement.rowIndex,last=cell.parentElement.rowIndex;
      for(let i=Math.min(row,last);i<=Math.max(row,last);i++)
       for(let j=Math.min(start.cellIndex,cell.cellIndex);j<=Math.max(start.cellIndex,cell.cellIndex);j++){
         const next=table.rows[i].cells[j];
         if(usable(next)&&!selected.has(next))toggle(next);
       }
      anchor=start;
   }else{
      if(!extend)clear();
      toggle(cell);anchor=cell;
   }
   refresh();
 });
 document.addEventListener('mousedown',e=>{
   if(e.shiftKey&&anchor&&e.target.closest('tbody td'))e.preventDefault();
 });
 document.addEventListener('keydown',e=>{
   if(!anchor||e.target.closest('input,textarea,select,[contenteditable]'))return;
   if(e.key==='Escape'||!anchor.getClientRects().length)return clear();
   if(!(e.ctrlKey||e.metaKey)||!getSelection().isCollapsed)return;
   if(e.key.toLowerCase()==='a'){e.preventDefault();pickAll()}
   if(e.key.toLowerCase()==='c'){e.preventDefault();copyCells()}
 });
 new MutationObserver(()=>{if(anchor&&!anchor.isConnected)clear()}).observe(document.body,{childList:true,subtree:true});
})();
