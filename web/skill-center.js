// AI Skill Center: giao diện cho /api/skills/*. Mọi quyền được kiểm ở backend (SkillCenter.handle);
// giao diện chỉ ẩn / khóa nút cho dễ nhìn. Không chứa khóa API, không gọi trực tiếp Claude / Codex / nền tảng video.
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const when = t => t ? new Date(t * 1000).toLocaleString('vi-VN') : '';
const TABS = [
  ['overview', 'Tổng quan Engine'], ['library', 'Thư viện Skill'], ['installer', 'Cài đặt & Đồng bộ'],
  ['agents', 'Phân công Agent'], ['board', 'Workflow Builder'], ['outlines', 'Sườn kịch bản'], ['reviews', 'Duyệt kịch bản'],
  ['logs', 'Nhật ký chạy'], ['versions', 'Lịch sử phiên bản'], ['testing', 'Kiểm thử'], ['errors', 'Trung tâm lỗi'],
  ['permissions', 'Phân quyền'],
];
const STATE_LABEL = {Draft:'Nháp', Testing:'Đang kiểm thử', Approved:'Đã duyệt', Published:'Đang dùng', Disabled:'Tắt', Rejected:'Bị loại',
  Pending:'Chờ', Ready:'Sẵn sàng', Running:'Đang chạy', Reviewing:'Chờ duyệt', Completed:'Hoàn thành', Failed:'Lỗi', Blocked:'Bị chặn', Cancelled:'Đã hủy'};
const badge = s => `<span class="badge sc-${esc(String(s||'').toLowerCase())}">${esc(STATE_LABEL[s] || s || '—')}</span>`;
let host, tab = 'overview', info = null, timer = 0, busy = false;
const ui = {skill: '', candidate: '', workflow: '', project: '', outline: '', review: '', task: ''};

const call = (action, body = {}) => host.api('/api/skills/' + action, body);
// theo dõi một tác vụ Agent chạy nền; xong thì báo + tải lại tab Duyệt kịch bản (nếu đang mở đúng kịch bản)
function watchTask(id, file, label) {
  const tick = async () => {
    let t; try { t = await call('task', {id}); } catch { return; }
    if (t.state === 'Running') { setTimeout(tick, 3000); return; }
    if (t.state === 'Completed') host.toast(`${label}: xong → phiên bản mới, cần duyệt lại.`);
    else if (t.state !== 'Chat') host.toast(`${label}: không áp dụng được — ${t.error || 'xem Nhật ký chạy'}.`, true);
    if (tab === 'reviews' && ui.review === file) render();
  };
  setTimeout(tick, 3000);
}
const can = perm => !!info?.allowed?.includes(perm);
const dis = perm => can(perm) ? '' : ' disabled title="Vai trò của bạn không có quyền này"';
async function run(fn, done) {
  if (busy) return; busy = true;
  try { const r = await fn(); if (done) host.toast(typeof done === 'function' ? done(r) : done); return r; }
  catch (e) { host.toast(e.message, true); }
  finally { busy = false; }
}
const engineSelect = (id, value = 'codex') => `<select id="${id}"><option value="claude"${value==='claude'?' selected':''}>Claude Code</option><option value="codex"${value==='codex'?' selected':''}>Codex</option></select>`;
const workflowSelect = (id, value) => `<select id="${id}">${(info?.workflows||[]).map(w => `<option value="${esc(w.slug)}"${w.slug===value?' selected':''}>${esc(w.name)} (${esc(w.slug)})</option>`).join('')}</select>`;
const simNote = '<p class="detail sc-sim">Kiểm thử ở đây là <b>kiểm tra tĩnh / giả lập</b> (cấu trúc, luật, hồi quy chữ). Không phải kết quả chạy thật của Claude Code / Codex hay nền tảng tạo video.</p>';

export function initSkillCenter(options) {
  host = options;
  const root = $('skillsView');
  root.innerHTML = `<div class="heading"><div><div class="eyebrow">AI AGENT · SKILL REGISTRY</div><h1>AI Skill Center</h1>
    <p>Quản lý kỹ năng cho Claude Code &amp; Codex: kiểm thử → duyệt → phát hành → đồng bộ, phân công agent, sườn và duyệt kịch bản.</p></div>
    <span class="mode" id="scRole"></span></div>
    <nav class="sc-tabs" role="tablist">${TABS.map(([id, name]) => `<button type="button" role="tab" data-sc-tab="${id}">${name}</button>`).join('')}</nav>
    <div id="scBody" class="sc-body"></div>`;
  root.addEventListener('click', onClick);
  root.addEventListener('change', onChange);
}
export function openSkillCenter(which) {
  if (which) tab = which;
  load();
  clearInterval(timer);
  timer = setInterval(() => { if (['logs', 'outlines'].includes(tab) && !document.querySelector('#scBody :focus')) render(true); }, 5000);  // Duyệt kịch bản: không tự tải lại (giữ phần đang sửa)
}
export function closeSkillCenter() { clearInterval(timer); timer = 0; }
export function openReview(file) { ui.review = file; tab = 'reviews'; openSkillCenter('reviews'); }

async function load() {
  try { info = await call('overview'); } catch (e) { $('scBody').innerHTML = `<div class="card sc-pad"><p class="detail error">${esc(e.message)}</p></div>`; return; }
  ui.workflow ||= info.workflows[0]?.slug || '';
  $('scRole').textContent = 'Vai trò: ' + info.role_name;
  render();
}
async function render(quiet = false) {
  document.querySelectorAll('[data-sc-tab]').forEach(b => b.classList.toggle('active', b.dataset.scTab === tab));
  const body = $('scBody');
  try { body.innerHTML = await VIEWS[tab](); }
  catch (e) { if (!quiet) body.innerHTML = `<div class="card sc-pad"><p class="detail error">${esc(e.message)}</p></div>`; }
}

// ---------- 1. Tổng quan ----------
async function viewOverview() {
  const c = info.counts, env = info.environment;
  const tile = (n, label) => `<div class="card sc-tile"><b>${n}</b><span>${label}</span></div>`;
  return `<div class="sc-tiles">${tile(c.skills, 'kỹ năng')}${tile(c.published, 'đang dùng')}${tile(c.disabled, 'đã tắt')}
    ${tile(c.candidates, 'bản chờ kiểm thử / duyệt')}${tile(c.conflicts, 'xung đột đồng bộ')}${tile(c.with_errors, 'kỹ năng lỗi manifest')}
    ${tile(c.projects, 'dự án Workflow')}${tile(c.outlines, 'sườn kịch bản')}</div>
    <div class="card sc-pad"><h2>Engine trên máy này</h2>${envTable(env, false)}
      <p class="detail">${env.ready ? 'Máy đủ điều kiện chạy Agent.' : 'Chưa đủ: cần Python, FFmpeg và ít nhất Claude Code hoặc Codex. Vào tab «Cài đặt & Đồng bộ».'}
      HanaMedia dùng phiên đăng nhập của chính Claude Code / Codex, không lưu API key.</p></div>
    <div class="card sc-pad"><h2>Duyệt kịch bản trước khi vào Studio</h2>
      <label class="check"><input type="checkbox" id="scReviewRequired" ${info.review_required ? 'checked' : ''}${dis('manage_permissions')}>
      <span>Bắt buộc duyệt MỌI kịch bản<small>Tắt: chỉ kịch bản đã mở bản duyệt (vd viết theo sườn) mới phải duyệt. Bật: mọi kết quả .json phải duyệt mới vào Studio.</small></span></label></div>
    <div class="card sc-pad"><h2>Quyền của bạn</h2><p class="detail">${info.allowed.map(a => esc(info.actions[a] || a)).join(' · ') || 'Chỉ xem'}</p></div>`;
}
function envTable(env, actions) {
  return `<table class="sc-table"><thead><tr><th>Thành phần</th><th>Trạng thái</th><th>Phiên bản</th><th>Ghi chú</th>${actions ? '<th></th>' : ''}</tr></thead><tbody>${env.checks.map(c => `<tr>
    <td><b>${esc(c.name)}</b>${c.required ? ' <small>(bắt buộc)</small>' : ''}</td>
    <td>${c.ok ? '<b class="ok">✓ Có</b>' : '<b class="bad">✕ Chưa có</b>'}${c.login === false ? ' · <b class="bad">chưa đăng nhập</b>' : c.login ? ' · đã đăng nhập' : ''}</td>
    <td>${esc(c.version)}</td><td><small>${esc(c.note)}</small></td>
    ${actions ? `<td class="sc-actions">${!c.ok && c.install ? `<button type="button" data-sc="install" data-what="${esc(c.install)}"${dis('install_engine')}>Cài</button>` : ''}
      ${c.ok && (c.key === 'claude' || c.key === 'codex') ? `<button type="button" data-sc="login" data-engine="${c.key}"${dis('install_engine')}>Đăng nhập</button>` : ''}</td>` : ''}</tr>`).join('')}</tbody></table>`;
}

// ---------- 2. Thư viện ----------
async function viewLibrary() {
  const data = await call('library');
  const groups = {};
  for (const s of data.skills) (groups[s.workflow] ||= []).push(s);
  const list = Object.entries(groups).map(([wf, skills]) => `<h3>${esc(wf)}</h3>${skills.map(s => `<button type="button" class="sc-row ${s.id===ui.skill?'selected':''}" data-sc="pick-skill" data-id="${esc(s.id)}">
      <span><b>${esc(s.name)}</b> <small>v${esc(s.version)} · ${esc(s.category)}</small><br><small>${esc(s.description).slice(0, 140)}</small></span>
      <span>${badge(s.state)}${s.candidates ? ` <span class="badge">${s.candidates} bản chờ</span>` : ''}${s.errors.length ? ' <span class="badge error">lỗi manifest</span>' : ''}</span></button>`).join('')}`).join('');
  let detail = '<p class="detail">Chọn một kỹ năng để xem chi tiết.</p>';
  if (ui.candidate) detail = await candidateView(ui.candidate);
  else if (ui.skill) detail = await skillView(ui.skill);
  return `<div class="sc-split"><div class="card sc-pad sc-list">${list || '<p class="detail">Chưa có kỹ năng nào.</p>'}</div><div class="card sc-pad">${detail}</div></div>`;
}
async function skillView(id) {
  const d = await call('skill', {id}), m = d.manifest;
  return `<div class="production-heading"><h2>${esc(m.name)} ${badge(m.state)}</h2><span class="detail">${esc(id)} · v${esc(m.version)}</span></div>
    <p>${esc(m.description)}</p>
    <p class="detail">Danh mục: ${esc(m.category)} · Engine: ${esc((m.engines||[]).join(', '))} · Quyền: ${esc((m.permissions||[]).join(', ') || '—')} · Tác giả: ${esc(m.author || '—')}${m.migrated ? ' · <b>kỹ năng cũ được chuyển vào sổ (mặc định Đang dùng)</b>' : ''}</p>
    ${d.errors.length ? `<p class="detail error">Lỗi manifest: ${d.errors.map(esc).join('; ')}</p>` : ''}
    <div class="sc-actions">
      <button type="button" data-sc="candidate-new" data-id="${esc(id)}"${dis('edit_draft')}>Tạo bản nháp để sửa</button>
      ${m.state === 'Disabled' ? `<button type="button" data-sc="skill-state" data-id="${esc(id)}" data-state="Published"${dis('publish')}>Bật lại</button>`
        : `<button type="button" data-sc="skill-state" data-id="${esc(id)}" data-state="Disabled"${dis('publish')}>Tắt kỹ năng</button>`}
      <button type="button" data-sc="goto-versions" data-id="${esc(id)}">Lịch sử phiên bản</button></div>
    ${d.candidates.length ? `<h3>Bản ứng viên</h3>${d.candidates.map(c => `<button type="button" class="sc-row" data-sc="pick-candidate" data-id="${esc(c.id)}"><span>${esc(c.note || c.source)} <small>${when(c.updated)}</small></span>${badge(c.state)}</button>`).join('')}` : ''}
    <h3>SKILL.md (bản đang dùng, chỉ đọc)</h3><pre class="sc-pre">${esc(d.skill_md)}</pre>`;
}
async function candidateView(id) {
  const c = await call('candidate', {id});
  const last = c.tests[0], open = ['Draft', 'Testing', 'Approved'].includes(c.state);
  const engineFail = c.tests.find(t => t.kind === 'engine' && !t.ok);
  return `<div class="production-heading"><h2>Bản ứng viên ${badge(c.state)}</h2><button type="button" class="text-button" data-sc="back-skill">← ${esc(c.skill_id)}</button></div>
    <p class="detail">Nguồn: ${esc(c.source)} · Từ phiên bản ${esc(c.base_version || '—')} · ${esc(c.note)} · Cập nhật ${when(c.updated)}</p>
    ${simNote}
    ${c.changed_since_test ? '<p class="detail error">Nội dung đã đổi sau lần kiểm thử gần nhất: phải kiểm thử lại trước khi duyệt.</p>' : ''}
    ${engineFail ? '<p class="detail error">Có lần kiểm thử bằng engine thật không đạt: không duyệt được.</p>' : ''}
    <div class="sc-actions">
      <button type="button" data-sc="cand-save" data-id="${esc(id)}"${open ? dis('edit_draft') : ' disabled'}>Lưu SKILL.md</button>
      <button type="button" data-sc="cand-test" data-id="${esc(id)}"${open ? dis('test_skill') : ' disabled'}>Kiểm thử</button>
      <button type="button" data-sc="cand-approve" data-id="${esc(id)}"${c.state === 'Testing' ? dis('approve') : ' disabled'}>Duyệt</button>
      <button type="button" data-sc="cand-publish" data-id="${esc(id)}"${c.state === 'Approved' ? dis('publish') : ' disabled'}>Phát hành + đồng bộ</button>
      <button type="button" data-sc="cand-reject" data-id="${esc(id)}"${open ? dis('approve') : ' disabled'}>Loại</button></div>
    ${last ? `<h3>Kiểm thử gần nhất · ${last.ok ? '<b class="ok">Đạt</b>' : '<b class="bad">Không đạt</b>'} <small>(${esc(last.kind === 'engine' ? 'engine thật' : 'giả lập')}, ${when(last.created)})</small></h3>
      <ul class="sc-checks">${(last.result.checks||[]).map(k => `<li>${k.ok ? '<b class="ok">✓</b>' : '<b class="bad">✕</b>'} ${esc(k.name)}${k.detail ? ` <small>${esc(k.detail)}</small>` : ''}</li>`).join('')}</ul>` : '<p class="detail">Chưa kiểm thử.</p>'}
    <h3>Khác biệt so với bản đang dùng</h3><pre class="sc-pre sc-diff">${esc(c.diff || '(không có khác biệt)')}</pre>
    <h3>SKILL.md của bản ứng viên</h3><textarea id="scCandText" class="sc-code" ${open && can('edit_draft') ? '' : 'readonly'}>${esc(c.skill_md)}</textarea>`;
}

// ---------- 3. Cài đặt & đồng bộ ----------
async function viewInstaller() {
  const [env, conflicts] = await Promise.all([call('env'), call('conflicts')]);
  return `<div class="card sc-pad"><div class="production-heading"><h2>Kiểm tra môi trường</h2><button type="button" data-sc="env-refresh">Kiểm tra lại (gồm đăng nhập)</button></div>
      ${envTable(env, true)}<p class="detail">Nút Cài / Đăng nhập mở cửa sổ cài đặt hoặc đăng nhập chính thức trên máy để bạn tự làm. Tool không đọc, không lưu mật khẩu hay mã xác minh.</p></div>
    <div class="card sc-pad"><h2>Nhập kỹ năng (thư mục hoặc ZIP)</h2>
      <div class="sc-form"><label>Workflow nhận${workflowSelect('scImportWf', ui.workflow)}</label><label>Đường dẫn thư mục / file .zip trên máy<input id="scImportSrc" placeholder="C:\\Users\\...\\my-skill.zip"></label></div>
      <button type="button" data-sc="import"${dis('import_skill')}>Kiểm tra &amp; nhập vào khu chờ</button>
      <p class="detail">Kỹ năng nhập vào thành <b>bản nháp</b> (không đè bản đang dùng). Phải kiểm thử → duyệt → phát hành mới được dùng.</p><div id="scImportResult"></div></div>
    <div class="card sc-pad"><h2>Đồng bộ sang Claude Code / Codex</h2>
      <div class="sc-form"><label>Workflow${workflowSelect('scSyncWf', ui.workflow)}</label></div>
      <div class="sc-actions"><button type="button" data-sc="sync"${dis('sync')}>Đồng bộ + xác minh</button><button type="button" data-sc="verify">Chỉ xác minh</button></div>
      <p class="detail">Chép tới .claude/skills, .agents/skills và ~/.codex/skills. Bản người dùng đã sửa tay không bị ghi đè: hiện thành xung đột bên dưới.</p><div id="scSyncResult"></div></div>
    <div class="card sc-pad"><h2>Xung đột đồng bộ (${conflicts.conflicts.length})</h2>
      ${conflicts.conflicts.map(c => `<div class="sc-row"><span><b>${esc(c.workflow)}/${esc(c.skill)}</b> → ${esc(c.target)}<br><small>${esc(c.path)} · bản ở đây đã bị sửa tay ${when(c.at)}</small></span>
        <span class="sc-actions"><button type="button" data-sc="resolve" data-action="keep_mine" data-path="${esc(c.path)}"${dis('resolve_conflict')}>Giữ bản sửa tay</button>
        <button type="button" data-sc="resolve" data-action="use_source" data-path="${esc(c.path)}"${dis('resolve_conflict')}>Dùng bản nguồn (có sao lưu)</button>
        <button type="button" data-sc="adopt" data-path="${esc(c.path)}"${dis('edit_draft')}>Đưa bản sửa tay thành bản nháp</button></span></div>`).join('') || '<p class="detail">Không có xung đột.</p>'}
      ${conflicts.pinned.length ? `<h3>Đang ghim (giữ bản sửa tay)</h3>${conflicts.pinned.map(c => `<div class="sc-row"><span>${esc(c.workflow || '')}/${esc(c.skill || '')} → ${esc(c.path)}</span><button type="button" data-sc="resolve" data-action="unpin" data-path="${esc(c.path)}"${dis('resolve_conflict')}>Bỏ ghim</button></div>`).join('')}` : ''}</div>`;
}
const syncReport = r => `<table class="sc-table"><tbody>${(r.report||[]).map(x => `<tr><td>${esc(x.skill)}</td><td>${esc(x.target)}</td><td>${esc(x.status)}${x.error ? ' · ' + esc(x.error) : ''}</td></tr>`).join('')}</tbody></table>
  ${r.verify ? `<h3>Xác minh (so tệp)</h3><table class="sc-table"><tbody>${r.verify.map(v => `<tr><td>${esc(v.skill)}</td><td>${esc(v.target)}</td><td>${v.ok ? `<b class="ok">khớp</b>${v.pinned ? ' <small>(đang ghim)</small>' : ''}` : `<b class="bad">${esc((v.problems || []).join('; ') || 'lệch')}</b>`}</td></tr>`).join('')}</tbody></table>` : ''}`;

// ---------- 4. Phân công agent ----------
async function viewAgents() {
  const d = await call('agents', {workflow: ui.workflow});
  const ids = d.agents.map(a => a.id);
  return `<div class="card sc-pad"><div class="production-heading"><h2>Phân công Agent</h2><label>${workflowSelect('scAgentsWf', ui.workflow)}</label></div>
    <p class="detail">9 agent; 4 ô cũ (Điều phối, Phân tích, Viết prompt, Studio) vẫn được ghi lại vào workflow như trước. Agent Rendering chỉ <b>xếp hàng</b> video, người dùng tự bấm gửi.</p>
    <table class="sc-table sc-agents"><thead><tr><th>Bật</th><th>Agent</th><th>Kỹ năng (theo thứ tự)</th><th>Engine</th><th>Chạy sau</th><th>Thứ tự</th></tr></thead><tbody>
    ${d.agents.map(a => `<tr data-agent="${a.id}"><td><input type="checkbox" data-f="enabled" ${a.enabled ? 'checked' : ''}></td>
      <td><b>${esc(a.name)}</b>${a.slot ? ` <small>(ô cũ: ${esc(a.slot)})</small>` : ''}<br><small>${esc(a.role)}</small></td>
      <td><select multiple data-f="skills" size="3">${d.skills.map(s => `<option ${a.skills.includes(s) ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></td>
      <td><select data-f="engine">${['auto', 'claude', 'codex'].map(e => `<option ${a.engine === e ? 'selected' : ''}>${e}</option>`).join('')}</select></td>
      <td><select multiple data-f="depends" size="3">${ids.filter(i => i !== a.id).map(i => `<option ${a.depends.includes(i) ? 'selected' : ''}>${i}</option>`).join('')}</select></td>
      <td><input type="number" data-f="order" value="${a.order}" min="0" max="99" class="sc-num"></td></tr>`).join('')}</tbody></table>
    <p class="detail">Thứ tự chạy: ${d.plan.map(esc).join(' → ')}</p>
    <button type="button" class="primary" data-sc="agents-save"${dis('assign_agents')}>Lưu phân công</button></div>`;
}

// ---------- 5. Workflow builder ----------
async function viewBoard() {
  const d = await call('board', {project: ui.project});
  const projects = d.projects.map(p => `<button type="button" class="sc-row ${p.project === ui.project ? 'selected' : ''}" data-sc="pick-project" data-id="${esc(p.project)}"><span><b>${esc(p.project)}</b> <small>${esc(p.workflow)}</small></span><span>${Object.entries(p.counts || {}).map(([s, n]) => `${badge(s)} ${n}`).join(' ')}</span></button>`).join('');
  const items = d.items.map(i => `<tr><td>${i.id}</td><td><b>${esc(i.title)}</b><br><small>${esc(i.step)}${i.scene_id ? ' · ' + esc(i.scene_id) : ''}${i.costly ? ' · <b class="bad">tốn phí</b>' : ''}${i.submitted ? ' · đã gửi' : ''}${i.verified ? ' · xác minh: ' + esc(i.verified) : ''}</small>${i.note ? `<br><small>${esc(i.note)}</small>` : ''}</td>
    <td>${badge(i.state)}${i.attempts ? ` <small>lần ${i.attempts}</small>` : ''}</td><td class="sc-actions">${boardActions(i)}</td></tr>`).join('');
  return `<div class="sc-split"><div class="card sc-pad sc-list"><h2>Dự án</h2>${projects || '<p class="detail">Chưa có dự án.</p>'}
      <h3>Tạo kế hoạch</h3><div class="sc-form"><label>Tên dự án<input id="scPlanName"></label><label>Workflow${workflowSelect('scPlanWf', ui.workflow)}</label>
      <label>Scene ID (mỗi dòng một cảnh, để trống nếu chưa có)<textarea id="scPlanScenes" rows="4" class="sc-short"></textarea></label></div>
      <button type="button" data-sc="board-plan"${dis('manage_workflow')}>Tạo kế hoạch theo phân công agent</button></div>
    <div class="card sc-pad"><div class="production-heading"><h2>${ui.project ? esc(ui.project) : 'Chọn dự án'}</h2>${ui.project ? `<button type="button" data-sc="board-cancel"${dis('manage_workflow')}>Hủy dự án</button>` : ''}</div>
      <p class="detail">Pending → Ready → Running → Reviewing → Approved → Completed (+ Failed / Blocked / Cancelled). Việc <b>tốn phí</b> (tạo video) không bao giờ tự thử lại; chỉ thử lại khi đã xác minh không có video và bạn xác nhận chi phí.</p>
      ${items ? `<table class="sc-table"><thead><tr><th>#</th><th>Việc</th><th>Trạng thái</th><th></th></tr></thead><tbody>${items}</tbody></table>` : ''}
      <details><summary>Sự kiện gần đây (${d.events.length})</summary><ol class="sc-events">${d.events.map(e => `<li>${when(e.at)} · #${e.item_id} ${esc(e.source || '')} → ${esc(e.target)} <small>${esc(e.actor)} ${esc(e.note || '')}</small></li>`).join('')}</ol></details></div></div>`;
}
function boardActions(i) {
  const b = (label, attrs) => `<button type="button" ${attrs}${dis('manage_workflow')}>${label}</button>`;
  const out = [];
  if (i.costly) {
    if (i.state === 'Ready' || (i.state === 'Running' && !i.submitted)) out.push(b('Đánh dấu đã gửi', `data-sc="board-submitted" data-id="${i.id}"`));
    if (i.submitted && !['Completed', 'Cancelled', 'Approved'].includes(i.state) && i.verified !== 'ok') {
      out.push(b('Xác minh: có video', `data-sc="board-verify" data-id="${i.id}" data-result="ok"`));
      out.push(b('Xác minh: không có video', `data-sc="board-verify" data-id="${i.id}" data-result="failed"`));
    }
    if (i.state === 'Failed') out.push(b('Thử lại (tốn phí)', `data-sc="board-retry" data-id="${i.id}" data-costly="1"`));
  } else if (i.state === 'Failed') out.push(b('Thử lại', `data-sc="board-retry" data-id="${i.id}"`));
  for (const target of i.actions) {
    if (target === 'Ready' && i.state === 'Failed') continue;
    if (i.costly && target === 'Running') continue;
    out.push(b(STATE_LABEL[target] || target, `data-sc="board-move" data-id="${i.id}" data-target="${target}"`));
  }
  return out.join('');
}

// ---------- 6. Sườn kịch bản ----------
async function viewOutlines() {
  const d = await call('outlines');
  const list = d.outlines.map(o => `<button type="button" class="sc-row ${o.slug === ui.outline ? 'selected' : ''}" data-sc="pick-outline" data-id="${esc(o.slug)}"><span><b>${esc(o.name)}</b> <small>${esc(o.genre)} · ${o.acts} hồi · v${o.version}</small>${o.source ? `<br><small>Học từ: ${esc(o.source)}</small>` : ''}</span></button>`).join('');
  const drafts = d.drafts.map(x => `<div class="sc-row"><span><b>${esc(x.outline?.name || x.id)}</b> <small>bản AI trích · ${esc(x.engine || '')} ${when(x.created)}</small>${x.error ? `<br><small class="bad">${esc(x.error)}</small>` : ''}</span>
    ${x.outline ? `<button type="button" data-sc="outline-draft" data-id="${esc(x.id)}">Xem &amp; lưu</button>` : ''}</div>`).join('');
  let editor = outlineEditor(ui.outline === '__new' ? {name: '', acts: [{title: 'Hồi 1', share: 25}, {title: 'Hồi 2', share: 50}, {title: 'Hồi 3', share: 25}]} : null, null);
  if (ui.outline && ui.outline !== '__new') {
    if (ui.outline.startsWith('draft:')) {
      const draft = d.drafts.find(x => 'draft:' + x.id === ui.outline);
      editor = draft ? outlineEditor(draft.outline, null, draft.id, draft.warnings) : '<p class="detail">Bản nháp không còn.</p>';
    } else editor = outlineEditor(await call('outline', {slug: ui.outline}), ui.outline);
  }
  return `<div class="sc-split"><div class="card sc-pad sc-list"><div class="production-heading"><h2>Thư viện sườn</h2><button type="button" data-sc="outline-new"${dis('edit_outline')}>+ Sườn mới</button></div>
      ${list || '<p class="detail">Chưa có sườn. Tạo mới hoặc trích từ đoạn chat / câu chuyện bên dưới.</p>'}
      <h3>AI trích sườn</h3><p class="detail">Dán đoạn chat với Codex / Claude, câu chuyện, hoặc bản tả video. Thông tin xác thực trong văn bản bị che trước khi gửi cho engine.</p>
      <textarea id="scExtractText" rows="6" class="sc-short" placeholder="Hồi 1: ... Hồi 2: ... Hồi 3: ..."></textarea>
      <div class="sc-form"><label>Hoặc file trong input/ (txt, md, json, srt)<input id="scExtractFile" placeholder="input/cau-chuyen.txt"></label><label>Engine${engineSelect('scExtractEngine')}</label></div>
      <label class="check"><input type="checkbox" id="scExtractChat"><span>Mở cửa sổ trò chuyện (chat tiếp với Agent)</span></label>
      <button type="button" data-sc="outline-extract"${dis('edit_outline')}${can('run_workflow') ? '' : ' disabled'}>Trích sườn bằng AI</button>
      ${drafts ? `<h3>Bản trích chờ lưu</h3>${drafts}` : ''}</div>
    <div class="card sc-pad">${editor}</div></div>`;
}
function outlineEditor(o, slug, draftId = '', warnings = []) {
  if (!o) return '<p class="detail">Chọn một sườn, hoặc bấm «+ Sườn mới».</p>';
  const acts = (o.acts || []).map(actRow).join('');
  return `<div class="production-heading"><h2>${slug ? esc(o.name) : draftId ? 'Bản AI trích (chưa lưu)' : 'Sườn mới'}</h2>${slug ? `<span class="detail">v${o.version} · ${esc(slug)}</span>` : ''}</div>
    ${warnings.length || (o.warnings || []).length ? `<p class="detail error">${[...warnings, ...(o.warnings || [])].map(esc).join(' · ')}</p>` : ''}
    <div id="scOutlineForm"><div class="sc-form sc-form3"><label>Tên sườn<input data-o="name" value="${esc(o.name)}"></label><label>Thể loại<input data-o="genre" value="${esc(o.genre || '')}"></label>
      <label>Thời lượng mục tiêu (giây)<input data-o="duration" type="number" min="0" value="${esc(o.duration || '')}"></label></div>
      <div class="sc-form"><label>Mở đầu (hook)<input data-o="hook" value="${esc(o.hook || '')}"></label><label>Kết<input data-o="ending" value="${esc(o.ending || '')}"></label></div>
      <label>Nguồn học được (tên câu chuyện / video)<input data-o="source" value="${esc(o.source?.title || '')}"></label>
      <h3>Các hồi</h3><div id="scActs">${acts}</div><button type="button" data-sc="act-add">+ Thêm hồi</button>
      <label>Luật bắt buộc (mỗi dòng một)<textarea data-o="rules" rows="3" class="sc-short">${esc((o.rules || []).join('\n'))}</textarea></label>
      <label>Vai nhân vật (mỗi dòng: vai | mô tả)<textarea data-o="characters" rows="3" class="sc-short">${esc((o.characters || []).map(c => `${c.role || ''} | ${c.description || ''}`).join('\n'))}</textarea></label>
      <label>Thẻ (cách nhau dấu phẩy)<input data-o="tags" value="${esc((o.tags || []).join(', '))}"></label>
      <label>Ghi chú phiên bản<input id="scOutlineNote" placeholder="vd: thêm hồi hậu truyện"></label></div>
    <div class="sc-actions">${draftId ? `<button type="button" class="primary" data-sc="outline-promote" data-id="${esc(draftId)}"${dis('edit_outline')}>Lưu vào thư viện</button>`
      : `<button type="button" class="primary" data-sc="outline-save" data-slug="${esc(slug || '')}"${dis('edit_outline')}>${slug ? 'Lưu phiên bản mới' : 'Lưu sườn'}</button>`}
      ${slug ? `<button type="button" data-sc="outline-delete" data-slug="${esc(slug)}"${dis('edit_outline')}>Xóa (chuyển vào _deleted)</button>` : ''}</div>
    ${slug ? `<h3>Viết kịch bản mới theo sườn này</h3><p class="detail">HanaMedia gọi Claude Code / Codex trên máy bạn với sườn + kỹ năng story-outline-writer. Kết quả <b>dừng ở Duyệt kịch bản</b>, không tự vào Studio.</p>
      <div class="sc-form sc-form3"><label>Chủ đề / câu chuyện mới<input id="scWriteTopic"></label><label>Nhân vật<input id="scWriteChars" placeholder="Linh: cô bé chăn trâu"></label><label>Thời lượng (giây)<input id="scWriteDur" type="number" min="10" value="${esc(o.duration || 60)}"></label></div>
      <div class="sc-form sc-form3"><label>Ngôn ngữ<select id="scWriteLang"><option value="vi">Tiếng Việt</option><option value="en">English</option></select></label><label>Engine${engineSelect('scWriteEngine')}</label><label>Ghi chú thêm<input id="scWriteNote"></label></div>
      <label class="check"><input type="checkbox" id="scWriteChat"><span>Mở cửa sổ trò chuyện (bạn chat tiếp với Agent; xong bấm «Lấy kết quả» ở tab Nhật ký)</span></label>
      <button type="button" data-sc="outline-write" data-slug="${esc(slug)}"${dis('run_workflow')}>Viết kịch bản theo sườn</button>
      <details><summary>Phiên bản (${(o.versions || []).length})</summary>${(o.versions || []).map(v => `<div class="sc-row"><span>v${v.version} <small>${when(v.at)} · ${esc(v.by || '')} ${esc(v.note || '')}</small></span><button type="button" data-sc="outline-revert" data-slug="${esc(slug)}" data-v="${v.version}"${dis('edit_outline')}>Khôi phục</button></div>`).join('')}</details>` : ''}`;
}
const actRow = (a, i) => `<div class="sc-act" data-act="${i}"><div class="sc-form sc-form3"><label>Tên hồi<input data-a="title" value="${esc(a.title)}"></label>
      <label>Tỉ lệ thời lượng (%)<input data-a="share" type="number" min="1" max="100" value="${esc(a.share ?? '')}"></label><label>Mục đích<input data-a="purpose" value="${esc(a.purpose || '')}"></label></div>
      <label>Sự kiện (mỗi dòng một)<textarea data-a="events" rows="2" class="sc-short">${esc((a.events || []).join('\n'))}</textarea></label>
      <button type="button" class="text-button" data-sc="act-remove" data-i="${i}">Bỏ hồi này</button></div>`;
function readOutline() {
  const form = $('scOutlineForm'), get = k => form.querySelector(`[data-o="${k}"]`).value.trim();
  const lines = k => get(k).split('\n').map(s => s.trim()).filter(Boolean);
  return {name: get('name'), genre: get('genre'), duration: Number(get('duration')) || 0, hook: get('hook'), ending: get('ending'),
    source: get('source') ? {title: get('source')} : {}, rules: lines('rules'), tags: get('tags').split(',').map(s => s.trim()).filter(Boolean),
    characters: lines('characters').map(l => { const [role, ...rest] = l.split('|'); return {role: role.trim(), description: rest.join('|').trim()}; }),
    acts: [...form.querySelectorAll('[data-act]')].map(el => { const v = k => el.querySelector(`[data-a="${k}"]`).value.trim();
      return {title: v('title'), share: Number(v('share')) || undefined, purpose: v('purpose'), events: v('events').split('\n').map(s => s.trim()).filter(Boolean)}; })};
}

// ---------- 7. Duyệt kịch bản ----------
async function viewReviews() {
  const d = await call('reviews');
  const list = d.items.map(i => `<button type="button" class="sc-row ${i.file === ui.review ? 'selected' : ''}" data-sc="pick-review" data-id="${esc(i.file)}"><span><b>${esc(i.name)}</b> <small>${when(i.updated)}</small></span>${i.state ? badge(i.state) : '<span class="badge">chưa mở duyệt</span>'}</button>`).join('');
  let detail = '<p class="detail">Chọn một kết quả để mở bản duyệt.</p>';
  if (ui.review) {
    let v;
    try { v = await call('review', {file: ui.review}); }
    catch { detail = `<p class="detail">Kết quả này chưa mở bản duyệt.</p><button type="button" class="primary" data-sc="review-open"${dis('edit_script')}>Mở bản duyệt</button>`; }
    if (v) detail = reviewEditor(v);
  }
  return `<div class="sc-split"><div class="card sc-pad sc-list"><h2>Kết quả Agent</h2>
      <p class="detail">${d.review_required ? 'Đang bật: mọi kịch bản phải duyệt mới vào Studio.' : 'Kịch bản đã mở bản duyệt phải duyệt xong mới vào Studio.'}</p>${list || '<p class="detail">Chưa có kết quả nào trong output/.</p>'}</div>
    <div class="card sc-pad">${detail}</div></div>`;
}
let reviewScenes = [];
function reviewEditor(v) {
  reviewScenes = v.scenes;
  const edit = can('edit_script') ? '' : ' readonly';
  const rows = v.scenes.map((s, i) => `<div class="sc-scene ${s.problems.blocking.length ? 'bad' : ''}" data-scene="${i}" data-from="${i}">
    <div class="sc-scene-top"><b>Cảnh ${esc(s.scene)}</b>${s.act ? ` <small>hồi ${esc(s.act)}</small>` : ''}
      <span class="sc-actions"><button type="button" data-sc="scene-up" data-i="${i}">↑</button><button type="button" data-sc="scene-down" data-i="${i}">↓</button>
      <button type="button" data-sc="scene-del" data-i="${i}">Xóa</button><button type="button" data-sc="scene-rewrite" data-n="${esc(s.scene)}"${dis('edit_script')}>Agent viết lại cảnh này</button></span></div>
    ${s.problems.blocking.length ? `<p class="detail error">${s.problems.blocking.map(esc).join(' · ')}</p>` : ''}${s.problems.warnings.length ? `<p class="detail">${s.problems.warnings.map(esc).join(' · ')}</p>` : ''}
    <div class="sc-form sc-form3"><label>Tiêu đề<input data-s="title" value="${esc(s.title || '')}"${edit}></label><label>Số giây<input data-s="duration" type="number" step="0.5" min="0" value="${esc(s.duration ?? '')}"${edit}></label><label>Máy quay<input data-s="camera" value="${esc(s.camera || '')}"${edit}></label></div>
    <label>Diễn biến<textarea data-s="description" rows="2"${edit}>${esc(s.description || '')}</textarea></label>
    <label>Lời thoại<textarea data-s="dialogue" rows="2"${edit}>${esc(s.dialogue || '')}</textarea></label>
    <label>Prompt (gửi nền tảng tạo video)<textarea data-s="prompt" rows="3"${edit}>${esc(s.prompt || '')}</textarea></label></div>`).join('');
  const last = v.versions[v.versions.length - 1] || {};
  return `<div class="production-heading"><h2>${esc(v.name)} ${badge(v.state)}</h2><span class="detail">phiên bản ${v.version}${v.approved != null ? ` · đã duyệt v${v.approved}` : ''}</span></div>
    ${actTable(v.acts)}
    ${last.summary ? `<div class="sc-reply"><b>Agent trả lời (v${last.v}):</b><p>${esc(last.summary)}</p></div>` : ''}
    <div class="sc-revise"><h3>Yêu cầu sửa kịch bản (Claude Code / Codex)</h3>
      <textarea id="scReviseNote" class="sc-short" rows="3" placeholder="vd: Hồi 2 ngắn lại còn 3 cảnh, thêm một cảnh đối đầu ở hồi 3, lời thoại tự nhiên hơn"${dis('edit_script')}></textarea>
      <div class="sc-actions"><label class="sc-inline">Engine ${engineSelect('scReviseEngine')}</label><label class="sc-inline"><input type="checkbox" id="scReviseChat" class="sc-auto"> mở cửa sổ chat</label>
      <button type="button" data-sc="review-revise"${dis('edit_script')}${can('run_workflow') ? '' : ' disabled'}>Gửi yêu cầu sửa</button></div>
      <p class="detail">Agent đọc phiên bản đang xem (và sườn nếu có), ghi bản sửa + lời trả lời. Tool kiểm tra rồi lưu thành phiên bản mới — bảng hồi ở trên được tính lại; bạn vẫn phải bấm Duyệt.</p></div>
    <p class="detail">${v.scenes.length} cảnh · ${v.blocking ? `<b class="bad">${v.blocking} lỗi chặn duyệt</b>` : 'không có lỗi chặn'} · ${v.warnings} cảnh báo. Bản Agent gốc (v0) luôn được giữ nguyên.</p>
    <div class="sc-actions"><button type="button" data-sc="review-save"${dis('edit_script')}>Lưu phiên bản mới</button>
      <button type="button" class="primary" data-sc="review-approve"${dis('edit_script')}>Duyệt → cho phép vào Studio</button>
      <label class="sc-inline">Engine viết lại ${engineSelect('scRewriteEngine')}</label><label class="sc-inline"><input type="checkbox" id="scRewriteChat" class="sc-auto"> cửa sổ chat</label><input id="scReviewNote" placeholder="Ghi chú (lưu / viết lại cảnh)" class="sc-note"></div>
    <div id="scScenes">${rows}</div>
    <h3>Phiên bản</h3>${v.versions.map(x => `<div class="sc-row"><span>v${x.v} <small>${when(x.at)} · ${esc(x.by)} · ${esc(x.note || '')}</small>${x.summary ? `<br><small>Agent: ${esc(x.summary).slice(0, 300)}</small>` : ''}</span><span class="sc-actions">
      ${x.v ? `<button type="button" data-sc="review-diff" data-a="${x.v - 1}" data-b="${x.v}">So với v${x.v - 1}</button>` : ''}${x.v ? `<button type="button" data-sc="review-diff" data-a="0" data-b="${x.v}">So với bản Agent</button>` : ''}
      <button type="button" data-sc="review-revert" data-v="${x.v}"${dis('edit_script')}>Khôi phục</button></span></div>`).join('')}
    <div id="scDiff"></div>`;
}
export function actTable(a) {
  if (!a || !a.rows?.length) return '';
  const hasTarget = a.rows.some(r => r.expected != null);
  return `<div class="sc-acts"><h3>Bảng tóm tắt các hồi${a.outline ? ` · theo sườn «${esc(a.outline)}»` : ''}</h3>
    <table class="sc-table"><thead><tr><th>Hồi</th><th>Tên</th><th>Số cảnh</th><th>Số giây</th><th>Tỉ lệ</th>${hasTarget ? '<th>Sườn</th><th>Lệch</th>' : ''}</tr></thead><tbody>
    ${a.rows.map(r => `<tr class="${hasTarget && !r.seconds ? 'bad' : ''}"><td>${esc(r.act)}</td><td>${esc(r.title || '')}</td><td>${r.scenes ?? ''}</td><td>${r.seconds}</td><td>${r.share}%</td>
      ${hasTarget ? `<td>${r.expected}%</td><td class="${Math.abs(r.diff) > 10 ? 'bad' : ''}">${r.diff > 0 ? '+' : ''}${r.diff}</td>` : ''}</tr>`).join('')}</tbody></table>
    <p class="detail">Tổng ${a.seconds} giây${a.target ? ` · mục tiêu ${esc(a.target)} giây` : ''}. Tool tự tính từ các cảnh của phiên bản đang xem.</p>
    ${a.errors?.length ? `<p class="detail error">${a.errors.map(esc).join(' · ')}</p>` : ''}${a.warnings?.length ? `<p class="detail">${a.warnings.map(esc).join(' · ')}</p>` : ''}</div>`;
}
function readScenes() {
  // bắt đầu từ cảnh gốc (giữ act, nhân vật, ghi chú…), chỉ ghi đè trường người dùng thật sự sửa
  return [...document.querySelectorAll('#scScenes [data-scene]')].map((el, i) => {
    const {problems, ...orig} = reviewScenes[Number(el.dataset.from)] || {};
    const out = {...orig, _from: Number(el.dataset.from), scene: i + 1};
    el.querySelectorAll('[data-s]').forEach(f => {
      const k = f.dataset.s, before = orig[k] ?? '';
      if (k === 'duration') { if (String(before) !== f.value) out[k] = f.value === '' ? null : Number(f.value); }
      else if (String(before) !== f.value) out[k] = f.value;
    });
    return out;
  });
}

// ---------- 8. Nhật ký ----------
async function viewLogs() {
  const d = await call('logs');
  let task = '';
  if (ui.task) { try { const t = await call('task', {id: ui.task}); task = `<h3>${esc(t.label)} ${badge(t.state)}</h3><p class="detail">${esc(t.engine)} · ${t.chat ? 'cửa sổ trò chuyện' : 'chạy nền'} · bắt đầu ${when(t.started)}${t.finished ? ' · xong ' + when(t.finished) : ''}${t.error ? ' · ' + esc(t.error) : ''}</p>
      ${t.check ? `<p class="detail">Kiểm tra theo sườn: ${t.check.ok ? '<b class="ok">đủ hồi</b>' : '<b class="bad">' + t.check.errors.map(esc).join('; ') + '</b>'}${t.check.warnings?.length ? ' · ' + t.check.warnings.map(esc).join('; ') : ''}</p>` : ''}
      <pre class="sc-pre sc-log">${esc(t.log || '')}</pre>`; } catch (e) { task = `<p class="detail error">${esc(e.message)}</p>`; } }
  return `<div class="sc-split"><div class="card sc-pad sc-list"><h2>Tác vụ Agent (Skill Center)</h2>
      ${d.tasks.map(t => `<div class="sc-row ${t.id === ui.task ? 'selected' : ''}"><button type="button" class="text-button" data-sc="pick-task" data-id="${esc(t.id)}">${esc(t.label)}</button><span>${badge(t.state)} <small>${esc(t.engine)} ${when(t.started)}</small>
        ${t.state === 'Running' ? `<button type="button" data-sc="task-stop" data-id="${esc(t.id)}"${dis('run_workflow')}>Dừng</button>` : ''}
        ${t.project ? `<button type="button" data-sc="outline-collect" data-id="${esc(t.project)}"${dis('run_workflow')}>Lấy kết quả</button>` : ''}
        ${t.kind === 'review-revise' && t.chat && t.file ? `<button type="button" data-sc="apply-revise" data-file="${esc(t.file)}" data-note="${esc(t.note || '')}"${dis('edit_script')}>Áp dụng bản sửa</button>` : ''}
        ${t.kind === 'review-rewrite' && t.chat && t.file ? `<button type="button" data-sc="apply-rewrite" data-file="${esc(t.file)}" data-n="${esc(t.scene)}"${dis('edit_script')}>Áp dụng cảnh viết lại</button>` : ''}</span></div>`).join('') || '<p class="detail">Chưa có tác vụ.</p>'}
      <h3>Lần chạy workflow</h3>${d.runs.map(r => `<div class="sc-row"><span>${esc(r.workflow)} · ${esc(r.file || (r.running ? 'đang chạy' : 'lần gần nhất'))}</span><small>${r.updated ? when(r.updated) : esc(r.engine || '')}</small></div>`).join('') || '<p class="detail">Chưa có.</p>'}</div>
    <div class="card sc-pad">${task || '<p class="detail">Chọn một tác vụ để xem nhật ký (thông tin xác thực đã được che).</p>'}
      <h3>Sổ thao tác</h3><ol class="sc-events">${d.audit.map(a => `<li>${when(a.at)} · <b>${esc(a.actor)}</b> ${esc(a.action)} ${esc(a.target)} <small>${esc(a.detail || '')}</small></li>`).join('')}</ol></div></div>`;
}

// ---------- 9. Lịch sử phiên bản ----------
async function viewVersions() {
  const lib = await call('library');
  ui.skill ||= lib.skills[0]?.id || '';
  const d = ui.skill ? await call('skill', {id: ui.skill}) : null;
  return `<div class="card sc-pad"><div class="production-heading"><h2>Lịch sử phiên bản</h2><select id="scVersionSkill">${lib.skills.map(s => `<option value="${esc(s.id)}"${s.id === ui.skill ? ' selected' : ''}>${esc(s.id)} · v${esc(s.version)}</option>`).join('')}</select></div>
    ${d ? `<p class="detail">Đang dùng: v${esc(d.manifest.version)} ${badge(d.manifest.state)}. Khôi phục tạo phiên bản mới (tăng số cuối) và đồng bộ lại.</p>
    <table class="sc-table"><thead><tr><th>Phiên bản</th><th>Lúc</th><th>Bởi</th><th>Ghi chú</th><th></th></tr></thead><tbody>${d.versions.map(v => `<tr><td>v${esc(v.version)}</td><td>${when(v.created)}</td><td>${esc(v.by)}</td><td>${esc(v.note)}</td>
      <td><button type="button" data-sc="rollback" data-id="${esc(ui.skill)}" data-v="${v.id}"${dis('rollback')}>Khôi phục</button></td></tr>`).join('')}</tbody></table>
    ${d.manifest.changelog?.length ? `<h3>Changelog</h3><ul>${d.manifest.changelog.map(c => `<li>v${esc(c.version)} · ${esc(c.note)} <small>${esc(c.date || '')} ${esc(c.by || '')}</small></li>`).join('')}</ul>` : ''}` : '<p class="detail">Chưa có kỹ năng.</p>'}</div>`;
}

// ---------- 10. Kiểm thử ----------
async function viewTesting() {
  const [d, lib] = await Promise.all([call('tests'), call('library')]);
  const waiting = lib.candidates.filter(c => ['Draft', 'Testing'].includes(c.state));
  return `<div class="card sc-pad"><h2>Kiểm thử</h2>${simNote}
    <h3>Bản chờ kiểm thử (${waiting.length})</h3>${waiting.map(c => `<div class="sc-row"><span><b>${esc(c.skill_id)}</b> <small>${esc(c.note || c.source)}</small></span><span>${badge(c.state)} <button type="button" data-sc="cand-test" data-id="${esc(c.id)}"${dis('test_skill')}>Kiểm thử</button> <button type="button" data-sc="pick-candidate" data-id="${esc(c.id)}" data-go="library">Mở</button></span></div>`).join('') || '<p class="detail">Không có.</p>'}
    <h3>Kết quả gần đây</h3><table class="sc-table"><thead><tr><th>Lúc</th><th>Kỹ năng</th><th>Loại</th><th>Kết quả</th><th>Chi tiết</th></tr></thead><tbody>
    ${d.tests.map(t => `<tr><td>${when(t.created)}</td><td>${esc(t.skill_id)}</td><td>${t.kind === 'engine' ? 'Engine thật' : 'Giả lập'}</td><td>${t.ok ? '<b class="ok">Đạt</b>' : '<b class="bad">Không đạt</b>'}</td>
      <td><small>${(t.result?.checks || []).filter(k => !k.ok).map(k => esc(k.name)).join('; ') || '—'}</small></td></tr>`).join('')}</tbody></table></div>`;
}

// ---------- 11. Trung tâm lỗi ----------
async function viewErrors() {
  const [d, lib] = await Promise.all([call('errors'), call('library')]);
  const causes = info.causes || {};
  return `<div class="card sc-pad"><h2>Báo lỗi video → học thành luật cho kỹ năng</h2>
      <p class="detail">Mô tả lỗi của video đã tạo. Tool tạo <b>bản nháp</b> có luật mới + kiểm thử hồi quy; phải kiểm thử → duyệt → phát hành mới dùng. Không tự gửi lại tác vụ tạo video.</p>
      <div class="sc-form sc-form3"><label>Kỹ năng<select id="scErrSkill">${lib.skills.map(s => `<option value="${esc(s.id)}">${esc(s.id)}</option>`).join('')}</select></label>
      <label>Nguyên nhân<select id="scErrCause">${Object.entries(causes).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('')}</select></label>
      <label>Scene ID<input id="scErrScene"></label></div>
      <div class="sc-form"><label>Video / dự án<input id="scErrVideo"></label><label>Luật rút ra (để trống nếu muốn nhờ AI viết)<input id="scErrRule"></label></div>
      <label>Mô tả lỗi<textarea id="scErrText" rows="3" class="sc-short"></textarea></label>
      <button type="button" data-sc="error-report"${dis('report_error')}>Tạo bản nháp sửa kỹ năng</button></div>
    <div class="card sc-pad"><h2>Báo cáo lỗi (${d.reports.length})</h2>${d.reports.map(r => `<div class="sc-row"><span><b>${esc(r.skill_id)}</b> · ${esc(causes[r.cause] || r.cause)} <small>${when(r.at)} ${esc(r.scene_id || '')}</small><br><small>${esc(r.description)}</small></span>
      <span class="sc-actions">${r.candidate ? `<button type="button" data-sc="pick-candidate" data-id="${esc(r.candidate)}" data-go="library">Mở bản nháp</button>
        <label class="sc-inline">${engineSelect('scLearnEngine-' + esc(r.candidate))}</label><button type="button" data-sc="learning-ai" data-id="${esc(r.candidate)}"${dis('edit_draft')}>Nhờ AI viết luật</button>` : ''}</span></div>`).join('') || '<p class="detail">Chưa có.</p>'}</div>
    <div class="card sc-pad"><h2>Việc lỗi / bị chặn</h2>
      ${[...d.failed_items.map(i => `<div class="sc-row"><span>#${i.id} ${esc(i.project)} · ${esc(i.title)} ${i.costly ? '<b class="bad">tốn phí</b>' : ''}</span>${badge(i.state)}</div>`),
         ...d.failed_tasks.map(t => `<div class="sc-row"><span>${esc(t.label)} <small>${esc(t.error || '')}</small></span>${badge(t.state)}</div>`),
         ...d.skill_errors.map(s => `<div class="sc-row"><span>${esc(s.id)} <small>${s.errors.map(esc).join('; ')}</small></span><span class="badge error">manifest</span></div>`),
         ...d.conflicts.map(c => `<div class="sc-row"><span>Xung đột đồng bộ: ${esc(c.workflow)}/${esc(c.skill)} → ${esc(c.target)}</span><button type="button" data-sc-tab="installer">Xử lý</button></div>`),
         ...d.requests.map(r => `<div class="sc-row"><span><small>${esc(r.workflow)}</small> ${esc(r.text).slice(0, 300)}</span></div>`)].join('') || '<p class="detail">Không có.</p>'}</div>`;
}

// ---------- 12. Phân quyền ----------
async function viewPermissions() {
  const d = await call('permissions');
  const roles = Object.keys(d.roles);
  const owner = can('manage_permissions');
  return `<div class="card sc-pad"><h2>Phân quyền</h2><p class="detail">Kiểm ở backend cho mọi thao tác. Duyệt, phát hành, khôi phục, xử lý xung đột, cài engine và sửa phân quyền luôn chỉ dành cho Super Admin (chủ máy).</p>
    <p class="detail"><b>Gán vai trò cho từng người:</b> mục <b>Bản quyền</b> → sửa (hoặc thêm) tài khoản → ô <b>Vai trò AI Skill Center</b> → Lưu. Máy của người đó nhận vai trò mới trong khoảng 5 phút (hoặc khi mở lại app). Không chọn thì vai trò suy từ role bản quyền: Admin → Dev, Manager → Edit; khách hàng (User, Viewer) mặc định Chỉ xem; chọn vai trò nào trong key thì dùng đúng vai trò đó. Bảng dưới đây quyết định mỗi vai trò được làm gì.</p>
    <table class="sc-table" id="scPerms"><thead><tr><th>Quyền</th>${roles.map(r => `<th>${esc(d.roles[r])}</th>`).join('')}</tr></thead><tbody>
    ${Object.entries(d.actions).map(([a, label]) => `<tr><td>${esc(label)}${d.owner_only.includes(a) ? ' <small>(chỉ Super Admin)</small>' : ''}</td>${roles.map(r => `<td><input type="checkbox" data-role="${r}" data-perm="${a}" ${d.matrix[r]?.includes(a) ? 'checked' : ''} ${!owner || r === 'super_admin' || d.owner_only.includes(a) ? 'disabled' : ''}></td>`).join('')}</tr>`).join('')}</tbody></table>
    <button type="button" class="primary" data-sc="permissions-save"${dis('manage_permissions')}>Lưu phân quyền</button></div>`;
}

const VIEWS = {overview: viewOverview, library: viewLibrary, installer: viewInstaller, agents: viewAgents, board: viewBoard, outlines: viewOutlines,
  reviews: viewReviews, logs: viewLogs, versions: viewVersions, testing: viewTesting, errors: viewErrors, permissions: viewPermissions};

// ---------- sự kiện ----------
async function onChange(e) {
  const t = e.target;
  if (t.id === 'scAgentsWf') { ui.workflow = t.value; render(); }
  else if (t.id === 'scVersionSkill') { ui.skill = t.value; render(); }
  else if (t.id === 'scReviewRequired') { await run(() => call('review-setting', {required: t.checked}), r => r.review_required ? 'Đã bật bắt buộc duyệt mọi kịch bản.' : 'Đã tắt bắt buộc duyệt mọi kịch bản.'); load(); }
}
async function onClick(e) {
  const tabButton = e.target.closest('[data-sc-tab]');
  if (tabButton) { tab = tabButton.dataset.scTab; ui.candidate = tab === 'library' ? ui.candidate : ''; render(); return; }
  const b = e.target.closest('[data-sc]');
  if (!b || b.disabled) return;
  const d = b.dataset, act = d.sc;
  const refresh = () => render();
  switch (act) {
    case 'install': await run(() => call('install', {what: d.what}), r => r.note); break;
    case 'login': await run(() => call('login', {engine: d.engine}), r => r.note); break;
    case 'env-refresh': await run(() => call('env', {refresh: true}), 'Đã kiểm tra lại.'); refresh(); break;
    case 'pick-skill': ui.skill = d.id; ui.candidate = ''; refresh(); break;
    case 'pick-candidate': ui.candidate = d.id; if (d.go) tab = d.go; refresh(); break;
    case 'back-skill': ui.candidate = ''; refresh(); break;
    case 'goto-versions': ui.skill = d.id; tab = 'versions'; refresh(); break;
    case 'candidate-new': { const r = await run(() => call('candidate-new', {id: d.id, note: prompt('Ghi chú cho bản sửa:', 'Sửa kỹ năng') || 'Sửa kỹ năng'}), 'Đã tạo bản nháp. Bản đang dùng không đổi.'); if (r) { ui.candidate = r.id; refresh(); } break; }
    case 'skill-state': await run(() => call('skill-state', {id: d.id, state: d.state}), d.state === 'Disabled' ? 'Đã tắt kỹ năng và gỡ bản sao do tool tạo.' : 'Đã bật lại kỹ năng.'); refresh(); break;
    case 'cand-save': await run(() => call('candidate-save', {id: d.id, file: 'SKILL.md', text: $('scCandText').value}), 'Đã lưu bản nháp. Cần kiểm thử lại.'); refresh(); break;
    case 'cand-test': await run(() => call('candidate-test', {id: d.id}), r => r.tests?.[0]?.ok ? 'Kiểm thử giả lập: ĐẠT.' : 'Kiểm thử giả lập: KHÔNG ĐẠT — xem chi tiết.'); refresh(); break;
    case 'cand-approve': await run(() => call('approve', {id: d.id}), 'Đã duyệt. Bấm Phát hành để đưa vào dùng.'); refresh(); break;
    case 'cand-reject': await run(() => call('reject', {id: d.id, note: prompt('Lý do loại:') || ''}), 'Đã loại bản ứng viên.'); refresh(); break;
    case 'cand-publish': if (!confirm('Phát hành bản này thành bản đang dùng và đồng bộ sang Claude Code / Codex?')) break;
      await run(() => call('publish', {id: d.id}), r => `Đã phát hành v${r.version}. Đồng bộ: ${syncCount(r.sync)}.`); ui.candidate = ''; refresh(); break;
    case 'rollback': if (!confirm('Khôi phục phiên bản này? Bản hiện tại được chụp lại trước.')) break;
      await run(() => call('rollback', {id: d.id, version_id: Number(d.v)}), r => `Đã khôi phục → v${r.manifest.version}. Đồng bộ: ${syncCount(r.sync)}.`); refresh(); break;
    case 'import': { const r = await run(() => call('import', {workflow: $('scImportWf').value, source: $('scImportSrc').value.trim()}));
      if (r) $('scImportResult').innerHTML = `<p class="detail">Đã nhập ${r.imported.length} kỹ năng vào khu chờ: ${r.imported.map(i => esc(i.name)).join(', ') || '—'}</p>${r.errors.map(x => `<p class="detail error">${esc(x.name)}: ${x.errors.map(esc).join('; ')}</p>`).join('')}`; break; }
    case 'sync': { ui.workflow = $('scSyncWf').value; const r = await run(() => call('sync', {workflow: ui.workflow}), r => `Đồng bộ: ${syncCount(r)}.`); if (r) $('scSyncResult').innerHTML = syncReport(r); break; }
    case 'verify': { const r = await run(() => call('verify', {workflow: $('scSyncWf').value})); if (r) $('scSyncResult').innerHTML = syncReport(r); break; }
    case 'resolve': if (d.action === 'use_source' && !confirm('Thay bản sửa tay bằng bản nguồn? Bản sửa tay được sao lưu trước.')) break;
      await run(() => call('resolve', {path: d.path, action: d.action}), r => r.backup ? `Đã dùng bản nguồn. Sao lưu: ${r.backup}` : 'Đã cập nhật.'); refresh(); break;
    case 'adopt': { const r = await run(() => call('candidate-adopt', {path: d.path}), 'Đã tạo bản nháp từ bản sửa tay.'); if (r) { ui.candidate = r.id; tab = 'library'; refresh(); } break; }
    case 'agents-save': {
      const agents = {};
      document.querySelectorAll('.sc-agents [data-agent]').forEach(tr => { const f = k => tr.querySelector(`[data-f="${k}"]`);
        agents[tr.dataset.agent] = {enabled: f('enabled').checked, skills: [...f('skills').selectedOptions].map(o => o.value),
          engine: f('engine').value, depends: [...f('depends').selectedOptions].map(o => o.value), order: Number(f('order').value) || 0}; });
      await run(() => call('agents-save', {workflow: ui.workflow, agents}), 'Đã lưu phân công (4 ô cũ đã ghi lại vào workflow).'); refresh(); break; }
    case 'pick-project': ui.project = d.id; refresh(); break;
    case 'board-plan': { const project = $('scPlanName').value.trim(); const r = await run(() => call('board-plan', {project, workflow: $('scPlanWf').value, scenes: $('scPlanScenes').value}), r => `Đã tạo ${r.items.length} việc.`); if (r) { ui.project = project; refresh(); } break; }
    case 'board-move': await run(() => call('board-move', {id: Number(d.id), target: d.target, note: d.target === 'Failed' || d.target === 'Blocked' ? prompt('Ghi chú:') || '' : ''})); refresh(); break;
    case 'board-submitted': await run(() => call('board-submitted', {id: Number(d.id)}), 'Đã ghi nhận: bạn đã tự gửi tác vụ tạo video.'); refresh(); break;
    case 'board-verify': await run(() => call('board-verify', {id: Number(d.id), result: d.result, note: prompt('Ghi chú xác minh (bạn đã kiểm tra trên nền tảng):') || ''})); refresh(); break;
    case 'board-retry': { const costly = d.costly === '1';
      if (costly && !confirm('Việc này TỐN PHÍ. Bạn đã xác minh trên nền tảng là KHÔNG có video và đồng ý tạo lại (phát sinh chi phí mới)?')) break;
      await run(() => call('board-retry', {id: Number(d.id), confirm: costly}), 'Đã đưa lại về Sẵn sàng.'); refresh(); break; }
    case 'board-cancel': if (!confirm('Hủy mọi việc chưa xong của dự án này?')) break; await run(() => call('board-cancel', {project: ui.project}), 'Đã hủy.'); refresh(); break;
    case 'pick-outline': ui.outline = d.id; refresh(); break;
    case 'outline-new': ui.outline = '__new'; refresh(); break;
    case 'outline-draft': ui.outline = 'draft:' + d.id; refresh(); break;
    case 'act-add': { const box = $('scActs'); box.insertAdjacentHTML('beforeend', actRow({title: `Hồi ${box.children.length + 1}`}, box.children.length)); break; }
    case 'act-remove': b.closest('[data-act]').remove(); break;
    case 'outline-save': { const r = await run(() => call('outline-save', {data: readOutline(), slug: d.slug || null, note: $('scOutlineNote').value}), r => `Đã lưu sườn v${r.version}.${r.warnings?.length ? ' Lưu ý: ' + r.warnings.join('; ') : ''}`); if (r) { ui.outline = r.slug; refresh(); } break; }
    case 'outline-promote': { const r = await run(() => call('outline-promote', {draft: d.id, data: readOutline()}), 'Đã lưu sườn vào thư viện.'); if (r) { ui.outline = r.slug; refresh(); } break; }
    case 'outline-delete': if (!confirm('Xóa sườn này? (chuyển vào outlines/_deleted, khôi phục tay được)')) break; await run(() => call('outline-delete', {slug: d.slug}), 'Đã xóa.'); ui.outline = ''; refresh(); break;
    case 'outline-revert': await run(() => call('outline-revert', {slug: d.slug, version: Number(d.v)}), r => `Đã khôi phục → v${r.version}.`); refresh(); break;
    case 'outline-extract': { const r = await run(() => call('outline-extract', {engine: $('scExtractEngine').value, text: $('scExtractText').value, file: $('scExtractFile').value.trim(), chat: $('scExtractChat').checked}),
      r => r.chat ? 'Đã mở cửa sổ trò chuyện. Agent ghi sườn xong sẽ hiện ở «Bản trích chờ lưu».' : 'Agent đang trích sườn (chạy nền). Theo dõi ở tab Nhật ký.'); if (r) { ui.task = r.id; refresh(); } break; }
    case 'outline-write': { const r = await run(() => call('outline-write', {slug: d.slug, engine: $('scWriteEngine').value, topic: $('scWriteTopic').value, characters: $('scWriteChars').value,
        duration: Number($('scWriteDur').value) || 0, language: $('scWriteLang').value, note: $('scWriteNote').value, chat: $('scWriteChat').checked}),
      r => `Agent đang viết dự án «${r.project}». Xong sẽ dừng ở tab Duyệt kịch bản.`); if (r) { ui.task = r.id; tab = 'logs'; refresh(); } break; }
    case 'outline-collect': { const r = await run(() => call('outline-collect', {project: d.id}), r => r.ready ? `Đã lấy kết quả: ${r.check?.ok ? 'đủ hồi theo sườn' : 'thiếu hồi — xem chi tiết'}. Mở Duyệt kịch bản.` : r.message);
      if (r?.ready) { ui.review = r.file; tab = 'reviews'; refresh(); } break; }
    case 'pick-task': ui.task = d.id; refresh(); break;
    case 'apply-rewrite': { const r = await run(() => call('review-apply-rewrite', {file: d.file, scene: Number(d.n)}), r => `Đã áp dụng cảnh ${d.n} → phiên bản ${r.version}. Cần duyệt lại.`); if (r) { ui.review = d.file; tab = 'reviews'; refresh(); } break; }
    case 'task-stop': await run(() => call('task-stop', {id: d.id}), 'Đã dừng.'); refresh(); break;
    case 'pick-review': ui.review = d.id; refresh(); break;
    case 'review-open': await run(() => call('review-open', {file: ui.review}), 'Đã mở bản duyệt (bản Agent gốc được giữ làm v0).'); refresh(); break;
    case 'scene-up': case 'scene-down': { const el = b.closest('[data-scene]'); const other = act === 'scene-up' ? el.previousElementSibling : el.nextElementSibling;
      if (other) act === 'scene-up' ? other.before(el) : other.after(el); break; }
    case 'scene-del': if (confirm('Xóa cảnh này khỏi bản duyệt? (lưu mới có hiệu lực)')) b.closest('[data-scene]').remove(); break;
    case 'review-save': await run(() => call('review-save', {file: ui.review, scenes: readScenes(), note: $('scReviewNote').value}), r => `Đã lưu phiên bản ${r.version}. Cần duyệt lại.`); refresh(); break;
    case 'review-approve': await run(() => call('review-approve', {file: ui.review}), 'Đã duyệt. Quay lại Studio và bấm «Đưa vào Studio».'); refresh(); break;
    case 'review-revert': await run(() => call('review-revert', {file: ui.review, version: Number(d.v)}), r => `Đã khôi phục thành phiên bản ${r.version}.`); refresh(); break;
    case 'review-diff': { const r = await run(() => call('review-diff', {file: ui.review, from: Number(d.a), to: Number(d.b)}));
      if (r) $('scDiff').innerHTML = `<h3>Khác biệt v${r.from} → v${r.to} (${r.changes.length})</h3>${r.changes.map(c => `<div class="sc-diffrow"><b>Cảnh ${c.scene}</b> · ${c.kind === 'added' ? 'thêm' : c.kind === 'removed' ? 'bỏ' : 'đổi'}
        ${c.fields ? Object.entries(c.fields).map(([k, v]) => `<div><small>${esc(k)}</small><del>${esc(fmt(v.before))}</del><ins>${esc(fmt(v.after))}</ins></div>`).join('') : `<div><small>${esc(fmt(c.before || c.after))}</small></div>`}</div>`).join('') || '<p class="detail">Không khác.</p>'}`; break; }
    case 'review-revise': { const note = $('scReviseNote').value.trim(), chat = $('scReviseChat').checked, file = ui.review;
      const r = await run(() => call('review-revise', {file, note, engine: $('scReviseEngine').value, chat}),
        r => r.chat ? 'Đã mở cửa sổ chat với yêu cầu sửa. Agent ghi xong, vào Nhật ký chạy bấm «Áp dụng bản sửa».' : 'Agent đang sửa kịch bản (chạy nền). Xong tool tự lưu phiên bản mới.');
      if (r) { ui.task = r.id; if (!r.chat) watchTask(r.id, file, 'Sửa kịch bản'); } break; }
    case 'apply-revise': { const r = await run(() => call('review-apply-revise', {file: d.file, note: d.note || ''}), r => `Đã áp dụng bản sửa → phiên bản ${r.version}. Cần duyệt lại.`); if (r) { ui.review = d.file; tab = 'reviews'; refresh(); } break; }
    case 'scene-rewrite': { const r = await run(() => call('review-rewrite', {file: ui.review, scene: Number(d.n), note: $('scReviewNote').value, engine: $('scRewriteEngine').value, chat: $('scRewriteChat').checked}).then(r => { if (!r.chat) watchTask(r.id, ui.review, `Viết lại cảnh ${d.n}`); return r; }),
      r => r.chat ? `Đã mở cửa sổ chat. Agent ghi xong, vào Nhật ký bấm «Áp dụng cảnh viết lại».` : `Agent đang viết lại cảnh ${d.n}. Xong sẽ thành phiên bản mới (cần duyệt lại).`); if (r) ui.task = r.id; break; }
    case 'error-report': { const r = await run(() => call('error-report', {skill_id: $('scErrSkill').value, cause: $('scErrCause').value, description: $('scErrText').value,
        video: $('scErrVideo').value, scene_id: $('scErrScene').value, rule: $('scErrRule').value}), 'Đã tạo bản nháp. Kiểm thử → duyệt → phát hành để áp dụng.'); if (r) refresh(); break; }
    case 'learning-ai': { const sel = document.getElementById('scLearnEngine-' + d.id); await run(() => call('learning-ai', {id: d.id, engine: sel ? sel.value : 'codex'}), 'Agent đang viết luật vào bản nháp (chỉ sửa khu chờ). Theo dõi ở Nhật ký.'); break; }
    case 'permissions-save': {
      const matrix = {};
      document.querySelectorAll('#scPerms [data-role]').forEach(c => { if (c.checked) (matrix[c.dataset.role] ||= []).push(c.dataset.perm); });
      await run(() => call('permissions-save', {matrix}), 'Đã lưu phân quyền.'); load(); break; }
  }
}
const fmt = v => typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v ?? '');
const syncCount = s => s?.done ? `Claude ${s.done.claude}, Codex ${s.done.codex}` : '—';
