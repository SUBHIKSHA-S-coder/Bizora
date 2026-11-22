// BIZORA AI Assistant chat. Answers arrive as structured JSON and are built with textContent only (no HTML injection).
document.addEventListener('DOMContentLoaded', () => {
  const data = JSON.parse(document.getElementById('chat-data').textContent);
  const chat = document.getElementById('chat'), form = document.getElementById('ask'), input = document.getElementById('q');
  const send = document.getElementById('send'), welcome = document.getElementById('welcome');
  const csrf = document.querySelector('meta[name=csrf-token]').content;
  let conversationId = data.conversation_id;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  // **bold** and *italic* inside plain text
  const rich = (parent, text) => {
    String(text).split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g).forEach(part => {
      if (!part) return;
      if (part.startsWith('**')) parent.appendChild(el('b', null, part.slice(2, -2)));
      else if (part.startsWith('*') && part.length > 2) parent.appendChild(el('i', null, part.slice(1, -1)));
      else parent.appendChild(document.createTextNode(part));
    });
    return parent;
  };
  const num = (v, col) => {
    if (typeof v !== 'number') return v === null || v === undefined ? '-' : String(v);
    const money = /₹|rate|value|amount|sales|outstanding|overdue|balance|paid|total|margin/i.test(col) && !/%|pkts|packets/i.test(col);
    return v.toLocaleString('en-IN', { maximumFractionDigits: money || !Number.isInteger(v) ? 2 : 0, minimumFractionDigits: money && !Number.isInteger(v) ? 2 : 0 });
  };

  function bubbleUser(q) {
    const row = el('div', 'msg me'); row.appendChild(el('div', 'bubble', q)); chat.appendChild(row);
  }

  function bubbleBot(resp, outcome) {
    const row = el('div', 'msg bot ' + (outcome || ''));
    const card = el('div', 'bubble');
    const section = (cls, label, icon) => { const h = el('div', 'sec-label ' + cls); h.appendChild(el('i', 'bi bi-' + icon)); h.appendChild(document.createTextNode(' ' + label)); return h; };
    const isData = resp.kind === 'data';
    if (isData) card.appendChild(section('fact', 'Verified facts · from the BIZORA database', 'database-check'));
    let list = null;
    (resp.text || []).forEach(t => {
      if (!t) return;
      if (t.startsWith('- ')) { if (!list) { list = el('ul', 'ans-list'); card.appendChild(list); } list.appendChild(rich(el('li'), t.slice(2))); }
      else { list = null; card.appendChild(rich(el('p'), t)); }
    });
    if (resp.chart && window.BizChart) { const host = el('div', 'ans-chart'); card.appendChild(host); requestAnimationFrame(() => window.BizChart.render(host, resp.chart)); }
    if (resp.predictions && resp.predictions.length) {
      const box = el('div', 'ans-pred'); box.appendChild(section('pred', 'Prediction · tested before it is shown', 'graph-up-arrow'));
      const ul = el('ul'); resp.predictions.forEach(p => ul.appendChild(rich(el('li'), p))); box.appendChild(ul);
      if (resp.meta && resp.meta.basis) box.appendChild(el('div', 'basis', resp.meta.basis));
      card.appendChild(box);
    }
    if (resp.table && resp.table.rows && resp.table.rows.length) {
      const wrap = el('div', 'ans-table'), tbl = el('table', 'tbl'), thead = el('thead'), tr = el('tr');
      const numeric = resp.table.cols.map((c, i) => resp.table.rows.some(r => typeof r[i] === 'number'));
      resp.table.cols.forEach((c, i) => tr.appendChild(el('th', numeric[i] ? 'num' : null, c)));
      thead.appendChild(tr); tbl.appendChild(thead);
      const tb = el('tbody');
      resp.table.rows.forEach(r => { const row = el('tr'); r.forEach((v, i) => row.appendChild(el('td', numeric[i] ? 'num' : null, num(v, resp.table.cols[i])))); tb.appendChild(row); });
      tbl.appendChild(tb); wrap.appendChild(tbl); card.appendChild(wrap);
    }
    if (resp.recommendations && resp.recommendations.length) {
      const box = el('div', 'ans-recs'); box.appendChild(section('rec', 'Recommendations · suggested actions, your decision', 'lightbulb'));
      const ul = el('ul'); resp.recommendations.forEach(r => ul.appendChild(rich(el('li'), r))); box.appendChild(ul); card.appendChild(box);
    }
    if (resp.ai_summary && resp.ai_summary.text) {
      const box = el('div', 'ans-ai'); box.appendChild(section('ai', 'AI-written summary · ' + resp.ai_summary.model + ' · numbers checked against the facts', 'stars'));
      box.appendChild(el('p', null, resp.ai_summary.text)); card.appendChild(box);
    }
    if (resp.links && resp.links.length) {
      const lk = el('div', 'ans-links'); resp.links.forEach(([label, url]) => { const a = el('a', 'btn btn-sm btn-outline-primary', label + ' →'); a.href = url; lk.appendChild(a); });
      card.appendChild(lk);
    }
    if (resp.meta) {
      const m = resp.meta, d = el('details', 'ans-meta'), s = el('summary', null, 'How I answered');
      d.appendChild(s);
      const parts = [];
      if (m.interpreted) parts.push(`Read your ${m.language === 'tamil' ? 'Tamil' : 'Tanglish'} question as: "${m.interpreted}"`);
      parts.push(`Understood as: ${m.intent_title} (${Math.round((m.confidence || 0) * 100)}% confident)`);
      if (m.followup) parts.push(`Follow-up: ${m.followup} from your previous question`);
      if (m.period) parts.push(`Period: ${m.period}`);
      parts.push(`Scope: ${m.scope}`);
      if (m.tables && m.tables.length) parts.push(`Data: ${m.tables.join(', ')} · ${m.rows} rows read (read-only)`);
      parts.push(`As of ${m.as_of} · ${m.elapsed_ms} ms`);
      parts.forEach(p => d.appendChild(el('div', null, p)));
      card.appendChild(d);
    }
    row.appendChild(card);
    if (resp.suggest && resp.suggest.length) {
      const chips = el('div', 'chips');
      resp.suggest.forEach(q => { const b = el('button', 'chip', q); b.type = 'button'; b.dataset.q = q; chips.appendChild(b); });
      row.appendChild(chips);
    }
    chat.appendChild(row);
  }

  const scroll = () => { chat.scrollTop = chat.scrollHeight; };
  (data.messages || []).forEach(m => { bubbleUser(m.question); bubbleBot(m.response, m.outcome); });
  scroll();

  async function ask(q) {
    q = (q || '').trim(); if (!q) return;
    if (welcome) welcome.hidden = true;
    bubbleUser(q); input.value = ''; send.disabled = true;
    const typing = el('div', 'msg bot typing'); typing.appendChild(el('div', 'bubble', 'Looking at the data…')); chat.appendChild(typing); scroll();
    try {
      const r = await fetch(data.ask_url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ question: q, conversation_id: conversationId }), credentials: 'same-origin' });
      typing.remove();
      if (r.status === 401) { window.location = '/login'; return; }
      const j = await r.json();
      if (!r.ok) { bubbleBot({ text: [j.error || 'Something went wrong.'] }, 'error'); }
      else {
        if (!conversationId) {
          conversationId = j.conversation_id; history.replaceState(null, '', '?c=' + conversationId);
          const list = document.querySelector('.conv-list');
          if (list) {
            list.querySelectorAll('li').forEach(li => { if (!li.querySelector('a')) li.remove(); li.classList.remove('active'); });
            const li = el('li', 'active'), a = el('a'); a.href = '?c=' + conversationId;
            a.appendChild(el('span', 't', q.slice(0, 60))); a.appendChild(el('span', 'muted', 'just now'));
            li.appendChild(a); list.prepend(li);
          }
        }
        bubbleBot(j.response, j.outcome);
      }
    } catch (e) { typing.remove(); bubbleBot({ text: ['Could not reach the server. Check that BIZORA is running.'] }, 'error'); }
    send.disabled = false; input.focus(); scroll();
  }

  form.addEventListener('submit', e => { e.preventDefault(); ask(input.value); });

  // Optional voice input (browser speech recognition - Chrome / Edge). Hidden when the browser has none.
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition, mic = document.getElementById('mic'), langSel = document.getElementById('voice-lang');
  if (Rec && mic) {
    mic.hidden = false; if (langSel) langSel.hidden = false;
    let rec = null;
    mic.addEventListener('click', () => {
      if (rec) { rec.stop(); return; }
      rec = new Rec(); rec.lang = langSel ? langSel.value : 'en-IN'; rec.interimResults = true; rec.maxAlternatives = 1;
      mic.classList.add('listening'); input.placeholder = 'Listening…';
      rec.onresult = ev => { input.value = Array.from(ev.results).map(r => r[0].transcript).join(' '); if (ev.results[ev.results.length - 1].isFinal) { rec.stop(); ask(input.value); } };
      rec.onerror = ev => { bubbleBot({ text: [ev.error === 'not-allowed' ? 'Microphone access was blocked. Allow it in the browser to use voice.' : 'Voice input stopped: ' + ev.error + '. You can type the question instead.'] }, 'unknown'); };
      rec.onend = () => { mic.classList.remove('listening'); input.placeholder = 'Ask BIZORA… e.g. Who are my top 5 customers?'; rec = null; };
      rec.start();
    });
  }
  document.addEventListener('click', e => { const c = e.target.closest('.chip[data-q]'); if (c) ask(c.dataset.q); });
  input.focus();
});
