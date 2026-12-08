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
