const entry = document.createElement('button');
entry.id = 'feedbackEntry';
entry.type = 'button';
entry.title = '问题与建议';
entry.innerHTML = '? <span>问题与建议</span>';
const dialog = document.createElement('dialog');
dialog.id = 'feedbackDialog';
dialog.innerHTML = `<form><h2>问题与建议</h2><label>标题<input name="title" required maxlength="100"></label><label>问题描述 / 改进建议<textarea name="details" required maxlength="3000"></textarea></label><p role="status"></p><div><button type="submit">提交反馈</button> <button type="button" data-close>关闭</button></div></form><h3>我的反馈（最近100条）</h3><div id="feedbackHistory"></div>`;
document.body.append(entry, dialog);
const status = dialog.querySelector('[role=status]');
async function request(method, payload) {
  const response = await fetch('/api/feedback', { method, credentials:'same-origin', headers:{'Content-Type':'application/json'}, ...(payload ? {body:JSON.stringify(payload)} : {}) });
  const data = await response.json();
  if (!response.ok) throw new Error(response.status === 401 ? '请先登录后提交反馈' : (data.error || '提交失败，请重试'));
  return data;
}
async function history() {
  const data = await request('GET');
  const container = dialog.querySelector('#feedbackHistory');
  container.replaceChildren();
  for (const item of data.items) {
    const p = document.createElement('p');
    p.textContent = `#${item.id} ${item.title} · ${item.created_at} UTC\n${item.details}`;
    container.append(p);
  }
}
entry.onclick = async () => {
  status.textContent = '';
  dialog.querySelector('#feedbackHistory').replaceChildren();
  dialog.showModal();
  try { await history(); } catch(error) { status.textContent = error.message; }
};
dialog.querySelector('[data-close]').onclick = () => dialog.close();
dialog.querySelector('form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('[type=submit]');
  button.disabled = true;
  try {
    await request('POST', {title:form.elements.title.value, details:form.elements.details.value, page:location.pathname});
    form.reset();
    status.textContent = '反馈已保存，谢谢你的建议';
    await history();
  } catch(error) { status.textContent = error.message; }
  finally { button.disabled = false; }
};

const inbox = document.createElement('dialog');
inbox.id = 'feedbackInbox';
inbox.setAttribute('aria-label', '反馈管理');
inbox.innerHTML = `
  <header><h2>反馈管理</h2><button type="button" class="secondary" data-close>关闭</button></header>
  <form><input type="search" maxlength="100" placeholder="搜索提交人、标题或描述" aria-label="搜索全部团队反馈"><button>搜索</button></form>
  <section></section>
  <footer><span role="status"></span><button data-prev class="secondary">上一页</button><button data-next class="secondary">下一页</button></footer>`;
document.body.append(inbox);
const list = inbox.querySelector('section');
const message = inbox.querySelector('[role=status]');
const prev = inbox.querySelector('[data-prev]');
const next = inbox.querySelector('[data-next]');
let currentPage = 1, keyword = '', version = 0;

async function loadInbox(page) {
  const requestId = ++version;
  list.replaceChildren();
  prev.disabled = next.disabled = true;
  message.textContent = '加载中…';
  try {
    const response = await fetch('/api/admin/feedback?' + new URLSearchParams({page, q:keyword}), {cache:'no-store'});
    const data = await response.json();
    if (requestId !== version) return;
    if (!response.ok) throw new Error(data.error || '读取反馈失败');
    for (const item of data.items) {
      const card = document.createElement('article');
      const title = document.createElement('strong');
      const meta = document.createElement('small');
      const body = document.createElement('p');
      title.textContent = '#' + item.id + '  ' + item.title;
      meta.textContent = [item.display_name || '已删除账号', item.username, item.created_at + ' UTC', item.page].filter(Boolean).join(' · ');
      body.textContent = item.details;
      card.append(title, meta, body);
      list.append(card);
    }
    list.scrollTop = 0;
    currentPage = page;
    message.textContent = data.total ? '全部团队 · ' + data.total + ' 条 · 第 ' + page + ' 页' : (keyword ? '没有匹配的反馈' : '暂无反馈');
    prev.disabled = page === 1;
    next.disabled = page * 20 >= data.total;
  } catch (error) {
    if (requestId === version) message.textContent = error.message;
  }
}
document.querySelector('#feedbackManage').onclick = () => {
  keyword = '';
  inbox.querySelector('form').reset();
  inbox.showModal();
  loadInbox(1);
};
inbox.querySelector('form').onsubmit = event => {
  event.preventDefault();
  keyword = inbox.querySelector('input').value.trim();
  loadInbox(1);
};
prev.onclick = () => loadInbox(currentPage - 1);
next.onclick = () => loadInbox(currentPage + 1);
inbox.querySelector('[data-close]').onclick = () => inbox.close();
inbox.onclose = () => {
  version++;
  list.replaceChildren();
  message.textContent = '';
};
