// No navega, no envía el formulario y no interactúa con verificaciones.
(() => {
  const norm = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/[^a-z0-9]+/gi,' ').trim().toLowerCase();
  const visible = el => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden' && !el.disabled;
  const labelsOf = el => [el.getAttribute('aria-label'),el.getAttribute('placeholder'),el.getAttribute('name'),el.getAttribute('formcontrolname'),...(el.labels ? [...el.labels].map(label=>label.textContent) : [])];

  function findField(spec) {
    const wanted = new Set(spec.labels.map(norm));
    const fields = [...document.querySelectorAll('input:not([type=hidden]):not([type=radio]):not([type=checkbox]),textarea,select')].filter(visible);
    const direct = fields.filter(field => labelsOf(field).some(label => wanted.has(norm(label))));
    if (direct.length === 1) return direct[0];
    if (direct.length > 1) return null;
    const matches = [];
    for (const wrapper of document.querySelectorAll(SMARTPOST_WRAPPERS)) {
      const names = [...wrapper.querySelectorAll('label,mat-label,.mat-label,.mat-mdc-floating-label')].map(el=>norm(el.textContent));
      if (!names.some(name=>wanted.has(name))) continue;
      const inputs = [...wrapper.querySelectorAll('input:not([type=hidden]):not([type=radio]),textarea,select')].filter(visible);
      if (inputs.length === 1 && !matches.includes(inputs[0])) matches.push(inputs[0]);
    }
    return matches.length === 1 ? matches[0] : null;
  }

  function setValue(field, value) {
    let text = String(value);
    if (field.type === 'date' && /^\d{2}\/\d{2}\/\d{4}$/.test(text)) text = text.split('/').reverse().join('-');
    const prototype = field.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : field.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
    setter.call(field,text);
    field.dispatchEvent(new Event('input',{bubbles:true}));
    field.dispatchEvent(new Event('change',{bubbles:true}));
    return field.value === text;
  }

  function fill(data) {
    let filled=0,kept=0;const needsReview=[], sections=new Set(),missing=[];
    for (const spec of SMARTPOST_FIELDS) {
      const value = spec.section === 'root' ? data[spec.key] : data[spec.section]?.[spec.key];
      if (value === undefined || value === null || String(value).trim() === '') continue;
      const field=findField(spec);
      if (!field) {missing.push(spec);continue;}
      sections.add(spec.section);
      if (String(field.value || '').trim()) {kept++;continue;}
      if (setValue(field,value)) {filled++;if(spec.manualSuggestion) needsReview.push(spec.labels[0]+' (elegí la sugerencia si aparece)');}
      else needsReview.push(spec.labels[0]);
    }
    // Solo tocar género si la etiqueta identifica una opción única y visible.
    const gender=norm(data.driver?.gender);
    if (SMARTPOST_GENDER_OPTIONS.map(norm).includes(gender)) {
      const options=[...document.querySelectorAll('label,mat-radio-button,[role=radio]')].filter(el=>visible(el)&&norm(el.textContent)===gender);
      const leaves=options.filter(el=>!options.some(other=>other!==el && el.contains(other)));
      if (leaves.length===1) {
        const input=leaves[0].querySelector('input[type=radio]') || (leaves[0].htmlFor ? document.getElementById(leaves[0].htmlFor) : null);
        const group=input?.name ? [...document.querySelectorAll('input[type=radio]')].filter(r=>r.name===input.name) : [];
        if (!group.some(r=>r.checked) && leaves[0].getAttribute('aria-checked')!=='true') {leaves[0].click();filled++;}
      }
    }
    // Las demás opciones se revisan manualmente para evitar seleccionar otro grupo.
    const radioVisible=[...document.querySelectorAll('input[type=radio],[role=radio]')].some(visible);
    if (radioVisible) needsReview.push('seleccioná y revisá las opciones de género o violencia');
    for (const spec of missing) if (sections.has(spec.section)) needsReview.push(spec.labels[0]+' (no encontrado)');
    const message = filled || kept ? `Completé ${filled} campo(s); conservé ${kept} con datos existentes.` : 'No encontré campos para completar en esta pantalla. Aceptá los términos, resolvé el CAPTCHA o avanzá al formulario.';
    return {message: message + (needsReview.length ? '\nRevisá: '+needsReview.join('; ')+'.' : '') + '\nAvanzá manualmente y repetí en la siguiente pantalla.'};
  }
  chrome.runtime.onMessage.addListener((message,sender,respond) => {
    if (message?.type !== 'smartpost-fill') return;
    try {respond(fill(message.data));} catch (_) {respond({message:'No pude completar esta pantalla. Revisá los datos y completá los campos manualmente.'});}
  });
})();
