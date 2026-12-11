const DIMENSIONS = {
  completeness: ["完整性", 20], logic: ["逻辑性", 25], quantification: ["量化度", 20],
  action: ["行动性", 20], iteration: ["迭代性", 15],
};
const MAP_ICONS = { business: "◎", organization: "⌘", talent: "◈", climate: "☼" };
const TABS = {
  home: "团队总览", people: "员工档案", actions: "举措台账", diagnosis: "12 问诊断",
  checklist: "10 动作", score: "质量评分卡", reviews: "季度复盘", compare: "团队对比",
  method: "方法与公约",
};

export function createTeamMaps({ root, api, canOperate, context, selectTeam, openMembers, openWorkbench, toast, escapeHtml: esc }) {
  const outlet = root.querySelector("[data-tm-content]");
  const modal = root.querySelector("dialog");
  const dialogBody = modal.querySelector("[data-tm-dialog-body]");
  let model, currentContext = "", tab = "home", comparisons, ticket = 0, saving = false;
  let filterMap = "", filterStatus = "", dirty = false;

  const allowed = action => canOperate("team-maps", action);
  const data = key => model.documents[key] || {};
  const compact = value => esc(value || "未填写");
  const selectOptions = (values, value, blank = "") => (blank ? `<option value="">${esc(blank)}</option>` : "") +
    Object.entries(values).map(([key, label]) => `<option value="${esc(key)}"${String(value ?? "") === key ? " selected" : ""}>${esc(label)}</option>`).join("");
  const field = (key, label, value = "", options = {}) => {
    const { type = "text", list, blank, required = false, locked = false, maxlength = 240 } = options;
    const props = `name="${esc(key)}"${required ? " required" : ""}${locked ? " disabled" : ""}`;
    let control;
    if (list) control = `<select ${props}>${selectOptions(list, value, blank)}</select>`;
    else if (type === "textarea") control = `<textarea ${props} maxlength="${maxlength}">${esc(value ?? "")}</textarea>`;
    else control = `<input ${props} type="${type}" value="${esc(value ?? "")}" maxlength="${maxlength}">`;
    return `<label class="tm-field"><span>${esc(label)}</span>${control}</label>`;
  };
  const members = prior => ({
    ...Object.fromEntries(model.members.map(person => [person.id, person.name])),
    ...(prior && !model.members.some(p => p.id === Number(prior)) ? { [prior]: "原成员 · 已不在当前团队" } : {}),
  });
  const numbered = (rows, prefix) => Object.fromEntries((rows || []).flatMap((row, i) =>
    row.name ? [[prefix + (i + 1), `${prefix}${i + 1} · ${row.name}`]] : []));
  const challenges = () => numbered(data("business").challenges, "T");
  const capabilities = () => numbered(data("organization").capabilities, "K");
  const relationOptions = () => ({
    ...challenges(), ...capabilities(),
    ...Object.fromEntries(model.schema.climate.map((label, i) => [`C${i + 1}`, `氛围 · ${label}`])),
    ...Object.fromEntries(model.members.map(p => [`M${p.id}`, `成员风险 · ${p.name}`])),
  });
  const historyOption = (list, key) => key && !Object.hasOwn(list, key) ? { ...list, [key]: `${key} · 原关联` } : list;
  const nameOf = id => model.members.find(p => p.id === id)?.name || "";
  const saveBar = (text, extra = "") => `<div class="tm-save"><span>${esc(extra)}</span><button type="submit">${esc(text)}</button></div>`;
  const jump = (page, label, className = "secondary") => `<button type="button" class="${className}" data-tm-tab="${page}">${esc(label)}</button>`;
  const empty = text => `<p class="tm-empty">${esc(text)}</p>`;
  const bar = (value, label) => `<progress max="100" value="${value}" aria-label="${esc(label)}" class="${value === 100 ? "tm-finished" : ""}"></progress>`;
  const saveMeta = key => model.updated[key] ? `最近保存 · ${model.updated[key].by || "成员"} · ${model.updated[key].at.replace("T", " ")}` : "尚未保存";

  function overview() {
    const { summary, schema, team } = model;
    const { counts } = summary;
    const cards = [["有效目标", counts.goals, " / 3"], ["业务挑战", counts.challenges, " / 3"],
      ["在册人员", counts.members, " 人"], ["氛围红项", counts.climate_red, " 项"]];
    const actionsFor = link => model.initiatives.filter(action => action.link_key === link);
    const actionLines = key => {
      const actions = actionsFor(key);
      return actions.length ? actions.map(a => `<span class="tm-link-item">${esc(a.content)}<small>${esc(nameOf(a.member_id) || a.owner_name || "待指定责任人")} · ${esc(a.due_date || "待定截止")} · ${esc(schema.statuses[a.status])}</small></span>`).join("") : "<span>待关联举措</span>";
    };
    const challengeRows = Object.entries(challenges()).map(([key, label]) =>
      `<div class="tm-match"><strong>${esc(label)}</strong><div>${actionLines(key)}</div></div>`).join("");
    const abilityRows = (data("organization").capabilities || []).map((row, i) => row.name
      ? `<div class="tm-match"><div><strong>${esc(row.name)}</strong><small>${esc(challenges()[row.challenge] || "待关联挑战")}</small></div><div>${actionLines(`K${i + 1}`)}</div></div>` : "").join("");
    return `<div class="tm-hero">
      <div><span class="tm-team-name">${esc(team.name)} · ${esc(summary.quarter)}</span><h2>${esc(data("business").vision?.statement || "团队愿景待填写")}</h2>
      <p>${esc(data("business").mission?.audience || "从业务方向出发，把组织能力、人才培养和团队氛围落到行动。")}</p></div>
      <button type="button" class="tm-score" data-tm-tab="score"><span>质量评分 ↗</span><strong>${summary.score}<small> / 100</small></strong><span>${esc(summary.level)}</span></button>
    </div>
    <div class="tm-stats">${cards.map(([label, n, unit]) => `<div><span>${label}</span><strong>${n}<small>${unit}</small></strong></div>`).join("")}</div>
    <div class="tm-heading"><h2>四张地图</h2>${jump("method", "方法与公约")}</div>
    <div class="tm-maps">${Object.entries(schema.maps).map(([key, [label, metaphor, tagline]]) => {
      const progress = summary.progress[key];
      return `<button type="button" class="tm-map tm-${key}" data-tm-tab="${key}"><span class="tm-map-icon" aria-hidden="true">${MAP_ICONS[key]}</span><span class="tm-map-main"><span class="tm-map-name">${label}<small>${metaphor}</small></span><span class="tm-tagline">${tagline}</span>${bar(progress, `${label}完成度`)}</span><span class="tm-map-progress">${progress}% <span aria-hidden="true">↗</span></span></button>`;
    }).join("")}</div>
    <div class="tm-pairs">
      <section class="tm-panel"><h2>业务挑战 → 走向行动</h2>${challengeRows || empty("业务地图中的挑战将在这里与对应举措并排显示。")}</section>
      <section class="tm-panel"><h2>安身立命之本</h2>${abilityRows || empty("组织地图中的关键能力将在这里显示承接挑战和对应举措。")}</section>
    </div>
    <section class="tm-panel"><div class="tm-heading"><h2>诊断与推进</h2><span class="tm-risk">风险举措 ${counts.risk} · 高风险关键人 ${counts.high_risk}</span></div>
      <div class="tm-worklinks">${jump("diagnosis", `12 问诊断 · ${counts.answered}/12`)}${jump("checklist", `10 动作 · ${counts.simple_done}/10`)}${jump("people", `员工档案 · ${counts.members} 人`)}${jump("actions", `举措台账 · ${counts.actions} 条`)}${jump("reviews", "季度复盘")}${jump("compare", "总体透视与团队对比")}</div>
    </section>`;
  }

  function mapField(spec, value) {
    const locked = !allowed("edit");
    if (spec.kind === "member") return field(spec.key, spec.label, value, { list: members(value), blank: "请选择在册成员", locked });
    if (spec.kind === "challenge" || spec.kind === "capability") {
      const list = spec.kind === "challenge" ? challenges() : capabilities();
      return field(spec.key, spec.label, value, { list: historyOption(list, value), blank: "请选择关联项", locked });
    }
    if (spec.kind === "rating") return field(spec.key, spec.label, value, { list: model.schema.ratings, blank: "未评级", locked });
    return field(spec.key, spec.label, value, spec.kind === "long" ? { type: "textarea", maxlength: 2500, locked } : { locked });
  }

  function fieldRow(block, content = {}, index = 0) {
    const label = ({ goals: "G", challenges: "T", capabilities: "K" })[block.key];
    const rowTitle = block.key === "checks" ? model.schema.climate[index] : label ? label + (index + 1) : "";
    return `<div class="tm-row" data-tm-row>${rowTitle ? `<strong class="tm-row-title">${esc(rowTitle)}</strong>` : ""}
      <div class="tm-fields">${block.fields.map(spec => mapField(spec, content[spec.key])).join("")}</div>
      ${!block.fixed && block.rows && allowed("edit") ? '<button type="button" class="secondary" data-tm-remove-row aria-label="移除本行草稿">移除</button>' : ""}</div>`;
  }

  function radarCanvas(values, label) {
    return `<canvas class="tm-radar" width="320" height="240" role="img" aria-label="${esc(label)}" data-tm-radar="${esc(JSON.stringify(values))}"></canvas>`;
  }

  function talentMirror(key) {
    if (!model.members.length) return empty("当前团队暂无符合名单条件的直属成员。");
    if (key === "people") {
      return `<p>在册 ${model.members.length} 人 · 高风险 ${model.summary.counts.high_risk} 人</p><div class="tm-tags">${model.members.map(p =>
        `<span>${esc(p.name)} · ${esc(model.schema.risks[p.profile.risk] || "未评")}</span>`).join("")}</div>${jump("people", "查看员工档案")}`;
    }
    if (key === "matrix") {
      const dimensions = Object.values(model.schema.matrix).flat();
      const columns = dimensions.map(d => `<th scope="col">${esc(d)}</th>`).join("");
      return `<div class="tm-table"><table><thead><tr><th scope="col">成员</th>${columns}</tr></thead><tbody>${model.members.map(person =>
        `<tr><th scope="row">${esc(person.name)}</th>${dimensions.map(d => {
          const rating = person.profile.matrix?.[d] || "";
          return `<td><span class="tm-dot ${rating}">${model.schema.ratings[rating] || "—"}</span></td>`;
        }).join("")}</tr>`).join("")}</tbody></table></div>`;
    }
    const dimensions = model.schema.radar;
    const mean = dimensions.map(d => {
      const observed = model.members.map(p => p.profile.radar?.[d]).filter(n => Number.isInteger(n));
      return observed.length ? Math.round(10 * observed.reduce((a, b) => a + b, 0) / observed.length) / 10 : null;
    });
    return `<div class="tm-radar-layout">${radarCanvas(mean, "团队六维能力雷达")}
      <dl>${dimensions.map((d, i) => `<div><dt>${esc(d)}</dt><dd>${mean[i] ?? "未评"}</dd></div>`).join("")}</dl></div><small>各维仅平均已评分成员。</small>`;
  }

  function mapPage(key) {
    const blocks = model.schema.blocks[key];
    const flags = model.summary.map_checks[key];
    return `<nav class="tm-progress-nav" aria-label="填写进度">${blocks.map(b => `<a href="#tm-${b.key}" class="${flags[b.key] ? "tm-complete" : ""}" data-tm-anchor="${b.key}">${flags[b.key] ? "✓ " : ""}${esc(b.label)}</a>`).join("")}</nav>
      <form data-tm-form="map" data-map="${key}">${blocks.map(b => {
        const saved = data(key)[b.key];
        const rows = b.rows ? Array.from({ length: b.fixed ? b.rows : (saved?.length || 1) }, (_, i) => saved?.[i]) : [saved];
        return `<section class="tm-panel tm-block" id="tm-${b.key}" data-tm-block="${b.key}"><div class="tm-heading"><h2>${esc(b.label)}</h2>
          <span class="${flags[b.key] ? "tm-complete" : "tm-pending"}">${flags[b.key] ? "已完整" : "待补齐"}</span></div><p class="tm-help">${esc(b.help)}</p>
          ${b.fields.length ? `<div data-tm-rows>${rows.map((row, i) => fieldRow(b, row, i)).join("")}</div>
          ${b.rows && !b.fixed && allowed("edit") ? '<button type="button" class="secondary" data-tm-add-row>＋ 添加一行</button>' : ""}` : talentMirror(b.key)}</section>`;
      }).join("")}${allowed("edit") ? saveBar("保存地图", saveMeta(key)) : ""}</form>`;
  }

  function peoplePage() {
    return `<div class="tm-heading"><h2>直属成员 · ${model.members.length} 人</h2><button type="button" class="secondary" data-tm-members>前往团队成员</button></div>
      <p class="tm-help">姓名、岗位和职责来自团队成员。打开档案补充风险、培养方向及能力评级。</p><div class="tm-people">${model.members.map(p => {
        const ratings = Object.values(p.profile.matrix || {});
        return `<article class="tm-panel tm-person"><div class="tm-heading"><h3>${esc(p.name)}</h3><span class="tm-risk">${esc(model.schema.risks[p.profile.risk] || "未评")}风险</span></div>
          <p>${compact(p.title)}${p.profile.years ? ` · ${esc(p.profile.years)}` : ""}${p.profile.grade ? ` · ${esc(p.profile.grade)}` : ""}</p>
          <p>责任田 · ${compact(p.responsibilities)}</p><p>培养方向 · ${compact(p.profile.development)}</p>
          <div class="tm-tags">${Object.entries(model.schema.ratings).map(([key, label]) => `<span class="tm-dot ${key}">${label} ${ratings.filter(v => v === key).length}</span>`).join("")}</div>
          <button type="button" class="secondary" data-tm-person="${p.id}">查看员工档案</button></article>`;
      }).join("") || empty("当前团队暂无直属成员。")}</div>`;
  }

  function profileDialog(person) {
    const profile = person.profile;
    const locked = !allowed("edit");
    const matrix = Object.entries(model.schema.matrix).map(([group, skills]) =>
      `<fieldset><legend>${esc(group)}</legend><div class="tm-matrix-buttons">${skills.map(skill => {
        const value = profile.matrix?.[skill] || "";
        return `<div><span>${esc(skill)}</span><button type="button" class="tm-dot ${value}" data-tm-rate="${esc(skill)}" data-value="${value}"${locked ? " disabled" : ""} aria-label="${esc(skill + " " + (model.schema.ratings[value] || "未评"))}">${model.schema.ratings[value] || "—"}</button></div>`;
      }).join("")}</div></fieldset>`).join("");
    const values = model.schema.radar.map(d => profile.radar?.[d] ?? null);
    openDialog(person.name + " · 员工档案", `<p>${compact(person.title)} · ${compact(person.responsibilities)}</p>
      <form data-tm-form="profile" data-id="${person.id}"><div class="tm-fields">${["years", "grade", "strengths", "weaknesses", "development"].map((key, i) =>
        field(key, ["角色年限", "职级", "优点", "待改进", "培养方向"][i], profile[key], { type: i >= 2 ? "textarea" : "text", maxlength: 1200, locked })).join("")}
      ${field("risk", "关键人风险", profile.risk, { list: model.schema.risks, blank: "未评", locked })}</div>
      <h3>能力矩阵 · 14 项</h3>${matrix}<h3>能力雷达 · 6 维</h3><div class="tm-radar-layout">${radarCanvas(values, "个人六维能力雷达")}
      <div>${model.schema.radar.map((d, i) => `<div class="tm-range"><span>${esc(d)}</span>
        <input type="range" min="1" max="5" value="${values[i] ?? 1}" data-tm-slider="${i}" aria-label="${esc(d)}滑块"${locked ? " disabled" : ""}>
        <input type="number" min="1" max="5" step="1" value="${values[i] ?? ""}" data-tm-number="${i}" aria-label="${esc(d)}分数"${locked ? " disabled" : ""}></div>`).join("")}</div></div>
      ${locked ? "" : saveBar("保存档案")}</form>`);
  }

  function actionFields(value = {}, locked = false) {
    return [
      field("content", "举措内容", value.content, { required: true, locked, maxlength: 400 }),
      field("map_key", "所属地图", value.map_key, { list: Object.fromEntries(Object.entries(model.schema.maps).map(([key, label]) => [key, label[0]])), locked }),
      field("member_id", "责任人", value.member_id, { list: members(value.member_id), blank: "待指定", locked }),
      field("due_date", "截止日期", value.due_date, { type: "date", locked }),
      field("priority", "优先级", value.priority || "normal", { list: model.schema.priorities, locked }),
      field("status", "状态", value.status || "todo", { list: model.schema.statuses, locked }),
      field("acceptance", "验收标准", value.acceptance, { type: "textarea", maxlength: 2000, locked }),
      field("link_key", "关联挑战、能力、氛围或成员风险", value.link_key, { list: historyOption(relationOptions(), value.link_key), blank: "暂不关联", locked }),
    ];
  }

  function actionPage() {
    const { initiatives, summary, schema } = model;
    const shown = initiatives.filter(a => (!filterMap || a.map_key === filterMap) && (!filterStatus || a.status === filterStatus));
    const labels = Object.fromEntries(Object.entries(schema.maps).map(([key, map]) => [key, map[0]]));
    return `<div class="tm-heading"><h2>举措 ${summary.counts.actions} 条 · 风险 ${summary.counts.risk} 条</h2>
      ${allowed("create") ? '<button type="button" data-tm-new-action>＋ 新增举措</button>' : ""}</div>
      <div class="tm-filters"><label>所属地图<select data-tm-filter="map">${selectOptions(labels, filterMap, "全部")}</select></label>
      <label>状态<select data-tm-filter="status">${selectOptions(schema.statuses, filterStatus, "全部")}</select></label></div>
      <div class="tm-table tm-panel"><table class="tm-action-table"><thead><tr>${["举措内容", "地图", "责任人", "截止", "优先级", "状态", "验收标准", "关联项", "操作"].map(v => `<th scope="col">${v}</th>`).join("")}</tr></thead>
      <tbody>${shown.map(a => `<tr data-tm-action="${a.id}">${actionFields(a, !allowed("edit")).map(v => `<td>${v}</td>`).join("")}<td>${allowed("delete") ? `<button type="button" class="secondary" data-tm-delete="actions/${a.id}" aria-label="删除举措">删除</button>` : "—"}</td></tr>`).join("")}</tbody></table>
      ${shown.length ? "" : empty("暂无符合条件的举措。")}</div><p class="tm-help">${allowed("edit") ? "单元格修改后自动保存。" : ""}内容、责任人、截止日期和验收标准齐全才算合格举措。</p>`;
  }

  function diagnosisPage() {
    const marks = model.summary.answered;
    return `<p class="tm-help">先回答 12 问，再填写四张地图。每题至少 10 个有效字符，纯敷衍回答计为待补。</p>
      <form data-tm-form="diagnosis">${Object.entries(model.schema.maps).map(([key, map], group) =>
        `<section class="tm-panel"><div class="tm-heading"><h2>${esc(map[0])}</h2>${jump(key, "前往地图")}</div>
        ${model.schema.questions.slice(group * 3, group * 3 + 3).map((q, i) => {
          const id = group * 3 + i + 1;
          return `<div class="tm-question">${field(String(id), `Q${id} · ${q}`, data("diagnosis").answers?.[id], { type: "textarea", maxlength: 4000, locked: !allowed("edit") })}<small>${marks.includes(id) ? "✓ 已作答" : "待补"}</small></div>`;
        }).join("")}</section>`).join("")}${allowed("edit") ? saveBar("保存全部答案", saveMeta("diagnosis")) : ""}</form>`;
  }

  function checklistPage() {
    const status = { todo: "未开始", doing: "进行中", done: "已完成" };
    const values = data("checklist");
    return `<p>${model.summary.counts.simple_done} / 10 项已完成并填写证据</p>${bar(model.summary.counts.simple_done * 10, "10 动作完成度")}
      <form data-tm-form="checklist">${Object.entries(model.schema.maps).map(([map, label]) =>
        `<section class="tm-panel"><div class="tm-heading"><h2>${label[0]}</h2>${jump(map, "前往地图")}</div>
          ${model.schema.actions.filter(([, m]) => m === map).map(([key, , name]) => `<div class="tm-checkline"><strong>${key} · ${name}</strong>
            ${field(key + "_status", "状态", values[key]?.status || "todo", { list: status, locked: !allowed("edit") })}
            ${field(key + "_note", "证据备注", values[key]?.note, { type: "textarea", locked: !allowed("edit"), maxlength: 2000 })}</div>`).join("")}</section>`
      ).join("")}${allowed("edit") ? saveBar("保存进度", saveMeta("checklist")) : ""}</form>`;
  }

  const microbars = dimensions => Object.entries(DIMENSIONS).map(([key, [label, max]]) =>
    `<div class="tm-micro"><span>${label}</span>${bar(Math.round(100 * (dimensions[key] || 0) / max), label)}<strong>${dimensions[key] || 0}/${max}</strong></div>`).join("");

  function scorePage() {
    const { summary } = model;
    return `<div class="tm-heading"><h2>${summary.score} / 100 · ${esc(summary.level)}</h2><button class="secondary" type="button" data-tm-reload>刷新</button></div>
      <section class="tm-panel">${microbars(summary.dimensions)}<p class="tm-help">从保存后的数据自动计算。氛围红项单列风险，量化度按评级覆盖计算。</p></section>
      <section class="tm-panel"><h2>完整性 · ${summary.dimensions.completeness}/20</h2><div class="tm-checkgrid">
      ${summary.checklist.map(item => jump(item.map, (item.passed ? "✓ " : "✗ ") + item.name, item.passed ? "secondary tm-complete" : "secondary")).join("")}</div></section>
      <section class="tm-panel"><h2>其余四维的取分依据</h2><dl>
        <dt>逻辑性</dt><dd>挑战有能力承接、能力有培养安排、关键风险和能力建设能追到合格举措。12 问覆盖及 Q1／Q3 作答参与计分。</dd>
        <dt>量化度</dt><dd>目标指标与目标值、能力矩阵的评级、氛围 8 维的评级。</dd>
        <dt>行动性</dt><dd>责任人和截止日期 10 分，合格举措完成 4 分，10 动作完成并提供证据 6 分。</dd>
        <dt>迭代性</dt><dd>当季复盘 10 分，Start 关联到合格举措 5 分。</dd></dl></section>`;
  }

  function reviewPage() {
    return `<div class="tm-heading"><h2>复盘记录</h2>${allowed("create") ? '<button type="button" data-tm-new-review>＋ 新增复盘记录</button>' : ""}</div>
      ${model.reviews.map(record => {
        const item = record.data, snapshot = record.score_snapshot;
        return `<article class="tm-panel"><div class="tm-heading"><h3>${esc(record.period)} · ${snapshot.score} 分 · ${esc(snapshot.level)}</h3>
          ${allowed("delete") ? `<button type="button" class="secondary" data-tm-delete="reviews/${record.id}">删除</button>` : ""}</div>
          <div class="tm-tags">${Object.entries(snapshot.dimensions).map(([d, value]) => `<span>${DIMENSIONS[d][0]} ${value}</span>`).join("")}</div>
          <p>${Object.entries(item.goals).map(([key, rating], i) => `${key} ${esc(snapshot.goals?.[i]?.name || "")} · ${esc(model.schema.ratings[rating] || "未评")}`).join(" / ")}</p>
          <dl class="tm-review-record">${Object.entries({ challenges: "挑战进展", capability: "能力成熟度", people_risk: "关键人风险", climate: "氛围变化", keep: "Keep · 保留", stop: "Stop · 停止", start: "Start · 新增" }).map(([key, label]) => `<div><dt>${label}</dt><dd>${compact(item[key])}</dd></div>`).join("")}</dl>
          ${record.start_action_id ? `<p>关联举措 #${record.start_action_id} · ${compact(model.initiatives.find(a => a.id === record.start_action_id)?.content)}</p>` : ""}</article>`;
      }).join("") || empty("暂无复盘。每季各落下一件保留、停止、新增。")}`;
  }

  function reviewDialog() {
    const fields = { challenges: "挑战进展", capability: "能力成熟度", people_risk: "关键人风险变化", climate: "氛围 8 维变化",
      keep: "Keep · 保留一件", stop: "Stop · 停止一件", start: "Start · 新增一件" };
    openDialog("新增季度复盘", `<form data-tm-form="review">${field("period", "复盘周期", model.summary.quarter, { required: true, maxlength: 7 })}
      <div class="tm-fields">${["G1", "G2", "G3"].map((key, i) => field(key, key + " · " + (data("business").goals?.[i]?.name || "目标"), "", { list: model.schema.ratings, blank: "未评" })).join("")}</div>
      ${Object.entries(fields).map(([key, name]) => field(key, name, "", { type: "textarea", maxlength: 2500, required: ["keep","stop","start"].includes(key) })).join("")}
      ${field("start_action_id", "关联 Start 举措", "", { list: Object.fromEntries(model.initiatives.map(a => [a.id, a.content])), blank: "暂不关联" })}
      ${saveBar("保存复盘")}</form>`);
  }

  function comparePage() {
    if (!comparisons) return empty("正在读取可访问团队…");
    if (!comparisons.length) return empty("暂无可访问团队。");
    const sum = key => comparisons.reduce((total, row) => total + row.summary.counts[key], 0);
    const avg = Math.round(comparisons.reduce((total, row) => total + row.summary.score, 0) / comparisons.length);
    const stats = [["平均成熟度", avg], ["在册人员", sum("members")], ["举措总数", sum("actions")], ["已完成", sum("done")], ["风险举措 / 氛围红项", `${sum("risk")} / ${sum("climate_red")}`]];
    const orgButton = row => `<button class="secondary" type="button" data-tm-team="${esc(row.team.path)}">${esc(row.team.name)}</button>`;
    return `<div class="tm-stats tm-compare-stats">${stats.map(([name, value]) => `<div><span>${name}</span><strong>${value}</strong></div>`).join("")}</div>
      <section class="tm-panel"><h2>团队成熟度</h2><p class="tm-help">用于跨组抽查和讲评，分数可点进团队核对依据。</p>
      ${comparisons.map((row, i) => `<div class="tm-ranking ${i === 0 && row.summary.score ? "tm-lead" : ""}"><div>${orgButton(row)}<p>${compact(row.positioning)}</p><small>首要目标 · ${compact(row.goals[0]?.name)}</small></div>
      <div>${microbars(row.summary.dimensions)}</div><strong>${row.summary.score} · ${esc(row.summary.level)}</strong></div>`).join("")}</section>
      <section class="tm-panel"><h2>团队对比 · 10 项指标</h2><div class="tm-table"><table><thead><tr>${["团队","业务","组织","人才","氛围","有效目标","挑战","在册","高风险人员","举措完成率","风险举措"].map(x => `<th scope="col">${x}</th>`).join("")}</tr></thead><tbody>
      ${comparisons.map(row => { const c = row.summary.counts; return `<tr><th scope="row">${orgButton(row)}</th>${Object.values(row.summary.progress).map(value => `<td>${value}%</td>`).join("")}<td>${c.goals}</td><td>${c.challenges}</td><td>${c.members}</td><td>${c.high_risk}</td><td>${c.action_rate}%</td><td>${c.risk}</td></tr>`; }).join("")}</tbody></table></div></section>
      <section class="tm-panel"><h2>业务靶心 · 人员与执行风险</h2>${comparisons.map(row => {
        const targets = [row.goals, row.challenges].flatMap((items, group) => items.map((item, i) => item.name ? `${group ? "T" : "G"}${i + 1} ${item.name}` : "")).filter(Boolean);
        const total = Object.values(row.ratings).reduce((a, b) => a + b, 0);
        return `<details class="tm-org-detail"><summary>${esc(row.team.name)} · ${row.risk_people.length} 位高风险关键人</summary>
          <p>${esc(targets.join("　") || "暂无目标和挑战")}</p><div class="tm-rating-bar" aria-label="能力矩阵绿黄红评级分布">${Object.entries(row.ratings).map(([key, value]) => value ? `<div class="${key}" style="width:${100 * value / total}%"></div>` : "").join("")}</div>
          <p>${Object.entries(row.ratings).map(([key, value]) => `${model.schema.ratings[key]} ${value}`).join(" · ")}</p>
          <p>高风险关键人 · ${esc(row.risk_people.map(p => p.name + (p.title ? `（${p.title}）` : "")).join("、") || "暂无")}</p>
          <p>${Object.entries(row.action_states).map(([key, value]) => `${model.schema.statuses[key]} ${value}`).join(" · ")}</p></details>`;
      }).join("")}</section>`;
  }

  function methodPage() {
    return `<section class="tm-panel"><h2>从诊断走到行动</h2><ol><li>先答 12 问，写实际情况。</li><li>填四张地图，把挑战、能力和人才计划关联起来。</li><li>举措写责任人、截止日期和验收标准。</li><li>用 10 动作追踪进展，季度复盘各留一件 Keep、Stop、Start。</li></ol>
    <p>一人一卡，诚实记录风险。同一时间由一人编辑同一张地图。质量评分用于讲评和改进。</p>${jump("diagnosis", "打开 12 问")}</section>`;
  }

  const renderers = { home: overview, people: peoplePage, actions: actionPage, diagnosis: diagnosisPage, checklist: checklistPage,
    score: scorePage, reviews: reviewPage, compare: comparePage, method: methodPage };

  function drawRadar(canvas) {
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const values = JSON.parse(canvas.dataset.tmRadar);
    const centerX = 160, centerY = 120, radius = 76;
    const points = level => values.map((_, i) => {
      const angle = Math.PI * (i / 3 - 0.5);
      const n = (Array.isArray(level) ? level[i] || 0 : level) / 5;
      return [centerX + n * radius * Math.cos(angle), centerY + n * radius * Math.sin(angle)];
    });
    const polygon = points => {
      ctx.beginPath();
      points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
      ctx.closePath();
    };
    ctx.clearRect(0, 0, 320, 240);
    ctx.strokeStyle = "#c6d9cc";
    for (let i = 1; i <= 5; i++) { polygon(points(i)); ctx.stroke(); }
    points(5).forEach(([x, y]) => { ctx.beginPath(); ctx.moveTo(centerX, centerY); ctx.lineTo(x, y); ctx.stroke(); });
    if (values.some(v => v !== null)) {
      polygon(points(values)); ctx.fillStyle = "#72ad8b55"; ctx.fill(); ctx.strokeStyle = "#267046"; ctx.stroke();
    }
    ctx.fillStyle = "#344c42";
    ctx.font = "13px system-ui";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    points(6.25).forEach(([x, y], i) => ctx.fillText(model.schema.radar[i], x, y));
  }

  function render() {
    if (!model) return;
    const isMap = Object.hasOwn(model.schema.maps, tab);
    const label = isMap ? model.schema.maps[tab][0] : TABS[tab];
    const title = tab === "home" ? "团队总览" : label;
    root.querySelector("[data-tm-team-name]").textContent = model.team.name;
    root.querySelector("[data-tm-breadcrumb]").textContent = title;
    root.querySelector("[data-tm-home]").hidden = tab === "home";
    outlet.innerHTML = (tab === "home" ? "" : `<div class="tm-page-title"><h2>${esc(title)}</h2></div>`)
      + (isMap ? mapPage(tab) : renderers[tab]());
    outlet.querySelectorAll("[data-tm-radar]").forEach(drawRadar);
  }

  function openDialog(title, content) {
    if (modal.open) modal.close();
    modal.querySelector("h2").textContent = title;
    dialogBody.innerHTML = content;
    modal.showModal();
    dialogBody.querySelectorAll("[data-tm-radar]").forEach(drawRadar);
  }

  function closeDialog() {
    if (modal.open) modal.close();
    dialogBody.replaceChildren();
  }

  function leave() {
    ticket++;
    closeDialog();
    dirty = false;
    model = null;
    comparisons = null;
    currentContext = "";
    outlet.replaceChildren();
  }

  async function openTab(key) {
    if (saving || key === tab) return;
    if ((dirty || modal.open) && !window.confirm("放弃未保存的修改并继续？")) return;
    closeDialog();
    dirty = false;
    tab = key;
    render();
    outlet.focus({ preventScroll: true });
    window.scrollTo({ top: 0 });
    if (key === "compare") await loadComparison();
  }

  async function loadComparison() {
    const boundContext = context();
    const response = await api("/api/team-maps/compare");
    if (boundContext !== currentContext || context() !== boundContext || tab !== "compare") return;
    comparisons = response.teams;
    render();
  }

  async function load(force = false) {
    const boundContext = context();
    if (!boundContext || (saving && boundContext === currentContext)) return;
    if (boundContext !== currentContext || !model) {
      closeDialog();
      dirty = false;
      model = null;
      comparisons = null;
      currentContext = boundContext;
      tab = "home";
      outlet.textContent = "正在读取当前团队…";
    } else if ((dirty || modal.open) && !force) {
      return;
    }
    const pending = ++ticket;
    try {
      const response = await api("/api/team-maps");
      if (pending !== ticket || context() !== boundContext) return;
      model = response;
      dirty = false;
      render();
      if (tab === "compare") await loadComparison();
    } catch (error) {
      if (pending !== ticket || error.name === "AbortError") return;
      outlet.textContent = error.message;
      throw error;
    }
  }

  async function save(path, method, payload, message = "已保存", rerender = true) {
    if (saving || !model || context() !== currentContext) return;
    saving = true;
    ticket++;
    root.classList.add("tm-saving");
    const boundContext = currentContext;
    try {
      const response = await api("/api/team-maps" + path, { method, body: JSON.stringify({ ...payload, team_id: model.team.id }) });
      if (context() !== boundContext || currentContext !== boundContext) return;
      model = { ...model, ...response };
      dirty = false;
      if (rerender) {
        closeDialog();
        render();
      }
      toast(`${message} · 质量评分 ${model.summary.score}`);
    } finally {
      saving = false;
      root.classList.remove("tm-saving");
    }
  }

  function readRow(row) {
    return Object.fromEntries([...row.querySelectorAll("[name]")].map(el => [el.name, el.value]));
  }

  function readMap(form) {
    const payload = {};
    model.schema.blocks[tab].filter(b => b.fields.length).forEach(block => {
      const root = form.querySelector(`[data-tm-block="${block.key}"]`);
      const rows = [...root.querySelectorAll("[data-tm-row]")].map(row => {
        const values = readRow(row);
        for (const f of block.fields) if (f.kind === "member") values[f.key] = values[f.key] ? Number(values[f.key]) : null;
        return values;
      });
      payload[block.key] = block.rows ? rows : rows[0];
    });
    return payload;
  }

  root.addEventListener("submit", async event => {
    const form = event.target.closest("[data-tm-form]");
    if (!form) return;
    event.preventDefault();
    if (saving) return;
    const kind = form.dataset.tmForm;
    const values = Object.fromEntries(new FormData(form));
    form.inert = true;
    try {
      if (kind === "map") await save("/documents/" + form.dataset.map, "PATCH", { data: readMap(form) });
      if (kind === "diagnosis") await save("/documents/diagnosis", "PATCH", { data: { answers: values } });
      if (kind === "checklist") {
        const rows = Object.fromEntries(model.schema.actions.map(([key]) =>
          [key, { status: values[key + "_status"], note: values[key + "_note"] }]));
        await save("/documents/checklist", "PATCH", { data: rows });
      }
      if (kind === "profile") {
        values.matrix = Object.fromEntries([...form.querySelectorAll("[data-tm-rate]")].map(b => [b.dataset.tmRate, b.dataset.value]));
        values.radar = Object.fromEntries([...form.querySelectorAll("[data-tm-number]")].map(input =>
          [model.schema.radar[Number(input.dataset.tmNumber)], input.value ? Number(input.value) : null]));
        await save("/people/" + form.dataset.id, "PATCH", { data: values });
      }
      if (kind === "action") await save("/actions", "POST", { ...values, member_id: values.member_id ? Number(values.member_id) : null });
      if (kind === "review") await save("/reviews", "POST", { ...values,
        goals: { G1: values.G1, G2: values.G2, G3: values.G3 },
        start_action_id: values.start_action_id ? Number(values.start_action_id) : null });
      if (kind === "delete") await save("/" + form.dataset.target, "DELETE", {}, "已删除");
    } catch (error) {
      showError(error, form);
    } finally {
      form.inert = false;
    }
  });

  function showError(error, form) {
    if (error.name === "AbortError") return;
    if (form && modal.contains(form)) {
      let note = form.querySelector("[role=alert]");
      if (!note) {
        note = document.createElement("p");
        note.setAttribute("role", "alert");
        note.className = "tm-error";
        form.prepend(note);
      }
      note.textContent = error.message;
    } else toast(error.message);
  }

  root.addEventListener("input", event => {
    if (event.target.closest("[data-tm-form]")) dirty = true;
    const input = event.target;
    const index = input.dataset.tmSlider ?? input.dataset.tmNumber;
    if (index === undefined) return;
    const form = input.closest("form");
    const slider = form.querySelector(`[data-tm-slider="${index}"]`);
    const numeric = form.querySelector(`[data-tm-number="${index}"]`);
    if (input === slider) numeric.value = slider.value;
    if (input === numeric && input.value && input.validity.valid) slider.value = numeric.value;
    const values = [...form.querySelectorAll("[data-tm-number]")].map(el => el.value && el.validity.valid ? Number(el.value) : null);
    const chart = form.querySelector("[data-tm-radar]");
    chart.dataset.tmRadar = JSON.stringify(values);
    drawRadar(chart);
  });

  // Serialize all edits for a row so a slow response cannot erase a more recent cell edit.
  let cellQueue = Promise.resolve();
  root.addEventListener("change", event => {
    const el = event.target;
    if (el.dataset.tmFilter) {
      if (el.dataset.tmFilter === "map") filterMap = el.value;
      else filterStatus = el.value;
      render();
    }
    const row = el.closest("[data-tm-action]");
    if (!row || !allowed("edit")) return;
    const value = el.name === "member_id" ? (el.value ? Number(el.value) : null) : el.value;
    const boundContext = currentContext;
    const key = row.dataset.tmAction;
    el.removeAttribute("aria-invalid");
    cellQueue = cellQueue.catch(() => {}).then(async () => {
      if (boundContext !== context() || boundContext !== currentContext) return;
      if (saving) {
        el.setAttribute("aria-invalid", "true");
        toast("其他内容正在保存，请重新提交此项修改");
        return;
      }
      try {
        await save("/actions/" + key, "PATCH", { [el.name]: value }, "举措已保存", tab === "actions" && Boolean(filterMap || filterStatus));
      } catch (error) {
        el.setAttribute("aria-invalid", "true");
        showError(error);
      }
    });
  });

  root.addEventListener("click", event => {
    const anchor = event.target.closest("[data-tm-anchor]");
    if (anchor) {
      event.preventDefault();
      document.getElementById("tm-" + anchor.dataset.tmAnchor)?.scrollIntoView({ block: "start", behavior: "smooth" });
      return;
    }
    const button = event.target.closest("button");
    if (!button || saving) return;
    const d = button.dataset;
    if (d.tmClose !== undefined) {
      if (!dirty || window.confirm("放弃未保存的修改？")) {
        closeDialog();
        dirty = false;
      }
      return;
    }
    if (!model) {
      if (d.tmWorkbench !== undefined) openWorkbench();
      return;
    }
    if (d.tmTab) openTab(d.tmTab).catch(showError);
    if (d.tmHome !== undefined) openTab("home").catch(showError);
    if (d.tmWorkbench !== undefined || d.tmMembers !== undefined) {
      if (!dirty || window.confirm("放弃未保存的修改并返回？")) {
        dirty = false;
        (d.tmWorkbench !== undefined ? openWorkbench : openMembers)();
      }
    }
    if (d.tmReload !== undefined) load(true).catch(showError);
    if (d.tmTeam) selectTeam(d.tmTeam).then(() => openTab("home")).catch(showError);
    if (d.tmPerson) profileDialog(model.members.find(p => p.id === Number(d.tmPerson)));
    if (d.tmNewAction !== undefined) openDialog("新增举措", `<form data-tm-form="action"><div class="tm-fields">${actionFields().join("")}</div>${saveBar("保存举措")}</form>`);
    if (d.tmNewReview !== undefined) reviewDialog();
    if (d.tmDelete) openDialog("确认删除", `<form data-tm-form="delete" data-target="${esc(d.tmDelete)}"><p>确认删除这条${d.tmDelete.startsWith("actions") ? "举措" : "复盘"}？</p>
      <div class="tm-dialog-actions"><button type="button" class="secondary" data-tm-close>取消</button><button type="submit" class="danger">确认删除</button></div></form>`);
    if (d.tmRate) {
      const order = ["", "green", "yellow", "red"];
      const next = order[(order.indexOf(d.value) + 1) % order.length];
      button.dataset.value = next;
      button.className = "tm-dot " + next;
      button.textContent = model.schema.ratings[next] || "—";
      button.setAttribute("aria-label", d.tmRate + " " + (model.schema.ratings[next] || "未评"));
      dirty = true;
    }
    if (d.tmAddRow !== undefined) {
      const wrapper = button.closest("[data-tm-block]");
      const spec = model.schema.blocks[tab].find(b => b.key === wrapper.dataset.tmBlock);
      const rows = wrapper.querySelector("[data-tm-rows]");
      if (rows.children.length >= spec.rows) return toast(`最多 ${spec.rows} 条`);
      rows.insertAdjacentHTML("beforeend", fieldRow(spec));
      rows.lastElementChild.querySelector("input, select, textarea")?.focus();
      dirty = true;
    }
    if (d.tmRemoveRow !== undefined) { button.closest("[data-tm-row]").remove(); dirty = true; }
  });
  modal.addEventListener("cancel", event => {
    if (saving || (dirty && !window.confirm("放弃未保存的修改？"))) event.preventDefault();
    else { dialogBody.replaceChildren(); dirty = false; }
  });
  root.addEventListener("keydown", event => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "s") return;
    const form = outlet.querySelector('[data-tm-form="map"]');
    if (!form || !allowed("edit") || modal.open) return;
    event.preventDefault();
    form.requestSubmit();
  });
  return { load, leave };
}
