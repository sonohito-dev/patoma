'use strict';
const $ = id => document.getElementById(id);
const state = {name: '', messages: [], items: [], users: [], proposals: [], user_id:null};
let polling = false;
let view = 'chat', editing = null, serial = 0, timer, pendingMessage;
const localDate = () => new Intl.DateTimeFormat('sv-SE').format(new Date());
$('month').value = localDate().slice(0, 7);
function node(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
async function request(path, data) {
  const options = data ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)} : {};
  const response = await fetch('/api/' + path, options);
  const payload = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== 'login') signedOut();
    throw Error(payload.error || '操作を完了できませんでした。');
  }
  return payload;
}
function signedOut() {
  ++serial;
  clearInterval(timer);
  editing = null; state.proposals = []; state.users = []; state.user_id = null; $('candidates').replaceChildren();
  state.name = ''; state.items = []; state.messages = [];
  $('messages').replaceChildren(); $('events').replaceChildren(); $('taskList').replaceChildren();
  $('editor').close(); $('body').value = ''; pendingMessage = null;
  $('login').hidden = false; $('home').hidden = true; $('logout').hidden = true;
}
function showView(next) {
  view = next;
  for (const section of ['chat','calendar','tasks']) $(section).hidden = section !== view;
  for (const button of document.querySelectorAll('nav button')) {
    if (button.dataset.view === view) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  }
  render();
}
function render() {
  if (view === 'chat') {
    renderCandidates();
    const list = $('messages');
    const follow = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    list.replaceChildren(...state.messages.map(m => {
      const article = node('article','',m.name === state.name ? 'bubble mine' : 'bubble');
      const when = new Date(m.created * 1000).toLocaleString('ja-JP',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
      article.append(node('small',m.name + ' · ' + when),node('p',m.body));
      return article;
    }));
    if (!list.children.length) list.append(node('p','まだメッセージはありません。','empty'));
    if (follow) list.scrollTop = list.scrollHeight;
    return;
  }
  const events = view === 'calendar', list = events ? $('events') : $('taskList');
  const rows = state.items.filter(i => events ? i.kind === 'event' && i.day.startsWith($('month').value) : i.kind === 'task');
  if (!events) rows.sort((a,b) => a.done-b.done);
  list.replaceChildren();
  for (const item of rows) {
    const row = node('article','','row'), details = node('div','');
    details.append(node('small',[item.day || '期限なし', item.clock, ownerName(item.owner), item.done ? '完了' : ''].filter(Boolean).join(' · ')),node('p',item.title));
    if (item.note) details.append(node('small',item.note));
    const edit = node('button','編集');
    edit.onclick = () => openItem(item);
    row.append(details,edit);
    if (!events) {
      const toggle = node('button', item.done ? '戻す' : '完了');
      toggle.onclick = () => run(toggle, async () => {
        await request('items',{...item,done:!item.done});
        await refresh();
      });
      row.append(toggle);
    }
    list.append(row);
  }
  if (!rows.length) list.append(node('p',events ? 'この月の予定はありません。' : 'タスクはありません。','empty'));
}
async function refresh(force=false) {
  const sequence = ++serial;
  const data = await request('state');
  if (sequence !== serial) return;
  const changed = JSON.stringify(data) !== JSON.stringify(state);
  Object.assign(state,data);
  $('home').hidden = false; $('logout').hidden = false; $('login').hidden = true;
  if (changed || force) showView(view);
  if ($('status').textContent === '同期を再試行します。') $('status').textContent = '';
}
async function run(button, action, output=$('status')) {
  button.disabled = true; output.textContent = '';
  try { await action(); } catch (err) { output.textContent = err.message; }
  finally { button.disabled = false; }
}
function poll() {
  clearInterval(timer);
  timer = setInterval(() => {
    if (document.hidden || polling) return;
    polling = true;
    refresh().catch(() => {
      if (state.name) $('status').textContent = '同期を再試行します。';
    }).finally(() => { polling = false; });
  }, 3000);
}
$('signin').onsubmit = e => {
  e.preventDefault();
  run(e.submitter, async () => {
    await request('login',Object.fromEntries(new FormData(e.target)));
    $('signin').reset(); await refresh(true); poll();
  });
};
$('logout').onclick = e => run(e.currentTarget,async () => { await request('logout',{}); signedOut(); });
$('composer').onsubmit = e => {
  e.preventDefault();
  const body = $('body').value.trim();
  if (!body) return;
  if (pendingMessage?.body !== body) pendingMessage = {id:crypto.randomUUID(),body};
  run(e.submitter, async () => {
    await request('messages',pendingMessage);
    if ($('body').value.trim() === body) $('body').value = '';
    pendingMessage = null; await refresh(); $('messages').scrollTop = $('messages').scrollHeight;
  });
};
function ownerName(id) {
  return state.users.find(person => person.id === id)?.name || '';
}
async function reviewAction(item, action, draft) {
  await request('proposals',{id:item.id,version:item.version,action,draft});
}
function renderCandidates() {
  const box = $('candidates');
  box.replaceChildren();
  $('review').hidden = !state.proposals.length;
  for (const item of state.proposals) {
    const card = node('article','');
    card.append(node('small',(item.kind === 'task' ? 'タスク' : '予定') + (item.updating ? 'の変更' : 'の候補')),
                node('p',item.title),node('small',[item.day,item.clock,ownerName(item.owner)].filter(Boolean).join(' · ')));
    if (item.note) card.append(node('p',item.note));
    for (const proof of item.evidence) {
      card.append(node('p',ownerName(proof.user_id) + '「' + proof.quote + '」'));
    }
    const edit = node('button','修正');
    edit.onclick = () => openItem({...item,proposal:true});
    card.append(edit);
    for (const [action,label] of [['reject','却下'],['approve','承認']]) {
      const button = node('button',label);
      if (action === 'approve' && item.owner && item.owner !== state.user_id) {
        button.disabled = true;
        button.textContent = ownerName(item.owner) + 'の承認待ち';
      }
      button.onclick = () => run(button,async () => {
        await reviewAction(item,action); await refresh(true);
      });
      card.append(button);
    }
    box.append(card);
  }
}
function openItem(item) {
  editing = {...item};
  const form = $('itemForm');
  for (const key of ['title','day','clock','note']) form.elements[key].value = item[key] || '';
  $('assigneeLabel').hidden = !(item.proposal && item.kind === 'task');
  form.elements.owner.replaceChildren(new Option('未指定',''), ...state.users.map(u => new Option(u.name,String(u.id))));
  form.elements.owner.value = item.owner ? String(item.owner) : '';
  form.elements.day.required = item.kind === 'event';
  $('dayLabel').firstElementChild.textContent = item.kind === 'event' ? '日付' : '期限（任意）';
  $('editTitle').textContent = (item.kind === 'event' ? '予定' : 'タスク') + (item.version ? 'を編集' : 'を追加');
  $('editError').textContent = ''; $('editor').showModal();
}
$('itemForm').onsubmit = e => {
  e.preventDefault();
  const item = {...editing,...Object.fromEntries(new FormData(e.target)),done:Boolean(editing.done)};
  run(e.submitter,async () => {
    if (editing.proposal) {
      await reviewAction(editing,'edit',{...item,owner:item.owner ? Number(item.owner) : null});
    } else {
      delete item.owner;
      await request('items',item);
    }
    if (item.kind === 'event') $('month').value = item.day.slice(0,7);
    $('editor').close(); await refresh(true);
  },$('editError'));
};
$('cancel').onclick = () => $('editor').close();
$('newEvent').onclick = () => openItem({id:crypto.randomUUID(),kind:'event',version:0,day:$('month').value === localDate().slice(0,7) ? localDate() : $('month').value+'-01'});
$('newTask').onclick = () => openItem({id:crypto.randomUUID(),kind:'task',version:0});
$('month').onchange = render;
for (const button of document.querySelectorAll('nav button')) button.onclick = () => showView(button.dataset.view);
refresh(true).then(poll).catch(err => { if (!$('login').hidden || !err.message.includes('ログイン')) $('status').textContent = err.message; });
