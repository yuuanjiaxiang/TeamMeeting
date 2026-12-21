// Allow a single decision at a time. A popconfirm inside a native dialog
// belongs to that dialog so the browser keeps it interactive in the top layer.
let dismissDecision;
let hideTip;

function make(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  if (tag === "button") node.type = "button";
  return node;
}

function anchorPanel(panel, trigger) {
  const box = trigger.getBoundingClientRect();
  const gap = 8;
  const width = document.documentElement.clientWidth;
  const height = document.documentElement.clientHeight;
  const left = box.left + (box.width - panel.offsetWidth) / 2;
  const below = box.bottom + gap;
  const top = below + panel.offsetHeight <= height - gap ? below : box.top - panel.offsetHeight - gap;
  panel.style.left = Math.max(gap, Math.min(left, width - panel.offsetWidth - gap)) + "px";
  panel.style.top = Math.max(gap, Math.min(top, height - panel.offsetHeight - gap)) + "px";
}

function floatingPanel(panel, trigger, dismiss, signal) {
  const parent = trigger.closest("dialog[open]") || document.body;
  parent.append(panel);
  if (panel.showPopover) {
    panel.popover = "manual";
    panel.showPopover();
  }
  const reposition = () => {
    const rect = trigger.getBoundingClientRect();
    if (!trigger.getClientRects().length || rect.bottom < 0 || rect.top > innerHeight) return dismiss();
    anchorPanel(panel, trigger);
  };
  window.addEventListener("resize", reposition, { signal });
  document.addEventListener("scroll", reposition, { capture: true, signal });
  if (parent !== document.body) parent.addEventListener("close", dismiss, { signal });
  reposition();
}

export function clearFormError(scope) {
  scope?.querySelector(":scope > .ui-alert")?.remove();
}

export function showFormError(scope, error) {
  const message = error?.message || String(error);
  clearFormError(scope);
  const alert = make("div", "ui-alert");
  alert.setAttribute("role", "alert");
  const close = make("button", "ui-dismiss", "×");
  close.setAttribute("aria-label", "关闭提示");
  close.onclick = () => alert.remove();
  alert.append(make("span", "", message), close);
  scope.prepend(alert);
  alert.scrollIntoView({ block: "nearest" });
}

export function cancelDecision() {
  dismissDecision?.();
  hideTip?.();
}

export function confirmAction(trigger, { title, detail, action, modal = false, danger = true }) {
  cancelDecision();
  if (!trigger?.getClientRects().length) return Promise.resolve(false);
  // Keep the parent editor available when the action is local to that editor.
  const blocking = modal && !trigger.closest('dialog[open], [aria-modal="true"]');
  const panel = make(blocking ? "dialog" : "div", "ui-decision " + (blocking ? "ui-modal" : "ui-popconfirm"));
  const heading = make("h2", "ui-heading", title);
  heading.id = "decisionTitle";
  const description = make("p", "ui-description", detail);
  description.id = "decisionDetail";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-labelledby", heading.id);
  panel.setAttribute("aria-describedby", description.id);
  const actions = make("div", "ui-actions");
  actions.id = "decisionActions";
  const cancel = make("button", "secondary", "取消");
  const accept = make("button", danger ? "danger" : "primary", action);
  actions.append(cancel, accept);
  panel.append(heading, description, actions);

  return new Promise((resolve) => {
    const controller = new AbortController();
    const { signal } = controller;
    function finish(accepted, restoreFocus = true) {
      if (signal.aborted) return;
      const valid = trigger.getClientRects().length > 0 && !trigger.disabled;
      controller.abort();
      dismissDecision = null;
      if (blocking) panel.close();
      panel.remove();
      if (restoreFocus && valid) trigger.focus({ preventScroll: true });
      resolve(accepted && valid);
    }
    dismissDecision = () => finish(false);
    cancel.onclick = dismissDecision;
    accept.onclick = () => finish(true);
    panel.addEventListener("click", event => event.stopPropagation());
    panel.addEventListener("cancel", dismissDecision);
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopImmediatePropagation();
      finish(false);
    }, { capture: true, signal });
    if (blocking) {
      document.body.append(panel);
      panel.showModal();
    } else {
      const outside = event => {
        if (!panel.contains(event.target)) finish(false, false);
      };
      document.addEventListener("pointerdown", outside, { capture: true, signal });
      document.addEventListener("focusin", outside, { capture: true, signal });
      floatingPanel(panel, trigger, dismissDecision, signal);
    }
    cancel.focus({ preventScroll: true });
  });
}

export function editEvidence(trigger, save) {
  cancelDecision();
  const dialog = make("dialog", "ui-modal");
  dialog.setAttribute("aria-labelledby", "evidenceTitle");
  const heading = make("h2", "ui-heading", "编辑感谢记录");
  heading.id = "evidenceTitle";
  const form = make("form", "ui-edit");
  const field = make("label", "", "感谢事实依据");
  const input = make("textarea", "");
  input.rows = 5;
  input.required = true;
  input.value = trigger.dataset.evidence || "";
  field.append(input);
  const actions = make("div", "ui-actions");
  const cancel = make("button", "secondary", "取消");
  const submit = make("button", "primary", "保存修改");
  submit.type = "submit";
  actions.append(cancel, submit);
  form.append(field, actions);
  dialog.append(heading, form);
  document.body.append(dialog);
  cancel.onclick = () => dialog.close();
  dialog.onclose = () => dialog.remove();
  dialog.oncancel = event => { if (submit.disabled) event.preventDefault(); };
  dialog.onkeydown = event => { if (event.key === "Escape") event.stopPropagation(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    if (!input.value.trim()) {
      showFormError(form, "请填写具体的感谢事由。");
      input.focus();
      return;
    }
    submit.disabled = cancel.disabled = input.readOnly = true;
    try {
      await save(input.value.trim());
      dialog.close();
    } catch (error) {
      showFormError(form, error);
    } finally {
      submit.disabled = cancel.disabled = input.readOnly = false;
    }
  };
  dialog.showModal();
  input.focus();
}

export function bindInteractions() {
  for (const type of ["submit", "reset"]) {
    document.addEventListener(type, event => clearFormError(event.target), true);
  }
  function showTip(event) {
    const trigger = event.target.closest?.("[data-tip]");
    if (!trigger || trigger.contains(event.relatedTarget) || trigger.disabled || dismissDecision) return;
    hideTip?.();
    const controller = new AbortController();
    const { signal } = controller;
    const tip = make("div", "ui-tooltip", trigger.dataset.tip);
    tip.id = "controlTip";
    tip.setAttribute("role", "tooltip");
    const previous = trigger.getAttribute("aria-describedby");
    const timer = setTimeout(() => {
      if (!trigger.isConnected) return hideTip();
      trigger.setAttribute("aria-describedby", [previous, tip.id].filter(Boolean).join(" "));
      floatingPanel(tip, trigger, hideTip, signal);
    }, 320);
    hideTip = () => {
      clearTimeout(timer);
      controller.abort();
      tip.remove();
      if (previous) trigger.setAttribute("aria-describedby", previous);
      else trigger.removeAttribute("aria-describedby");
      hideTip = null;
    };
    for (const type of ["pointerleave", "focusout", "dragstart"]) {
      trigger.addEventListener(type, hideTip, { signal });
    }
    document.addEventListener("pointerdown", hideTip, { capture: true, signal });
    document.addEventListener("click", hideTip, { capture: true, signal });
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.stopImmediatePropagation();
      event.preventDefault();
      hideTip();
    }, { capture: true, signal });
  }
  document.addEventListener("pointerover", showTip);
  document.addEventListener("focusin", showTip);
}
