'use strict';

(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_TEXT = 262144;
  const MAX_LOG_LINES = 500;
  const METRIC_TTL = 6000;
  const TEMPERATURE = /^(?:thermal[._]|(?:cpu|gpu|npu)[._].*(?:temperature|temp))/i;
  const PAGES = {
    overview: ['总览', '宿主、Home Assistant 与各组件的当前状态。'],
    system: ['系统配置', '主机名、时区、网络与固定参数；修改前先预览差异。'],
    access: ['SSH 与 TTY', 'SSH 公钥与端口设置，以及救援串口清单。'],
    hardware: ['硬件', 'CPU、GPU、NPU、温度与风扇的读数。'],
    containers: ['容器', '查看、重建与回滚 Home Assistant 相关容器。'],
    disks: ['磁盘', '空间占用、可清理空间与受保护的数据分区。'],
    backups: ['备份与恢复', '通过 Home Assistant 官方工具创建、恢复与删除备份。'],
    files: ['文件', '浏览与编辑宿主配置文件。'],
    logs: ['日志与诊断', '按来源查看宿主与组件日志。'],
    terminal: ['终端', '登录后在宿主上打开 root 终端。'],
    settings: ['管理设置', '管理器账号、端口与操作审计。']
  };
  const CONFIG = [
    ['host.hostname', '主机名', '基础参数', '主机名；由后端核验范围'],
    ['host.timezone', '时区', '基础参数', 'IANA 时区名称'],
    ['host.ntp', 'NTP', '基础参数', '由后端返回允许值'],
    ['network.ipv4', 'IPv4 配置', '网络', '仅固定网络参数；不得输入命令'],
    ['network.gateway', '网关', '网络', '实际接口对应网关'],
    ['network.dns', 'DNS', '网络', '由后端核验地址格式'],
    ['services.manager.log_level', '管理器日志级别', '服务与环境', '仅已确认消费者读取的服务字段'],
    ['services.manager.no_proxy', '管理器 NO_PROXY', '服务与环境', '不修改 OTA 信任设置，不进行 shell 展开']
  ];
  const OPERATIONS = new Set([
    'logs.read', 'config.preview', 'config.apply', 'ha.action',
    'container.inspect', 'container.images', 'container.adopt', 'container.action', 'container.preview',
    'container.rebuild', 'container.rollback', 'disk.preview', 'disk.clean', 'tasks.read', 'demo.scenario',
    'ota.status', 'ota.check', 'ota.install', 'ota.url_install',
    'backups.list', 'backups.create', 'backups.restore', 'backups.remove',
    'service.action', 'host.power', 'slots.status', 'slots.switch', 'diagnostics.read',
    'network.status', 'network.preview', 'network.apply', 'network.confirm',
    'official.versions', 'repair.status', 'repair.check', 'repair.apply',
    'images.list', 'images.preview', 'images.clean', 'journal.status', 'journal.preview', 'journal.clean',
    'mirrors.status', 'mirrors.preview', 'mirrors.apply', 'auth.list', 'auth.reset', 'core.safe_restart',
    'store.list', 'store.add', 'store.remove', 'recorder.status', 'recorder.preview', 'recorder.apply',
    'time.sync', 'netcheck.run', 'supervisor.recover', 'ssh.purge_keys',
    'disk.scan', 'supervisor.channels', 'health.history', 'repair.history', 'jobs.status',
    'disk.prune', 'recorder.maintain', 'core.upgrade', 'supervisor.channel'
  ]);
  const ASYNC_OPERATIONS = new Set(['config.apply', 'ha.action', 'container.adopt', 'container.action', 'container.rebuild', 'container.rollback', 'disk.clean', 'ota.check', 'ota.install', 'ota.url_install', 'backups.create', 'backups.restore', 'backups.remove', 'service.action', 'host.power', 'network.apply', 'official.versions', 'repair.status', 'repair.check', 'repair.apply', 'images.clean', 'journal.clean', 'mirrors.apply', 'auth.reset', 'core.safe_restart', 'store.add', 'store.remove', 'recorder.apply', 'time.sync', 'supervisor.recover', 'ssh.purge_keys', 'disk.prune', 'recorder.maintain', 'core.upgrade', 'supervisor.channel']);
  const CORE_VERSION = /^[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})(?:b[0-9]{1,3})?$/;
  const UPGRADE_VERSION = /^[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})$/;
  const OTA_VERSION = /^(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.[1-9][0-9]{0,5}$/;
  const LOG_SOURCES = [['host', '宿主 journal'], ['kernel', '内核'], ['core', 'Home Assistant Core'], ['supervisor', 'Supervisor'], ['docker', 'Docker 服务'], ['ssh', 'SSH'], ['journal', 'Journal'], ['manager', '管理器']];
  const validToken = (value) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value);
  const S = {
    authenticated: false, demo: false, csrf: '', page: 'overview', state: null, sessionGeneration: 0, cspBlocked: null,
    metrics: null, stateError: '', metricError: '', stateAt: null,
    stateBusy: false, metricsBusy: false, bootstrapBusy: false,
    tasks: [], taskSeq: 0, taskReads: 0, renderSeq: 0, active: true, rollbackTokens: new Map(), rebuildTargets: new Map(),
    systemTab: '系统信息', hardwareTab: '全部', hardwareLimit: 30, taskLimit: 20, selectedContainer: '',
    ota: { result: null, at: null, busy: false, reason: '尚未成功读取 OTA 状态或检查更新' },
    slots: { result: null, at: null, busy: false, error: '' },
    network: { result: null, at: null, busy: false, error: '' },
    repair: { result: null, at: null, busy: false, error: '' },
    official: { result: null, at: null, busy: false, error: '' },
    jobs: { result: null, at: null, busy: false, error: '' },
    health: { result: null, at: null, busy: false, error: '' },
    repairHistory: { result: null, at: null, busy: false, error: '' },
    channels: { result: null, at: null, busy: false, error: '' },
    // Non-secret mutation uncertainty survives navigation; only ssh.snapshot clears it.
    ssh: { needsRefresh: false },
    logs: { source: 'host', lines: 200, filter: '', paused: false, follow: true, busy: false, text: '', at: null, truncated: false },
    addons: { rows: [], at: null, busy: false },
    backups: { rows: [], at: null, busy: false },
    files: { roots: [], rootsLoaded: false, root: 'data', path: '', entries: [], total: 0, nextCursor: null, showHidden: false, busy: false, error: '', editor: null, renaming: null, upload: null, message: '', messageKind: '' },
    terminal: { term: null, fit: null, ws: null, target: '', ready: false, connecting: false, observer: null, disposables: [], outputPending: 0, generation: 0, unavailable: '', resume: '', resumeAt: 0, resumeTimer: 0, resizeTimer: 0, resizeSent: '' }
  };
  let confirmResolve = null;
  let confirmFocus = null;
  let disposeSSH = null;
  const mobileNav = window.matchMedia ? window.matchMedia('(max-width: 800px)') : { matches: false };
  function setSidebarOpen(open, focus = false) {
    const sidebar = $('sidebar'); const toggle = $('nav-toggle');
    const mobile = mobileNav.matches;
    const expanded = mobile && open;
    sidebar.classList.toggle('open', expanded);
    document.body.classList.toggle('nav-open', expanded);
    toggle.setAttribute('aria-expanded', String(expanded));
    if (mobile) {
      if (expanded) sidebar.removeAttribute('inert'); else sidebar.setAttribute('inert', '');
      sidebar.setAttribute('aria-hidden', String(!expanded));
    } else {
      sidebar.removeAttribute('inert');
      sidebar.removeAttribute('aria-hidden');
    }
    if (expanded && focus) ($('navigation').querySelector('[aria-current="page"]') || $('nav-close')).focus();
    else if (!expanded && focus && mobile) toggle.focus();
  }

  function text(value, fallback = 'N/A') {
    if (value === null || value === undefined || value === '') return fallback;
    if (typeof value === 'object') return safeJSON(value, 4096);
    return String(value).slice(0, MAX_TEXT);
  }
  function obj(value) { return value && typeof value === 'object' && !Array.isArray(value) ? value : {}; }
  function list(value) {
    if (Array.isArray(value)) return value.slice(0, 512);
    return Object.entries(obj(value)).slice(0, 512).map(([id, v]) => typeof v === 'object' && v !== null ? { id, ...v } : { id, value: v });
  }
  function safeJSON(value, limit = 32768) {
    const secret = /password|passwd|secret|token|ticket|private.?key|authorization|cookie|environ|confirmation.?code|^code$|^env$|^csrf$/i;
    const seen = new WeakSet();
    try {
      const result = JSON.stringify(value, function (key, val) {
        if (/^env$/i.test(key)) return undefined;
        if (secret.test(key)) return '[已遮蔽]';
        if (['value', 'current', 'persistent', 'old', 'new'].includes(key) && (this.sensitive === true || (typeof this.key === 'string' && configDescriptor(this.key).sensitive === true))) return '[已遮蔽]';
        if (val && typeof val === 'object') {
          if (seen.has(val)) return '[重复对象]';
          seen.add(val);
        }
        return val;
      }, 2) || '{}';
      return result.length > limit ? `${result.slice(0, limit)}\n[展示已限长]` : result;
    } catch { return '结果无法显示'; }
  }
  function node(tag, className = '', value) {
    const n = document.createElement(tag);
    if (className) n.className = className;
    if (value !== undefined) n.textContent = text(value, '');
    return n;
  }
  function append(parent, ...children) {
    children.flat().forEach((child) => { if (child !== null && child !== undefined) parent.append(child); });
    return parent;
  }
  function button(label, handler, className = '', disabled = false) {
    const b = node('button', className, label);
    b.type = 'button'; b.disabled = disabled;
    if (handler) b.addEventListener('click', handler);
    return b;
  }
  function announce(message) { $('announcement').textContent = message; }
  function note(message, kind = '') { return node('div', `note ${kind}`, message); }
  function empty(message) { return node('div', 'empty', message); }
  function panel(title, action) {
    const p = node('section', 'panel');
    const heading = append(node('div', 'section-heading'), node('h2', '', title));
    if (action) heading.append(action);
    p.append(heading); return p;
  }
  function time(value) {
    const ms = timestamp(value);
    return ms === null ? 'N/A · 未提供时间' : new Date(ms).toLocaleString('zh-CN', { hour12: false });
  }
  function clock(value) {
    const ms = timestamp(value);
    return ms === null ? 'N/A' : new Date(ms).toLocaleTimeString('zh-CN', { hour12: false });
  }
  function timestamp(value) {
    if (value === null || value === undefined || value === '') return null;
    const ms = typeof value === 'number' ? (value < 1e12 ? value * 1000 : value) : Date.parse(value);
    return Number.isFinite(ms) ? ms : null;
  }
  function number(value, digits = 1) {
    return typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits: digits }) : 'N/A';
  }
  const STATUS_LABELS = {
    running: '运行中', active: '运行中', online: '可达', available: '可用', healthy: '健康', ok: '有效',
    success: '成功', succeeded: '成功', completed: '完成', failed: '失败', error: '错误', offline: '不可达',
    unavailable: '不可用', stopped: '已停止', exited: '已退出', inactive: '未运行', degraded: '降级',
    unknown: '未知', submitting: '已提交', submitted: '已受理', failure: '失败', pending: '已受理', accepted: '已受理', queued: '排队中', stale: '已过期',
    readonly: '只读', 'read-only': '只读', unsupported: '未支持', uninitialized: '未初始化',
    unconfirmed: '结果待确认', 'manual-intervention': '需人工处理', paused: '已暂停'
  };
  function statusLabel(value) {
    const raw = text(value, 'unknown').toLowerCase();
    return STATUS_LABELS[raw] || text(value);
  }
  function statusBadge(value, prefix = '') {
    const raw = text(value, 'unknown').toLowerCase();
    const good = ['active', 'online', 'available', 'healthy', 'ok', 'success', 'succeeded', 'completed'];
    const bad = ['failed', 'failure', 'error', 'offline', 'unavailable', 'unhealthy'];
    const neutral = ['readonly', 'read-only'];
    const kind = good.includes(raw) ? 'good' : bad.includes(raw) ? 'bad' : ['running', 'pending', 'accepted', 'queued'].includes(raw) ? 'info' : neutral.includes(raw) ? 'neutral' : 'warn';
    return node('span', `badge ${kind}`, `${prefix}${statusLabel(value)}`);
  }
  function kv(items) {
    const dl = node('dl', 'kv');
    items.forEach(([key, value]) => append(dl, node('dt', '', key), node('dd', 'mono', text(value))));
    return dl;
  }
  function identity(items) {
    const dl = node('dl', 'identity');
    items.forEach(([key, value]) => dl.append(append(node('div'), node('dt', '', key), node('dd', 'mono', text(value)))));
    return dl;
  }
  function table(headers, rows, caption, className = '') {
    const wrap = node('div', `table-wrap${className ? ` ${className}` : ''}`); wrap.tabIndex = 0;
    wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', caption || headers.join('、'));
    const t = node('table');
    if (caption) t.append(node('caption', '', caption));
    const tr = node('tr'); headers.forEach((label) => { const th = node('th', '', label); th.scope = 'col'; tr.append(th); });
    t.append(append(node('thead'), tr));
    const body = node('tbody');
    rows.forEach((cells) => {
      const row = node('tr');
      cells.forEach((cell, index) => {
        const td = node('td');
        td.dataset.label = headers[index] || '';
        td.append(cell instanceof Node ? cell : node('span', '', text(cell)));
        row.append(td);
      });
      body.append(row);
    });
    t.append(body); wrap.append(t); return wrap;
  }
  function field(label, control, className = '') {
    const div = node('div', `field ${className}`);
    if (control.type === 'checkbox') div.classList.add('check-field');
    const id = control.id || `field-${++S.renderSeq}`; control.id = id;
    const l = node('label', '', label); l.htmlFor = id;
    return append(div, l, control);
  }
  function input(type = 'text', value = '', max = 1024) {
    const i = node('input'); i.type = type; i.value = text(value, ''); i.maxLength = max; return i;
  }
  function select(options, value) {
    const s = node('select');
    options.forEach(([id, label]) => { const o = node('option', '', label); o.value = id; s.append(o); });
    if (value !== undefined) s.value = value;
    return s;
  }
  function link(label, page) { const a = node('a', '', label); a.href = `#${page}`; return a; }
  function tabs(labels, selected, onChange) {
    const bar = node('div', 'tabs'); bar.setAttribute('role', 'group'); bar.setAttribute('aria-label', '内容分类');
    labels.forEach((label) => {
      const b = button(label, () => onChange(label)); b.setAttribute('aria-pressed', String(label === selected)); bar.append(b);
    }); return bar;
  }
  // Result of a host operation that may carry an automatic pre-operation backup (backup_* fields).
  const BACKUP_STATES = { complete: '已创建', existing: '同名备份已存在', failed: '失败', skipped: '已跳过' };
  function backupLine(result) {
    const r = obj(result);
    if (!('backup_state' in r) && !('backup_name' in r)) return null;
    const state = text(r.backup_state, 'unknown');
    return note(`操作前自动备份：${text(r.backup_name, '名称未提供')}（${text(BACKUP_STATES[state] || state)}）` +
      (r.backup_slug ? ` · 备份标识 ${text(r.backup_slug)}` : ' · 备份标识未提供') +
      (state === 'failed' ? '。自动备份失败时后端已阻止后续危险操作，未执行变更。' : ''), 'warning');
  }
  function resultBlock(result, title = '服务端返回结果') {
    const block = node('div', 'result-block');
    append(block, node('h3', '', title), statusBadge(outcome(result)), backupLine(result), node('pre', 'result-code', safeJSON(result)));
    return block;
  }
  function outcome(result) {
    const r = obj(result);
    if (r.task && typeof r.task === 'object') return taskOutcome(r.task);
    if (r.task_status === 'failure') return 'failed';
    if (r.task_status === 'unknown') return 'unknown';
    // A refused execution (error / non-zero exit) is a failure. A host answer that only
    // declares the capability read-only / disabled (host readonly()) is not an execution failure.
    if (r.error || (typeof r.exit_code === 'number' && r.exit_code !== 0)) return 'failed';
    if (r.readonly === true) return 'readonly';
    if (r.success === false || r.ok === false || r.disabled === true) return 'failed';
    const status = String(r.status || '').toLowerCase();
    if (status === 'unknown') return 'unknown';
    if (status === 'submitted') return 'submitted';
    if (['failed', 'error', 'failure'].includes(status)) return 'failed';
    if (['manual-intervention', 'manual', 'needs_attention'].includes(status)) return 'manual-intervention';
    if (['accepted', 'pending', 'queued', 'running'].includes(status)) return status;
    if (r.success === true || r.ok === true || ['success', 'succeeded', 'completed', 'done'].includes(status) || r.exit_code === 0) return 'completed';
    return 'unconfirmed';
  }

  async function api(path, method = 'GET', payload) {
    if (method !== 'GET' && path !== '/api/login' && !S.csrf) throw new Error('未提供 CSRF 授权，写请求已禁用。请重新登录或检查后端会话。');
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    try {
      const headers = { Accept: 'application/json' };
      if (method !== 'GET') {
        headers['Content-Type'] = 'application/json';
        if (S.csrf) headers['X-CSRF-Token'] = S.csrf;
      }
      const response = await fetch(path, { method, headers, body: payload === undefined ? undefined : JSON.stringify(payload), credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: controller.signal });
      if (response.status === 401 && path !== '/api/login') {
        expireSession(); throw new Error('会话已过期。维护任务不一定取消，请重新登录后核对结果。');
      }
      if (!response.headers.get('content-type')?.includes('application/json')) throw new Error(`接口未返回 JSON（HTTP ${response.status}），请检查独立管理器服务。`);
      const reader = response.body?.getReader();
      let raw = '';
      if (reader) {
        const decoder = new TextDecoder(); let bytes = 0;
        try {
          for (;;) {
            const part = await reader.read(); if (part.done) break;
            bytes += part.value.byteLength;
            if (bytes > 2 * 1024 * 1024) { await reader.cancel(); throw new Error('响应超过 2 MiB 安全限额，已停止读取。'); }
            raw += decoder.decode(part.value, { stream: true });
          }
          raw += decoder.decode();
        } finally { reader.releaseLock(); }
      } else raw = await response.text();
      let data;
      try { data = JSON.parse(raw); } catch { throw new Error('接口 JSON 无法解析，未将响应视为成功。'); }
      if (!response.ok || obj(data).error) throw new Error(text(obj(data).error, `请求失败：HTTP ${response.status}`));
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('请求超时，执行结果未知。请查询任务，勿自动重复提交。');
      throw error;
    } finally { clearTimeout(timer); }
  }
  async function action(operation, params, title = operation) {
    if (!OPERATIONS.has(operation)) throw new Error('此操作未在前端固定合同中登记。');
    if (!S.authenticated) throw new Error('请先登录独立管理器。');
    const generation = S.sessionGeneration;
    const task = { id: ++S.taskSeq, operation, params: safeJSON(params, 2048), title, page: S.page, at: Date.now(), status: 'submitting', result: null, containerId: operation === 'container.rebuild' ? S.rebuildTargets.get(params.token) : undefined };
    S.tasks.unshift(task);
    trimTasks(); renderTasks();
    try {
      const data = await api('/api/action', 'POST', { operation, params });
      if (generation !== S.sessionGeneration || !S.authenticated) throw new Error('会话已失效；本次响应未写入当前会话。');
      if (!data.result || typeof data.result !== 'object' || Array.isArray(data.result)) throw new Error('接口缺少 result 对象，执行结果待确认。');
      task.result = data.result;
      if (ASYNC_OPERATIONS.has(operation) && (!S.demo || data.result.task)) {
        const remote = obj(data.result.task);
        if (!validToken(remote.id) || !['submitted', 'running', 'success', 'failure', 'unknown'].includes(remote.status)) throw new Error('接口缺少有效 task 身份 / 状态，执行结果待确认。');
        task.serverId = remote.id; task.status = taskOutcome(remote); task.remoteStatus = remote.status;
        S.tasks = S.tasks.filter((t) => t === task || t.serverId !== remote.id);
        const completion = new Promise((resolve) => { task.resolve = resolve; });
        announce(`${title}：已受理，须等待宿主任务结果；切换页面不取消任务。`);
        renderTasks();
        if (['success', 'failure', 'unknown'].includes(remote.status)) readTask(task);
        else fetchState(false);
        return await completion;
      }
      task.status = outcome(data.result); captureRollback(task, data.result);
      announce(`${title}：${task.status === 'completed' ? '服务端明确返回完成' : task.status === 'readonly' ? '宿主声明此能力只读 / 不可用，未执行修改' : task.status === 'failed' ? '服务端返回失败' : '已收到结果，请核对详情'}`);
      return data.result;
    } catch (error) {
      if (generation === S.sessionGeneration) {
        task.status = !S.demo && ASYNC_OPERATIONS.has(operation) ? 'unknown' : /超时|结果待确认|会话|Failed to fetch|NetworkError|fetch failed/i.test(error.message) ? 'unconfirmed' : 'failed';
        task.result = { error: error.message, execution: ['unknown', 'unconfirmed'].includes(task.status) ? '执行结果未知；请核对宿主任务，不要自动重试' : '请求被拒绝或失败；未确认执行完成' };
        announce(`${title}：${error.message}`);
      }
      throw error;
    } finally { if (generation === S.sessionGeneration) renderTasks(); }
  }
  async function runAt(destination, operation, params, title, dangerousMessage) {
    if (dangerousMessage && !await confirmAction(title, dangerousMessage, params)) return null;
    destination.replaceChildren(note('请求已提交，等待服务端结果；不会自动重试。'));
    try {
      const result = await action(operation, params, title);
      destination.replaceChildren(resultBlock(result));
      if (outcome(result) === 'completed') fetchState(false);
      return result;
    } catch (error) { destination.replaceChildren(note(error.message, 'danger')); return null; }
  }
  function confirmAction(title, message, details) {
    if (confirmResolve) return Promise.resolve(false);
    confirmFocus = document.activeElement;
    $('confirm-title').textContent = title; $('confirm-message').textContent = message;
    $('confirm-details').textContent = safeJSON(details, 8192); $('confirm-check').checked = false;
    $('confirm-submit').disabled = true; $('confirm-dialog').showModal();
    return new Promise((resolve) => { confirmResolve = resolve; });
  }
  function finishConfirm(accepted) {
    const resolve = confirmResolve; confirmResolve = null;
    $('confirm-dialog').close();
    if (confirmFocus?.isConnected) confirmFocus.focus();
    resolve?.(accepted);
  }
  function renderTasks(force = false) {
    $('task-count').textContent = String(S.tasks.length);
    if (!force && $('tasks-list').contains(document.activeElement)) return;
    const visible = S.tasks.slice(0, S.taskLimit);
    const rows = visible.map((t) => {
      const item = node('article', 'task-item');
      append(item, append(node('div', 'task-title'), node('strong', '', t.title), statusBadge(t.status)), node('p', 'small muted', `${time(t.at)} · ${t.operation}`), link('返回对应工作区', t.page));
      const details = node('details');
      append(details, node('summary', '', '参数与实际返回'), node('pre', 'result-code', `${t.params}\n\n${t.result ? safeJSON(t.result) : '等待响应；尚未确认执行完成'}`));
      item.append(details);
      if (t.serverId) {
        item.append(node('p', 'small mono muted', `宿主任务 ID：${t.serverId}`));
        item.append(button('读取任务结果', () => readTask(t, true), 'small-button', t.reading || !S.csrf));
      }
      return item;
    });
    if (S.tasks.length > visible.length) {
      const remaining = S.tasks.length - visible.length;
      rows.push(append(node('div', 'task-more'), button(`显示更多（还有 ${remaining} 条）`, () => {
        S.taskLimit += 20; renderTasks(true);
        const more = $('tasks-list').querySelector('.task-more button');
        (more || $('tasks-close')).focus();
      })));
    }
    $('tasks-list').replaceChildren(...(rows.length ? rows : [empty('尚无任务。保留执行中的任务及最近响应，不是完整宿主审计。')]));
  }

  function loginControls(disabled) {
    $('login-form').querySelectorAll('input, button').forEach((control) => { control.disabled = disabled; });
    $('login-notice').textContent = S.demo ? '隔离演示不接收真实凭据；账号、密码与提交均已禁用，不会绕过认证。' : '凭据仅在你提交时发送。不使用 HA 账号，不自动填写敏感输入。';
    $('password').value = '';
    if (S.demo) $('username').value = '';
  }
  async function bootstrap() {
    if (S.bootstrapBusy) return; S.bootstrapBusy = true;
    loginControls(true);
    $('gate-status').textContent = '正在检查初始化与会话…'; $('bootstrap-retry').hidden = true;
    $('init-guide').hidden = true; $('login-form').hidden = true;
    try {
      const b = obj(await api('/api/bootstrap'));
      if (typeof b.initialized !== 'boolean' || typeof b.demo !== 'boolean' || typeof b.authenticated !== 'boolean') throw new Error('bootstrap 会话合同不完整。');
      const previousDemo = S.demo;
      S.demo = b.demo; S.csrf = typeof b.csrf === 'string' ? b.csrf : '';
      if (previousDemo !== S.demo) resetTerminalResources();
      if (b.initialized && b.authenticated) { loginControls(S.demo); enterConsole(); return; }
      if (S.authenticated) expireSession();
      S.authenticated = false;
      $('gate').hidden = false; $('console').hidden = true;
      $('init-guide').hidden = b.initialized;
      $('login-form').hidden = !b.initialized;
      loginControls(S.demo || !b.initialized);
      $('gate-status').textContent = S.demo ? b.initialized ? '隔离演示 · 登录布局只读，不接收真实凭据。请通过演示后端恢复正常场景。' : '隔离演示 · 未初始化。本地初始化指引仅作布局展示，不创建真实管理员。' : b.initialized ? '请使用独立管理员账号登录。HA / Docker 故障不影响此入口。' : '未初始化 · 管理 API 尚未开放';
      $('bootstrap-retry').hidden = !S.demo;
    } catch (error) { $('gate-status').textContent = error.message; $('bootstrap-retry').hidden = false; }
    finally { S.bootstrapBusy = false; }
  }
  function enterConsole() {
    S.authenticated = true; $('gate').hidden = true; $('console').hidden = false;
    $('demo-banner').hidden = !S.demo;
    $('password').value = ''; $('login-form').reset();
    navigate(false); fetchState(true); fetchMetrics(); updateGlobal();
  }
  function expireSession() {
    S.sessionGeneration++;
    disposeSSH?.(); disposeSSH = null; S.ssh.needsRefresh = true;
    S.authenticated = false; S.csrf = ''; closeTerminal('会话失效；终端连接已关闭，宿主 PTY 回收结果需由后端确认。');
    S.rollbackTokens.clear(); S.rebuildTargets.clear();
    S.ota.result = null; S.ota.at = null; S.ota.busy = false; S.ota.reason = '会话已失效，须重新读取 OTA 状态';
    S.slots.result = null; S.slots.at = null; S.slots.busy = false; S.slots.error = '';
    S.network = { result: null, at: null, busy: false, error: '' };
    S.repair = { result: null, at: null, busy: false, error: '' };
    S.official = { result: null, at: null, busy: false, error: '' };
    S.jobs = { result: null, at: null, busy: false, error: '' };
    S.health = { result: null, at: null, busy: false, error: '' };
    S.repairHistory = { result: null, at: null, busy: false, error: '' };
    S.channels = { result: null, at: null, busy: false, error: '' };
    S.tasks.forEach((t) => {
      if (!t.resolve) return;
      t.status = 'unknown'; t.result = { status: 'unknown', reason: '会话失效不代表任务取消；重新登录后核对宿主任务。' };
      settleTask(t, t.result);
    });
    S.tasks = []; S.taskSeq = 0; S.taskReads = 0; S.taskLimit = 20; S.hardwareLimit = 30;
    S.state = null; S.stateAt = null; S.stateError = ''; S.stateBusy = false;
    S.metrics = null; S.metricError = ''; S.metricsBusy = false;
    S.selectedContainer = '';
    S.logs = { source: 'host', lines: 200, filter: '', paused: false, follow: true, busy: false, text: '', at: null, truncated: false };
    S.addons = { rows: [], at: null, busy: false };
    resetTerminalResources();
    $('page-content')?.replaceChildren(); $('tasks-list')?.replaceChildren();
    if ($('task-count')) $('task-count').textContent = '0';
    if (confirmResolve) finishConfirm(false);
    if ($('task-dialog').open) $('task-dialog').close();
    $('console').hidden = true; $('gate').hidden = false; $('init-guide').hidden = true; $('login-form').hidden = false;
    loginControls(S.demo);
    $('gate-status').textContent = S.demo ? '隔离演示不接收真实凭据。请恢复演示后端正常场景，再重新检查会话；不绕过认证。' : '会话已过期。请重新登录；先核对之前任务，断线不代表任务取消。';
    $('bootstrap-retry').hidden = false;
  }
  async function fetchState(render = false) {
    if (!S.authenticated || S.stateBusy) return; S.stateBusy = true;
    const generation = S.sessionGeneration;
    try {
      const data = await api('/api/state');
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('状态快照格式不正确。');
      S.state = data; S.stateAt = Date.now(); S.stateError = '';
      updateBackendTasks(data);
      // Background snapshots update global status only; never replace focused controls,
      // expanded details or dirty forms. Page objects refresh on explicit navigation.
      if (render) renderPage();
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      S.stateError = error.message; if (render) renderPage();
    }
    finally { if (generation === S.sessionGeneration) { S.stateBusy = false; updateGlobal(); } }
  }
  function taskOutcome(remote) {
    return { submitted: 'submitted', running: 'running', success: 'completed', failure: 'failed', unknown: 'unknown' }[remote.status] || 'unknown';
  }
  function trimTasks() {
    let finished = 0;
    S.tasks = S.tasks.filter((t) => ['submitting', 'submitted', 'running'].includes(t.status) || ++finished <= 50);
  }
  function captureRollback(task, result) {
    if (task.operation === 'container.preview' && result.ok === true && validToken(result.token)) {
      S.rebuildTargets.set(result.token, result.id);
      if (S.rebuildTargets.size > 128) S.rebuildTargets.delete(S.rebuildTargets.keys().next().value);
    }
    if (task.operation !== 'container.rebuild' || !validToken(result.rollback_token) || result.restored === true) return;
    // Only the actual rebuild result grants rollback; never reuse the preview token by assumption.
    for (const id of [task.containerId, result.id]) if (id) S.rollbackTokens.set(id, result.rollback_token);
    if (S.rollbackTokens.size > 128) S.rollbackTokens.delete(S.rollbackTokens.keys().next().value);
  }
  function settleTask(task, result) {
    const resolve = task.resolve; task.resolve = null;
    resolve?.(result);
  }
  async function readTask(task, manual = false) {
    if (!S.authenticated || !S.csrf || S.taskReads >= 2 || task.reading || !task.serverId || (!manual && task.resultRead)) return;
    const generation = S.sessionGeneration;
    task.reading = true; S.taskReads++; renderTasks();
    try {
      const response = await api('/api/action', 'POST', { operation: 'tasks.read', params: { id: task.serverId } });
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      const remote = obj(response.result);
      if (remote.id !== task.serverId || !['submitted', 'running', 'success', 'failure', 'unknown'].includes(remote.status)) throw new Error('任务结果合同不完整，执行结果待确认。');
      task.status = taskOutcome(remote); task.result = remote; task.remoteStatus = remote.status;
      if (['success', 'failure', 'unknown'].includes(remote.status)) {
        task.resultRead = true;
        const actual = obj(remote.result);
        captureRollback(task, actual);
        // Result payload is absent after broker restart; metadata never invents a rollback grant.
        const result = { ...actual, task_status: remote.status, reason: actual.reason || remote.reason || (remote.result ? '' : '宿主未保留详细结果；请核对状态和日志，不自动重试。') };
        settleTask(task, result);
        announce(`${task.title}：${text(remote.status)}。${text(result.reason, '请核对实际返回。')}`);
        if (remote.status === 'success') fetchState(false);
      }
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      task.status = 'unknown'; task.result = { status: 'unknown', reason: error.message, execution: '任务结果未知；只可查询，不自动重复维护动作' };
      // Stop automatic detail retries; a user can explicitly read again.
      task.resultRead = true; settleTask(task, task.result);
    } finally {
      if (generation === S.sessionGeneration) {
        task.reading = false; S.taskReads = Math.max(0, S.taskReads - 1); renderTasks();
        const next = S.tasks.find((t) => t.serverId && !t.reading && !t.resultRead && ['success', 'failure', 'unknown'].includes(t.remoteStatus));
        if (next) readTask(next);
      }
    }
  }
  function updateBackendTasks(data) {
    if (!Array.isArray(data.tasks)) return;
    const remote = data.tasks.slice(0, 64);
    for (const r of remote) {
      if (!validToken(r.id)) continue;
      let t = S.tasks.find((v) => v.serverId === r.id);
      if (!t) {
        const page = r.operation?.startsWith('container.') || r.operation === 'ha.action' ? 'containers' : r.operation?.startsWith('disk.') ? 'disks' : 'system';
        t = { id: ++S.taskSeq, serverId: r.id, operation: r.operation, title: text(r.operation), page, at: timestamp(r.time), params: '宿主未返回原请求参数', result: null };
        S.tasks.push(t);
      }
      if (t.resultRead && t.remoteStatus === r.status) continue;
      t.remoteStatus = r.status; t.resultRead = false;
      t.status = taskOutcome(r); t.result = r;
      if (['success', 'failure', 'unknown'].includes(r.status)) readTask(t);
    }
    for (const t of S.tasks) {
      if (t.serverId && !t.resultRead && !remote.some((r) => r.id === t.serverId)) {
        t.status = 'unknown'; t.result = { status: 'unknown', reason: '任务已不在宿主快照中；请主动读取结果，不自动重复提交。' };
        t.resultRead = true; settleTask(t, t.result);
      }
    }
    trimTasks(); renderTasks();
  }
  async function fetchMetrics() {
    if (!S.authenticated || S.metricsBusy || document.hidden) return; S.metricsBusy = true;
    const generation = S.sessionGeneration;
    try {
      const data = await api('/api/metrics');
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      if (data.version !== 1 || !Array.isArray(data.metrics)) throw new Error('指标协议不兼容，要求 version:1 与 metrics 数组。');
      S.metrics = { ...data, metrics: data.metrics.slice(0, 4096), history: Array.isArray(data.history) ? data.history.slice(-450) : [] };
      S.metricError = ''; updateMetricNodes();
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      S.metricError = error.message; updateMetricNodes();
    }
    finally { if (generation === S.sessionGeneration) { S.metricsBusy = false; updateGlobal(); } }
  }
  function fresh() {
    const t = timestamp(S.metrics?.sample_time);
    return !S.metricError && (!S.metrics?.status || S.metrics.status === 'ok') && t !== null && Date.now() - t <= METRIC_TTL && t - Date.now() <= 5000;
  }
  function metricReason(m) {
    if (S.metricError) return `采集请求失败：${S.metricError}`;
    if (!S.metrics) return '尚未收到指标快照';
    if (S.metrics.status && S.metrics.status !== 'ok') return text(S.metrics.reason, `采集状态：${S.metrics.status}`);
    if (!fresh()) return timestamp(S.metrics.sample_time) === null ? '采样时间未提供或无法解析' : '采样已过期或时钟异常；旧值不作为实时读数';
    if (!m) return '后端未提供该指标或未发现对应设备';
    if (!['ok', 'valid', 'available'].includes(String(m.status).toLowerCase())) return text(m.reason, `采集状态：${text(m.status, '未声明有效状态')}`);
    if (typeof m.value !== 'number' || !Number.isFinite(m.value)) return text(m.reason, '数据源未提供有效数字');
    return '';
  }
  function deviceKind(identity) {
    if (/(?:^|[._\s:/-])(?:npu|rknpu)(?:$|[._\s:/-])/i.test(identity)) return 'npu';
    if (/(?:^|[._\s:/-])(?:gpu|mali|panthor)(?:$|[._\s:/-])/i.test(identity)) return 'gpu';
    if (/(?:^|[._\s:/-])(?:cpu[0-9]*|cpufreq|policy[0-9]+|bigcore[0-9]*|littlecore)(?:$|[._\s:/-])/i.test(identity)) return 'cpu';
    return '';
  }
  function metricKind(m) {
    const zone = String(m.id).replace(/^thermal\./, '');
    const thermalType = obj(obj(S.metrics?.info).thermal_types)[zone];
    return deviceKind(`${m.id} ${m.device || ''} ${text(thermalType, '')}`);
  }
  function metricReading(m) {
    const unit = text(m?.unit, '');
    const value = typeof m?.value === 'number' ? m.value : null;
    if (value === null) return { value: null, unit };
    if (unit === 'Hz') return { value: value / 1000000, unit: 'MHz' };
    if (unit === 'kHz') return { value: value / 1000, unit: 'MHz' };
    if (unit === 'B' || unit === 'bytes') {
      const abs = Math.abs(value);
      if (abs >= 1024 ** 3) return { value: value / 1024 ** 3, unit: 'GiB' };
      if (abs >= 1024 ** 2) return { value: value / 1024 ** 2, unit: 'MiB' };
      if (abs >= 1024) return { value: value / 1024, unit: 'KiB' };
      return { value, unit: 'B' };
    }
    if (unit === 'bytes/s') {
      const abs = Math.abs(value);
      if (abs >= 1024 ** 2) return { value: value / 1024 ** 2, unit: 'MiB/s' };
      if (abs >= 1024) return { value: value / 1024, unit: 'KiB/s' };
      return { value, unit: 'B/s' };
    }
    return { value, unit };
  }
  function readingLabel(m) {
    if (metricReason(m)) return 'N/A';
    const r = metricReading(m);
    return `${number(r.value)}${r.unit ? ` ${r.unit}` : ''}`;
  }
  function findMetric(pattern, { device, kind } = {}) {
    return S.metrics?.metrics.find((m) => pattern.test(String(m.id)) && (device === undefined || String(m.device || '') === String(device)) && (!kind || metricKind(m) === kind)) || null;
  }
  function metricCard(title, pattern, { device, kind, missingReason, unit, pairPattern } = {}) {
    const p = node('section', 'panel metric-card');
    p.dataset.metricPattern = pattern.source;
    if (device !== undefined) p.dataset.metricDevice = String(device);
    if (kind) p.dataset.metricKind = kind;
    if (missingReason) p.dataset.missingReason = missingReason;
    if (unit) p.dataset.metricUnit = unit;
    if (pairPattern) p.dataset.metricPairPattern = pairPattern.source;
    append(p, node('h3', 'metric-label', title), node('div', 'metric-value'), node('div', 'metric-meta'), node('div', 'metric-reason'));
    updateMetricCard(p); return p;
  }
  function updateMetricCard(p) {
    const m = findMetric(new RegExp(p.dataset.metricPattern, 'i'), { device: p.dataset.metricDevice, kind: p.dataset.metricKind });
    const reason = !m && fresh() && p.dataset.missingReason ? p.dataset.missingReason : metricReason(m);
    const reading = metricReading(m);
    const value = p.querySelector('.metric-value');
    const parts = [reason ? 'N/A' : `${number(reading.value)}${reading.unit || p.dataset.metricUnit || '' ? ` ${reading.unit || p.dataset.metricUnit || ''}` : ''}`];
    if (p.dataset.metricPairPattern && m) {
      const pair = findMetric(new RegExp(p.dataset.metricPairPattern, 'i'), { device: p.dataset.metricDevice, kind: p.dataset.metricKind });
      if (pair && pair.id !== m.id) parts.push(readingLabel(pair));
    }
    value.replaceChildren(node('span', '', parts.join(' / ')), node('span', 'metric-unit', ''));
    p.querySelector('.metric-meta').textContent = `${text(m?.device, '设备未提供')} · ${text(m?.source, '来源未提供')} · ${time(S.metrics?.sample_time)}`;
    p.querySelector('.metric-reason').textContent = reason || text(m.reason, '');
  }
  function npuSummary() {
    const cores = S.metrics?.metrics.filter((m) => /^npu\.core[0-9]+$/.test(m.id) && !metricReason(m)) || [];
    if (!cores.length) return { value: null, reason: metricReason(null) };
    const busiest = cores.reduce((max, m) => m.value > max.value ? m : max);
    const complete = [0, 1, 2].every((id) => cores.some((m) => m.id === `npu.core${id}`));
    return { value: busiest.value, core: busiest.id.slice('npu.core'.length), reason: `${complete ? '三核有效' : '核心数据不完整，仅比较已报告核心'}；不是 NPU 整体利用率` };
  }
  function npuSummaryCard() {
    const p = panel('NPU · 最忙核心（非整体利用率）'); p.dataset.npuSummary = '';
    append(p, node('div', 'metric-value'), node('div', 'metric-reason')); updateNPUSummary(p); return p;
  }
  function updateNPUSummary(p) {
    const summary = npuSummary();
    p.querySelector('.metric-value').textContent = summary.value === null ? 'N/A' : `Core ${summary.core} · ${number(summary.value)} %`;
    p.querySelector('.metric-reason').textContent = summary.reason;
  }
  function diskUsageCard() {
    const p = node('section', 'panel metric-card'); p.dataset.diskUsage = '';
    append(p, node('h3', 'metric-label', '数据盘已用'), node('div', 'metric-value'), node('div', 'metric-meta'), node('div', 'metric-reason'));
    updateDiskCard(p); return p;
  }
  function updateDiskCard(p) {
    const disks = list(S.state?.disks);
    const disk = disks.find((d) => d.id === 'data') || disks[0];
    const value = p.querySelector('.metric-value');
    if (!disk) {
      value.replaceChildren(node('span', '', 'N/A'), node('span', 'metric-unit', ''));
      p.querySelector('.metric-meta').textContent = S.stateError ? '状态获取失败' : '后端未提供磁盘容量';
      p.querySelector('.metric-reason').textContent = S.stateError ? S.stateError : '';
      return;
    }
    const valid = typeof disk.used_percent === 'number' && Number.isFinite(disk.used_percent);
    value.replaceChildren(node('span', '', valid ? `${number(disk.used_percent)} %` : 'N/A'), node('span', 'metric-unit', ''));
    p.querySelector('.metric-meta').textContent = `${text(disk.mount || disk.id, '数据盘')} · 已用 ${bytesLabel(disk.used_bytes)} / ${bytesLabel(disk.total_bytes)}`;
    p.querySelector('.metric-reason').textContent = valid ? '' : text(disk.reason, '未提供使用率');
  }
  function updateMetricNodes() {
    const hardware = $('hardware-readings');
    if (hardware && !hardware.contains(document.activeElement) && !hardware.querySelector('[data-paused="true"]') && hardware.dataset.identity !== hardwareIdentity()) renderHardwareReadings(hardware);
    document.querySelectorAll('[data-npu-summary]').forEach(updateNPUSummary);
    document.querySelectorAll('[data-metric-pattern]').forEach(updateMetricCard);
    document.querySelectorAll('[data-disk-usage]').forEach(updateDiskCard);
    const body = $('metric-table-body');
    if (body) renderMetricRows(body);
    document.querySelectorAll('[data-trend-pattern]').forEach(updateTrend);
  }
  function serviceMatch(id) {
    return Array.isArray(S.state?.services) ? S.state.services.find((s) => s.id === id) || null : null;
  }
  function serviceStatus(s) { return s?.status || 'unknown'; }
  function dockerAvailable() {
    const docker = serviceMatch('docker');
    return docker ? ['running', 'active', 'online', 'available', 'ok', 'healthy'].includes(String(serviceStatus(docker))) : null;
  }
  function healthKind(value) {
    const raw = String(value ?? '').toLowerCase();
    if (['running', 'active', 'online', 'available', 'ok', 'healthy', 'success', 'succeeded', 'completed'].includes(raw)) return 'good';
    if (['failed', 'failure', 'error', 'offline', 'unavailable', 'unhealthy', 'inactive', 'stopped', 'exited'].includes(raw)) return 'bad';
    return 'warn';
  }
  function pill(kind, label, title) {
    const p = node('span', `pill ${kind}`);
    p.append(node('i', 'dot'), node('span', '', label));
    if (title) p.title = title;
    return p;
  }
  function chip(kind, label, title) {
    const c = node('span', `chip ${kind}`);
    c.append(node('i', 'dot'), node('span', '', label));
    if (title) c.title = title;
    return c;
  }
  function overallHealth() {
    if (S.stateError) return { kind: 'bad', label: '状态获取失败', detail: S.stateError };
    if (!S.state) return { kind: 'unknown', label: '正在获取状态', detail: '' };
    const services = list(S.state.services);
    if (!services.length) return { kind: 'unknown', label: '状态未知', detail: '后端未提供组件状态' };
    const bad = []; const warn = [];
    services.forEach((s) => { const kind = healthKind(serviceStatus(s)); if (kind === 'bad') bad.push(s.id); else if (kind === 'warn') warn.push(s.id); });
    if (bad.length) return { kind: 'bad', label: `${bad.length} 个组件异常`, detail: bad.join('、') };
    if (warn.length) return { kind: 'warn', label: '部分组件状态未知', detail: warn.join('、') };
    return { kind: 'good', label: '运行正常', detail: '' };
  }
  function updateGlobal() {
    const host = obj(S.state?.host);
    $('hostname').textContent = text(host.hostname, 'Rock 5B');
    const version = $('host-version');
    const versionText = text(host.os_version || host.os, '');
    version.textContent = versionText; version.hidden = !versionText;
    const status = $('global-status');
    const overall = overallHealth();
    const components = [['HA', 'core'], ['Supervisor', 'supervisor'], ['Docker', 'docker']].map(([label, id]) => {
      const s = serviceMatch(id);
      return chip(s ? healthKind(serviceStatus(s)) : 'warn', `${label} ${s ? statusLabel(serviceStatus(s)) : '未知'}`);
    });
    status.replaceChildren(pill(overall.kind, overall.label, overall.detail), ...components);
    $('freshness').textContent = fresh() ? `采样 ${clock(S.metrics.sample_time)}${S.demo ? ' · 演示' : ''}` : S.metrics ? '采样已过期' : '等待采样';
    $('state-time').textContent = S.stateAt ? `状态获取于 ${time(S.stateAt)}` : '尚未获取状态';
    const messages = [S.stateError ? `状态获取失败：${S.stateError}。页面中的状态可能陈旧。` : '', S.metricError || (S.metrics?.status && S.metrics.status !== 'ok') ? `监控降级：${metricReason(null)}` : '', !S.csrf && S.authenticated ? '会话未提供 CSRF，写操作不可用；只读快照仍可查看。' : ''].filter(Boolean);
    $('connection-banner').hidden = messages.length === 0; $('connection-banner').textContent = messages.join(' ');
  }
  function navigate(focus = true) {
    const requested = location.hash.slice(1).split('?')[0]; const page = Object.hasOwn(PAGES, requested) ? requested : 'overview';
    if (S.page === 'terminal' && page !== 'terminal' && (S.terminal.ws || S.terminal.connecting)) closeTerminal('离开终端页，连接已关闭；请核对后端 PTY 回收结果。');
    S.page = page;
    if (!S.authenticated) return;
    document.querySelectorAll('nav [data-page]').forEach((a) => { if (a.dataset.page === page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    setSidebarOpen(false);
    renderPage(); if (focus) $('main').focus({ preventScroll: true });
  }
  function renderPage() {
    if (!S.authenticated) return;
    const [title, description] = PAGES[S.page];
    $('page-title').textContent = title; $('page-description').textContent = description;
    document.title = `${title} · Rock 5B 宿主管理`;
    if (S.page === 'terminal' && $('terminal-viewport')) return;
    disposeSSH?.(); disposeSSH = null;
    const root = $('page-content'); root.replaceChildren(); root.setAttribute('aria-busy', 'false');
    if (!S.state && !['terminal', 'logs', 'files'].includes(S.page)) root.append(note(S.stateError || '正在获取状态；以下 N/A 不是零值。', S.stateError ? 'warning' : ''));
    const renderers = { overview: renderOverview, system: renderSystem, access: renderAccess, hardware: renderHardware, containers: renderContainers, disks: renderDisks, backups: renderBackups, files: renderFiles, logs: renderLogs, terminal: renderTerminal, settings: renderSettings };
    renderers[S.page](root);
  }

  const FILE_TRANSFER_LIMIT = 8 * 1024 * 1024;
  function bytesLabel(value) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return 'N/A';
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']; let n = value; let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    return `${n.toLocaleString('zh-CN', { maximumFractionDigits: i ? 1 : 0 })} ${units[i]}`;
  }
  function b64ToBytes(value) {
    const raw = atob(value); const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
    return out;
  }
  function bytesToB64(bytes) {
    let raw = ''; const step = 32768;
    for (let i = 0; i < bytes.length; i += step) raw += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    return btoa(raw);
  }
  function hexDigest(buffer) { return Array.from(new Uint8Array(buffer)).map((b) => b.toString(16).padStart(2, '0')).join(''); }
  function joinPath(dir, name) { return dir ? `${dir}/${name}` : name; }
  function filesRootInfo(id) { return S.files.roots.find((r) => r.id === id) || {}; }
  function filesMessage(message, kind = '') { S.files.message = message; S.files.messageKind = kind; }

  async function fileRequest(name, params) {
    if (!S.authenticated) throw new Error('请先登录独立管理器。');
    const data = await api(`/api/files/${name}`, 'POST', params);
    const result = obj(data.result);
    if (!Object.keys(result).length) throw new Error('接口缺少 result 对象，文件操作结果待确认。');
    return result;
  }
  async function filesLoadRoots() {
    const f = S.files;
    try {
      const data = await api('/api/files/roots', 'GET');
      f.roots = list(obj(data.result).roots);
      if (f.roots.length && !f.roots.some((r) => r.id === f.root)) f.root = f.roots[0].id;
      f.error = '';
    } catch (error) { f.error = error.message; }
  }
  async function filesList(cursor = 0, append = false) {
    const f = S.files; f.busy = true; f.error = ''; renderPage();
    try {
      const result = await fileRequest('list', { root: f.root, path: f.path, cursor, limit: 200, show_hidden: f.showHidden });
      if (result.ok !== true) throw new Error(text(result.reason, '目录读取失败'));
      const entries = list(result.entries);
      f.entries = append ? f.entries.concat(entries) : entries;
      f.total = typeof result.total === 'number' ? result.total : f.entries.length;
      f.nextCursor = typeof result.next_cursor === 'number' ? result.next_cursor : null;
    } catch (error) { f.error = error.message; if (!append) f.entries = []; }
    finally { f.busy = false; renderPage(); }
  }
  async function filesOpen(root, path) {
    const f = S.files; f.busy = true; renderPage();
    try {
      const r = await fileRequest('read', { root, path });
      if (r.ok !== true) throw new Error(text(r.reason, '读取失败'));
      if (r.text !== true) {
        f.editor = { root, path, readOnlyView: true, reason: text(r.reason, '该文件不可编辑，仅可下载'), size: r.size };
      } else {
        const decoded = new TextDecoder('utf-8', { fatal: true }).decode(b64ToBytes(r.content));
        const content = (r.bom ? '﻿' : '') + decoded;
        f.editor = { root, path, content, original: content, sha256: r.sha256, mtime_ns: r.mtime_ns, newline: r.newline, dirty: false, create: false, editable: r.editable === true && r.readonly !== true, size: r.size, readOnlyView: false };
      }
      filesMessage('');
    } catch (error) { filesMessage(error.message, 'danger'); f.editor = null; }
    finally { f.busy = false; renderPage(); }
  }
  async function filesSave() {
    const f = S.files; const ed = f.editor;
    if (!ed || ed.readOnlyView || !ed.editable) return;
    const bytes = new TextEncoder().encode(ed.content);
    if (bytes.length > MAX_TEXT) { filesMessage('文本超过 256 KiB 编辑上限，未保存', 'danger'); renderPage(); return; }
    const info = filesRootInfo(ed.root);
    const params = { root: ed.root, path: ed.path, content: bytesToB64(bytes) };
    if (info.vfat) {
      if (!await confirmAction('写入 boot 分区', 'boot 为 vfat 引导分区，写入可能影响启动。确认已备份并核对目标文件。', { path: ed.path })) return;
      params.confirm = true;
    }
    if (ed.create) params.create = true;
    else { params.expected_sha256 = ed.sha256; if (typeof ed.mtime_ns === 'number') params.expected_mtime_ns = ed.mtime_ns; }
    f.busy = true; renderPage();
    try {
      const r = await fileRequest('save', params);
      if (r.ok === true) {
        ed.sha256 = r.sha256; ed.mtime_ns = r.mtime_ns; ed.original = ed.content; ed.dirty = false; ed.create = false; ed.size = r.size;
        filesMessage('已保存'); announce('文件已保存');
        await filesList();
      } else if (r.conflict) { filesMessage(text(r.reason, '文件已被其他进程修改；请重新加载后再保存'), 'danger'); }
      else { filesMessage(text(r.reason, '保存被拒绝'), 'danger'); }
    } catch (error) { filesMessage(error.message, 'danger'); }
    finally { f.busy = false; renderPage(); }
  }
  async function filesDownload(root, path) {
    const f = S.files;
    if (!S.csrf) { filesMessage('会话未提供 CSRF，下载不可用', 'danger'); renderPage(); return; }
    filesMessage('正在下载…'); renderPage();
    try {
      const response = await fetch('/api/files/download', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': S.csrf, Accept: 'application/octet-stream' }, body: JSON.stringify({ root, path }), credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
      if (response.status === 401) { expireSession(); throw new Error('会话已过期，请重新登录'); }
      if (!response.ok) {
        let message = `下载失败：HTTP ${response.status}`;
        try { message = text(obj(await response.json()).error, message); } catch { /* 非 JSON 错误体 */ }
        throw new Error(message);
      }
      const expected = Number(response.headers.get('Content-Length'));
      const reader = response.body.getReader(); const chunks = []; let bytes = 0;
      for (;;) {
        const part = await reader.read(); if (part.done) break;
        bytes += part.value.byteLength;
        if (bytes > FILE_TRANSFER_LIMIT) { await reader.cancel(); throw new Error('下载超过 8 MiB 限额，已停止'); }
        chunks.push(part.value);
      }
      if (Number.isFinite(expected) && bytes !== expected) throw new Error('下载不完整（长度与服务端声明不符）；文件可能已变化，请重试');
      const name = path.split('/').pop() || 'download';
      const url = URL.createObjectURL(new Blob(chunks, { type: 'application/octet-stream' }));
      const a = node('a'); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      filesMessage(`已下载 ${name}（${bytesLabel(bytes)}）`);
    } catch (error) { filesMessage(error.message, 'danger'); }
    renderPage();
  }
  async function filesUpload(file) {
    const f = S.files;
    if (!file) return;
    const name = file.name;
    if (!name || name.length > 255 || name === '.' || name === '..' || /[/\\\u0000-\u001f]/.test(name)) { filesMessage('文件名无效', 'danger'); renderPage(); return; }
    if (file.size > FILE_TRANSFER_LIMIT) { filesMessage('文件超过 8 MiB 上传上限', 'danger'); renderPage(); return; }
    if (f.entries.some((e) => e.name === name)) { filesMessage('目标已存在；上传不覆盖，请先重命名或删除', 'danger'); renderPage(); return; }
    const info = filesRootInfo(f.root);
    if (info.readonly) { filesMessage('该 root 只读', 'danger'); renderPage(); return; }
    const path = joinPath(f.path, name);
    if (info.vfat && !await confirmAction('上传到 boot 分区', 'boot 为 vfat 引导分区，写入可能影响启动。确认已备份并核对目标文件。', { path })) return;
    f.upload = { name, progress: 0 }; renderPage();
    try {
      const buffer = await file.arrayBuffer();
      const digest = hexDigest(await crypto.subtle.digest('SHA-256', buffer));
      const begin = await fileRequest('upload', { phase: 'begin', root: f.root, path, size: file.size, sha256: digest, ...(info.vfat ? { confirm: true } : {}) });
      if (begin.ok !== true) throw new Error(text(begin.reason, '上传开始被拒绝'));
      const token = begin.token;
      const chunkLimit = typeof begin.chunk_limit === 'number' && begin.chunk_limit > 0 ? begin.chunk_limit : 262144;
      let offset = 0;
      while (offset < buffer.byteLength) {
        const slice = new Uint8Array(buffer.slice(offset, offset + chunkLimit));
        const r = await fileRequest('upload', { phase: 'chunk', token, offset, data: bytesToB64(slice) });
        if (r.ok !== true || typeof r.offset !== 'number') throw new Error(text(r.reason, '上传分块失败'));
        offset = r.offset; f.upload.progress = offset; renderPage();
      }
      const fin = await fileRequest('upload', { phase: 'finish', token });
      if (fin.ok !== true) throw new Error(text(fin.reason, '上传完成被拒绝'));
      filesMessage(`已上传 ${name}`); announce(`已上传 ${name}`);
      await filesList();
    } catch (error) { filesMessage(error.message, 'danger'); }
    finally { f.upload = null; renderPage(); }
  }
  async function filesMutate(name, params, title, danger) {
    if (danger && !await confirmAction(title, danger, params)) return;
    const f = S.files; f.busy = true; renderPage();
    try {
      const r = await fileRequest(name, params);
      if (r.ok === true) {
        filesMessage(`${title}：完成`); announce(`${title}：完成`);
        if (f.editor && (f.editor.path === params.path || f.editor.path === params.new_path)) f.editor = null;
        await filesList();
      } else { filesMessage(text(r.reason, `${title}被拒绝`), 'danger'); }
    } catch (error) { filesMessage(error.message, 'danger'); }
    finally { f.busy = false; renderPage(); }
  }
  function filesVfatConfirm(info, params, title) {
    if (!info.vfat) return Promise.resolve(true);
    return confirmAction(title, 'boot 为 vfat 引导分区，写入可能影响启动。确认已备份并核对目标。', params).then((ok) => { if (ok) params.confirm = true; return ok; });
  }

  function renderFiles(root) {
    const f = S.files;
    if (!f.rootsLoaded) { f.rootsLoaded = true; filesLoadRoots().then(() => { if (S.page === 'files') filesList(); }); }
    const info = filesRootInfo(f.root);
    const writable = info.readonly !== true;
    const toolbar = node('div', 'toolbar');
    const rootSelect = select(f.roots.map((r) => [r.id, `${r.id} · ${r.path}${r.readonly ? '（只读）' : ''}`]), f.root);
    rootSelect.addEventListener('change', () => { f.root = rootSelect.value; f.path = ''; f.editor = null; f.renaming = null; filesMessage(''); filesList(); });
    toolbar.append(field('Root', rootSelect));
    const hidden = input('checkbox'); hidden.checked = f.showHidden;
    hidden.addEventListener('change', () => { f.showHidden = hidden.checked; filesList(); });
    toolbar.append(field('显示隐藏项', hidden, 'compact'));
    toolbar.append(button('刷新目录', () => filesList(), '', f.busy));
    root.append(toolbar);
    if (info.description) root.append(node('p', 'small muted', info.description));
    const crumbs = node('div', 'toolbar');
    crumbs.append(button(f.root || 'root', () => { f.path = ''; f.editor = null; filesList(); }, 'small-button'));
    let acc = '';
    f.path.split('/').filter(Boolean).forEach((part) => {
      acc = joinPath(acc, part);
      const target = acc;
      crumbs.append(node('span', 'muted', '/'), button(part, () => { f.path = target; f.editor = null; filesList(); }, 'small-button'));
    });
    root.append(crumbs);
    if (f.error) root.append(note(f.error, 'danger'));
    if (f.message) root.append(note(f.message, f.messageKind));
    if (f.upload) root.append(note(`正在上传 ${f.upload.name}：${bytesLabel(f.upload.progress)} / 已发送分块；请勿关闭页面。`));

    const listing = panel('目录内容', statusBadge(f.busy ? 'running' : 'ok', f.busy ? '读取中 · ' : `${f.total} 项 · `));
    if (f.busy && !f.entries.length) listing.append(empty('正在读取目录…'));
    else if (!f.entries.length) listing.append(empty(f.error ? '目录不可用' : '空目录'));
    else {
      const rows = f.entries.map((e) => {
        const path = joinPath(f.path, e.name);
        const nameCell = e.type === 'dir' ? button(e.name, () => { f.path = path; f.editor = null; f.renaming = null; filesList(); }, 'small-button') : node('span', 'mono', e.name);
        const typeLabel = { dir: '目录', file: '文件', symlink: '符号链接', other: '特殊文件' }[e.type] || e.type;
        const actions = [];
        if (e.type === 'file') {
          actions.push(button('编辑', () => filesOpen(f.root, path), 'small-button'));
          actions.push(button('下载', () => filesDownload(f.root, path), 'small-button'));
        } else if (e.type === 'dir') {
          actions.push(button('进入', () => { f.path = path; f.editor = null; f.renaming = null; filesList(); }, 'small-button'));
        } else if (e.type === 'symlink') {
          actions.push(node('span', 'small muted', `→ ${text(e.target, '未知')}（不跟随）`));
        }
        if (writable && (e.type === 'file' || e.type === 'dir')) {
          actions.push(button('重命名', () => { f.renaming = { path, value: e.name }; renderPage(); }, 'small-button'));
          actions.push(button('删除', () => filesMutate('delete', { root: f.root, path, confirm: true }, `删除 ${e.name}`, e.type === 'dir' ? '仅删除空目录；不会递归删除内容。确认目标正确。' : '删除后无法通过网页恢复；确认已备份。'), 'small-button'));
        }
        return [nameCell, typeLabel, e.type === 'dir' ? '—' : bytesLabel(e.size), time(typeof e.mtime_ns === 'number' ? e.mtime_ns / 1e9 : null), append(node('div', 'row-actions'), actions)];
      });
      listing.append(table(['名称', '类型', '大小', '修改时间', '操作'], rows, '目录条目；符号链接与特殊文件不可编辑', 'files-table'));
      if (f.nextCursor !== null) listing.append(button('加载更多', () => filesList(f.nextCursor, true), '', f.busy));
    }
    root.append(listing);

    if (f.renaming) {
      const renamePanel = panel('重命名');
      const nameInput = input('text', f.renaming.value, 255);
      renamePanel.append(field('新名称（同一 root 内相对路径）', nameInput));
      const target = f.renaming.path;
      renamePanel.append(append(node('div', 'dialog-actions'),
        button('取消', () => { f.renaming = null; renderPage(); }),
        button('确认重命名', async () => {
          const value = nameInput.value.trim();
          if (!value || value === '.' || value === '..' || value.startsWith('/') || value.split('/').some((p) => !p || p === '.' || p === '..')) { filesMessage('新名称无效', 'danger'); renderPage(); return; }
          const new_path = joinPath(f.path, value);
          const params = { root: f.root, path: target, new_path };
          if (!await filesVfatConfirm(info, params, '重命名 boot 分区条目')) return;
          f.renaming = null;
          await filesMutate('rename', params, '重命名');
        }, 'primary')));
      root.append(renamePanel);
    }

    if (writable) {
      const createPanel = panel('新建与上传');
      const folderInput = input('text', '', 255);
      const fileInput = input('text', '', 255);
      createPanel.append(append(node('div', 'toolbar'), field('新建文件夹', folderInput), button('创建文件夹', async () => {
        const value = folderInput.value.trim();
        if (!value || value === '.' || value === '..' || value.startsWith('/') || value.split('/').some((p) => !p || p === '.' || p === '..')) { filesMessage('文件夹名无效', 'danger'); renderPage(); return; }
        const params = { root: f.root, path: joinPath(f.path, value) };
        if (!await filesVfatConfirm(info, params, '在 boot 分区创建文件夹')) return;
        await filesMutate('mkdir', params, '创建文件夹');
      }, '', f.busy)));
      createPanel.append(append(node('div', 'toolbar'), field('新建文本文件', fileInput), button('创建并编辑', () => {
        const value = fileInput.value.trim();
        if (!value || value === '.' || value === '..' || value.startsWith('/') || value.includes('/') || /[\u0000-\u001f]/.test(value)) { filesMessage('文件名无效', 'danger'); renderPage(); return; }
        if (f.entries.some((e) => e.name === value)) { filesMessage('目标已存在', 'danger'); renderPage(); return; }
        f.editor = { root: f.root, path: joinPath(f.path, value), content: '', original: null, dirty: true, create: true, editable: true, readOnlyView: false, size: 0 };
        filesMessage(''); renderPage();
      }, '', f.busy)));
      const uploadInput = input('file'); uploadInput.accept = '*/*';
      uploadInput.addEventListener('change', () => { const file = uploadInput.files && uploadInput.files[0]; uploadInput.value = ''; filesUpload(file); });
      createPanel.append(field('上传文件（≤ 8 MiB，不覆盖已有文件）', uploadInput));
      createPanel.append(node('p', 'small muted', '上传按 256 KiB 分块并校验 SHA-256；boot 分区写入需额外确认。大文件请使用终端。'));
      root.append(createPanel);
    }

    const ed = f.editor;
    if (ed) {
      const editorPanel = panel(ed.create ? `新建文件 · ${ed.path}` : `编辑 · ${ed.path}`, button('关闭', async () => {
        if (ed.dirty && !await confirmAction('放弃未保存修改', '关闭将丢弃当前编辑内容，不会写入宿主。', { path: ed.path })) return;
        f.editor = null; renderPage();
      }, 'small-button'));
      if (ed.readOnlyView) {
        editorPanel.append(note(ed.reason, 'warning'));
        editorPanel.append(button('下载该文件', () => filesDownload(ed.root, ed.path)));
      } else {
        const meta = kv([['大小', bytesLabel(ed.size)], ['换行', text(ed.newline, 'N/A')], ['SHA-256', ed.sha256 ? `${ed.sha256.slice(0, 16)}…` : '新文件'], ['状态', ed.dirty ? '未保存' : '已同步']]);
        const statusValue = meta.lastElementChild;
        editorPanel.append(meta);
        if (!ed.editable) editorPanel.append(note('该文件不可编辑（只读 root 或硬链接）；可下载查看。', 'warning'));
        const area = node('textarea', 'file-editor'); area.value = ed.content; area.spellcheck = false;
        area.setAttribute('aria-label', `文件内容 ${ed.path}`);
        const saveButton = button(ed.create ? '创建文件' : '保存', () => filesSave(), 'primary', !ed.editable || (!ed.dirty && !ed.create) || f.busy);
        area.addEventListener('input', () => {
          ed.content = area.value; ed.dirty = ed.create || area.value !== ed.original;
          if (statusValue) statusValue.textContent = ed.dirty ? '未保存' : '已同步';
          saveButton.disabled = !ed.editable || (!ed.dirty && !ed.create) || f.busy;
        });
        editorPanel.append(area, append(node('div', 'dialog-actions'), saveButton));
        editorPanel.append(node('p', 'small muted', '保存使用乐观并发校验：若文件已被其他进程修改，服务端拒绝覆盖并提示重新加载。文本上限 256 KiB，UTF-8。'));
      }
      root.append(editorPanel);
    }
  }

  function repairPanel() {
    const supervisor = serviceMatch('supervisor');
    const core = serviceMatch('core');
    const output = node('div');
    const suggestions = node('div');
    const p = panel('故障修复 · Supervisor / Core / 官方建议');
    p.append(kv([
      ['Supervisor', `${serviceStatus(supervisor)} · ${text(supervisor?.reason, '未提供原因')}`],
      ['Core', `${serviceStatus(core)} · ${text(core?.reason, '未提供原因')}`]
    ]));
    const supervisorStatus = serviceStatus(supervisor);
    if (supervisor && !['active', 'running'].includes(supervisorStatus)) {
      p.append(note(`Supervisor 当前为 ${supervisorStatus}。先执行“修复 / 重启 Supervisor”：后端会清除 failed / start-limit 状态并重启 haos-supervisor.service；恢复后再处理 Core。`, 'warning'));
    }
    const allowed = !!S.csrf && S.authenticated;
    const canSupervisorRestart = haAllowed(supervisor, 'supervisor', 'restart') && allowed;
    const canSupervisorRepair = haAllowed(supervisor, 'supervisor', 'repair') && allowed;
    const canCoreStart = haAllowed(core, 'core', 'start') && allowed;
    const canCoreRestart = haAllowed(core, 'core', 'restart') && allowed;
    const canCoreCheck = haAllowed(core, 'core', 'check') && allowed;
    const loadRepair = button('读取官方修复建议', async () => {
      loadRepair.disabled = true;
      try {
        S.repair.result = await action('repair.status', {}, '读取官方修复建议');
        S.repair.at = Date.now(); S.repair.error = '';
      } catch (error) { S.repair.error = error.message; }
      finally { loadRepair.disabled = !allowed; drawSuggestions(); }
    }, 'small-button', !allowed);
    const drawSuggestions = () => {
      suggestions.replaceChildren();
      if (S.repair.error) { suggestions.append(note(S.repair.error, 'danger')); return; }
      const result = obj(S.repair.result);
      if (!result.ok) { suggestions.append(empty('尚未读取官方修复建议。')); return; }
      const issues = list(result.issues);
      const rows = list(result.suggestions);
      suggestions.append(note(`官方 ha resolution info：${issues.length} 项问题；${rows.length} 项建议 · ${time(S.repair.at)}`));
      if (issues.length) suggestions.append(table(['问题 ID', '类型', '上下文', '关联对象'], issues.slice(0, 12).map((i) => [text(i.issue_id || i.uuid), text(i.type), text(i.context), text(i.reference || i.description)])));
      if (!rows.length) { suggestions.append(empty('官方未返回可应用的修复建议；可运行 Supervisor 健康检查或修复 Supervisor 后复查。')); return; }
      const apply = (id, title) => runAt(output, 'repair.apply', { suggestion_id: id, confirm: true },
        `应用官方修复建议 · ${title || id}`,
        `将提交建议 ${id} 并调用官方 ha resolution suggestion apply。可能重启受管容器或修改 Supervisor 状态；请确认已备份并了解该建议的影响，应用后重新读取建议与状态；结果未知时不要连续重复提交。`);
      suggestions.append(table(['建议 ID', '类型', '上下文 / 说明', '操作'], rows.map((s) => {
        const id = String(s.suggestion_id || s.uuid || '');
        return [id, text(s.type), text(s.title || s.description || `${text(s.context)}${s.reference ? ` / ${text(s.reference)}` : ''}`), button('应用建议', async () => {
          await apply(id, s.type);
          await loadRepair();
          await fetchState(true);
        }, 'small-button', !allowed || !/^[A-Za-z0-9_-]{4,64}$/.test(id))];
      })));
      suggestions.append(note('建议列表来自官方 ha resolution CLI；应用建议不等同于修复完成，需复查 issues、日志与组件状态。'));
    };
    const actions = node('div', 'toolbar');
    actions.append(
      button('修复 / 重启 Supervisor', async () => {
        await runAt(output, 'ha.action', { target: 'supervisor', action: 'restart' }, '修复 Supervisor',
          '先清除 haos-supervisor.service 的 failed / start-limit 状态，再重启 Supervisor 服务。会中断 Supervisor 管理的容器；若容器或镜像损坏，启动脚本可能重新拉取镜像。结果未知时不要连续重复提交，先刷新状态并查看 Supervisor 日志。');
      }, 'primary', !canSupervisorRestart),
      button('修复 Supervisor 仓库 / 容器', async () => {
        await runAt(output, 'ha.action', { target: 'supervisor', action: 'repair' }, '修复 Supervisor 仓库 / 容器',
          '调用官方 ha supervisor repair：清理未被使用的容器、镜像、构建缓存与卷，并修复插件、应用、Core 与 Supervisor 的本地镜像。不会绕过 Supervisor token；完成后回读 Supervisor 的运行与健康状态，结果未知时先核对日志。');
      }, '', !canSupervisorRepair),
      button('检查 Core 配置', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'check' }, '检查 Core 配置');
      }, '', !canCoreCheck),
      button('启动 Core', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'start' }, '启动 Home Assistant Core',
          '仅在 Supervisor 与 HA CLI 可用时执行；会启动 Core 容器并等待实际状态回读。');
      }, '', !canCoreStart),
      button('重启 Core', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'restart' }, '重启 Home Assistant Core',
          '会中断 Home Assistant Core 服务并等待实际状态回读；请先确认配置与备份。');
      }, '', !canCoreRestart),
      button('Supervisor 健康检查', async () => {
        await runAt(output, 'repair.check', { action: 'healthcheck' }, 'Supervisor 健康检查');
        await loadRepair();
      }, '', !allowed),
      loadRepair,
      button('刷新状态', async () => { await fetchState(true); }, 'small-button')
    );
    const advanced = node('div', 'toolbar');
    advanced.append(
      button('Core 安全模式重启', async () => {
        await runAt(output, 'core.safe_restart', { confirm: true }, 'Core 安全模式重启',
          '将调用官方 ha core restart --safe-mode：自定义集成与加载项被禁用，仅保留核心功能，用于排查配置或集成导致的启动失败。会中断 Home Assistant 服务并等待实际运行状态回读；恢复正常需再次普通重启 Core。');
      }, '', !canCoreRestart),
      button('Supervisor 启动修复（重启 + repair + 回读）', async () => {
        await runAt(output, 'supervisor.recover', { confirm: true }, 'Supervisor 启动修复',
          '依次执行 Supervisor 重启、官方 ha supervisor repair，并回读全部系统容器运行状态。可能重建 Supervisor 容器或重新拉取镜像；结果未知时先核对日志与容器状态，不要连续重复提交。');
      }, '', !allowed)
    );
    p.append(actions, advanced, output, suggestions, note('修复顺序：先读取官方修复建议或修复 / 重启 Supervisor，再启动或重启 Core。后端仅调用官方 ha resolution / supervisor / core CLI 与现有 haos-supervisor.service，不直接操作受管容器。结果状态为 unknown 表示命令已返回但尚未证明就绪，请刷新状态与日志，不要自动重复。'));
    drawSuggestions();
    return p;
  }
  function slotsPanel() {
    const p = panel('A/B 启动槽位'); const output = node('div');
    const status = () => obj(obj(S.slots.result).status);
    const uboot = () => obj(obj(S.slots.result).uboot);
    const draw = () => {
      output.replaceChildren();
      if (S.slots.error) { output.append(note(S.slots.error, 'danger')); return; }
      if (!S.slots.result) { output.append(empty('尚未读取 A/B 槽位状态。')); return; }
      const st = status(), ub = uboot(), attempts = obj(ub.attempts), osInfo = obj(S.slots.result.os_info);
      const rows = list(st.slots).map((s) => [text(s.name), text(s.class), text(s.bootname), text(s.state), text(s.boot_status), text(s.device)]);
      output.append(kv([
        ['当前启动槽', text(st.booted, 'N/A')],
        ['RAUC booted / primary', `${text(st.booted_raw || st.booted, 'N/A')} / ${text(st.boot_primary, 'N/A')}`],
        ['RAUC boot_status', text(st.boot_status, 'N/A')],
        ['OS 版本 / 待生效版本', `${text(osInfo.version, 'N/A')} / ${text(osInfo.version_pending, '无')}`],
        ['U-Boot BOOT_ORDER', text(ub.order, 'N/A')],
        ['剩余启动次数', `A: ${text(attempts.A, 'N/A')} · B: ${text(attempts.B, 'N/A')}`],
        ['当前槽 mark-good', ub.marked_good === true ? '是（3 次）' : ub.marked_good === false ? '否' : 'N/A'],
        ['切换条件', S.slots.result.switch_ready === true ? '允许' : `禁止 · ${text(S.slots.result.switch_reason, '原因未提供')}`]
      ]));
      if (rows.length) output.append(table(['槽位项', '类别', 'A/B', '状态', '启动状态', '设备'], rows));
      if (list(osInfo.boot_slots).length) output.append(table(['官方 boot_slots', '槽位', '状态', '启动状态', '版本'], list(osInfo.boot_slots).map((s) => [text(s.bootname), text(s.state), text(s.status), text(s.version)])));
      output.append(note('切换写入 U-Boot BOOT_ORDER 并立即重启；当前槽未 mark-good、RAUC 忙、已有待重启更新或目标槽剩余次数为 0 时后端拒绝。kernel/rootfs 为 A/B，但 boot/DTB/SPL 共享，不能承诺整盘回滚。', 'warning'));
    };
    const load = async () => {
      if (S.slots.busy || !S.csrf || !S.authenticated) return;
      S.slots.busy = true; sync();
      try {
        S.slots.result = await action('slots.status', {}, '读取 A/B 启动槽状态');
        S.slots.at = Date.now(); S.slots.error = '';
      } catch (error) { S.slots.error = error.message; }
      finally { S.slots.busy = false; sync(); draw(); }
    };
    const act = async (slot) => {
      const current = text(status().booted, '未知');
      const title = `切换到 ${slot} 槽并重启 · 高风险确认`;
      const message = `将把 U-Boot BOOT_ORDER 设为 "${slot} ${slot === 'A' ? 'B' : 'A'}"，并立即经公开 HA CLI 请求重启宿主，从 ${slot} 槽启动（当前 ${current} 槽）。须已 mark-good 且目标槽剩余次数 > 0。重启会中断管理页面和所有容器；Rock 5B 引导区更新后软重启可能卡死，必要时需断电上电。`;
      await runAt(output, 'slots.switch', { slot, confirm: true }, title, message);
    };
    const refresh = button('刷新槽位', load, 'small-button');
    const toA = button('切换到 A 槽并重启', () => act('A'), 'danger-button');
    const toB = button('切换到 B 槽并重启', () => act('B'), 'danger-button');
    const sync = () => {
      refresh.disabled = S.slots.busy || !S.csrf || !S.authenticated;
      const ready = S.slots.result?.ok === true && !S.demo && S.slots.result.switch_ready === true;
      const current = status().booted, attempts = obj(uboot().attempts);
      toA.disabled = S.slots.busy || !ready || current === 'A' || !(Number(attempts.A) > 0);
      toB.disabled = S.slots.busy || !ready || current === 'B' || !(Number(attempts.B) > 0);
    };
    p.append(append(node('div', 'toolbar'), refresh, toA, toB), output);
    sync(); draw(); if (!S.slots.at && S.authenticated) load();
    return p;
  }
  function hostPowerPanel() {
    const p = panel('宿主电源控制'); const output = node('div'); let busy = false;
    const act = async (action) => {
      if (busy || !S.csrf || !S.authenticated) return;
      const label = action === 'reboot' ? '重启宿主' : '关闭宿主';
      if (!await confirmAction(`${label} · 高风险确认`, `将调用官方 HA CLI 请求${label}。所有服务、容器和当前网页连接都会中断；请确认已备份并保留串口/本地救援。结果未知时不要连续提交，待重新上线后核对启动状态。`, { action, confirm: true })) return;
      busy = true; sync();
      try { await runAt(output, 'host.power', { action, confirm: true }, label); }
      finally { busy = false; sync(); }
    };
    const reboot = button('重启宿主', () => act('reboot'), 'danger-button', !S.csrf || !S.authenticated);
    const shutdown = button('关闭宿主', () => act('shutdown'), 'danger-button', !S.csrf || !S.authenticated);
    const sync = () => { reboot.disabled = shutdown.disabled = busy || !S.csrf || !S.authenticated; };
    append(p, note('重启 / 关机通过公开 HA CLI 提交，不等同于断电冷启动；操作会中断管理页面。', 'warning'), append(node('div', 'actions'), reboot, shutdown), output);
    return p;
  }
  function serviceControlPanel() {
    const p = panel('宿主服务控制'); const output = node('div');
    const names = { docker: 'Docker', ssh: 'SSH / Dropbear', ntp: 'NTP / timesyncd' };
    const services = list(S.state?.services).filter((s) => names[s.id]);
    if (!services.length) { p.append(empty('后端未提供可控制的宿主服务。')); return p; }
    const rows = services.map((s) => {
      const actions = Array.isArray(s.actions) ? s.actions : [];
      const controls = node('div', 'actions');
      [['start', '启动'], ['restart', '重启'], ['stop', '停止']].forEach(([action, label]) => {
        const allowed = actions.includes(action) && !!S.csrf && S.authenticated && !s.disabled && !s.readonly;
        controls.append(button(label, async () => {
          if (!await confirmAction(`${names[s.id]} · ${label}`, `将调用 systemctl ${action} ${s.id === 'ssh' ? 'dropbear' : s.id === 'ntp' ? 'systemd-timesyncd' : 'docker'}.service，可能中断对应服务。请确认影响范围，结果未知时不要自动重试。`, { service: s.id, action })) return;
          await runAt(output, 'service.action', { name: s.id, action, confirm: true }, `${names[s.id]} ${label}`);
        }, action === 'stop' ? 'danger-button' : 'small-button', !allowed));
      });
      return [text(s.id), statusBadge(serviceStatus(s)), text(s.reason), controls];
    });
    p.append(table(['服务', '状态', '原因', '允许操作'], rows), output);
    return p;
  }
  function renderOverview(root) {
    const host = obj(S.state?.host);
    const overall = overallHealth();
    const state = node('div', 'state-line');
    const meta = [text(host.board, ''), text(host.os_version || host.os, ''), host.kernel ? `内核 ${text(host.kernel)}` : '', host.uptime ? `已运行 ${text(host.uptime)}` : ''].filter(Boolean).join(' · ');
    state.append(
      pill(overall.kind, overall.label, overall.detail),
      node('span', 'state-text', overall.detail ? `异常组件：${overall.detail}` : S.state ? '所有组件状态正常。' : '正在获取宿主状态。'),
      node('span', 'state-meta', meta || '后端未提供宿主信息'));
    root.append(state);
    if (obj(host.config_import).warning) root.append(note(obj(host.config_import).warning, 'warning'));

    root.append(append(node('div', 'grid four'),
      metricCard('CPU 使用率', /^(cpu[._]usage|cpu[._]total[._]usage|cpu[._]total|cpu_usage_percent)$/i),
      metricCard('内存使用', /^(memory[._]used|memory[._]usage|memory_usage_percent|memory[._]used[._]percent)$/i, { pairPattern: /^(memory[._]used[._]percent|memory[._]usage_percent|memory_usage_percent)$/i }),
      diskUsageCard(),
      metricCard('CPU 温度', TEMPERATURE, { kind: 'cpu' })));
    root.append(append(node('div', 'grid two'), trend('CPU 使用率 · 近 15 分钟', /^(cpu[._]usage|cpu[._]total[._]usage|cpu[._]total|cpu_usage_percent)$/i), trend('CPU 温度 · 近 15 分钟', TEMPERATURE, { kind: 'cpu' })));

    const components = panel('组件状态', link('查看日志 →', 'logs'));
    const services = list(S.state?.services);
    if (!services.length) components.append(empty('后端未提供组件状态。'));
    else components.append(table(['组件', '状态', '版本', '说明', '日志'], services.map((s) => [text(s.id), statusBadge(serviceStatus(s)), text(s.version, '—'), text(s.reason, '—'), LOG_SOURCES.some(([id]) => id === s.id) ? button('查看日志', () => openLogs(s.id), 'small-button') : node('span', 'muted', '—')])));
    root.append(components);

    const maintenance = node('details', 'fold');
    append(maintenance, node('summary', '', '维护与修复'), append(node('div', 'fold-body'), repairPanel(), serviceControlPanel(), slotsPanel(), hostPowerPanel(), jobsPanel(), healthHistoryPanel(), repairHistoryPanel()));
    root.append(maintenance);

    const details = node('details', 'fold');
    const identityPanel = panel('宿主信息');
    identityPanel.append(identity([
      ['板型 / 主机名', `${text(host.board, '未提供板型')} / ${text(host.hostname)}`],
      ['系统 / 版本', `${text(host.os, '未提供')} / ${text(host.os_version || host.revision)}`],
      ['内核 / 架构', `${text(host.kernel)} / ${text(host.architecture)}`],
      ['运行时间', text(host.uptime, '未提供运行时间')],
      ...(host.slot ? [['启动槽位', text(host.slot)]] : [])]));
    if (host.reason) identityPanel.append(note(host.reason));
    const storage = panel('本地存储');
    const disks = list(S.state?.disks);
    storage.append(disks.length ? table(['标识', '挂载点', '容量', '已用', '使用率', '可用', '说明'], disks.map((d) => [
      text(d.id), text(d.mount), bytesLabel(d.total_bytes), bytesLabel(d.used_bytes),
      typeof d.used_percent === 'number' ? `${number(d.used_percent)} %` : 'N/A',
      bytesLabel(d.free_bytes), text(d.reason, '只读')])) : empty('后端未提供本地挂载容量。'));
    const audit = list(obj(S.state?.settings).audit);
    const auditPanel = audit.length ? append(panel('操作审计'), table(['时间', '对象 / 动作', '结果'], audit.slice(0, 10).map((a) => [time(a.time), `${text(a.target || 'host')} / ${text(a.operation)}`, statusBadge(a.status)]))) : null;
    append(details, node('summary', '', '技术细节'), append(node('div', 'fold-body'), identityPanel, storage, auditPanel));
    root.append(details);
  }
  function historyPoints(pattern, options = {}) {
    const history = Array.isArray(S.metrics?.history) ? S.metrics.history : [];
    const metric = findMetric(pattern, options) || history.flatMap((sample) => Array.isArray(sample.metrics) ? sample.metrics : []).find((m) => pattern.test(String(m.id)) && (!options.kind || metricKind(m) === options.kind));
    if (!metric) return [];
    const points = [];
    const add = (v, stamp) => {
      const t = timestamp(stamp);
      const valid = ['ok', 'valid', 'available'].includes(String(v.status || '').toLowerCase()) && typeof v.value === 'number' && Number.isFinite(v.value);
      if (t !== null && t >= Date.now() - 900000 && t <= Date.now() + 5000) points.push({ t, value: valid && v.unit === metric.unit ? metricReading(v).value : null, unit: metricReading(metric).unit, reason: text(v.reason, valid && v.unit === metric.unit ? '' : '采样无效或单位变化') });
    };
    history.forEach((sample) => {
      if (Array.isArray(sample.metrics)) {
        const m = sample.metrics.find((v) => v.id === metric.id);
        if (m) add(m, sample.sample_time);
        else add({ status: 'missing', value: null, reason: '该采样缺少设备指标' }, sample.sample_time);
      } else if (sample.id === metric.id && String(sample.device || '') === String(metric.device || '')) {
        if (Array.isArray(sample.points)) sample.points.slice(-900).forEach((p) => add(p, p.sample_time));
        else add(sample, sample.sample_time);
      }
    });
    return points.sort((a, b) => a.t - b.t).slice(-900);
  }
  function trend(title, pattern, { kind } = {}) {
    const pause = button('暂停趋势', () => {
      p.dataset.paused = p.dataset.paused === 'true' ? 'false' : 'true';
      pause.textContent = p.dataset.paused === 'true' ? '恢复趋势' : '暂停趋势';
      pause.setAttribute('aria-pressed', p.dataset.paused);
      if (p.dataset.paused !== 'true') updateTrend(p);
    }, 'small-button');
    pause.setAttribute('aria-pressed', 'false');
    const p = panel(title, pause); p.dataset.trendPattern = pattern.source;
    if (kind) p.dataset.trendKind = kind;
    append(p, node('div', 'trend-graphic'), node('p', 'chart-caption', '仅显示后端最近 15 分钟历史；无效与间断不插值。'));
    const details = node('details'); append(details, node('summary', '', '数值表与采样原因'), node('div', 'trend-table'));
    p.append(details); updateTrend(p); return p;
  }
  function updateTrend(p) {
    if (p.dataset.paused === 'true') return;
    const pattern = new RegExp(p.dataset.trendPattern, 'i'); const points = historyPoints(pattern, { kind: p.dataset.trendKind }); const valid = points.filter((v) => v.value !== null);
    const graphic = p.querySelector('.trend-graphic'); const tableTarget = p.querySelector('.trend-table');
    if (!valid.length) { graphic.replaceChildren(empty('N/A · 无有效历史样本。不会生成模拟曲线。')); tableTarget?.replaceChildren(note('历史样本缺失或协议未提供可用值。')); return; }
    const NS = 'http://www.w3.org/2000/svg';
    const svgNode = (tag, attributes) => { const n = document.createElementNS(NS, tag); Object.entries(attributes).forEach(([k, v]) => n.setAttribute(k, String(v))); return n; };
    const svg = svgNode('svg', { viewBox: '0 0 560 160', role: 'img', 'aria-label': `短期趋势，${valid.length} 个有效样本；具体数值见下方表格`, class: 'chart' });
    const max = Math.max(...valid.map((v) => v.value)); const min = Math.min(...valid.map((v) => v.value)); const range = max - min || Math.max(Math.abs(max) * .1, 1);
    const start = points[0].t; const end = Math.max(points[points.length - 1].t, start + 2000);
    const x = (t) => 48 + (t - start) / (end - start) * 500; const y = (v) => 132 - (v - min) / range * 108;
    [24, 78, 132].forEach((cy) => svg.append(svgNode('line', { x1: 48, x2: 548, y1: cy, y2: cy, class: 'chart-grid' })));
    [max, min].forEach((v, i) => { const label = svgNode('text', { x: 0, y: i ? 136 : 24 }); label.textContent = number(v); svg.append(label); });
    let d = ''; let previous = null;
    points.forEach((point) => {
      if (point.value === null) { previous = null; return; }
      d += `${previous && point.t - previous.t <= METRIC_TTL ? 'L' : 'M'}${x(point.t).toFixed(2)},${y(point.value).toFixed(2)} `;
      previous = point;
    });
    svg.append(svgNode('path', { d, class: 'chart-line' }));
    if (valid.length === 1) svg.append(svgNode('circle', { cx: x(valid[0].t), cy: y(valid[0].value), r: 3, class: 'chart-point' }));
    graphic.replaceChildren(svg);
    const caption = p.querySelector('.chart-caption');
    caption.textContent = `${time(start)} — ${time(end)} · ${text(valid[0]?.unit, '单位未提供')} · ${fresh() ? '后端历史' : '历史快照，当前采集已过期'} · 间断不插值`;
    // Do not replace an expanded numeric table during a reader's keyboard navigation.
    if (tableTarget && !tableTarget.contains(document.activeElement)) tableTarget.replaceChildren(table(['采样时间', `数值（${text(valid[0]?.unit, '单位未提供')}）`, '状态 / 原因'], points.slice(-120).map((v) => [time(v.t), v.value === null ? 'N/A' : `${number(v.value)} ${text(valid[0]?.unit, '')}`.trim(), v.value === null ? v.reason : '有效历史样本']), '最近 120 个历史点；图表上限 15 分钟'));
  }

  // Read-only status / history polls use the action endpoint, but do not flood the task list.
  async function quietRead(state, operation, title) {
    const generation = S.sessionGeneration;
    try {
      const response = await api('/api/action', 'POST', { operation, params: {} });
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      const result = obj(response.result);
      if (!response.result || outcome(result) === 'failed') throw new Error(text(result.reason || result.error, `${title}失败，未返回有效 result。`));
      state.result = result; state.at = Date.now(); state.error = '';
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      state.error = error.message;
    }
  }
  function readPanel(state, operation, title) {
    const load = async () => {
      if (state.busy || !S.csrf || !S.authenticated) return;
      state.busy = true; sync();
      try { await quietRead(state, operation, title); } finally { state.busy = false; sync(); draw(); }
    };
    const refresh = button('刷新', load, 'small-button');
    const sync = () => { refresh.disabled = state.busy || !S.csrf || !S.authenticated; };
    const draw = () => { state.draw?.(); };
    return { load, refresh, sync, draw: (fn) => { state.draw = fn; } };
  }
  function jobRows(result) {
    return list(obj(result).jobs).filter((j) => j.done !== true);
  }
  async function refreshJobs() {
    // Polled on the overview page at the state cadence while a host task (OTA / upgrade / pull) runs.
    if (S.page !== 'overview' || S.jobs.busy || !S.csrf || !S.authenticated || document.hidden) return;
    if (!S.tasks.some((t) => ['submitting', 'submitted', 'running'].includes(t.status))) return;
    S.jobs.busy = true;
    try { await quietRead(S.jobs, 'jobs.status', 'Supervisor 后台任务'); } finally { S.jobs.busy = false; }
    if (S.page === 'overview') renderPage();
  }
  function jobsPanel() {
    const p = panel('Supervisor 后台任务 · ha jobs info'); const out = node('div');
    const draw = () => {
      out.replaceChildren();
      if (S.jobs.error) out.append(note(S.jobs.error, 'danger'));
      const r = obj(S.jobs.result);
      if (r.ok !== true) { out.append(empty(S.jobs.error ? 'Supervisor 后台任务状态读取失败；不会用示例任务填充。' : '尚未读取 Supervisor 后台任务状态。')); return; }
      const jobs = jobRows(r);
      out.append(note(`最近读取 ${S.jobs.at ? time(S.jobs.at) : 'N/A'} · 未完成任务 ${number(r.running, 0)} 项 · ${text(r.reason, '')}`));
      if (!jobs.length) { out.append(empty('当前没有 Supervisor 后台任务')); return; }
      out.append(table(['任务', '对象', '阶段', '进度', '错误'], jobs.map((j) => {
        const percent = typeof j.progress === 'number' && Number.isFinite(j.progress) ? Math.max(0, Math.min(100, j.progress)) : null;
        const bar = node('progress'); bar.max = '100'; bar.value = percent === null ? '0' : String(percent);
        bar.setAttribute('aria-label', percent === null ? '进度未知' : `进度 ${number(percent, 0)} %`);
        const wrap = append(node('div'), bar, node('span', 'small mono', percent === null ? '进度未知' : `${number(percent, 0)} %`));
        const errors = list(j.errors);
        return [text(j.name), text(j.reference, '未提供'), text(j.phase), text(j.stage, '未提供阶段'), wrap,
          errors.length ? errors.map((e) => text(e.message || e.type, '错误详情未提供')).join('；') : '无'];
      })));
    };
    const reader = readPanel(S.jobs, 'jobs.status', 'Supervisor 后台任务'); reader.draw(draw);
    reader.refresh.textContent = '读取后台任务';
    append(p, append(node('div', 'toolbar'), reader.refresh), out);
    p.append(note('任务列表来自官方 ha jobs info，进度为 Supervisor 上报的百分比。OTA 安装、Core 升级或镜像拉取等宿主任务执行期间，本面板随状态刷新自动更新；读取失败只显示原因，不推测进度。'));
    reader.sync(); draw(); if (!S.jobs.at) reader.load();
    return p;
  }
  function healthHistoryPanel() {
    const p = panel('健康历史 · 周期采样'); const out = node('div');
    const draw = () => {
      out.replaceChildren();
      if (S.health.error) out.append(note(S.health.error, 'danger'));
      const r = obj(S.health.result);
      if (r.ok !== true) { out.append(empty(S.health.error ? '健康历史读取失败。' : '尚未读取健康历史。')); return; }
      const entries = list(r.entries).slice().reverse();
      out.append(note(`每 ${number(r.interval_seconds, 0)} 秒采样一次 · 累计 ${number(r.total, 0)} 条 · 显示最近 ${entries.length} 条 · ${text(r.reason, '')}`));
      if (!entries.length) { out.append(empty('暂无健康采样：管理器刚启动尚未完成首次采样，或采样尚未写入历史；请稍后刷新。')); return; }
      const temperatures = (sample) => {
        const zones = Object.entries(obj(sample.temperature)).filter(([, v]) => typeof v === 'number' && Number.isFinite(v));
        return zones.length ? zones.map(([zone, value]) => `${zone} ${number(value)} °C`).join(', ') : 'N/A';
      };
      out.append(table(['时间', '状态', '问题', '温度', 'CPU', '内存'], entries.map((e) => [
        time(e.time), statusBadge(e.status), list(e.issues).length ? list(e.issues).map((issue) => text(issue)).join('；') : '无',
        temperatures(e), typeof e.cpu === 'number' ? `${number(e.cpu)} %` : 'N/A',
        typeof e.memory_percent === 'number' ? `${number(e.memory_percent)} %` : 'N/A'
      ]), '最近健康采样；缺少的指标按 N/A 显示'));
    };
    const reader = readPanel(S.health, 'health.history', '健康历史'); reader.draw(draw);
    reader.refresh.textContent = '刷新健康历史';
    append(p, append(node('div', 'toolbar'), reader.refresh), out);
    reader.sync(); draw(); if (!S.health.at) reader.load();
    return p;
  }
  function repairHistoryPanel() {
    const p = panel('修复历史 · repair.check / repair.apply / supervisor.recover'); const out = node('div');
    const draw = () => {
      out.replaceChildren();
      if (S.repairHistory.error) out.append(note(S.repairHistory.error, 'danger'));
      const r = obj(S.repairHistory.result);
      if (r.ok !== true) { out.append(empty(S.repairHistory.error ? '修复历史读取失败。' : '尚未读取修复历史。')); return; }
      const entries = list(r.entries).slice().reverse();
      out.append(note(`共 ${number(r.total, 0)} 条 · ${text(r.reason, '')}`));
      if (!entries.length) { out.append(empty('暂无修复记录：尚未执行 Supervisor 健康检查、应用官方修复建议或 Supervisor 启动修复。')); return; }
      out.append(table(['时间', '操作', '结果'], entries.map((e) => [time(e.time), text(e.operation), statusBadge(e.status === 'success' ? 'success' : e.status)])));
    };
    const reader = readPanel(S.repairHistory, 'repair.history', '修复历史'); reader.draw(draw);
    reader.refresh.textContent = '刷新修复历史';
    append(p, append(node('div', 'toolbar'), reader.refresh), out, note('记录来自管理器审计日志的有界尾部，仅含时间、操作与结果；完整审计以管理器审计文件为准。'));
    reader.sync(); draw(); if (!S.repairHistory.at) reader.load();
    return p;
  }
  function networkPanel() {
    const p = panel('IP 地址配置 · 官方 ha network update');
    const statusOut = node('div'); const out = node('div'); const execution = node('div');
    const iface = select([['', '读取后选择接口']]);
    const method = select([['auto', '自动 DHCP (auto)'], ['static', '静态 IPv4 (static)'], ['disabled', '禁用 IPv4 (disabled)'], ['keep', '不修改 IPv4（仅变更 IPv6）']]);
    const address = input('text', '', 32); address.placeholder = '192.168.1.50/24'; address.autocomplete = 'off';
    const gateway = input('text', '', 32); gateway.placeholder = '192.168.1.1'; gateway.autocomplete = 'off';
    const dns = input('text', '', 64); dns.placeholder = '192.168.1.1, 1.1.1.1'; dns.autocomplete = 'off';
    // IPv6 fields are sent only when the user picks an IPv6 method; auto / disabled carry no static fields.
    const ipv6Method = select([['', '不修改 IPv6（不提交 IPv6 字段）'], ['auto', '自动 IPv6 (auto)'], ['manual', '静态 IPv6 (manual)'], ['disabled', '禁用 IPv6 (disabled)']]);
    const ipv6Address = input('text', '', 64); ipv6Address.placeholder = 'fd00::10（不含前缀长度）'; ipv6Address.autocomplete = 'off';
    const ipv6Prefix = input('number', '64', 3); ipv6Prefix.min = '1'; ipv6Prefix.max = '128'; ipv6Prefix.step = '1';
    const ipv6Gateway = input('text', '', 64); ipv6Gateway.placeholder = 'fd00::1'; ipv6Gateway.autocomplete = 'off';
    const ipv6Dns = input('text', '', 96); ipv6Dns.placeholder = 'fd00::53, fd00::54'; ipv6Dns.autocomplete = 'off';
    const isIPv6 = (value) => typeof value === 'string' && value.length <= 45 && /^[0-9A-Fa-f:]+$/.test(value) && /^[0-9A-Fa-f]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:]*$/.test(value) && !value.includes(':::');
    const form = node('form'); const reason = note('');
    const preview = node('button', '', '预览网络修改'); preview.type = 'submit';
    const confirmOut = node('div');
    let approved = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const ipv6Params = () => {
      if (!ipv6Method.value) return {};
      const data = { ipv6_method: ipv6Method.value };
      if (ipv6Method.value === 'manual') {
        const addr = ipv6Address.value.trim();
        if (!isIPv6(addr) || !/^\d+$/.test(ipv6Prefix.value) || Number(ipv6Prefix.value) < 1 || Number(ipv6Prefix.value) > 128) return null;
        data.ipv6_address = addr; data.ipv6_prefix_length = Number(ipv6Prefix.value);
        if (ipv6Gateway.value.trim()) { if (!isIPv6(ipv6Gateway.value.trim())) return null; data.ipv6_gateway = ipv6Gateway.value.trim(); }
        const servers = ipv6Dns.value.split(/[\s,;]+/).filter(Boolean);
        if (ipv6Dns.value.trim()) { if (!servers.length || servers.length > 2 || !servers.every(isIPv6)) return null; data.ipv6_dns = servers; }
      }
      return data;
    };
    const ipv6Label = (params) => !params?.ipv6_method ? '' : `；IPv6 ${params.ipv6_method}${params.ipv6_address ? ` (${params.ipv6_address}/${params.ipv6_prefix_length})` : ''}`;
    const params = () => {
      if (!iface.value) return null;
      const extra = ipv6Params();
      if (!extra) return null;
      const data = { interface: iface.value };
      if (method.value === 'static') {
        if (!address.value.trim()) return null;
        data.method = method.value; data.address = address.value.trim();
        if (gateway.value.trim()) data.gateway = gateway.value.trim();
        if (dns.value.trim()) data.dns = dns.value.split(/[\s,;]+/).filter(Boolean).slice(0, 2);
      } else if (method.value) {
        if (method.value !== 'keep') data.method = method.value;
        else if (!ipv6Method.value) return null;
      } else return null;
      return Object.assign(data, extra);
    };
    const sync = () => {
      const staticMode = method.value === 'static';
      const ipv6Static = ipv6Method.value === 'manual';
      const locked = busy || !allowed();
      address.disabled = gateway.disabled = dns.disabled = !staticMode || locked;
      ipv6Address.disabled = ipv6Prefix.disabled = ipv6Gateway.disabled = ipv6Dns.disabled = !ipv6Static || locked;
      const ready = allowed() && !!params() && !busy;
      preview.disabled = !ready;
      confirmOut.replaceChildren();
      const r = obj(S.network.result);
      reason.textContent = r.fixture ? '隔离演示：不读取或修改宿主网络。' : text(r.reason, '须先读取官方网络配置；静态变更可能中断当前连接，后端提供 120 秒宿主计时回退。');
    };
    const load = async () => {
      if (busy || !allowed()) return;
      busy = true; sync();
      try {
        S.network.result = await action('network.status', {}, '读取官方网络配置');
        S.network.at = Date.now(); S.network.error = '';
      } catch (error) { S.network.error = error.message; }
      finally { busy = false; draw(); sync(); }
    };
    const draw = () => {
      statusOut.replaceChildren(); confirmOut.replaceChildren();
      if (S.network.error) statusOut.append(note(S.network.error, 'danger'));
      const r = obj(S.network.result);
      const rows = list(r.interfaces);
      const current = iface.value;
      iface.replaceChildren(node('option', '', '选择网络接口'), ...rows.map((n) => { const o = node('option', '', `${n.name}${n.primary ? '（主接口）' : ''}`); o.value = n.name; return o; }));
      if (rows.some((n) => n.name === current)) iface.value = current;
      else if (rows.some((n) => n.primary)) iface.value = rows.find((n) => n.primary).name;
      statusOut.append(rows.length ? table(['接口', '连接', 'IPv4 方式', '地址', '网关', 'DNS', 'IPv6 方式', 'IPv6 地址', 'IPv6 网关', 'IPv6 DNS'], rows.map((n) => [
        text(n.name), statusBadge(n.connected === true ? 'active' : n.connected === false ? 'inactive' : 'unknown'),
        text(n.method), text(n.address), text(n.gateway), text(Array.isArray(n.nameservers) ? n.nameservers.join(', ') : n.nameservers),
        text(n.ipv6_method, '未提供'), text(n.ipv6_address, '未提供'), text(n.ipv6_gateway, '未提供'),
        Array.isArray(n.ipv6_dns) && n.ipv6_dns.length ? n.ipv6_dns.join(', ') : '未提供'
      ])) : empty('N/A · 后端未提供官方 ha network info 接口列表。'));
      const pending = obj(r.pending_confirmation);
      if (pending.token) {
        statusOut.append(note(`待确认网络变更：接口 ${text(pending.interface)}，旧地址 ${text(pending.old_address, '自动')} → 新地址 ${text(pending.new_address, '自动')}；剩余 ${number(pending.seconds_left, 0)} 秒。请先用新地址重新连接并核对可达性，再确认；超时未确认将由宿主自动回退。`, 'warning'));
        const confirmNew = button('确认新连接可达并取消回退', async () => {
          confirmNew.disabled = true;
          const result = await runAt(confirmOut, 'network.confirm', { token: pending.token, confirm: true }, '确认网络新连接');
          // Readback decides: mismatches or an unreadable official config are a warning, never a claimed success.
          if (result && result.ok === true) {
            const keys = { method: 'IPv4 方式', address: 'IPv4 地址', gateway: 'IPv4 网关', dns: 'IPv4 DNS', ipv6_method: 'IPv6 方式', ipv6_address: 'IPv6 地址', ipv6_gateway: 'IPv6 网关', ipv6_dns: 'IPv6 DNS' };
            confirmOut.prepend(result.readback_ok === true
              ? note('回读一致：官方网络配置与已确认的变更相符，宿主计时回退已取消。')
              : note(result.readback_ok === false
                ? `回读与变更不一致（${list(result.mismatches).map((key) => keys[key] || key).join('、') || '字段未提供'}）：新连接已确认且回退已取消，但生效配置待核对，请重新读取网络状态。`
                : '结果待核对：新连接已确认、回退已取消，但官方网络配置回读不可用，未核对生效配置。', 'warning'));
          }
          await load(); await fetchState(true);
        }, 'primary', !allowed());
        statusOut.append(confirmNew, confirmOut);
      }
    };
    const apply = button('应用已预览的网络修改', async () => {
      if (!approved || !params() || JSON.stringify(params()) !== JSON.stringify(approved.params) || Date.now() >= approved.expires) { invalidate(); return; }
      const data = { token: approved.token, confirm: true };
      if (!await confirmAction('应用网络地址变更 · 高风险确认',
        `将经官方 ha network update 修改接口 ${approved.params.interface} 为 ${approved.params.method ? approved.params.method : 'IPv4 不变'}${approved.params.address ? ` (${approved.params.address})` : ''}${ipv6Label(approved.params)}。当前网页连接可能立即中断；宿主在 ${S.network.result?.rollback_seconds || 120} 秒内未收到“确认新连接可达”会自动回退旧配置。请保留串口 / 本地救援，结果未知时不要重复提交。`, data)) return;
      approved = null; apply.disabled = true; preview.disabled = true;
      await runAt(execution, 'network.apply', data, '应用网络地址变更');
      await load(); await fetchState(true);
    }, 'danger-button', true);
    function invalidate() { approved = null; apply.disabled = true; out.replaceChildren(note('参数已变化或预览过期，必须重新预览。')); }
    iface.addEventListener('change', () => { invalidate(); sync(); });
    method.addEventListener('change', () => { invalidate(); sync(); });
    [address, gateway, dns].forEach((input) => input.addEventListener('input', invalidate));
    [ipv6Method].forEach((control) => control.addEventListener('change', () => { invalidate(); sync(); }));
    [ipv6Address, ipv6Prefix, ipv6Gateway, ipv6Dns].forEach((control) => control.addEventListener('input', invalidate));
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); const data = params(); if (busy || !allowed() || !data) return;
      approved = null; busy = true; preview.disabled = true; apply.disabled = true;
      const result = await runAt(out, 'network.preview', data, '网络修改预览');
      busy = false; preview.disabled = !params();
      if (!result || JSON.stringify(data) !== JSON.stringify(params())) return;
      const ok = result.ok === true && result.supported === true && result.readonly === false && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0;
      out.prepend(note(ok ? `允许应用 · 有效 ${result.ttl} 秒 · ${text(result.effect, '官方 ha network update')}。${text(result.reason, '')}` : `预览禁用：${text(result.reason, '后端未确认可写能力')}`, ok ? '' : 'warning'));
      approved = ok ? { token: result.token, params: data, expires: Date.now() + result.ttl * 1000 } : null;
      apply.disabled = !approved || !allowed();
    });
    append(form, append(node('div', 'form-grid'), field('网络接口', iface), field('IPv4 方式', method), field('静态地址（CIDR）', address), field('网关（可选）', gateway), field('DNS（逗号分隔，可选）', dns),
      field('IPv6 方式（不选择则不提交 IPv6 字段）', ipv6Method), field('IPv6 静态地址（manual 时必填）', ipv6Address), field('IPv6 前缀长度（1–128）', ipv6Prefix), field('IPv6 网关（可选）', ipv6Gateway), field('IPv6 DNS（1–2 个，可选）', ipv6Dns)), reason, append(node('div', 'form-actions'), preview, apply), out, execution);
    p.append(statusOut, form);
    sync(); draw(); if (!S.network.at && allowed()) load();
    return p;
  }
  function configDescriptor(key) {
    return obj(obj(obj(S.state?.settings).fields)[key]);
  }
  function configEditor(keys, title = '固定参数编辑与预览') {
    const p = panel(title);
    const choices = CONFIG.filter(([key]) => keys.includes(key)).filter(([key]) => { const d = configDescriptor(key); return d.supported === true && d.editable === true && d.readonly === false; });
    if (!choices.length) { p.append(note('当前没有可修改的参数：后端未声明可写能力，因此不提供编辑控件。只读值见上方参数表。')); return p; }
    const form = node('form'); const key = select(choices.map(([id, label]) => [id, `${label} · ${id}`]));
    const value = input('text', '', 4096); value.autocomplete = 'off';
    const reason = note(''); const previewOutput = node('div'); const applyOutput = node('div');
    const current = node('p', 'small mono muted');
    const preview = node('button', '', '预览差异'); preview.type = 'submit';
    const apply = button('保存已预览的修改', save, 'primary', true);
    let approved = null; let previewBusy = false;
    const sync = () => {
      approved = null; apply.disabled = true; previewOutput.replaceChildren(); applyOutput.replaceChildren();
      const d = configDescriptor(key.value); const choice = choices.find(([id]) => id === key.value);
      value.type = d.sensitive === true ? 'password' : 'text';
      value.value = d.sensitive ? '' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current, '');
      const readonly = d.supported !== true || d.editable !== true || d.readonly === true;
      value.readOnly = readonly; value.disabled = readonly; preview.disabled = readonly || !S.csrf;
      current.textContent = `当前：${d.sensitive ? '[已遮蔽；留空不回传]' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current ?? d.value)} · 持久配置：${d.sensitive ? '[已遮蔽]' : text(d.persistent)} · 生效：${text(d.effect || d.apply_mode, '以预览结果为准')}`;
      reason.textContent = readonly ? `只读：${text(d.reason, '后端未开放此字段写入')}` : `${choice?.[3] || ''}。${d.supported === true || d.editable === true ? '仍须预览；保存不等于已经生效。' : '后端未声明可写能力，仅允许请求预览；明确支持之前不能保存。'}`;
    };
    key.addEventListener('change', sync);
    value.addEventListener('input', () => { approved = null; apply.disabled = true; previewOutput.replaceChildren(note('值已变更，需要重新预览。')); });
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (previewBusy || value.disabled) return;
      const d = configDescriptor(key.value);
      if (d.sensitive && !value.value) { previewOutput.replaceChildren(note('敏感值未修改，不发送空值或原值。')); return; }
      const params = { key: key.value, value: value.value };
      previewBusy = true; preview.disabled = true; apply.disabled = true;
      const result = await runAt(previewOutput, 'config.preview', params, '参数差异预览');
      previewBusy = false; preview.disabled = !S.csrf;
      if (!result || key.value !== params.key || value.value !== params.value) return;
      const r = obj(result);
      const writable = r.ok === true && r.supported === true && r.readonly === false;
      previewOutput.prepend(note(writable ? `允许保存 · 生效方式：${text(r.effect || r.apply_mode, '后端未声明；需核对实际结果')}。${text(r.reason, '没有提供额外原因')}` : `只读：${text(r.reason || result.reason, '后端未明确声明此字段可写，保存已禁用')}`, writable ? '' : 'warning'));
      approved = writable ? params : null; apply.disabled = !approved || !S.csrf;
    });
    async function save() {
      if (!approved || key.value !== approved.key || value.value !== approved.value) return;
      const params = { ...approved };
      const risky = /^(network\.|ssh\.|manager\.listen_)/.test(params.key);
      if (!await confirmAction('保存参数修改', risky ? '此修改可能中断连接。必须核对预览中宿主自动回退、旧/新地址和确认路径；原连接在线不代表新配置可达。没有后端防失联能力时不要执行。' : '保存会写入持久化文件并回读；NTP 会重启 systemd-timesyncd，主机名/时区对常驻服务可能需重启；请核对返回中的持久化与生效结论。', params)) return;
      apply.disabled = true;
      const result = await runAt(applyOutput, 'config.apply', params, '保存参数');
      approved = null;
      if (result) {
        const r = obj(result);
        if (r.rollback_deadline || r.rollback_seconds || r.confirmation_required) applyOutput.prepend(note(`宿主回退保护：截止 ${time(r.rollback_deadline)} / ${text(r.rollback_seconds)} 秒。旧连接 ${text(r.old_address)} → 新连接 ${text(r.new_address)}。请在「系统配置 → 网络」使用网络确认入口核对新连接；无法确认则等待宿主回退。`, 'warning'));
        else if (risky) applyOutput.prepend(note('未收到宿主回退与新连接确认信息，不宣称网络/SSH已安全生效。请通过救援入口核对。', 'warning'));
      }
    }
    append(form, append(node('div', 'form-grid'), field('固定字段', key), field('新值（仅提交此字段）', value)), current, reason, append(node('div', 'form-actions'), preview, apply), previewOutput, applyOutput);
    p.append(form); sync(); return p;
  }
  function parameterTable(keys) {
    // 「生效方式」is only a real column for groups whose backend descriptors carry effect / apply_mode;
    // otherwise every cell would be a permanent "N/A".
    const rows = CONFIG.filter(([key]) => keys.includes(key)).map(([key, label, , range]) => {
      const d = configDescriptor(key);
      const writable = d.supported === true && d.editable === true && d.readonly === false;
      const cells = [append(node('div'), node('strong', '', label), node('span', 'muted mono', key)), d.sensitive ? '[已遮蔽]' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current ?? d.value), d.sensitive ? '[已遮蔽]' : text(d.persistent), append(node('div'), statusBadge(writable ? 'available' : 'readonly'), node('span', 'muted', text(d.reason, writable ? text(d.range, range) : '后端未确认此字段可写')))];
      return { cells, effect: d.effect || d.apply_mode };
    });
    const headers = ['参数 / 所属对象', '当前值', '持久配置', '范围 / 状态 / 原因'];
    const hasEffect = rows.some((row) => row.effect);
    return table(hasEffect ? [...headers, '生效方式'] : headers, rows.map((row) => hasEffect ? [...row.cells, text(row.effect, 'N/A · 未提供')] : row.cells));
  }
  function renderSystem(root) {
    const labels = ['系统信息', '基础参数', '网络', '服务与环境', 'OS 更新'];
    root.append(tabs(labels, S.systemTab, (tab) => { S.systemTab = tab; renderPage(); }));
    const host = obj(S.state?.host);
    if (S.systemTab === '系统信息') {
      const p = panel('系统信息');
      p.append(kv([['主机名', host.hostname], ['板型', host.board], ['OS / 版本', host.os_version], ['发行修订', host.revision], ['内核', host.kernel], ['架构', host.architecture], ['运行时间', host.uptime], ['启动槽位', host.slot]]));
      p.append(note('接口返回与组件存在仅是状态证据，不代表 GPU 渲染、NPU 推理、媒体或 OTA 已实测通过。'));
      root.append(p); return;
    }
    if (S.systemTab === 'OS 更新') { root.append(otaPanel()); return; }
    const group = S.systemTab;
    const keys = CONFIG.filter(([, , g]) => g === group).map(([key]) => key);
    const p = panel(group === '网络' ? '实际网络接口' : group === '服务与环境' ? '逐服务参数与环境' : '当前参数');
    if (group === '网络') {
      // S.state.host.network: [{name, status (operstate), addresses, gateway, dns, source}] from `ip -json address`.
      const interfaces = Array.isArray(host.network) ? host.network : [];
      const linkState = (n) => n.status === 'up' ? 'active' : ['down', 'no-carrier', 'dormant', 'lowerlayerdown'].includes(n.status) ? 'inactive' : 'unknown';
      p.append(interfaces.length ? table(['接口', '状态', '地址', '网关', 'DNS', '来源'], interfaces.map((n) => [text(n.name), statusBadge(linkState(n)), text(n.addresses), text(n.gateway), text(n.dns), text(n.source)])) : empty('N/A · 未发现网络接口或后端未提供网络信息。'));
      p.append(note('IPv4 / IPv6 地址修改使用下方官方 ha network update 入口，须经预览、显式确认和新连接确认；120 秒内未确认由宿主自动回退旧配置。', 'warning'));
      root.append(p, networkPanel(), configEditor(keys)); return;
    } else if (group === '服务与环境') p.append(note('仅固定服务字段；禁止全局环境注入、任意 unit、LD_PRELOAD、PYTHONPATH。敏感值遮蔽，未修改值不回传。'));
    p.append(parameterTable(keys)); root.append(p, configEditor(keys));
    if (group === '服务与环境') root.append(mirrorsPanel(), timeNetPanel());
  }

  function mirrorsPanel() {
    const p = panel('Docker 镜像源 · 换源 / 热加载 / 回读');
    const summary = node('div'); const output = node('div'); const execution = node('div');
    const editorWrap = node('div'); const reason = note('尚未读取镜像源状态。');
    let snapshot = null; let approved = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const editor = node('textarea'); editor.rows = 4; editor.maxLength = 2048; editor.spellcheck = false;
    editor.placeholder = '每行一个 https 镜像源根地址（1–8 条），例如 https://docker.1ms.run';
    editor.setAttribute('aria-label', '镜像源列表，每行一个 https 地址');
    const mirrorLines = () => editor.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const validInput = () => {
      const lines = mirrorLines();
      return lines.length >= 1 && lines.length <= 8 && lines.every((line) => /^https:\/\/\S+$/.test(line));
    };
    function invalidate() {
      approved = null; apply.disabled = true;
      output.replaceChildren(note('输入已变化或预览过期，必须重新预览。'));
      sync();
    }
    const preview = button('生成换源预览', async () => {
      if (busy || !allowed() || !validInput()) return;
      approved = null; busy = true; sync();
      const result = await runAt(output, 'mirrors.preview', { mirrors: mirrorLines() }, '镜像源换源预览');
      busy = false;
      if (result?.ok === true && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0) {
        approved = { token: result.token, expires: Date.now() + result.ttl * 1000 };
        output.prepend(note(`预览有效 ${result.ttl} 秒：新增 ${list(result.added).length} 条 · 移除 ${list(result.removed).length} 条。应用将写入持久化 overlay 并 SIGHUP 热加载，回读生效值；未生效自动恢复旧配置。`));
      }
      sync();
    }, 'primary', true);
    const apply = button('确认应用镜像源', async () => {
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      const params = { token: approved.token, confirm: true };
      if (!await confirmAction('应用镜像源', '将改写 daemon.json 的 registry-mirrors 并向 Docker 发送 SIGHUP 热加载；等待窗口内未回读到生效值时自动恢复旧配置。拉取镜像将优先走新镜像源。', { mirrors: mirrorLines() })) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; sync();
      await runAt(execution, 'mirrors.apply', params, '应用镜像源');
      await load();
    }, 'danger-button', true);
    async function load() {
      if (busy || !allowed()) return;
      busy = true; approved = null; sync();
      summary.replaceChildren(note('正在读取 daemon.json 配置与 Docker 生效镜像源…'));
      try {
        const result = await action('mirrors.status', {}, '镜像源状态');
        snapshot = result?.ok === true ? result : null;
        if (snapshot) {
          summary.replaceChildren(kv([
            ['配置值（daemon.json）', list(snapshot.configured).join('\n') || '（未配置镜像源）'],
            ['生效值（Docker info）', snapshot.effective_status === 'ok' ? list(snapshot.effective).join('\n') || '（无镜像源）' : 'N/A · Docker info 不可读'],
            ['持久化写入', snapshot.writable === true ? '可用 · overlay 绑定挂载' : '不可用']
          ]));
          reason.textContent = text(snapshot.reason, '');
          if (snapshot.writable === true && !editor.value) editor.value = list(snapshot.configured).join('\n');
        } else { summary.replaceChildren(resultBlock(result)); reason.textContent = '状态读取失败；修改入口保持禁用。'; }
      } catch (error) { snapshot = null; summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    const loadButton = button('读取镜像源状态', load);
    function sync() {
      const writable = snapshot?.ok === true && snapshot.writable === true;
      loadButton.disabled = busy || !allowed();
      editorWrap.hidden = !writable;
      preview.disabled = busy || !allowed() || !writable || !validInput();
      apply.disabled = busy || !allowed() || !writable || !approved;
      if (snapshot && !writable) reason.textContent = `${text(snapshot.reason, '当前镜像未启用 daemon.json 持久化挂载')}；不提供修改入口。`;
    }
    editor.addEventListener('input', invalidate);
    editorWrap.append(field('镜像源列表（每行一个 https 根地址）', editor), append(node('div', 'actions'), preview, apply), output, execution);
    append(p, note('换源写入 /mnt/overlay/etc/docker/daemon.json（绑定挂载到 /etc/docker/daemon.json），重启后保留。仅接受公网 https 根地址；预览后 300 秒内确认有效。', ''), append(node('div', 'toolbar'), loadButton), summary, reason, editorWrap);
    sync(); if (allowed()) load();
    return p;
  }

  function timeNetPanel() {
    const p = panel('时间同步与网络检查');
    const output = node('div'); const netOut = node('div');
    const allowed = () => !!S.csrf && S.authenticated;
    const sync = button('立即同步时间（重启 timesyncd）', async () => {
      await runAt(output, 'time.sync', { confirm: true }, '时间同步',
        '将重启 systemd-timesyncd 并等待 NTPSynchronized 回读；同步可能引起系统时间跳变，影响依赖时间的服务与证书校验。');
    }, 'primary', !allowed());
    const check = button('运行网络检查（网关 / DNS / 镜像源）', async () => {
      if (!allowed()) return;
      check.disabled = true;
      netOut.replaceChildren(note('正在对固定目标做 DNS 解析与 TCP 连通检查…'));
      try {
        const result = await action('netcheck.run', {}, '网络检查');
        if (result?.ok === true && Array.isArray(result.targets)) {
          const kinds = { gateway: '网关', dns: 'DNS', mirror: '镜像源' };
          netOut.replaceChildren(result.targets.length ? table(['目标', '类型', '解析地址', 'DNS 解析', 'TCP 连通', '延迟', '错误'], result.targets.map((t) => [
            text(t.target), kinds[t.kind] || text(t.kind), text(t.address),
            t.resolved === true ? '成功' : '失败', t.tcp_ok === true ? '可达' : '不可达',
            typeof t.latency_ms === 'number' && t.latency_ms >= 0 ? `${t.latency_ms} ms` : 'N/A', text(t.error, '—')
          ])) : empty(text(result.reason, '未发现网关、DNS 或镜像源检查目标。')));
        } else netOut.replaceChildren(resultBlock(result));
      } catch (error) { netOut.replaceChildren(note(error.message, 'danger')); }
      finally { check.disabled = !allowed(); }
    }, '', !allowed());
    append(p, note('检查目标固定为默认网关、resolv.conf DNS 与 daemon.json 镜像源主机，不接受任意地址探测；TCP 探测仅连接对应服务端口。'), append(node('div', 'toolbar'), sync, check), output, netOut);
    return p;
  }

  function otaInstallReason() {
    const r = S.ota.result; const data = obj(r?.data); const version = obj(data.candidate).version;
    if (!S.authenticated || !S.csrf) return '会话未授权，安装已禁用';
    if (S.ota.busy) return '正在等待 OTA 响应 / 后台任务结果，安装已禁用';
    if (S.stateError) return '宿主快照不可达，须先恢复连接并核对任务';
    if (!r || r.ok !== true || outcome(r) !== 'completed') return S.ota.reason;
    if (r.status !== 'update_available') return `${text(r.status)} · 未发现合格更新，安装已禁用`;
    if (typeof version !== 'string' || !OTA_VERSION.test(version) || version.split('.').some((part) => Number(part) > 65535)) return '候选版本不是有效的四段 stable 版本，安装已禁用';
    if (data.reboot_pending_version) return '已有待重启版本；先核对安装状态，禁止重复安装';
    return '';
  }
  function otaPanel() {
    const p = panel('OS 更新 · 独立宿主 stable OTA');
    const summary = node('div'); const reason = note(''); const output = node('div');
    const read = button('读取 OTA 状态', () => readOTA('ota.status'));
    const check = button('显式检查更新', () => readOTA('ota.check'));
    const install = button('安装已核验候选版本', async () => {
      if (otaInstallReason()) { sync(); return; }
      const evidence = S.ota.result;
      const params = { version: evidence.data.candidate.version, confirm: true };
      if (!await confirmAction('OS 安装 · 二次风险确认', '此操作安装已核验的宿主 stable 镜像，可能中断服务。请先备份；A/B 不保护共享 boot / SPL 与数据。OTA 安装本身不自动重启；需要重启时，请在总览页的启动槽位切换 / 重启宿主操作中显式触发。结果未知时先读取任务与状态，不重复安装。', params)) return;
      if (evidence !== S.ota.result || otaInstallReason()) { sync(); return; }
      S.ota.busy = true; S.ota.result = null; S.ota.reason = '安装已提交，需等待任务结果后重新读取状态'; sync();
      try { await runAt(output, 'ota.install', params, '宿主 OS 安装'); }
      finally { S.ota.busy = false; sync(); }
    }, 'danger-button', true);
    function sync() {
      const r = S.ota.result; const data = obj(r?.data); const candidate = obj(data.candidate);
      summary.replaceChildren(kv([['当前版本（OTA 返回）', text(data.current_version)], ['候选 stable 版本', text(candidate.version, 'N/A · 未提供候选')], ['待重启版本', text(data.reboot_pending_version, 'N/A · 未声明待重启版本')], ['OTA 状态', text(r?.status, '尚未读取')], ['检查时间（后端）', text(data.checked_at)], ['最近成功读取', S.ota.at ? time(S.ota.at) : '尚未成功读取']]));
      const blocked = otaInstallReason();
      reason.textContent = blocked || `候选 ${candidate.version} 可提交安装；仍须独立风险确认与宿主再次校验。${text(r.reason, '')}`;
      read.disabled = check.disabled = S.ota.busy || !S.csrf || !S.authenticated;
      install.disabled = !!blocked;
    }
    async function readOTA(operation) {
      if (S.ota.busy || !S.csrf || !S.authenticated) return;
      S.ota.busy = true; S.ota.result = null; S.ota.at = null; S.ota.reason = '尚未得到成功的 OTA 状态 / 检查结果'; sync();
      try {
        const result = await runAt(output, operation, {}, operation === 'ota.status' ? 'OTA 状态读取' : '显式 OTA 更新检查');
        if (S.authenticated && result?.ok === true && outcome(result) === 'completed' && ['update_available', 'no_eligible_update'].includes(result.status)) {
          S.ota.result = result; S.ota.at = Date.now();
        } else S.ota.reason = `OTA 状态 / 检查未明确成功：${text(result?.reason, '结果未知或请求失败；先查询任务，不自动重试')}。安装已禁用`;
      } finally { S.ota.busy = false; sync(); }
    }
    append(p, summary, note('状态读取不触发远程检查；检查与安装分别提交。HTTP 受理不是任务完成，须核对后台任务实际结果。仅使用既有 OTA 信任与共享锁；不走 ha.action os，不自动重启。', 'warning'), append(node('div', 'actions'), read, check, install), reason, output);
    const urlPanel = node('div'); const urlForm = node('form');
    const urlInput = input('url', '', 2048); urlInput.placeholder = 'https://github.com/…/haos_rock5b_…raucb';
    const shaInput = input('text', '', 64); shaInput.placeholder = '64 位 SHA256（必填）'; shaInput.autocomplete = 'off';
    const verInput = input('text', '', 64); verInput.placeholder = '例如 18.5.0.4 或 18.5.dev20261222'; verInput.autocomplete = 'off';
    const urlOut = node('div'); let urlBusy = false;
    const urlSubmit = button('从 HTTPS 地址下载并安装', async () => {
      if (urlBusy || !S.csrf || !S.authenticated) return;
      const url = urlInput.value.trim(); const sha256 = shaInput.value.trim().toLowerCase(); const version = verInput.value.trim();
      if (!/^https:\/\//i.test(url) || url.length > 2048) { urlOut.replaceChildren(note('仅接受 HTTPS 地址，最长 2048 字符。', 'danger')); return; }
      if (!/^[0-9a-f]{64}$/.test(sha256)) { urlOut.replaceChildren(note('SHA256 必须是 64 位十六进制摘要。', 'danger')); return; }
      if (!/^(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,3}(?:\.dev[0-9]{1,30})?$/.test(version)) { urlOut.replaceChildren(note('版本格式无效（例如 18.5.0.4 或 18.5.dev20261222）。', 'danger')); return; }
      if (!await confirmAction('URL OTA 安装 · 高风险确认', '管理器将以 root 权限从该 HTTPS 地址下载 .raucb，拒绝私有/回环地址（重定向的每一跳同样校验），校验 SHA256 后直接调用 RAUC 安装。该路径绕过标准 stable OTA 索引与 pending 记录；共享 boot/SPL 与数据不在 A/B 保护范围内，dev 包仅供测试。安装后不会自动重启，请自行确认 RAUC 状态与槽位。', { url, sha256, version })) return;
      urlBusy = true; syncUrl();
      try { await runAt(urlOut, 'ota.url_install', { url, sha256, version, confirm: true }, 'URL OTA 安装'); }
      finally { urlBusy = false; syncUrl(); }
    }, 'danger-button');
    const syncUrl = () => { urlSubmit.disabled = urlBusy || !S.csrf || !S.authenticated; };
    urlForm.append(append(node('div', 'form-grid'), field('OTA 包 HTTPS 地址', urlInput, 'full'), field('SHA256', shaInput), field('目标版本（可含 dev 后缀）', verInput)), append(node('div', 'form-actions'), urlSubmit), urlOut);
    urlPanel.append(node('h3', '', '指定地址 OTA（开发包 / 手动包）'), note('该入口仅用于你明确提供 URL 与 SHA256 的 .raucb；GitHub Release 下载链接会跳转到 CDN，每一跳都按同一规则校验；私有/回环地址、超限文件和摘要不符会被拒绝。安装不会自动重启。', 'warning'), urlForm);
    p.append(urlPanel); sync(); syncUrl(); return p;
  }

  function sshEditor() {
    const p = node('div', 'ssh-editor');
    let snapshot = obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    let pending = snapshot.pending; let approved = null; let busy = false; let disposed = false;
    let rollbackAttempted = false; let inputRevision = 0; let keyBusy = false;
    // Confirmation codes belong only to this mounted component, never to S.tasks or storage.
    let confirmationCode = ''; let codeTransaction = ''; let codePhase = '';
    const stateLine = node('div', 'state-line');
    const summary = node('div'); const keysView = node('div'); const sourcesView = node('div'); const transactions = node('div');
    const reason = node('p', 'small muted'); const validation = node('p', 'small muted');
    const previewOutput = node('div'); const execution = node('div'); const codeView = node('div');
    execution.setAttribute('role', 'status'); execution.setAttribute('aria-live', 'polite');
    const form = node('form');
    const enabled = select([['', '未提供配置 · 不可编辑'], ['true', '启用 SSH · 公钥认证'], ['false', '停用 SSH · 独立操作']]);
    const port = input('number'); port.min = '1024'; port.max = '65535'; port.step = '1';
    const addKeys = node('textarea'); addKeys.rows = 4; addKeys.maxLength = 32768;
    addKeys.autocomplete = 'off'; addKeys.spellcheck = false;
    addKeys.placeholder = 'ssh-ed25519 AAAA… public-key-comment（每行一条公钥）';
    const keyComment = input('text', 'haos-rock5b-web', 80);
    keyComment.setAttribute('aria-label', '生成密钥的注释');
    const keyUpload = input('file'); keyUpload.accept = '.pub,text/plain';
    keyUpload.setAttribute('aria-label', '上传 OpenSSH 公钥文件');
    const sshPassword = input('password', '', 256);
    sshPassword.autocomplete = 'current-password';
    sshPassword.setAttribute('aria-label', '停用 SSH 时重新输入当前管理员密码');
    const removals = new Map();
    const live = () => !disposed && S.active && S.authenticated && S.page === 'access' && p.isConnected;
    const authorized = () => live() && !!S.csrf;
    const latest = () => obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    const writable = (s) => s.ok === true && s.supported === true && s.readonly === false && s.fixture === S.demo;
    const transactionId = (value) => typeof value === 'string' && value.length > 0 && value.length <= 256;
    const phaseLabel = (phase) => ({ armed: '已保存恢复记录', trial: '等待新 SSH 连接确认', final: '等待收口后的第二次新连接确认', disable: '等待独立重新认证确认', recovery_required: '需人工恢复', committed: '已提交', rolled_back: '已回退' }[phase] || text(phase, '阶段未提供'));
    function clearCode() { confirmationCode = ''; codeTransaction = ''; codePhase = ''; codeView.replaceChildren(); }
    disposeSSH = () => { disposed = true; approved = null; clearCode(); addKeys.value = ''; sshPassword.value = ''; };
    function editReason() {
      if (!authorized()) return '会话未授权或组件已离开；修改已禁用。';
      if (busy) return '正在等待同步 SSH 响应；不等待普通 Tasks，不自动重试。';
      if (pending || latest().pending) return '已有 SSH 事务；禁止新预览 / 应用，仍可显式回退。';
      if (S.ssh.needsRefresh) return '事务结果尚需核对。请手动“刷新SSH状态”，不重复应用。';
      if (S.stateError) return '宿主快照不可达；先恢复连接并刷新状态。';
      if (!writable(snapshot) || !writable(latest())) return `只读：${text(snapshot.reason, '后端未声明此 SSH 写入可用')}。`;
      if (typeof snapshot.configured?.enabled !== 'boolean' || !Number.isSafeInteger(snapshot.configured?.port)) return '配置快照不完整；修改已禁用。';
      return '';
    }
    function changes() {
      if (!['true', 'false'].includes(enabled.value)) throw new Error('请选择明确的启用 / 停用状态。');
      const configured = obj(snapshot.configured);
      // Stopping SSH is its own transaction: never mix it with port/key changes.
      if (enabled.value === 'false') {
        if (configured.enabled === false) throw new Error('持久配置已停用；没有新的停用修改。');
        return { enabled: false };
      }
      const value = Number(port.value);
      if (!/^\d+$/.test(port.value) || !Number.isSafeInteger(value) || value < 1024 || value > 65535) throw new Error('SSH 端口必须是 1024–65535 的整数。');
      if (!S.demo && value !== configured.port) throw new Error('生产 SSH 端口固定为官方 22222；根文件系统只读，自定义端口需镜像级 overlay。');
      const result = {};
      if (configured.enabled !== true) result.enabled = true;
      if (value !== configured.port) result.port = value;
      const lines = addKeys.value.trim() ? addKeys.value.trim().split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : [];
      const publicKey = /^(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256)[ \t]+[A-Za-z0-9+/]+={0,2}(?:[ \t]+[^\r\n]*)?$/;
      if (lines.some((line) => !publicKey.test(line) || /PRIVATE[ \t]+KEY/i.test(line))) throw new Error('只接受逐行 OpenSSH 公钥，不接收密码、私钥、命令或 authorized_keys 选项；最终格式由宿主核验。');
      if (lines.length) result.add_keys = lines;
      const remove = [...removals].filter(([, entry]) => entry.control.checked && !entry.locked).map(([fingerprint]) => fingerprint).sort();
      if (remove.length) result.remove_keys = remove;
      // The host rejects an enabled configuration with an empty authorized_keys; surface that before preview.
      if (enabled.value === 'true') {
        const kept = new Set(list(snapshot.public_keys).map((key) => key.fingerprint));
        remove.forEach((fingerprint) => kept.delete(fingerprint));
        if (kept.size + lines.length === 0) throw new Error('启用 SSH 须至少保留 1 把公钥');
      }
      if (!Object.keys(result).length) throw new Error('尚无修改；请先修改端口或增删公钥。');
      return result;
    }
    function syncButtons() {
      if (!live()) { clearCode(); return; }
      const blocked = editReason(); let valid = false;
      try { changes(); valid = true; validation.textContent = enabled.value === 'false' ? '停用仅提交 enabled:false；端口与密钥不会混入事务。请保留串口救援。' : '仅提交修改字段；公钥解析、来源冲突与救援保护由宿主再次核验。'; }
      catch (error) { validation.textContent = error.message; }
      enabled.disabled = !!blocked;
      port.disabled = !!blocked || enabled.value !== 'true' || !S.demo;
      addKeys.disabled = !!blocked || enabled.value !== 'true';
      generateKey.disabled = keyBusy || !!blocked || enabled.value !== 'true' || !window.HAOSKeyGen;
      keyComment.disabled = keyUpload.disabled = keyBusy || !!blocked || enabled.value !== 'true';
      removals.forEach(({ control, locked }) => { control.disabled = !!blocked || enabled.value !== 'true' || locked; });
      preview.disabled = !!blocked || !valid;
      apply.disabled = !!blocked || !approved || !valid;
      refresh.disabled = !authorized() || busy;
      rollback.disabled = !authorized() || busy || rollbackAttempted || !transactionId(pending?.id);
      if (proof) proof.disabled = !authorized() || busy || rollbackAttempted || snapshot.fixture !== true || !confirmationCode || pending?.id !== codeTransaction || pending?.phase !== codePhase;
      const disableReady = !S.demo && snapshot.fixture === false && pending?.phase === 'disable' && !!confirmationCode && pending.id === codeTransaction && pending.phase === codePhase;
      if (confirmDisable) confirmDisable.disabled = !authorized() || busy || rollbackAttempted || !disableReady || !sshPassword.value;
      sshPassword.disabled = !authorized() || busy || rollbackAttempted || !disableReady;
      // Purging is offered only while the host reports purge_available (SSH disabled, no live transaction, keys present).
      const purgeReady = !S.demo && snapshot.fixture === false && snapshot.purge_available === true && !S.stateError && !pending && !latest().pending && !S.ssh.needsRefresh;
      purgeBlock.hidden = !purgeReady;
      purgePassword.disabled = !purgeReady || !authorized() || busy;
      if (!purgeReady) purgePassword.value = '';
      if (purgeKeys) purgeKeys.disabled = !purgeReady || !authorized() || busy || !purgePassword.value;
      const hint = blocked || (S.demo ? '隔离演示：修改只对演示后端生效，不影响本机或实机 SSH。' : '修改后先预览差异；应用后须从新的 SSH 连接确认。');
      reason.className = blocked ? 'note warning' : 'small muted';
      reason.textContent = hint;
    }
    function invalidate() {
      inputRevision++; approved = null;
      previewOutput.replaceChildren(note('输入 / 选择已更改，旧预览失效；必须重新预览。'));
      syncButtons();
    }
    function appendKeyLine(current, line) {
      const base = current.trim(); const clean = line.trim();
      return base ? `${base}\n${clean}` : clean;
    }
    const keyResult = node('div', 'key-result'); keyResult.id = 'key-result';
    let keyPair = null;
    function downloadKeyPair() {
      const blob = new Blob([keyPair.privateKey], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = node('a'); a.href = url; a.download = keyPair.name;
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    async function copyText(value) {
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(value); return true; }
      const area = node('textarea', 'mono'); area.value = value; area.setAttribute('readonly', ''); area.style.position = 'fixed'; area.style.opacity = '0';
      document.body.append(area); area.select();
      const ok = document.execCommand('copy'); area.remove(); return ok;
    }
    function renderKeyResult() {
      if (!keyPair) { keyResult.replaceChildren(); return; }
      const pub = node('textarea', 'mono'); pub.value = keyPair.publicKey; pub.readOnly = true; pub.rows = 2; pub.setAttribute('aria-label', '新生成的公钥');
      const copy = button('复制公钥', async () => {
        const ok = await copyText(keyPair.publicKey).catch(() => false);
        copy.textContent = ok ? '已复制' : '复制失败，请手动选择复制';
      });
      const download = button('下载私钥', () => downloadKeyPair());
      let shown = false;
      const reveal = button('显示私钥', () => {
        shown = !shown;
        const priv = $('key-private');
        if (shown && priv) priv.hidden = false;
        else if (priv) priv.hidden = true;
        else {
          const area = node('textarea', 'mono'); area.id = 'key-private'; area.value = keyPair.privateKey; area.readOnly = true; area.rows = 8; area.setAttribute('aria-label', '新生成的私钥');
          keyResult.append(area);
        }
        reveal.textContent = shown ? '隐藏私钥' : '显示私钥';
      });
      keyResult.replaceChildren(
        note('公钥已填入上方“添加公钥”。私钥只保留在本页，请立即下载保存；刷新或离开页面后无法再次获取。', 'warning'),
        append(node('div', 'form-grid'), field('公钥', pub)), append(node('div', 'form-actions'), copy, download, reveal));
    }
    const generateKey = button('生成密钥对', async () => {
      if (editReason() || keyBusy || !authorized() || !window.HAOSKeyGen) return;
      keyBusy = true; syncButtons();
      try {
        const pair = await window.HAOSKeyGen.generateEd25519(keyComment.value);
        if (!live()) return;
        keyPair = { ...pair, name: `haos-rock5b-ed25519-${new Date().toISOString().slice(0, 10)}.key` };
        addKeys.value = appendKeyLine(addKeys.value, pair.publicKey);
        invalidate();
        renderKeyResult();
        announce('已生成密钥对。');
      } catch (error) { if (live()) keyResult.replaceChildren(note(`密钥生成失败：${error.message}`, 'danger')); }
      finally { keyBusy = false; if (live()) syncButtons(); }
    }, '', true);
    keyUpload.addEventListener('change', async () => {
      const file = keyUpload.files?.[0]; keyUpload.value = '';
      if (!file || editReason() || keyBusy || !authorized()) return;
      if (file.size > 65536) { keyResult.replaceChildren(note('公钥文件超过 64 KiB；仅接受 OpenSSH 公钥文本。', 'danger')); return; }
      keyBusy = true; syncButtons();
      try {
        const content = await file.text();
        if (!live()) return;
        const lines = content.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
        const publicKey = /^(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256)[ \t]+[A-Za-z0-9+/]+={0,2}(?:[ \t]+[^\r\n]*)?$/;
        if (!lines.length || lines.some((line) => !publicKey.test(line) || /PRIVATE[ \t]+KEY/i.test(line))) throw new Error('文件不是逐行 OpenSSH 公钥；不接收私钥、密码或带选项的 authorized_keys。');
        addKeys.value = lines.reduce((value, line) => appendKeyLine(value, line), addKeys.value);
        invalidate();
        keyResult.replaceChildren(note(`已从 ${file.name} 读入 ${lines.length} 条公钥，预览差异后再应用。`));
      } catch (error) { if (live()) keyResult.replaceChildren(note(`公钥文件读取失败：${error.message}`, 'danger')); }
      finally { keyBusy = false; if (live()) syncButtons(); }
    });
    function renderEvidence(resetInputs = false) {
      // step/steps come from the ssh.apply response; the phase mapping keeps the label after a snapshot refresh.
      const stepLabel = (p) => Number.isInteger(p.step) && Number.isInteger(p.steps) && p.steps > 0 && p.step >= 1 && p.step <= p.steps
        ? `第 ${p.step}/${p.steps} 步，尚未提交`
        : ({ disable: '第 1/1 步，尚未提交', trial: '第 1/2 步，尚未提交', final: '第 2/2 步，尚未提交' }[p.phase] || '');
      const policy = obj(snapshot.boot_policy);
      const enabledNow = typeof snapshot.enabled === 'boolean' ? snapshot.enabled : null;
      const keyCount = list(snapshot.public_keys).length;
      const listening = list(snapshot.listening_ports).join(' / ');
      const headline = enabledNow === null ? 'SSH 状态未知' : enabledNow ? 'SSH 已启用' : 'SSH 已停用';
      const detail = enabledNow === null ? '' : enabledNow
        ? `端口 ${text(snapshot.port)} · 仅公钥认证 · ${keyCount} 把公钥${listening ? ` · 监听 ${listening}` : ''}`
        : `仅公钥认证 · ${keyCount} 把公钥`;
      stateLine.replaceChildren(
        pill(enabledNow === true ? 'good' : '', headline),
        node('span', 'state-text', detail || '后端未提供 SSH 运行状态'),
        node('span', 'state-meta', pending ? `有待确认事务 · ${phaseLabel(pending.phase)}` : text(snapshot.reason, '')));
      const summaryRows = [['环境', snapshot.fixture === true ? '隔离 fixture · 非实机' : '生产 / 非 fixture'], ['当前启用', typeof snapshot.enabled === 'boolean' ? snapshot.enabled ? '启用' : '停用' : 'N/A'], ['当前端口', snapshot.port], ['监听端口（快照）', listening || '无监听 / 未提供'], ['持久配置启用', typeof snapshot.configured?.enabled === 'boolean' ? snapshot.configured.enabled ? '启用' : '停用' : 'N/A'], ['持久配置端口', snapshot.configured?.port], ['认证方式', '仅公钥认证；不开放密码登录']];
      if (Object.keys(policy).length) summaryRows.push(['开机持久停用标记', policy.marker_present === true ? '已写入（重启后保持停用）' : policy.marker_present === false ? '未写入' : 'N/A · 宿主未提供标记状态']);
      summaryRows.push(['快照原因', snapshot.reason]);
      summary.replaceChildren(statusBadge(snapshot.status), kv(summaryRows));
      if (S.ssh.needsRefresh) summary.append(note('以上仍是旧快照。事务响应不是运行状态回读，请手动刷新。', 'warning'));
      if (resetInputs) {
        enabled.value = typeof snapshot.configured?.enabled === 'boolean' ? String(snapshot.configured.enabled) : '';
        port.value = text(snapshot.configured?.port, ''); addKeys.value = ''; removals.clear();
        const keys = list(snapshot.public_keys);
        const lockedFingerprints = new Set(keys.filter((key) => key.readonly !== false || key.protected !== false || key.verified !== true).map((key) => key.fingerprint));
        keysView.replaceChildren(keys.length ? table(['', '算法 / 公钥指纹', '注释', '来源', '保护'], keys.map((key) => {
          const fingerprint = key.fingerprint;
          const locked = typeof fingerprint !== 'string' || !fingerprint || lockedFingerprints.has(fingerprint);
          const control = input('checkbox'); control.checked = false; control.disabled = true;
          control.setAttribute('aria-label', `选择删除公钥 ${text(fingerprint)}${locked ? ' · 受保护 / 只读 / 未验证，不可直接删除' : ''}`);
          if (!removals.has(fingerprint)) removals.set(fingerprint, { control, locked });
          else { control.disabled = true; control.setAttribute('aria-label', `重复来源公钥 ${text(fingerprint)}；使用首条指纹选择`); }
          control.addEventListener('change', invalidate);
          return [control, append(node('div'), node('span', '', key.algorithm), node('p', 'mono', fingerprint)), key.comment || '无注释', key.source, `${key.verified === true ? '已验证' : '未验证'} · ${key.protected === true ? '救援钥保护' : key.readonly !== false ? '来源只读' : '可删除'}`];
        }), '勾选要删除的公钥；受保护、只读或未验证的公钥不能直接删除') : note('未提供公钥清单。'));
        const sources = list(snapshot.sources);
        sourcesView.replaceChildren(sources.length ? table(['配置来源', '存在', '可读取', '原因'], sources.map((source) => [source.id, typeof source.present === 'boolean' ? source.present ? '是' : '否' : 'N/A', typeof source.readable === 'boolean' ? source.readable ? '是' : '否' : 'N/A', source.reason])) : note('来源状态未提供。'));
      }
      transactions.replaceChildren();
      if (pending) {
        const rows = [['事务 ID', pending.id], ['阶段（宿主返回）', phaseLabel(pending.phase)]];
        const step = stepLabel(pending); if (step) rows.push(['事务步骤', step]);
        rows.push(['宿主剩余秒数（读取时）', Number.isFinite(pending.remaining_seconds) ? `${pending.remaining_seconds} 秒` : 'N/A · 未提供'], ['旧端口 → 新端口（快照）', `${text(pending.old_port)} → ${text(pending.new_port)}`], ['原因', pending.reason]);
        transactions.append(note('事务尚未确认生效；当前网页连接正常不代表新的 SSH 可达。', 'warning'), kv(rows));
      } else transactions.append(node('p', 'small muted', S.ssh.needsRefresh ? '待确认状态未知，请先刷新快照。' : '当前没有待确认的 SSH 事务。'));
      const last = snapshot.last_transaction;
      if (last) transactions.append(node('h3', '', '最近事务'), kv([['事务 ID', last.id], ['阶段', phaseLabel(last.phase)], ['已恢复', last.restored === true ? '宿主明确报告已恢复' : last.restored === false ? '宿主未报告恢复成功' : 'N/A · 未提供恢复结论'], ['原因', last.reason]]));
    }
    // SSH broker calls return synchronously; bypass generic Tasks so one-time codes
    // cannot enter task parameters/results. Never retry a mutation automatically.
    async function request(operation, params) {
      if (!authorized() || !['ssh.snapshot', 'ssh.preview', 'ssh.apply', 'ssh.rollback', 'ssh.confirm_disable', 'ssh.purge_keys', 'demo.sshproof'].includes(operation) || (operation === 'demo.sshproof' && !S.demo)) throw new Error('SSH 操作未获授权。');
      const response = await api('/api/action', 'POST', { operation, params });
      if (!response.result || typeof response.result !== 'object' || Array.isArray(response.result)) throw new Error('SSH 响应缺少同步 result；执行状态未知，请手动刷新。');
      return response.result;
    }
    function showCode(result) {
      clearCode();
      if (typeof result.confirmation_code !== 'string' || !result.confirmation_code || result.confirmation_code.length > 256) return;
      confirmationCode = result.confirmation_code; codeTransaction = pending.id; codePhase = pending.phase;
      const value = node('pre', 'result-code', confirmationCode); value.tabIndex = 0;
      value.setAttribute('aria-label', '本阶段一次性 SSH 确认码');
      codeView.append(note('本阶段确认码仅在本组件显示一次；刷新网页、离开页面或会话失效即清除，不可从任务历史找回。请勿粘贴到日志、URL 或任务参数。', 'warning'), value);
      if (S.demo) return;
      if (pending.phase === 'disable') {
        codeView.append(note('停用确认不通过 SSH：在下方重新输入当前管理员密码并点击「确认停用 SSH」，确认成功后会撤销所有网页会话。'));
      } else {
        const command = node('pre', 'result-code', `haos-manager ssh-confirm --transaction ${pending.id} --code ${confirmationCode}`);
        command.tabIndex = 0;
        command.setAttribute('aria-label', '新 SSH 连接中的确认命令');
        codeView.append(note('请先用本事务新增的公钥，从真实新 SSH 连接登录 22222 端口（网页终端、串口与旧连接都不满足），再在该连接执行下列固定确认工具；每阶段均需新的连接证明。', 'warning'), command);
      }
    }
    async function reloadSnapshot() {
      if (!authorized() || busy) return;
      busy = true; approved = null; inputRevision++; syncButtons();
      previewOutput.replaceChildren(note('刷新使旧预览失效；保留尚未提交的输入。'));
      try {
        const result = await request('ssh.snapshot', {});
        if (!live()) return;
        if (result.ok !== true || !['active', 'inactive', 'unavailable'].includes(result.status) || !(result.pending === null || (result.pending && typeof result.pending === 'object' && !Array.isArray(result.pending)))) throw new Error('SSH 快照不完整；未将其视为最新状态。');
        if (confirmationCode && (result.pending?.id !== codeTransaction || result.pending?.phase !== codePhase)) clearCode();
        const hadConfiguration = typeof snapshot.configured?.enabled === 'boolean' && Number.isSafeInteger(snapshot.configured?.port);
        snapshot = result; pending = result.pending; S.ssh.needsRefresh = false; rollbackAttempted = false;
        if (S.state) { S.state.host = { ...obj(S.state.host), ssh: result }; S.state.settings = { ...obj(S.state.settings), ssh: result }; }
        // Refresh key identities without carrying deletion selections across revisions.
        const draftEnabled = enabled.value; const draftPort = port.value; const draftKeys = addKeys.value;
        renderEvidence(true);
        if (hadConfiguration) { enabled.value = draftEnabled; port.value = draftPort; addKeys.value = draftKeys; }
        execution.replaceChildren(note('已显式读取 SSH 快照；删除选择已清空，请核对当前配置 / 事务阶段与恢复结论。'));
      } catch (error) { if (live()) { S.ssh.needsRefresh = true; execution.replaceChildren(note(error.message, 'danger')); } }
      finally { busy = false; if (live()) syncButtons(); }
    }
    const refresh = button('刷新 SSH 状态', reloadSnapshot);
    const preview = node('button', '', '预览 SSH 差异'); preview.type = 'submit';
    const apply = button('应用已预览 SSH 事务', async () => {
      if (editReason() || !approved) return;
      const evidence = approved; const revision = inputRevision;
      if (!await confirmAction('SSH 事务 · 显式风险确认', enabled.value === 'false' ? '停用 SSH 会失去 SSH 救援连接，仅提交 enabled:false。必须保留可用串口救援。只读或暂不支持时宿主拒绝；未知结果不自动重试。' : '端口或密钥变更可能断开救援访问。请核对差异、保留旧救援钥与串口；原网页在线不是新 SSH 连接证明。应用后须核对宿主回退保护，并从真实新 SSH 连接运行固定确认工具。fixture 仅模拟，不代表实机生效。', evidence.diff)) return;
      if (!live() || editReason() || approved !== evidence || inputRevision !== revision) return;
      approved = null; busy = true; S.ssh.needsRefresh = true; clearCode(); syncButtons();
      try {
        const result = await request('ssh.apply', { preview_token: evidence.token, confirm: true });
        if (!live()) return;
        if (result.ok === true && result.readonly !== true && result.disabled !== true && result.fixture === S.demo && result.status === 'awaiting_confirmation' && transactionId(result.transaction?.id)) {
          const stepped = Number.isInteger(result.step) && Number.isInteger(result.steps) && result.steps > 0 && result.step >= 1 && result.step <= result.steps;
          pending = { ...result.transaction, ...(stepped ? { step: result.step, steps: result.steps } : {}) };
          execution.replaceChildren(note(`${stepped ? `第 ${result.step}/${result.steps} 步，尚未提交。` : ''}${S.demo ? '隔离 fixture' : '宿主'}返回等待确认；不宣称 SSH 已安全生效。${text(result.reason, '')}`, 'warning'));
          showCode(result);
          if (!confirmationCode) execution.append(note('未收到有效一次性确认码；只能刷新状态或回退，不自动重新应用。', 'warning'));
        } else execution.replaceChildren(note(`未确认应用生效 / 只读：${text(result.reason, '未得到完整待确认事务合同')}。请刷新 SSH 状态。`, 'warning'));
        renderEvidence(); announce('SSH 应用响应已收到；请核对待确认阶段，未自动确认。');
      } catch { if (live()) execution.replaceChildren(note('SSH 应用被拒绝或响应未知。请手动刷新SSH状态核对 pending / 恢复结果，不重复应用。', 'danger')); }
      finally { busy = false; if (live()) syncButtons(); }
    }, 'danger-button', true);
    const rollback = button('回退当前 SSH 事务', async () => {
      if (!authorized() || busy || rollbackAttempted || !transactionId(pending?.id)) return;
      const id = pending.id;
      if (!await confirmAction('手动回退 SSH 事务', '仅回退此 pending.id 对应的 SSH 事务；可能中断新连接。失败或响应未知时不自动重试，必须手动刷新后核对宿主恢复结论。', { transaction_id: id, confirm: true })) return;
      if (!authorized() || busy || rollbackAttempted || pending?.id !== id) return;
      approved = null; busy = true; S.ssh.needsRefresh = true; rollbackAttempted = true; clearCode(); syncButtons();
      try {
        const result = await request('ssh.rollback', { transaction_id: id, confirm: true });
        if (!live()) return;
        execution.replaceChildren(note(result.ok === true && result.restored === true ? '宿主回退响应明确报告已恢复；仍请刷新快照核对当前配置与最近事务。' : `未确认恢复成功：${text(result.reason || result.transaction?.reason, '请刷新状态后人工核对，不自动重试')}。`, result.ok === true && result.restored === true ? '' : 'danger'));
        if (result.transaction) execution.append(kv([['回退响应事务 ID', result.transaction.id], ['回退响应阶段', phaseLabel(result.transaction.phase)]]));
        renderEvidence();
      } catch { if (live()) execution.replaceChildren(note('SSH 回退被拒绝或结果未知；不自动重试。请手动刷新SSH状态核对恢复结论。', 'danger')); }
      finally { busy = false; if (live()) syncButtons(); }
    }, '', true);
    const proof = S.demo ? button('模拟新连接确认（非实机）', async () => {
      if (!authorized() || busy || rollbackAttempted || snapshot.fixture !== true || !confirmationCode || pending?.id !== codeTransaction || pending?.phase !== codePhase) return;
      const id = codeTransaction; const code = confirmationCode;
      busy = true; clearCode(); syncButtons();
      try {
        // The fixture broker creates proof internally; this is not a browser SSH login.
        const result = await request('demo.sshproof', { transaction_id: id, code });
        if (!live()) return;
        S.ssh.needsRefresh = true;
        if (result.ok === true && result.fixture !== false && result.status === 'awaiting_confirmation' && (!result.transaction || result.transaction.id === id)) {
          if (result.transaction) pending = { ...result.transaction };
          showCode(result);
          execution.replaceChildren(note(confirmationCode ? '仅模拟：宿主进入第二阶段等待确认，已展示本阶段新确认码；须再次显式点击，不自动确认。' : '模拟返回等待确认，但未提供有效新确认码。请刷新状态或回退，不重放确认请求。', 'warning'));
        } else if (result.ok === true && result.fixture !== false && result.status === 'committed') {
          execution.replaceChildren(note('仅隔离 fixture 返回 committed；不代表实机 SSH 已确认。请刷新状态核对最终配置。'));
        } else execution.replaceChildren(note('模拟确认未得到明确成功结果；确认码已清除。请刷新状态，可通过 pending.id 回退，不重放确认请求。', 'warning'));
        renderEvidence(); announce('SSH 模拟确认响应已收到；请核对阶段，非实机操作。');
      } catch { if (live()) { S.ssh.needsRefresh = true; execution.replaceChildren(note('模拟确认被拒绝或结果未知；确认码已清除，不自动重试。请刷新 SSH 状态。', 'danger')); } }
      finally { busy = false; if (live()) syncButtons(); }
    }, '', true) : null;
    const confirmDisable = S.demo ? null : button('确认停用 SSH', async () => {
      if (!authorized() || busy || rollbackAttempted || snapshot.fixture !== false || pending?.phase !== 'disable' || !confirmationCode || pending.id !== codeTransaction || pending.phase !== codePhase || !sshPassword.value) return;
      const id = codeTransaction; const code = confirmationCode; const password = sshPassword.value;
      busy = true; S.ssh.needsRefresh = true; clearCode(); syncButtons();
      try {
        const result = await request('ssh.confirm_disable', { transaction_id: id, code, password });
        if (!live()) return;
        if (result.ok === true && result.status === 'committed') {
          if (result.transaction) { snapshot.last_transaction = result.transaction; pending = null; }
          execution.replaceChildren(note('宿主明确报告停用已提交；停用已持久化，重启后保持停用。所有网页会话已撤销，请重新登录并刷新 SSH 状态核对。'));
          announce('SSH 停用已提交并持久化；会话已撤销。');
        } else execution.replaceChildren(note(`停用确认未得到明确成功结论：${text(result.reason, '请刷新 SSH 状态核对，不自动重试')}。`, 'warning'));
        renderEvidence();
      } catch { if (live()) { S.ssh.needsRefresh = true; execution.replaceChildren(note('停用确认被拒绝或结果未知；不自动重试。请刷新 SSH 状态核对阶段与恢复结论。', 'danger')); } }
      finally { sshPassword.value = ''; busy = false; if (live()) syncButtons(); }
    }, 'danger-button', true);
    // Factory-empty exit: host allows purging only while SSH is disabled; the admin password is re-entered here
    // and sent only through request(), never through the generic task list.
    const purgePassword = input('password', '', 256);
    purgePassword.autocomplete = 'current-password';
    purgePassword.setAttribute('aria-label', '清空 SSH 公钥时重新输入当前管理员密码');
    const purgeBlock = node('div'); purgeBlock.hidden = true;
    const purgeKeys = S.demo ? null : button('清空全部公钥（恢复出厂空钥）', async () => {
      if (!authorized() || busy || snapshot.purge_available !== true || snapshot.fixture !== false || !purgePassword.value) return;
      const password = purgePassword.value;
      const fingerprints = list(snapshot.public_keys).map((key) => key.fingerprint);
      if (!await confirmAction('清空全部 SSH 公钥', '将删除全部 SSH 公钥；SSH 保持停用，重启后仍停用；重新启用须先添加公钥并从新 SSH 连接确认。删除后无法从管理器恢复，请确认已在别处保管公钥副本。', { public_keys: fingerprints })) return;
      if (!live() || busy || snapshot.purge_available !== true) return;
      busy = true; S.ssh.needsRefresh = true; clearCode(); purgePassword.value = ''; syncButtons();
      let outcomeNote = null;
      try {
        const result = await request('ssh.purge_keys', { password });
        if (!live()) return;
        if (result.ok === true && ['purged', 'unchanged'].includes(result.status)) {
          const removed = list(result.removed).filter((item) => typeof item === 'string');
          outcomeNote = note(result.status === 'purged'
            ? `已清空全部公钥（${removed.length} 把）：${removed.length ? removed.join(' / ') : '宿主未列出指纹'}。SSH 保持停用，重启后仍停用；重新启用须先添加公钥并从新 SSH 连接确认。`
            : '宿主报告 authorized_keys 已为空，无需清空。', 'warning');
          announce('SSH 公钥已清空；正在重新读取快照。');
        } else execution.replaceChildren(note(`清空公钥未得到明确成功结论：${text(result.reason, '请刷新 SSH 状态核对，不自动重试')}。`, 'danger'));
      } catch { if (live()) execution.replaceChildren(note('清空公钥被拒绝或结果未知；不自动重试。请手动刷新 SSH 状态核对公钥清单。', 'danger')); }
      finally { busy = false; if (live()) syncButtons(); }
      await reloadSnapshot();
      if (live() && outcomeNote) execution.prepend(outcomeNote);
    }, 'danger-button', true);
    append(purgeBlock, note('仅在 SSH 已停用时可用：删除 authorized_keys 中的全部公钥并写入持久停用标记；SSH 保持停用，重启后仍停用。重新启用须先添加公钥并从新 SSH 连接确认。', 'warning'), append(node('div', 'form-grid'), field('清空公钥：重新输入当前管理员密码', purgePassword)), append(node('div', 'form-actions'), purgeKeys));
    purgePassword.addEventListener('input', syncButtons);
    addKeys.addEventListener('input', invalidate);
    form.addEventListener('input', (event) => { if ([enabled, port].includes(event.target)) invalidate(); });
    sshPassword.addEventListener('input', syncButtons);
    enabled.addEventListener('change', invalidate);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (editReason()) return;
      let requested; try { requested = changes(); } catch (error) { validation.textContent = error.message; return; }
      const revision = inputRevision; approved = null; busy = true; syncButtons();
      try {
        const result = await request('ssh.preview', { changes: requested });
        if (!live() || inputRevision !== revision) return;
        const diff = obj(result.diff);
        const validDiff = Array.isArray(diff.add_keys) && Array.isArray(diff.remove_keys) && [...diff.add_keys, ...diff.remove_keys].every((v) => typeof v === 'string' && v.length > 0) && (!diff.enabled || (typeof diff.enabled.old === 'boolean' && typeof diff.enabled.new === 'boolean')) && (!diff.port || (Number.isSafeInteger(diff.port.old) && Number.isSafeInteger(diff.port.new)));
        const matchesRequest = validDiff && (!diff.enabled || diff.enabled.new === requested.enabled) && (!diff.port || diff.port.new === requested.port) && diff.remove_keys.every((v) => requested.remove_keys?.includes(v)) && (!diff.add_keys.length || !!requested.add_keys?.length) && (requested.enabled !== false || (!!diff.enabled && !diff.port && !diff.add_keys.length && !diff.remove_keys.length));
        const validRevision = (typeof result.revision === 'string' && !!result.revision) || Number.isSafeInteger(result.revision);
        if (result.ok !== true || result.supported !== true || result.readonly !== false || result.fixture !== S.demo || result.disabled === true || typeof result.preview_token !== 'string' || !result.preview_token || result.preview_token.length > 4096 || !validRevision || !matchesRequest || pending || latest().pending) {
          previewOutput.replaceChildren(note(`预览未授权应用：${text(result.reason, '未获得完整、可写且匹配的 SSH 预览合同')}。`, 'warning')); return;
        }
        const rows = [];
        if (diff.enabled) rows.push(['SSH 启用', diff.enabled.old ? '启用' : '停用', diff.enabled.new ? '启用' : '停用']);
        if (diff.port) rows.push(['SSH 端口', diff.port.old, diff.port.new]);
        diff.add_keys.forEach((fingerprint) => rows.push(['添加公钥指纹', '—', fingerprint]));
        diff.remove_keys.forEach((fingerprint) => rows.push(['删除公钥指纹', fingerprint, '—']));
        if (!rows.length) { previewOutput.replaceChildren(note('宿主预览没有实际差异；应用已禁用。')); return; }
        previewOutput.replaceChildren(table(['修改项', '旧值', '新值'], rows, '宿主 SSH 差异预览；不是应用结果'), note(text(result.reason, '此预览允许提交；应用仍须显式风险确认与宿主再次校验。')));
        approved = { token: result.preview_token, revision: result.revision, diff };
      } catch (error) { if (live()) previewOutput.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; if (live()) syncButtons(); }
    });
    const keysPanel = panel('公钥');
    const addBlock = node('div', 'add-key');
    append(addBlock,
      node('h3', '', '添加公钥'),
      field('粘贴 OpenSSH 公钥（每行一条，不接收私钥或密码）', addKeys, 'full'),
      append(node('div', 'form-grid'), field('生成密钥的注释', keyComment), field('或上传 .pub 公钥文件', keyUpload)),
      append(node('div', 'form-actions'), generateKey),
      keyResult);
    append(keysPanel, keysView, addBlock, node('p', 'small muted', '受保护的救援公钥不能直接勾选删除；替换救援钥须先添加新公钥并完成新连接确认。'));

    const settingsPanel = panel('连接设置');
    append(form,
      append(node('div', 'form-grid'), field('SSH 启用 / 停用', enabled), field(S.demo ? 'SSH 端口（1024–65535）' : 'SSH 端口（固定 22222）', port)),
      validation, reason,
      append(node('div', 'form-actions'), preview, apply),
      previewOutput);
    settingsPanel.append(form);

    const pendingPanel = panel('待确认事务', append(node('div', 'actions'), refresh, rollback, proof));
    append(pendingPanel, transactions, codeView,
      S.demo ? null : append(node('div', 'form-grid'), field('停用确认：重新输入当前管理员密码', sshPassword), append(node('div', 'form-actions'), confirmDisable)),
      execution);

    const detailsFold = node('details', 'fold');
    const snapshotPanel = panel('SSH 快照');
    append(snapshotPanel, summary, sourcesView);
    append(detailsFold, node('summary', '', '技术细节'), append(node('div', 'fold-body'), snapshotPanel, purgeBlock,
      note(S.demo ? '模拟确认只在隔离演示生效，不代表实机 SSH。' : '启用或修改公钥须从真实的新 SSH 连接运行 haos-manager ssh-confirm；停用须重新输入当前管理员密码。', 'warning')));

    p.append(stateLine);
    if (writable(snapshot) && writable(latest())) {
      p.append(settingsPanel, keysPanel, pendingPanel, detailsFold);
    } else {
      p.append(note(`当前仅可查看，不能修改：${text(snapshot.reason, '后端未声明 SSH 写入可用')}`, 'warning'),
        append(panel('待确认事务', refresh), transactions, codeView, execution), detailsFold);
    }
    renderEvidence(true);
    // Initial controls are disabled until the returned section has been mounted.
    queueMicrotask(() => { if (live()) syncButtons(); });
    return p;
  }

  function renderAccess(root) {
    const host = obj(S.state?.host);
    root.append(sshEditor());
    const tty = panel('TTY 与救援串口', link('打开网页终端 →', 'terminal'));
    const devices = list(host.tty || host.ttys || obj(S.state?.hardware).tty);
    // Backend tty entries: {id, device, role, readonly, reason}; no parameter values are collected, so no parameter column.
    tty.append(devices.length ? table(['设备', '用途', '说明'], devices.map((d) => [d.device || d.id || d.name, d.purpose || d.role, text(d.reason, '只读')])) : empty('后端未提供 TTY 发现结果。'));
    tty.append(node('p', 'small muted', '串口清单由宿主只读采集；串口参数只读，管理器不提供修改。'));
    root.append(tty);
  }

  function hardwareMatches(m) {
    if (S.hardwareTab === '全部') return true;
    if (['GPU', 'NPU'].includes(S.hardwareTab)) return metricKind(m) === S.hardwareTab.toLowerCase();
    if (S.hardwareTab === 'CPU') return metricKind(m) === 'cpu' || /memory|swap|zram|pressure/i.test(m.id);
    const patterns = { 'MPP / VPU': /mpp|vpu|vdec|venc|jpeg/i, RGA: /rga/i, 温控: /thermal|temperature|fan|pwm|cooling/i };
    return patterns[S.hardwareTab].test(`${m.id} ${m.device}`);
  }
  function metricPattern(id) { return new RegExp(`^${String(id).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`); }
  function metricTitle(m) {
    const core = /^npu\.core([0-9]+)$/.exec(m.id);
    if (core) return `NPU · Core ${core[1]} 负载`;
    const kind = metricKind(m).toUpperCase();
    if (kind && /\.frequency$/.test(m.id)) return `${kind} · 当前频率`;
    if (kind && TEMPERATURE.test(m.id)) return `${kind} · 温度`;
    if (kind && /\.load$/.test(m.id)) return `${kind} · 数据源负载`;
    return String(m.id);
  }
  function hardwareIdentity() {
    const info = obj(S.metrics?.info);
    return JSON.stringify([S.hardwareTab, S.metrics?.metrics.filter(hardwareMatches).map((m) => [m.id, m.device]), info.thermal_types, info.devfreq_drivers, info.drm_drivers]);
  }
  function renderHardwareReadings(root) {
    root.replaceChildren(); root.dataset.identity = hardwareIdentity();
    const matching = S.metrics?.metrics.filter(hardwareMatches) || [];
    const cards = node('div', 'grid three');
    if (S.hardwareTab === 'NPU') {
      [0, 1, 2].forEach((id) => cards.append(metricCard(`NPU · Core ${id} 负载`, metricPattern(`npu.core${id}`), { unit: '%', missingReason: `Core ${id} 未报告；缺失不代表 0%` })));
      cards.append(npuSummaryCard());
    }
    const extra = matching.filter((m) => S.hardwareTab !== 'NPU' || !/^npu\.core[012]$/.test(m.id));
    extra.slice(0, 24).forEach((m) => cards.append(metricCard(metricTitle(m), metricPattern(m.id), { device: m.device })));
    if (['GPU', 'NPU'].includes(S.hardwareTab)) {
      const kind = S.hardwareTab.toLowerCase();
      if (!matching.some((m) => /\.frequency$/.test(m.id))) cards.append(metricCard(`${S.hardwareTab} · 当前频率`, new RegExp(`^${kind}\\..*\\.frequency$`), { unit: 'MHz' }));
      if (!matching.some((m) => TEMPERATURE.test(m.id))) cards.append(metricCard(`${S.hardwareTab} · 温度`, TEMPERATURE, { kind, unit: '°C', missingReason: '未发现可明确归属的温区；不会把 SoC 温度冒充设备温度' }));
      if (kind === 'gpu' && !matching.some((m) => /\.load$/.test(m.id))) cards.append(metricCard('GPU · 整设备负载', /^gpu(?:\..*)?\.load$/, { unit: '%', missingReason: '未提供整设备 busy 数据源；频率不能换算为利用率' }));
    }
    root.append(cards);
    if (['GPU', 'NPU'].includes(S.hardwareTab)) {
      const kind = S.hardwareTab.toLowerCase();
      const trends = node('div', 'grid two');
      if (kind === 'npu') [0, 1, 2].forEach((id) => trends.append(trend(`NPU · Core ${id} 负载 · 短期趋势`, metricPattern(`npu.core${id}`))));
      const numeric = matching.filter((m) => /\.frequency$|\.load$|^npu\.core[0-9]+$/.test(m.id) && (kind !== 'npu' || !/^npu\.core[012]$/.test(m.id)));
      numeric.slice(0, kind === 'npu' ? 5 : 8).forEach((m) => trends.append(trend(`${metricTitle(m)} · 短期趋势`, metricPattern(m.id))));
      if (!numeric.some((m) => /\.frequency$/.test(m.id))) trends.append(trend(`${S.hardwareTab} · 频率短期趋势`, new RegExp(`^${kind}\\..*\\.frequency$`)));
      trends.append(trend(`${S.hardwareTab} · 温度短期趋势`, TEMPERATURE, { kind }));
      root.append(trends);
      root.append(note(kind === 'gpu' ? '频率、温度和整设备负载口径分开；Panthor 进程 profiling 尚未接入，不自动开启统计，也不把进程忙时相加冒充整卡利用率。' : '各 Core ID 独立展示；真实 0% 是空闲，缺核是 N/A。最忙核心只比较有效已报告核心，不是整体利用率。'));
    }
    const p = panel('设备指标 · 数字与来源');
    const wrap = table(['指标 / 设备', '值 / 单位', '状态 / 原因', '来源', '采样时间'], [], '同一宿主快照；N/A 不等于 0，频率与吞吐不推算利用率', 'metric-table');
    const body = wrap.querySelector('tbody'); body.id = 'metric-table-body';
    const more = node('div', 'metric-more'); more.id = 'metric-more';
    append(more, node('span', 'small muted'),
      button('再显示 30 条', () => { S.hardwareLimit += 30; renderMetricRows(body); }),
      button('显示全部', () => { S.hardwareLimit = (S.metrics?.metrics.filter(hardwareMatches) || []).length; renderMetricRows(body); }));
    p.append(wrap, more);
    renderMetricRows(body); root.append(p);
    const info = obj(S.metrics?.info);
    // Collector (rkmon-export) only maps node id -> driver name / thermal type; it never reports driver versions,
    // so no version column is rendered.
    const rows = [];
    [['devfreq', info.devfreq_drivers], ['DRM', info.drm_drivers], ['温区', info.thermal_types]].forEach(([category, entries]) => {
      Object.entries(obj(entries)).slice(0, 256).forEach(([id, driver]) => {
        if (!hardwareMatches({ id: category === '温区' ? `thermal.${id}` : id, device: text(driver, '') })) return;
        rows.push([category, id, text(driver, 'N/A · 未提供驱动名称 / 温区类型')]);
      });
    });
    const devices = panel('只读监控节点与驱动身份');
    devices.append(rows.length ? table(['类别', '节点 / sysfs 身份', '驱动名称 / 温区类型'], rows) : empty(`N/A · ${metricReason(null) || '未提供节点身份信息'}`));
    devices.append(note('节点身份来自采集快照，有效性见顶部状态；动态发现 card / render 编号，节点存在不代表加速已通过。温区类型来自 thermal/type，不猜测物理节点关联。'));
    root.append(devices);
  }
  function fanPanel(entries) {
    const p = panel('系统风扇');
    const cooling = entries.filter((d) => d.kind === 'fan' || d.kind === 'cooling');
    p.append(cooling.length ? table(['冷却设备', '类型', '当前档位', '档位范围', '说明'], cooling.map((d) => [
      text(d.id), text(d.type),
      typeof d.state === 'number' ? `${number(d.state, 0)} / ${text(d.max_state, 'N/A')}` : 'N/A',
      `${text(d.min_state ?? 0, '0')}–${text(d.max_state, 'N/A')}`,
      text(d.reason, '非风扇 cooling device')
    ])) : empty('N/A · 后端未提供 cooling_device 风扇节点；不推测风扇状态。'));
    const zones = (S.metrics?.metrics || []).filter((m) => TEMPERATURE.test(String(m.id)));
    p.append(zones.length ? table(['温区', '当前温度', '采样状态'], zones.map((m) => [text(m.id), readingLabel(m), metricReason(m) || '有效采样'])) : note('温度读数未提供；风扇档位仍以后端 cooling_device 回读为准。'));
    p.append(note('风扇档位由内核温控按温度自动调节；管理器只读监控，不提供手动调速。'));
    return p;
  }
  function renderHardware(root) {
    const labels = ['全部', 'CPU', 'GPU', 'NPU', 'MPP / VPU', 'RGA', '温控'];
    root.append(tabs(labels, S.hardwareTab, (tab) => { S.hardwareTab = tab; S.hardwareLimit = 30; renderPage(); }));
    const readings = node('div'); readings.id = 'hardware-readings'; renderHardwareReadings(readings); root.append(readings);
    const devices = panel('参数设备与组件身份'); const hardware = S.state?.hardware;
    const entries = Array.isArray(hardware) ? hardware : [];
    const visible = entries.filter((d) => hardwareMatches({ id: d.id, device: `${d.kind} ${text(obj(obj(S.metrics?.info).devfreq_drivers)[d.id], '')}` }));
    devices.append(visible.length ? table(['设备身份', '类型', 'governor', '当前频率', '频率范围 / 可用值', '状态 / 原因'], visible.map((d) => [d.id, text(d.kind), text(d.governor), d.kind === 'cpu' ? `${number(d.current_khz, 0)} kHz` : d.kind === 'devfreq' ? `${number(metricReading({ value: d.current_hz, unit: 'Hz' }).value)} MHz` : 'N/A', d.kind === 'cpu' ? `${number(d.min_khz, 0)}–${number(d.max_khz, 0)} kHz · 可用 ${text(d.available_frequencies)} · ${text(d.available_governors)}` : text(d.available_frequencies), `${d.readonly === false ? '运行时能力' : '只读'} · ${text(d.reason)}`])) : empty('N/A · 未提供该类参数设备清单；不代表监控节点不存在。'));
    root.append(devices);
    const tuning = panel('参数与统计开关 · 与监控隔离');
    append(tuning, note('两线风扇没有 RPM 传感器，PWM 不证明转动；NPU 各核心、MPP 各引擎、RGA 各调度器分别展示。GPU 没有整设备 busy 来源时利用率 N/A。'), note('CPU 运行时写入仅在隔离 fixture 中可用；生产后端已在边界禁用 CPU 写入（持久恢复与板端验收未完成），网页不暴露生产 CPU 写入口。GPU / devfreq / MPP interval / Panthor profiling 写入仍只读，不更改热保护。', 'warning'));
    root.append(tuning);
    if (['全部', '温控'].includes(S.hardwareTab)) root.append(fanPanel(entries));
    if (['全部', 'CPU'].includes(S.hardwareTab)) root.append(cpuEditor(entries));
  }
  function cpuEditor(entries) {
    const p = panel('CPU policy · 仅隔离 fixture 预览 / 保存');
    const policies = entries.filter((d) => d.kind === 'cpu' && typeof d.id === 'string' && /^policy[0-9]{1,3}$/.test(d.id));
    const policy = select(policies.map((d) => [d.id, d.id]));
    const governor = select([]); const low = input('number'); const high = input('number');
    low.step = high.step = '1';
    const form = node('form'); const reason = note(''); const output = node('div'); const execution = node('div');
    const preview = node('button', '', '预览 CPU 修改'); preview.type = 'submit';
    let approved = null; let busy = false;
    const selected = () => policies.find((d) => d.id === policy.value);
    const enabled = () => {
      const d = selected();
      return S.demo && S.authenticated && !!S.csrf && !S.stateError && d?.readonly === false && Array.isArray(d.available_governors) && d.available_governors.length > 0 && d.available_governors.every((v) => typeof v === 'string') && Array.isArray(d.available_frequencies) && ['min_khz', 'max_khz', 'hardware_min_khz', 'hardware_max_khz'].every((key) => Number.isSafeInteger(d[key]) && d[key] > 0);
    };
    const changes = () => {
      const d = selected(); const min = Number(low.value); const max = Number(high.value);
      if (!enabled() || !low.value || !high.value || !Number.isSafeInteger(min) || !Number.isSafeInteger(max) || min < d.hardware_min_khz || max > d.hardware_max_khz || min > max || !d.available_governors.includes(governor.value) || (d.available_frequencies.length && [min, max].some((v) => !d.available_frequencies.includes(v)))) return null;
      return { policy: d.id, governor: governor.value, min_khz: min, max_khz: max };
    };
    const save = button('保存已预览 CPU 修改 · 非持久', async () => {
      const current = changes();
      if (busy || !approved || JSON.stringify(current) !== JSON.stringify(approved.changes)) return;
      const params = { service: 'cpu', changes: { ...approved.changes }, revision: approved.revision };
      if (!await confirmAction('CPU fixture 保存', '仅修改隔离演示 CPU policy。生产未板验，且尚未完成持久恢复；返回 persistent:false 不代表重启后保留。保存后核对实际回读，失败不自动重试。', params)) return;
      if (!enabled() || !approved || JSON.stringify(changes()) !== JSON.stringify(params.changes) || approved.revision !== params.revision) return;
      approved = null; busy = true; syncButtons();
      try { await runAt(execution, 'config.apply', params, 'CPU fixture 保存'); }
      finally { busy = false; syncButtons(); }
    }, 'primary', true);
    function syncButtons() {
      const disabled = !enabled() || busy;
      policy.disabled = busy || !S.demo || !S.authenticated || !S.csrf || !policies.length;
      governor.disabled = low.disabled = high.disabled = disabled;
      preview.disabled = disabled || !changes(); save.disabled = disabled || !approved;
    }
    function invalidate() { approved = null; output.replaceChildren(note('参数已变化，必须重新预览。')); syncButtons(); }
    function syncPolicy() {
      approved = null; output.replaceChildren(); execution.replaceChildren();
      const d = selected();
      governor.replaceChildren(...(Array.isArray(d?.available_governors) ? d.available_governors.map((v) => { const o = node('option', '', v); o.value = v; return o; }) : []));
      governor.value = text(d?.governor, ''); low.value = text(d?.min_khz, ''); high.value = text(d?.max_khz, '');
      low.min = high.min = text(d?.hardware_min_khz, ''); low.max = high.max = text(d?.hardware_max_khz, '');
      reason.textContent = !S.demo ? '生产只读：未完成 CPU 持久恢复与板端验收，运行时 readonly:false 也不开放生产写入。' : enabled() ? `仅隔离 fixture；范围 ${d.hardware_min_khz}–${d.hardware_max_khz} kHz。须选择设备实际允许的 governor / 频率，保存不是持久化。` : '只读：未发现完整且 readonly:false 的有效 CPU policy，或会话未授权。';
      syncButtons();
    }
    policy.addEventListener('change', syncPolicy); governor.addEventListener('change', invalidate); low.addEventListener('input', invalidate); high.addEventListener('input', invalidate);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); const requested = changes(); if (busy || !requested) return;
      approved = null; busy = true; syncButtons();
      try {
        const result = await runAt(output, 'config.preview', { service: 'cpu', changes: requested }, 'CPU fixture 预览');
        if (enabled() && JSON.stringify(changes()) === JSON.stringify(requested) && result?.ok === true && result.readonly === false && result.service === 'cpu' && /^[a-f0-9]{64}$/.test(result.revision) && JSON.stringify(result.changes) === JSON.stringify(requested)) approved = { changes: requested, revision: result.revision };
        else output.prepend(note('保存禁用：未得到匹配的可写 CPU 预览与 revision。', 'warning'));
      } finally { busy = false; syncButtons(); }
    });
    append(form, append(node('div', 'form-grid'), field('CPU policy', policy), field('governor', governor), field('最小频率（kHz）', low), field('最大频率（kHz）', high)), reason, append(node('div', 'form-actions'), preview, save), output, execution);
    p.append(form); syncPolicy(); return p;
  }
  function renderMetricRows(body) {
    const labels = ['指标 / 设备', '值 / 单位', '状态 / 原因', '来源', '采样时间'];
    const metrics = S.metrics?.metrics.filter(hardwareMatches) || [];
    const shown = metrics.slice(0, S.hardwareLimit);
    const rows = shown.map((m) => {
      const reason = metricReason(m); const reading = metricReading(m); const row = node('tr');
      [append(node('div'), node('span', '', metricTitle(m)), node('span', 'mono', m.id), node('span', 'muted mono', text(m.device, '设备未提供'))), `${reason ? 'N/A' : `${number(reading.value)}${reading.unit ? ` ${reading.unit}` : ''}`}`, reason || '有效采样', text(m.source, 'N/A · 来源未提供'), time(S.metrics.sample_time)].forEach((v, index) => {
        const td = node('td'); td.dataset.label = labels[index] || '';
        td.append(v instanceof Node ? v : node('span', '', v)); row.append(td);
      });
      return row;
    });
    if (!rows.length) { const row = node('tr'); const cell = node('td', '', `N/A · ${metricReason(null)}`); cell.colSpan = 5; row.append(cell); rows.push(row); }
    body.replaceChildren(...rows);
    const more = body.closest('.panel')?.querySelector('.metric-more');
    if (more) {
      more.hidden = shown.length >= metrics.length;
      const status = more.querySelector('span'); if (status) status.textContent = `显示 ${shown.length} / ${metrics.length} 条`;
      const [next, all] = [...more.querySelectorAll('button')];
      if (next) next.hidden = shown.length >= metrics.length;
      if (all) all.hidden = shown.length >= metrics.length;
    }
  }

  function containerClass(c) {
    if (c.classification === 'managed') return 'managed';
    if (['independent', 'adopted'].includes(c.classification)) return 'independent';
    return 'unknown';
  }
  function classificationLabel(c) {
    if (c.classification === 'adopted') return '独立容器 · 已明确接管';
    if (c.classification === 'independent') return '独立候选 · 未接管 / 只读';
    return { managed: 'HA 受管', unknown: '未识别 · 只读' }[containerClass(c)];
  }
  function capabilities(c) { return Array.isArray(c.actions) ? c.actions : []; }
  // Terminal targets: running containers with a backend category of managed / independent. hassio_observer
  // runs a minimal image without /bin/sh, so `docker exec -it <id> /bin/sh` can never succeed there.
  function terminalTargetable(c) {
    return c?.status === 'running' && ['managed', 'independent'].includes(c.category) && c.name !== 'hassio_observer';
  }
  function isAllowed(c, act) {
    if (dockerAvailable() !== true || S.stateError || c.disabled === true) return false;
    if (act !== 'adopt' && c.readonly === true) return false;
    return capabilities(c).includes(act);
  }
  function resourceValue(c, key, unit) {
    const r = obj(c.resources); const value = r[key];
    if (dockerAvailable() === false || c.status === 'unavailable') return 'N/A · Docker 不可达';
    const validStatus = r.status === 'ok' || (r.status === 'warming' && !key.endsWith('_per_second') && key !== 'cpu_percent');
    if (!validStatus || typeof value !== 'number' || !Number.isFinite(value) || value < 0) return `N/A · ${text(r.reason, '未提供有效资源采样')}`;
    if (unit === 'bytes') return bytesLabel(value);
    if (unit === 'bytes/s') return `${bytesLabel(value)}/s`;
    return `${number(value, key === 'cpu_percent' || key.endsWith('_per_second') ? 1 : 0)} ${unit}`;
  }
  function containerResources(c) {
    const r = obj(c.resources); const p = panel('容器资源 · 固定指标');
    p.append(kv([['采样时间', time(r.sample_time)], ['采集状态', text(r.status)], ['来源', text(r.source)], ['采集原因', text(r.reason)], ['健康检查', text(r.health)], ['重启次数', number(r.restarts, 0)]]));
    const metrics = [['CPU', 'cpu_percent', '%'], ['内存使用', 'memory_bytes', 'bytes'], ['内存限制', 'memory_limit_bytes', 'bytes'], ['网络接收累计', 'net_rx_bytes', 'bytes'], ['网络发送累计', 'net_tx_bytes', 'bytes'], ['网络接收速率', 'net_rx_bytes_per_second', 'bytes/s'], ['网络发送速率', 'net_tx_bytes_per_second', 'bytes/s'], ['块设备读取累计', 'block_read_bytes', 'bytes'], ['块设备写入累计', 'block_write_bytes', 'bytes'], ['块设备读取速率', 'block_read_bytes_per_second', 'bytes/s'], ['块设备写入速率', 'block_write_bytes_per_second', 'bytes/s']];
    p.append(table(['指标', '值 / 单位（N/A 附原因）'], metrics.map(([label, key, unit]) => [label, resourceValue(c, key, unit)])), note('CPU / 速率需要两次有效共享采样，CPU 可超过 100%。快照不是实时流；缺失、停止或故障不显示为零。'));
    return p;
  }
  function haAllowed(service, target, act) {
    if (!service || S.stateError || service.disabled === true || service.readonly === true) return false;
    const fixed = target === 'core' ? ['info', 'check', 'start', 'stop', 'restart', 'update', 'options'] : target === 'supervisor' ? ['info', 'restart', 'update', 'repair'] : [];
    return fixed.includes(act) && capabilities(service).includes(act);
  }
  function renderContainers(root) {
    if (dockerAvailable() === false) root.append(note('Docker 不可达：容器指标与引擎维护降级。宿主监控、journal 与宿主终端仍独立可用。旧容器快照不代表当前运行。', 'warning'));
    root.append(note('独立容器可能令 HAOS 显示 unsupported / unhealthy。不会伪装 labels 或关闭检测；未知对象不提供生命周期修改。'));
    const search = input('search', '', 128); const category = select([['all', '全部类别'], ['managed', 'HA 受管'], ['independent', '独立'], ['unknown', '未识别']]);
    const p = panel('容器工作区'); const cards = node('div', 'container-list'); const detail = node('div');
    p.append(append(node('div', 'toolbar'), field('搜索名称 / ID / 镜像', search), field('分类', category)), cards);
    const containers = list(S.state?.containers);
    const draw = () => {
      const selected = containers.filter((c) => `${c.name} ${c.id} ${text(c.image)}`.toLowerCase().includes(search.value.toLowerCase()) && (category.value === 'all' || containerClass(c) === category.value));
      cards.replaceChildren(...selected.map((c) => {
        const card = node('article', `container-card${String(c.id) === S.selectedContainer ? ' selected' : ''}`);
        append(card, append(node('div', 'section-heading'), node('h3', '', c.name || c.id), statusBadge(dockerAvailable() === false ? 'unavailable' : c.status)), node('p', 'small', classificationLabel(c)), node('p', 'small mono muted', text(c.image)));
        card.append(identity([['CPU', resourceValue(c, 'cpu_percent', '%')], ['内存', resourceValue(c, 'memory_bytes', 'bytes')]]));
        const resources = obj(c.resources);
        card.append(node('p', 'small mono muted', `采样 ${time(resources.sample_time)} · ${text(resources.status, '未提供采集状态')} · ${text(resources.source, '来源 N/A')} · ${text(resources.reason, '未提供资源采集原因')}`));
        card.append(button('查看详情与操作', () => { S.selectedContainer = String(c.id); draw(); renderContainerDetail(detail, c); }, 'small-button'));
        return card;
      }));
      if (!selected.length) cards.append(empty('没有匹配容器，或引擎未提供清单。不会用示例容器填充。'));
    };
    search.addEventListener('input', draw); category.addEventListener('change', draw); draw();
    root.append(p, detail, repairPanel());
    const chosen = containers.find((c) => String(c.id) === S.selectedContainer);
    if (chosen) renderContainerDetail(detail, chosen);
    const ha = panel('HA / Supervisor 支持操作');
    const target = select([['core', 'Home Assistant Core'], ['supervisor', 'Supervisor']]);
    const act = select([['info', '读取信息'], ['check', '配置检查'], ['start', '启动 Core'], ['stop', '停止 Core'], ['restart', '重启'], ['update', '官方渠道更新'], ['options', 'Core 固定布尔选项']]);
    const version = input('text', '', 32); version.autocomplete = 'off';
    const optionControls = ['boot', 'watchdog', 'backups_exclude_database', 'duplicate_log_file'].map((key) => ({ key, control: select([['', '不修改'], ['true', 'true · 启用'], ['false', 'false · 禁用']]) }));
    const options = node('div', 'form-grid');
    optionControls.forEach(({ key, control }) => options.append(field(`Core · ${key}`, control)));
    const reason = node('p', 'small muted'); const output = node('div'); let busy = false;
    const canVersion = () => target.value === 'core' && act.value === 'update' && haAllowed(serviceMatch('core'), 'core', 'update') && Array.isArray(serviceMatch('core')?.capabilities) && serviceMatch('core').capabilities.includes('version');
    const requestParams = () => {
      if (!haAllowed(serviceMatch(target.value), target.value, act.value) || !S.csrf || !S.authenticated) return null;
      const params = { target: target.value, action: act.value };
      if (canVersion() && version.value.trim()) {
        if (!CORE_VERSION.test(version.value.trim())) return null;
        params.version = version.value.trim();
      }
      if (target.value === 'core' && act.value === 'options') {
        params.options = {};
        optionControls.forEach(({ key, control }) => { if (['true', 'false'].includes(control.value)) params.options[key] = control.value === 'true'; });
        if (!Object.keys(params.options).length) return null;
      }
      return params;
    };
    const submit = button('提交支持操作', async () => {
      const params = requestParams(); if (busy || !params) return;
      busy = true; sync();
      try { await runAt(output, 'ha.action', params, `HA 支持操作 · ${params.target} ${params.action}`, ['info', 'check'].includes(params.action) ? null : '启动 / 停止 / 重启 / 更新 / 配置变更可能中断 HA 或加载项。仅走已支持的官方接口，不直接重建受管容器；请先备份并核对固定参数。后台任务受理不代表执行完成。'); }
      finally { busy = false; sync(); }
    }, 'primary');
    function sync() {
      const service = serviceMatch(target.value); const allowed = haAllowed(service, target.value, act.value);
      const pin = canVersion(); const coreOptions = target.value === 'core' && act.value === 'options';
      target.disabled = act.disabled = busy;
      version.disabled = version.readOnly = !pin || busy || !S.csrf;
      if (!pin) version.value = '';
      version.placeholder = pin ? '留空走官方默认更新；例如 2026.12.1' : '只读：仅 Core update 且正式 CLI 声明 version 时可填写';
      optionControls.forEach(({ control }) => { control.disabled = !coreOptions || !allowed || busy || !S.csrf; if (!coreOptions) control.value = ''; });
      submit.disabled = busy || !requestParams();
      reason.textContent = !allowed ? `不可用：services.actions 未声明此固定操作。${text(service?.reason, '未发现 HA / CLI / Supervisor 能力，不能绕过接口')}` : pin && version.value.trim() && !CORE_VERSION.test(version.value.trim()) ? 'Core 版本格式无效；必须符合后端允许的版本格式，如 2026.12.1。' : coreOptions && !requestParams() ? '请至少选择一个固定布尔选项；未修改项不回传，不接受任意 JSON。' : '按 services.actions 开放固定操作，后端再次核验；等待任务实际结果。version 仅 Core update 可选，Supervisor / addon / plugin 不开放任意 pin。';
    }
    target.addEventListener('change', sync); act.addEventListener('change', sync); version.addEventListener('input', sync);
    optionControls.forEach(({ control }) => control.addEventListener('change', sync));
    append(ha, append(node('div', 'toolbar'), field('目标', target), field('操作', act), field('Core 版本（可选）', version)), options, reason, submit, output, note('Supervisor 处于 failed / 未运行状态时，“重启”会先执行 reset-failed 再重启宿主 haos-supervisor.service；Core 操作仍须 Supervisor 与 HA CLI 可用。addon options 明确禁用：CLI 5.6.0 缺少此命令，不能绕过 CLI 注入 token / API。受管 addon / plugin 未发现正式身份与能力时仅只读，不凭容器名字推断操作。')); sync(); root.append(ha);

    const addons = panel('加载项（Add-ons）· 官方 HA CLI');
    const addonOut = node('div'); const addonTable = node('div'); const addonResult = node('div');
    let addonRows = Array.isArray(S.addons.rows) ? S.addons.rows.slice(0, 128) : [];
    let addonBusy = false;
    const addonSelect = select([]);
    const addonAct = select([['info', '读取信息'], ['status', '读取实际状态'], ['logs', '日志'], ['start', '启动'], ['stop', '停止'], ['restart', '重启'], ['update', '官方渠道更新'], ['install', '安装新加载项'], ['uninstall', '卸载选中加载项']]);
    const addonLines = input('number', 100); addonLines.min = '1'; addonLines.max = '500';
    const addonVersion = input('text', '', 64); addonVersion.placeholder = '可选：仅 update 且 CLI 声明 version 时填写'; addonVersion.autocomplete = 'off';
    const addonInstall = input('text', '', 80); addonInstall.placeholder = 'install 时填写新加载项 slug'; addonInstall.autocomplete = 'off';
    const addonReason = node('p', 'small muted');
    const addonAvailable = () => {
      const service = serviceMatch('supervisor');
      return !!service && !S.stateError && service.disabled !== true && service.readonly !== true && Array.isArray(service.actions) && service.actions.includes('info') && !!S.csrf && S.authenticated;
    };
    const addonLoad = button('刷新加载项列表', () => { loadAddons(); });
    function addonTerminalContainer(slug) {
      const matches = list(S.state?.containers).filter((c) => {
        const name = String(c.name || '').replace(/^\/+/, '');
        return (name === `addon_${slug}` || name === `app_${slug}`) && c.category === 'managed';
      });
      return matches.length === 1 && matches[0].status === 'running' && dockerAvailable() === true ? matches[0] : null;
    }
    function drawAddons() {
      addonTable.replaceChildren(addonRows.length ? table(['名称', 'Slug', '版本', '状态', '更新', '容器'], addonRows.map((r) => {
        const state = r.state === 'started' ? 'running' : r.state;
        const container = addonTerminalContainer(r.slug);
        const enter = container
          ? button('进入容器', () => { S.terminal.target = String(container.id); location.hash = '#terminal'; }, 'small-button')
          : node('span', 'muted', '—');
        return [r.name, r.slug, r.version, statusBadge(state), r.update_available === true ? '有可用更新' : r.update_available === false ? '无' : '未提供', enter];
      })) : empty('尚未读取加载项列表，或未安装任何加载项。不会用示例填充。'));
    }
    function requestAddonParams() {
      if (!addonAvailable()) return null;
      const action = addonAct.value;
      const slug = action === 'install' ? addonInstall.value.trim() : addonSelect.value;
      if (!/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug) || slug === 'self') return null;
      const params = { target: 'addon', action, slug };
      if (action === 'logs') {
        const lines = Number(addonLines.value);
        if (!Number.isInteger(lines) || lines < 1 || lines > 500) return null;
        params.lines = lines;
      }
      if (action === 'install' || action === 'uninstall') params.confirm = true;
      if (action === 'update' && addonVersion.value.trim()) {
        if (!/^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$/.test(addonVersion.value.trim())) return null;
        params.version = addonVersion.value.trim();
      }
      return params;
    }
    function syncAddon() {
      const busy = addonBusy || S.addons.busy; const available = addonAvailable(); const current = addonSelect.value;
      addonSelect.replaceChildren(...addonRows.map((r) => { const o = node('option', '', `${r.name} · ${r.slug}`); o.value = r.slug; return o; }));
      if (addonRows.some((r) => r.slug === current)) addonSelect.value = current;
      addonSelect.disabled = busy || !available || !addonRows.length || addonAct.value === 'install';
      addonAct.disabled = busy || !available || !addonRows.length;
      const logging = addonAct.value === 'logs';
      const updating = addonAct.value === 'update';
      const installing = addonAct.value === 'install';
      addonLines.disabled = !logging || busy || !available || !addonRows.length || !S.csrf;
      addonVersion.disabled = !updating || busy || !available || !addonRows.length || !S.csrf;
      if (!updating) addonVersion.value = '';
      addonInstall.disabled = !installing || busy || !available || !S.csrf;
      if (!installing) addonInstall.value = '';
      addonLoad.disabled = busy || !available;
      addonSubmit.disabled = busy || !requestAddonParams();
      addonReason.textContent = !available ? '不可用：Supervisor 未声明可用信息，或会话缺少 CSRF；不绕过 HA CLI 直接操作受管容器。' : !addonRows.length && !installing ? '尚无加载项清单，请刷新列表；不凭容器名称推断 addon。' : logging && !requestAddonParams() ? '日志行数必须为 1–500 的整数。' : installing && !requestAddonParams() ? '请输入有效的加载项 slug（不能为 self）。' : '仅经官方 HA CLI 执行固定动作；安装 / 卸载 / 启动 / 停止 / 重启 / 更新会再次确认并回读实际状态。update 可选版本仅在正式 CLI 声明 --version 时可用；options 明确禁用。';
    }
    async function loadAddons() {
      if (S.addons.busy || !addonAvailable()) return;
      S.addons.busy = true; syncAddon();
      addonOut.replaceChildren(note('正在读取加载项列表；等待宿主任务结果，不会自动重试。'));
      try {
        const result = await action('ha.action', { target: 'addon', action: 'list' }, '加载项列表');
        if (result?.ok === true) {
          const raw = obj(result.data).addons;
          if (!Array.isArray(raw)) throw new Error('加载项列表响应缺少 addons 数组，未更新清单。');
          const seen = new Set(); const rows = [];
          raw.slice(0, 128).forEach((item) => {
            const r = obj(item); const slug = text(r.slug, '');
            if (!/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug) || slug === 'self' || seen.has(slug)) return;
            seen.add(slug);
            rows.push({ name: text(r.name, slug), slug, version: text(r.version, 'N/A'), state: text(r.state, 'unknown'), update_available: typeof r.update_available === 'boolean' ? r.update_available : null });
          });
          addonRows = rows; S.addons.rows = rows; S.addons.at = Date.now();
          addonOut.replaceChildren(note(`已读取 ${rows.length} 个已安装加载项；仅显示名称、Slug、版本、状态与更新标记，不展示 options 或凭据。`));
        } else addonOut.replaceChildren(resultBlock(result));
      } catch (error) { addonOut.replaceChildren(note(error.message, 'danger')); }
      finally {
        if (S.addons.at === null) S.addons.at = Date.now();
        S.addons.busy = false;
        if (addons.isConnected) { drawAddons(); syncAddon(); drawOfficial(); }
        else if (S.page === 'containers' && S.authenticated) renderPage();
      }
    }
    const addonSubmit = button('执行加载项操作', async () => {
      const params = requestAddonParams(); if (!params || addonBusy) return;
      addonBusy = true; syncAddon();
      try {
        if (params.action === 'logs') {
          addonResult.replaceChildren(note('请求已提交，等待服务端结果；不会自动重试。'));
          try {
            const result = await action('ha.action', params, `加载项日志 · ${params.slug}`);
            if (result?.ok === true && Array.isArray(result.lines)) {
              addonResult.replaceChildren(node('h3', '', `加载项日志 · ${params.slug}`), node('pre', 'result-code', result.lines.map((line) => text(line, '')).join('\n') || '（无日志行）'), note('日志已由后端脱敏；仍可能包含应用自行输出的敏感信息，分享前人工核对。', 'warning'));
            } else addonResult.replaceChildren(resultBlock(result));
          } catch (error) { addonResult.replaceChildren(note(error.message, 'danger')); }
        } else {
          const mutation = ['start', 'stop', 'restart', 'update', 'install', 'uninstall'].includes(params.action);
          const result = await runAt(addonResult, 'ha.action', params, `加载项操作 · ${params.slug} ${params.action}`, mutation ? `目标加载项 ${params.slug}。安装 / 卸载 / 启动 / 停止 / 重启 / 更新可能中断加载项或 HA；仅走官方 HA CLI，版本选择仅使用正式 CLI 声明的参数，不接受 options 写入。请先备份并等待后台任务实际结果。` : null);
          if (result?.ok === true && ['install', 'uninstall'].includes(params.action)) loadAddons();
        }
      } finally { addonBusy = false; syncAddon(); }
    }, 'primary');
    addonSelect.addEventListener('change', syncAddon); addonAct.addEventListener('change', syncAddon); addonLines.addEventListener('input', syncAddon); addonVersion.addEventListener('input', syncAddon); addonInstall.addEventListener('input', syncAddon);
    append(addons, note('加载项清单与操作仅通过官方 HA CLI；运行中的对应容器可直接进入终端并预选，不读取或修改 addon options，不通过 Docker 启停受管容器。安装/卸载与版本选择在 CLI 能力不足时会只读拒绝。'), append(node('div', 'toolbar'), addonLoad), addonOut, addonTable, append(node('div', 'toolbar'), field('已安装加载项', addonSelect), field('操作', addonAct), field('新加载项 slug（install）', addonInstall), field('版本（可选，仅 update）', addonVersion), field('日志行数（1–500）', addonLines, 'compact')), addonReason, addonSubmit, addonResult);
    const official = panel('官方版本选择 · 受管 Core / Supervisor / Add-ons');
    const officialOut = node('div'); const officialTable = node('div');
    const officialLoad = button('读取官方版本', loadOfficial);
    let officialBusy = false;
    const officialAllowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const canPinCoreVersion = () => target.value === 'core' && act.value === 'update' && haAllowed(serviceMatch('core'), 'core', 'update') && Array.isArray(serviceMatch('core')?.capabilities) && serviceMatch('core').capabilities.includes('version');
    const updateFlag = (v) => v === true ? '有可用更新' : v === false ? '无' : '未提供';
    function drawOfficial() {
      const r = obj(S.official.result); const core = obj(r.core); const supervisor = obj(r.supervisor); const osInfo = obj(r.os);
      const coreLatest = text(core.version_latest, '');
      const rows = [
        ['Home Assistant Core', 'core', text(core.version), coreLatest, updateFlag(core.update_available),
          coreLatest && CORE_VERSION.test(coreLatest) && canPinCoreVersion()
            ? button('填入 Core 更新版本', () => { target.value = 'core'; act.value = 'update'; version.value = coreLatest; sync(); version.focus(); }, 'small-button')
            : node('span', 'muted', '只读（CLI 未声明 --version 或未授权）')],
        ['Supervisor', 'supervisor', text(supervisor.version), text(supervisor.version_latest), updateFlag(supervisor.update_available),
          node('span', 'muted', '仅官方渠道更新，不支持任意版本')],
        ['Home Assistant OS', 'os', text(osInfo.version), text(osInfo.version_pending, '无'), '—',
          node('span', 'muted', '宿主 OS 使用独立 OTA 入口')]
      ];
      list(r.addons).forEach((item) => {
        const slug = text(item.slug, ''); const latest = text(item.version_latest, '');
        const installed = addonRows.some((row) => row.slug === slug);
        rows.push([text(item.name, slug), slug, text(item.version), latest, updateFlag(item.update_available),
          latest && installed && addonAvailable()
            ? button('填入加载项更新版本', () => { addonAct.value = 'update'; addonSelect.value = slug; addonVersion.value = latest; syncAddon(); addonVersion.focus(); }, 'small-button')
            : node('span', 'muted', installed ? '请先核对加载项操作能力' : '未安装')]);
      });
      officialTable.replaceChildren(rows.length ? table(['受管对象', '标识', '当前版本', '官方版本 / 待生效', '更新标记', '选用'], rows) : empty('尚未读取官方版本；点击「读取官方版本」按官方 ha core/addons/supervisor/os info 获取。'));
    }
    async function loadOfficial() {
      if (officialBusy || !officialAllowed()) return;
      officialBusy = true; officialLoad.disabled = true;
      officialOut.replaceChildren(note('正在通过官方 HA CLI 读取版本；等待宿主任务结果，不会自动重试。'));
      try {
        const result = await action('official.versions', {}, '读取官方版本');
        if (!result || result.ok !== true) throw new Error('官方版本读取失败或未返回有效结果。');
        S.official.result = result; S.official.at = Date.now(); S.official.error = '';
        officialOut.replaceChildren(note(`官方来源：${text(result.source, 'public HA CLI')} · ${time(S.official.at)} · ${text(result.reason, '')}`));
      } catch (error) { S.official.error = error.message; officialOut.replaceChildren(note(error.message, 'danger')); }
      finally { officialBusy = false; officialLoad.disabled = !officialAllowed(); drawOfficial(); }
    }
    append(official, note('版本直接读取官方 ha core/addons/supervisor/os info 的 version_latest；选用后仅填入上方对应更新表单，仍须经既有能力检查与二次确认。独立容器不按此处版本自动拉取可变镜像 tag，仍须本地已批准 ARM64 digest。'), append(node('div', 'toolbar'), officialLoad), officialOut, officialTable);
    drawAddons(); syncAddon(); drawOfficial(); root.append(addons, official, storePanel(), authPanel(), recorderPanel(), coreUpgradePanel(), supervisorChannelPanel());
    if (!S.addons.at && addonAvailable()) loadAddons();
    if (!S.official.at && officialAllowed()) loadOfficial();
  }
  function storePanel() {
    const p = panel('加载项仓库 · 官方 HA CLI');
    const out = node('div'); const tableOut = node('div'); const execution = node('div');
    let rows = []; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const url = input('url', '', 200); url.placeholder = 'https://github.com/owner/repo（公网 https 仓库地址）'; url.autocomplete = 'off';
    function draw() {
      tableOut.replaceChildren(rows.length ? table(['名称', 'Slug', '保护', '操作'], rows.map((r) => [
        text(r.name), text(r.slug), r.protected === true ? '官方 / 本地 · 受保护' : '可删除',
        r.protected === true ? node('span', 'muted', '—') : button('删除仓库', async () => {
          const slug = String(r.slug);
          await runAt(execution, 'store.remove', { slug, confirm: true }, `删除加载项仓库 · ${slug}`,
            `将调用官方 ha store delete ${slug}。仍被已安装加载项使用的仓库会被 CLI 拒绝；删除后该仓库的加载项不再出现在商店。执行后回读仓库列表确认。`);
          await load();
        }, 'small-button', !allowed() || busy)
      ])) : empty('尚未读取仓库列表，或 Supervisor 未返回仓库。'));
    }
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
      out.replaceChildren(note('正在读取 ha supervisor info 的仓库列表…'));
      try {
        const result = await action('store.list', {}, '加载项仓库列表');
        if (result?.ok === true && Array.isArray(result.repositories)) {
          rows = result.repositories.slice(0, 64).map((r) => obj(r));
          out.replaceChildren(note(`已读取 ${rows.length} 个仓库；core / local 受保护，不可删除。`));
        } else { rows = []; out.replaceChildren(resultBlock(result)); }
      } catch (error) { rows = []; out.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); draw(); }
    }
    const add = button('添加仓库', async () => {
      const value = url.value.trim();
      if (busy || !allowed()) return;
      if (!/^https:\/\/\S+$/.test(value) || value.length > 200) { execution.replaceChildren(note('仓库地址必须是公网 https 地址（最长 200 字符），最终由后端核验。', 'danger')); return; }
      await runAt(execution, 'store.add', { url: value, confirm: true }, '添加加载项仓库',
        `将调用官方 ha store add ${value} 并刷新商店，随后回读仓库列表确认新增。第三方仓库的加载项由仓库作者维护，安装前请自行核对来源。`);
      await load();
    }, 'primary', true);
    const loadButton = button('读取仓库列表', load, '', true);
    function sync() {
      loadButton.disabled = busy || !allowed();
      add.disabled = busy || !allowed() || !/^https:\/\/\S+$/.test(url.value.trim());
      url.disabled = busy || !allowed();
    }
    url.addEventListener('input', sync);
    append(p, note('仓库增删仅通过官方 ha store add / delete；添加与删除均回读 supervisor info 的 addons_repositories 确认。被已安装加载项使用的仓库删除会被拒绝。'), append(node('div', 'toolbar'), loadButton), out, tableOut, append(node('div', 'toolbar'), field('新仓库 https 地址', url), add), execution);
    sync(); draw(); if (allowed()) load();
    return p;
  }

  function authPanel() {
    const p = panel('HA 账号密码重置 · 官方 HA CLI');
    const out = node('div'); const execution = node('div');
    let users = []; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const userSelect = select([]);
    const password = input('password', '', 128); password.autocomplete = 'new-password';
    const repeat = input('password', '', 128); repeat.autocomplete = 'new-password';
    const reason = node('p', 'small muted');
    const validPassword = (value) => value.length >= 8 && value.length <= 128 && !/[\u0000-\u001f]/.test(value);
    const load = button('读取 HA 用户', async () => {
      if (busy || !allowed()) return;
      busy = true; sync();
      out.replaceChildren(note('正在读取 ha auth list…'));
      try {
        const result = await action('auth.list', {}, 'HA 用户列表');
        if (result?.ok === true && Array.isArray(result.users)) {
          users = result.users.slice(0, 64).map((u) => obj(u));
          out.replaceChildren(table(['用户名', '名称', '所有者', '启用', '仅本地'], users.map((u) => [text(u.username), text(u.name), u.is_owner === true ? '是' : '否', u.is_active === true ? '是' : '否', u.local_only === true ? '是' : '否'])));
        } else { users = []; out.replaceChildren(resultBlock(result)); }
      } catch (error) { users = []; out.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }, '', true);
    const submit = button('重置密码', async () => {
      if (busy || !allowed()) return;
      const username = userSelect.value;
      if (!username || !validPassword(password.value) || password.value !== repeat.value) { sync(); return; }
      await runAt(execution, 'auth.reset', { username, password: password.value, confirm: true }, `重置 HA 密码 · ${username}`,
        `将调用官方 ha auth reset 重置用户 ${username} 的密码，并回读用户仍处于启用状态。密码只随本次请求提交，不在结果、任务记录或审计中显示；重置后该用户已登录的会话可能失效。`);
      password.value = ''; repeat.value = ''; sync();
    }, 'danger-button', true);
    function sync() {
      const current = userSelect.value;
      userSelect.replaceChildren(...users.map((u) => { const o = node('option', '', `${text(u.username)} · ${text(u.name)}`); o.value = String(u.username); return o; }));
      if (users.some((u) => String(u.username) === current)) userSelect.value = current;
      load.disabled = busy || !allowed();
      userSelect.disabled = busy || !allowed() || !users.length;
      password.disabled = repeat.disabled = busy || !allowed() || !users.length;
      submit.disabled = busy || !allowed() || !userSelect.value || !validPassword(password.value) || password.value !== repeat.value;
      reason.textContent = !users.length ? '先读取 HA 用户列表；不凭猜测提供用户名。' : !validPassword(password.value) ? '密码需 8–128 位且不含控制字符；最终由 HA 密码策略核验。' : password.value !== repeat.value ? '两次输入的密码不一致。' : '密码不会显示或记录；提交前须再次确认。';
    }
    userSelect.addEventListener('change', sync); password.addEventListener('input', sync); repeat.addEventListener('input', sync);
    append(p, note('仅通过官方 ha auth list / reset；不读取、显示或存储现有密码。重置后请用新密码登录 Home Assistant 验证。'), append(node('div', 'toolbar'), load), out, append(node('div', 'form-grid'), field('HA 用户', userSelect), field('新密码', password), field('重复新密码', repeat)), reason, append(node('div', 'actions'), submit), execution);
    sync();
    return p;
  }

  function recorderPanel() {
    const p = panel('历史数据保留 · recorder.purge_keep_days');
    const summary = node('div'); const output = node('div'); const execution = node('div');
    let snapshot = null; let approved = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const days = input('number', '', 3); days.min = '1'; days.max = '365'; days.step = '1';
    const validDays = () => /^\d+$/.test(days.value) && Number(days.value) >= 1 && Number(days.value) <= 365;
    async function load() {
      if (busy || !allowed()) return;
      busy = true; approved = null; sync();
      summary.replaceChildren(note('正在读取 configuration.yaml 与数据库大小…'));
      try {
        const result = await action('recorder.status', {}, 'recorder 保留配置');
        snapshot = result?.ok === true ? result : null;
        if (snapshot) summary.replaceChildren(kv([
          ['当前保留天数', `${number(snapshot.purge_keep_days, 0)} 天 · ${snapshot.source === 'configured' ? '显式配置' : 'HA 默认'}`],
          ['数据库大小', bytesLabel(snapshot.db_bytes)],
          ['配置文件', text(snapshot.config_path)], ['数据库文件', text(snapshot.db_path)]
        ]));
        else summary.replaceChildren(resultBlock(result));
      } catch (error) { snapshot = null; summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    const loadButton = button('读取保留配置', load, '', true);
    const preview = button('生成修改预览', async () => {
      if (busy || !allowed() || !validDays()) return;
      approved = null; busy = true; sync();
      const result = await runAt(output, 'recorder.preview', { days: Number(days.value) }, 'recorder 保留天数预览');
      busy = false;
      if (result?.ok === true && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0) {
        approved = { token: result.token, days: Number(days.value), expires: Date.now() + result.ttl * 1000 };
        output.prepend(note(`预览有效 ${result.ttl} 秒：${number(result.current, 0)} 天 → ${number(result.target, 0)} 天。应用将写入 configuration.yaml 并重启 Core；失败自动恢复旧配置。`));
      }
      sync();
    }, 'primary', true);
    const apply = button('确认修改并重启 Core', async () => {
      if (!approved || Date.now() >= approved.expires || Number(days.value) !== approved.days) { invalidate(); return; }
      const params = { token: approved.token, confirm: true };
      if (!await confirmAction('修改 recorder 保留天数', `将把 purge_keep_days 改为 ${approved.days} 天并重启 Home Assistant Core。历史数据按新保留天数在运行中清理，缩短保留会永久删除更早的历史；请先备份。失败时自动恢复旧配置并再次重启 Core。`, params)) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; sync();
      await runAt(execution, 'recorder.apply', params, '应用 recorder 保留天数');
      await load();
    }, 'danger-button', true);
    function invalidate() { approved = null; output.replaceChildren(note('输入已变化或预览过期，必须重新预览。')); sync(); }
    function sync() {
      loadButton.disabled = busy || !allowed();
      days.disabled = busy || !allowed();
      preview.disabled = busy || !allowed() || !validDays();
      apply.disabled = busy || !allowed() || !approved;
      analyze.disabled = reindex.disabled = busy || !allowed();
    }
    days.addEventListener('input', invalidate);
    // Recorder maintenance: explicit confirm per action, result judged by PRAGMA quick_check readback.
    const maintainOut = node('div');
    const maintain = (action, label) => button(label, async () => {
      if (busy || !allowed()) return;
      const params = { action, confirm: true };
      if (!await confirmAction(`recorder ${label} · 维护确认`, `将在 Home Assistant Core 容器内对 recorder 数据库执行 ${label}。维护期间历史写入可能短暂阻塞；该操作不可回滚；结果以 PRAGMA quick_check 为准。请先确认已有备份，结果未知时不要立即重复提交。`, params)) return;
      busy = true; sync();
      try {
        const result = await runAt(maintainOut, 'recorder.maintain', params, `recorder ${label}`);
        if (result && typeof result === 'object') {
          const status = outcome(result);
          maintainOut.prepend(note(status === 'unknown'
            ? `结果未知：${text(result.reason, '维护命令未在时限内返回')}。请稍后重新读取数据库大小并核对，不要立即重复提交。`
            : `数据库大小 ${bytesLabel(result.db_bytes_before)} → ${bytesLabel(result.db_bytes_after)} · 完整性（PRAGMA quick_check）：${result.integrity_ok === true ? '通过' : result.integrity_ok === false ? '未通过' : 'N/A · 未返回'} · 耗时 ${number(result.elapsed_seconds, 1)} 秒${text(result.db_path ? ` · ${result.db_path}` : '', '')} · ${text(result.reason, '')}`, status === 'completed' ? '' : 'warning'));
        }
        busy = false; await load();
      } finally { busy = false; sync(); }
    }, '', !allowed());
    const analyze = maintain('analyze', '分析（ANALYZE）');
    const reindex = maintain('reindex', '重建索引（REINDEX）');
    append(p, note('仅修改 recorder 块的 purge_keep_days（1–365 天）；内联或 !include 的 recorder 配置会被拒绝。写入后回读配置并等待 Core 运行状态确认。'), append(node('div', 'toolbar'), loadButton), summary, append(node('div', 'toolbar'), field('保留天数（1–365）', days), preview, apply), output, execution,
      node('h3', '', '数据库维护 · ANALYZE / REINDEX'), note('维护经官方 docker exec 在 Core 容器内执行，更新查询统计或重建索引；执行后以 PRAGMA quick_check 判定数据库完整性，管理器不会自动修复。'), append(node('div', 'actions'), analyze, reindex), maintainOut);
    sync(); if (allowed()) load();
    return p;
  }

  function coreUpgradePanel() {
    const p = panel('Core 指定版本升级 · ha core update --version'); const output = node('div');
    const version = input('text', '', 32); version.autocomplete = 'off'; version.placeholder = '例如 2026.12.1（YYYY.M.N，不含 beta 后缀）';
    const reason = node('p', 'small muted');
    let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError && !!serviceMatch('core') && serviceMatch('core').disabled !== true && serviceMatch('core').readonly !== true;
    const valid = () => UPGRADE_VERSION.test(version.value.trim());
    const upgrade = button('升级到指定版本', async () => {
      if (busy || !allowed() || !valid()) { sync(); return; }
      const params = { version: version.value.trim(), confirm: true };
      if (!await confirmAction('Core 指定版本升级 · 高风险确认', `将调用官方 ha core update --version ${params.version}。升级前管理器自动创建仅含 HA 配置目录的备份；Core 数据库迁移不可逆，管理器不提供自动降级，目标版本不高于当前版本时后端会拒绝。升级会重启 Home Assistant Core，最长等待约 270 秒回读版本与健康状态；超时表示结果未知，Supervisor 可能仍在后台安装，请稍后重新读取版本，不要重复提交。`, params)) return;
      if (!allowed() || !valid() || params.version !== version.value.trim()) { sync(); return; }
      busy = true; sync();
      try {
        const result = await runAt(output, 'core.upgrade', params, 'Core 指定版本升级');
        if (result && typeof result === 'object') {
          const status = outcome(result);
          output.prepend(note(status === 'unknown'
            ? `结果未知：${text(result.reason, '升级请求未得到确认')}。请稍后重新读取 Core 版本与 Supervisor 后台任务，不要重复提交。`
            : status === 'completed'
              ? `Core ${text(result.version_before, 'N/A')} → ${text(result.version, 'N/A')} · 容器状态 ${text(result.status, 'N/A')} · 耗时 ${number(result.elapsed_seconds, 1)} 秒。${text(result.reason, '')}`
              : status === 'failed' && result.status === 'timeout'
                ? `结果未知：${text(result.reason, '回读超时')}。当前回读版本 ${text(result.version, 'N/A')}，目标 ${text(result.target, 'N/A')}；Supervisor 可能仍在后台安装，不要重复提交。`
                : `升级未完成：${text(result.reason, '后端未说明原因')}。${result.version ? `回读版本 ${text(result.version)}。` : ''}`, status === 'completed' ? '' : 'warning'));
        }
      } finally { busy = false; sync(); }
    }, 'danger-button', true);
    function sync() {
      upgrade.disabled = busy || !allowed() || !valid();
      version.disabled = busy || !allowed();
      reason.textContent = !serviceMatch('core') ? '不可用：宿主快照未提供 Core 组件状态。' : !allowed() ? '不可用：Core 组件只读或会话未授权。' : version.value.trim() && !valid() ? '版本格式无效：须为 YYYY.M.N，例如 2026.12.1（指定版本升级不接受 beta 后缀）。' : '仅允许升级到高于当前版本的正式版本；数据库迁移不可逆，不提供自动降级。升级前自动备份 HA 配置目录。';
    }
    version.addEventListener('input', sync);
    append(p, note('指定版本升级走官方 ha core update --version；后端先自动备份，再提交升级并回读版本、容器运行与健康状态。升级前请确认已有完整备份。', 'warning'), append(node('div', 'toolbar'), field('目标 Core 版本（YYYY.M.N）', version), upgrade), reason, output);
    sync(); return p;
  }
  function supervisorChannelPanel() {
    const p = panel('Supervisor 更新通道 · ha supervisor options --channel'); const output = node('div'); const listing = node('div');
    const channel = select([['', '读取后选择通道']]);
    let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const current = () => text(obj(S.channels.result).current, '');
    const descriptions = () => list(obj(S.channels.result).channels);
    const draw = () => {
      listing.replaceChildren();
      if (S.channels.error) listing.append(note(S.channels.error, 'danger'));
      const r = obj(S.channels.result);
      if (r.ok === true) {
        listing.append(kv([['当前通道', current() || 'N/A'], ['读取时间', S.channels.at ? time(S.channels.at) : 'N/A']]));
        listing.append(table(['通道', '说明'], descriptions().map((row) => [row.name === current() ? `${text(row.name)}（当前）` : text(row.name), text(row.description)])));
      } else if (!S.channels.error) listing.append(empty('尚未读取 Supervisor 更新通道。'));
      const names = descriptions().map((row) => row.name).filter((name) => typeof name === 'string');
      const chosen = channel.value;
      channel.replaceChildren(node('option', '', names.length ? '选择目标通道' : '读取后可选择通道'), ...names.map((name) => { const o = node('option', '', name); o.value = name; return o; }));
      if (names.includes(chosen)) channel.value = chosen;
      if (r.reason) listing.append(note(`说明：${text(r.reason)}`));
    };
    const load = async () => {
      if (busy || !allowed()) return;
      busy = true; sync();
      try { await quietRead(S.channels, 'supervisor.channels', 'Supervisor 更新通道'); } finally { busy = false; sync(); draw(); }
    };
    const refresh = button('读取当前通道', load, 'small-button');
    const apply = button('切换', async () => {
      if (busy || !allowed() || !channel.value || channel.value === current()) { sync(); return; }
      const params = { channel: channel.value, confirm: true };
      if (!await confirmAction(`切换 Supervisor 更新通道为 ${params.channel} · 高风险确认`, `将调用官方 ha supervisor options --channel=${params.channel}（当前 ${current() || '未知'}）。该设置改变 Supervisor 自身的更新来源（并影响加载项与系统更新列表中出现的版本），不改变 Home Assistant Core 的更新渠道。切换后可能出现测试 / 开发版本；回读不一致时后端会尝试恢复原通道。请确认了解影响，结果未知时不要连续重复提交。`, params)) return;
      if (!allowed() || channel.value !== params.channel) { sync(); return; }
      busy = true; sync();
      try {
        const result = await runAt(output, 'supervisor.channel', params, `Supervisor 通道切换 · ${params.channel}`);
        if (result && typeof result === 'object' && result.ok !== true && 'channel_before' in result) {
          output.prepend(note(`切换未成功：${text(result.reason, '回读不一致')}。恢复原通道（${text(result.channel_before)}）：${result.restored === true ? '已确认恢复' : result.restored === false ? '恢复未获确认，请人工核对' : '结果未知，请人工核对'}。`, 'warning'));
        }
      } finally { busy = false; sync(); await load(); }
    }, 'danger-button', true);
    function sync() {
      refresh.disabled = busy || !allowed();
      channel.disabled = busy || !allowed();
      apply.disabled = busy || !allowed() || !channel.value || channel.value === current();
    }
    channel.addEventListener('change', sync);
    append(p, note('通道决定 Supervisor 自身的更新来源，并影响加载项与系统更新列表中出现的版本；不改变 Core 的更新渠道。管理器内 Supervisor 更新仍仅允许在 stable 通道执行。', 'warning'), append(node('div', 'toolbar'), refresh), listing, append(node('div', 'toolbar'), field('目标通道', channel), apply), output);
    sync(); draw(); if (!S.channels.at && allowed()) load();
    return p;
  }
  function renderContainerDetail(destination, c) {
    const kind = containerClass(c); const id = text(c.id, '');
    const p = panel(`${text(c.name || c.id)} · ${classificationLabel(c)}`, button('关闭详情', () => { destination.replaceChildren(); S.selectedContainer = ''; }));
    p.append(kv([['固定 ID', id], ['镜像引用', c.image], ['状态', dockerAvailable() === false ? 'N/A · Docker 不可达' : c.status], ['分类', c.classification], ['保护 / 原因', c.reason], ['回退范围', c.rollback]]), containerResources(c));
    const output = node('div');
    const inspect = button('读取详情', async () => {
      inspect.disabled = true;
      const result = await runAt(output, 'container.inspect', { id }, '容器详情');
      if (result?.ok === true) {
        const view = obj(result.container);
        output.replaceChildren(kv([['固定 ID', view.id], ['镜像引用', view.image], ['状态', view.status], ['健康检查', view.health], ['重启次数', number(view.restart_count, 0)], ['分类', view.classification], ['保护 / 原因', view.reason]]), note('仅展示固定身份与状态，不显示环境变量或完整原始配置。资源指标来自页面快照采样。'));
      }
      inspect.disabled = dockerAvailable() === false || !S.csrf;
    }, '', dockerAvailable() === false || !S.csrf);
    const actions = node('div', 'actions');
    append(actions, inspect, button('选择此终端目标', () => { S.terminal.target = id; location.hash = '#terminal'; }, '', !terminalTargetable(c)));
    p.append(note('本管理器不提供 container:ID 容器日志；Core / Supervisor 日志请到「日志与诊断」按来源查看。'));
    // Lifecycle buttons exist only for adopted independent containers the backend allows. Managed / unknown
    // containers get an explicit explanation in place of permanently disabled buttons.
    if (kind === 'independent') {
      ['start', 'stop', 'restart'].forEach((act) => {
        const labels = { start: '启动', stop: '停止', restart: '重启' };
        const allowed = () => isAllowed(c, act) && !!S.csrf;
        if (!allowed()) return;
        const b = button(labels[act], async () => {
          b.disabled = true;
          await runAt(output, 'container.action', { id, action: act }, `容器${labels[act]}`, `目标 ${id}。${labels[act]}可能中断应用；请核对独立身份和持久数据。`);
          b.disabled = !allowed();
        }, act === 'stop' ? 'danger-button' : ''); actions.append(b);
      });
    } else actions.append(node('span', 'muted', kind === 'managed' ? 'HA 受管容器由 Supervisor 管理，请在 HA 中操作' : '未识别容器为只读；明确接管为独立容器后才提供启动 / 停止 / 重启'));
    p.append(actions);
    if (kind !== 'independent') p.append(note(kind === 'managed' ? 'HA 受管容器仅通过 HA / Supervisor 支持操作；不露任意 env 编辑或 Docker 重建。' : '未知身份只读。接管需后端明确授权并重新核验受管清单；不依赖名字 / labels。', 'warning'));
    if (kind === 'unknown' || (kind === 'independent' && c.classification !== 'adopted')) {
      const adopt = button('明确接管为独立容器', async () => {
        adopt.disabled = true;
        await runAt(output, 'container.adopt', { id, confirm: true }, '接管独立容器', '请确认此对象不是 HA / Supervisor / addon，也没有身份冲突。独立容器可能令 HAOS unsupported。后端须再次核验，失败不强行接管。');
        adopt.disabled = !isAllowed(c, 'adopt') || !S.csrf;
      }, '', !isAllowed(c, 'adopt') || !S.csrf); p.append(adopt);
    }
    if (c.readonly === true) p.append(note(`对象只读：${text(c.reason, '后端未开放生命周期修改')}。仅后端 actions 明确允许的接管入口可能可用。`, 'warning'));
    else if (!capabilities(c).length) p.append(note('后端未提供 actions 能力清单，修改入口全部禁用。'));
    p.append(output);
    if (kind === 'independent') p.append(containerRebuild(c));
    destination.replaceChildren(p);
  }
  function containerRebuild(c) {
    const p = panel('独立容器 · 固定镜像版本预览'); const id = String(c.id);
    p.append(note('首版仅允许替换已在宿主安装、并经本地 ARM64 策略批准的 repo@sha256:digest。不可使用可变 tag，不自动 pull；其他配置由后端保留。'));
    const image = input('text', '', 256); image.autocomplete = 'off'; image.required = true; image.placeholder = '本地已批准的 repo@sha256:digest';
    const imageSelect = select([['', '读取后可选择已批准镜像版本']]);
    const loadImages = button('读取已批准镜像版本', async () => {
      loadImages.disabled = true;
      const result = await runAt(output, 'container.images', {}, '已批准镜像版本');
      if (result?.ok === true && Array.isArray(result.images)) {
        const refs = result.images.map((item) => item.reference).filter((ref) => typeof ref === 'string' && /@sha256:[a-f0-9]{64}$/.test(ref));
        imageSelect.replaceChildren(node('option', '', '选择已批准的固定镜像版本'), ...refs.map((ref) => { const o = node('option', '', ref); o.value = ref; return o; }));
        imageSelect.disabled = !refs.length;
      }
      loadImages.disabled = !isAllowed(c, 'preview') || !S.csrf;
    });
    imageSelect.addEventListener('change', () => { if (imageSelect.value) { image.value = imageSelect.value; invalidate(); } });
    const config = node('textarea'); config.readOnly = true; config.disabled = true;
    config.value = '只读：production contract 不接受 environment、ports、mounts、network、restart_policy、resources、devices、log_policy 修改；仅支持固定镜像版本。';
    const form = node('form'); const output = node('div'); const execution = node('div');
    const rollbackReason = note('');
    const preview = node('button', '', '预览镜像 / 重建影响'); preview.type = 'submit';
    let approved = null; let busy = false;
    const rebuild = button('确认重建', async () => {
      if (!approved || approved.image !== image.value.trim() || Date.now() >= approved.expires) { invalidate(); return; }
      const params = { token: approved.token };
      if (!await confirmAction('独立容器重建', '停旧建新可能停机。仅替换固定镜像；不回退共享数据或数据库迁移。请先备份，失败或结果未知不自动重复。', params)) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; rebuild.disabled = true; preview.disabled = true;
      await runAt(execution, 'container.rebuild', params, '独立容器重建');
      preview.disabled = !isAllowed(c, 'preview') || !S.csrf;
      syncRollback();
    }, 'danger-button', true);
    function invalidate() { approved = null; rebuild.disabled = true; output.replaceChildren(note('镜像已变化或预览过期，必须重新预览。')); }
    image.addEventListener('input', invalidate);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (busy || !S.csrf || !isAllowed(c, 'preview')) return;
      const candidate = image.value.trim();
      if (!candidate) { output.replaceChildren(note('请输入固定镜像 digest；不发送未修改配置。', 'warning')); return; }
      approved = null; busy = true; preview.disabled = true; rebuild.disabled = true;
      const result = await runAt(output, 'container.preview', { id, image: candidate }, '容器重建预览');
      busy = false; preview.disabled = !isAllowed(c, 'preview') || !S.csrf;
      if (!result || candidate !== image.value.trim()) return;
      const allowed = result.ok === true && result.supported === true && result.can_rebuild === true && validToken(result.token) && result.id === id && result.image === candidate && typeof result.ttl === 'number' && result.ttl > 0;
      output.prepend(note(allowed ? `预览可执行 · 有效 ${result.ttl} 秒。请核对回退范围并单独确认。` : `重建禁用：${text(result.reason, '后端未明确允许或预览合同不完整')}`, allowed ? '' : 'warning'));
      approved = allowed ? { token: result.token, image: candidate, expires: Date.now() + result.ttl * 1000 } : null;
      rebuild.disabled = !approved || !isAllowed(c, 'rebuild') || !S.csrf;
    });
    const rollback = button('回退配置 / 镜像', async () => {
      const token = S.rollbackTokens.get(id);
      if (!validToken(token)) { syncRollback(); return; }
      const params = { token };
      if (!await confirmAction('容器配置回退', '只使用重建实际结果返回的 rollback_token，回退保留容器 / 镜像。不回退共享数据或数据库迁移，不保证无损；请先备份。', params)) return;
      rollback.disabled = true;
      for (const [key, value] of S.rollbackTokens) if (value === token) S.rollbackTokens.delete(key);
      await runAt(execution, 'container.rollback', params, '容器配置回退');
      syncRollback();
    }, 'danger-button', true);
    function syncRollback() {
      const granted = validToken(S.rollbackTokens.get(id));
      rollback.disabled = !granted || !S.csrf || S.stateError !== '' || dockerAvailable() !== true;
      rollbackReason.textContent = granted ? '回退授权来自重建实际返回，仍须后端核验事务；不会使用预览 token 推断授权。' : '回退只读：尚未取得该事务实际返回的 rollback_token。请在任务列表读取重建结果；快照 actions 不包含回退授权。';
    }
    preview.disabled = !isAllowed(c, 'preview') || !S.csrf; image.disabled = preview.disabled;
    append(form, append(node('div', 'form-grid'), field('已批准镜像版本选择', imageSelect), field('候选 ARM64 固定镜像', image), field('其他配置 · 只读与原因', config)), append(node('div', 'form-actions'), loadImages, preview, rebuild, rollback), rollbackReason, output, execution);
    p.append(form); syncRollback(); return p;
  }

  // Items of a disk.preview / images.preview / disk.scan answer: one row per reclaimable object.
  const CLEANUP_TYPES = { build_cache: '构建缓存', dangling_image: '悬空镜像（无标签）', unused_image: '未被容器引用的镜像', stopped_container: '已停止的已接管容器' };
  function cleanupItems(items) {
    return table(['类型', '对象', '大小', '共享层', '可回收'], list(items).map((item) => [
      text(CLEANUP_TYPES[item.type] || item.type, item.type),
      item.type === 'build_cache' ? 'buildkit' : `${list(item.tags).join(', ') || '（无标签）'}${item.tags?.length ? ' · ' : ''}${text(item.id)}`,
      bytesLabel(item.size_bytes), bytesLabel(item.shared_bytes), bytesLabel(item.reclaimable_bytes)
    ]), '预览返回的清理对象');
  }
  function renderDisks(root) {
    const p = panel('磁盘 / 分区 / 挂载');
    const entries = Array.isArray(S.state?.disks) ? S.state.disks : [];
    // Backend disks(): {id, mount, total_bytes, free_bytes, used_bytes, used_percent, readonly, reason}; no inode sampling exists.
    p.append(entries.length ? table(['设备标识', '挂载点', '容量 / 可用', '保护 / 原因'], entries.map((d) => [
      d.id, d.mount, `${bytesLabel(d.total_bytes)} / ${bytesLabel(d.free_bytes)}`, text(d.reason, '文件系统只读；不提供格式化或卷删除')]
    )) : empty('N/A · 未提供挂载数据，不推测容量或健康状态。'));
    const official = panel('官方 swap / 数据盘只读汇总');
    const officialOut = node('div');
    const officialLoad = button('读取官方存储信息', async () => {
      if (!S.authenticated || !S.csrf) return;
      officialLoad.disabled = true;
      officialOut.replaceChildren(note('正在读取官方 ha os config swap info / ha os datadisk list / ha host disks usage…'));
      try {
        const result = await action('diagnostics.read', { section: 'storage' }, '官方存储信息');
        const data = obj(result?.data);
        officialOut.replaceChildren(resultBlock(result), note('仅只读展示官方 HA CLI 返回的 swap、数据盘与磁盘用量，不执行格式化、挂载或卷变更。'));
        if (result?.ok === true) officialOut.append(node('pre', 'result-code', safeJSON({ swap_official: data.swap_official, datadisk: data.datadisk, usage: data.usage }, 65536)));
      } catch (error) { officialOut.replaceChildren(note(error.message, 'danger')); }
      finally { officialLoad.disabled = !S.authenticated || !S.csrf; }
    }, 'primary');
    official.append(note('官方 swap / 数据盘状态与本地 statvfs 容量相互独立；任一来源不可用按 N/A 降级。'), append(node('div', 'toolbar'), officialLoad), officialOut);
    root.append(p, official);
    const clean = panel('安全清理 · 选择明确 ID → 预览 → 确认');
    clean.append(note('仅已接管且停止的独立容器。后端 disk.preview 要求 1–32 个明确完整 ID；空数组不是发现候选接口。预览返回的 ids / token 才是可执行范围，不删除卷、镜像、日志、HA 数据或回退资产。', 'warning'));
    const output = node('div'); const candidates = node('div'); const execution = node('div');
    let approved = null; let busy = false; const checks = [];
    const selectedIds = () => checks.filter((x) => x.input.checked && !x.input.disabled).map((x) => x.id);
    const apply = button('确认删除已预览对象', async () => {
      if (!approved || Date.now() >= approved.expires || JSON.stringify(selectedIds()) !== JSON.stringify(approved.ids)) { invalidate(); return; }
      const params = { token: approved.token };
      if (!await confirmAction('安全清理', '不可逆删除。仅删除服务端 token 绑定的已接管停止容器；变化、过期或回退保护须拒绝。执行结果未知时不自动重复。', { ids: approved.ids })) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; apply.disabled = true; preview.disabled = true;
      checks.forEach((x) => { x.input.disabled = true; });
      await runAt(execution, 'disk.clean', params, '安全清理');
      execution.prepend(note('预览已提交，不重复使用；刷新真实快照后才能生成新预览。'));
    }, 'danger-button', true);
    const preview = button('生成清理预览', async () => {
      const ids = selectedIds();
      if (busy || !S.csrf || !ids.length || ids.length > 32) return;
      approved = null; busy = true; preview.disabled = true; apply.disabled = true;
      const result = await runAt(output, 'disk.preview', { ids }, '磁盘清理预览');
      busy = false; preview.disabled = !S.csrf || !selectedIds().length;
      if (!result || JSON.stringify(ids) !== JSON.stringify(selectedIds())) return;
      const allowed = result.ok === true && validToken(result.token) && Array.isArray(result.ids) && JSON.stringify(result.ids) === JSON.stringify(ids) && typeof result.ttl === 'number' && result.ttl > 0;
      approved = allowed ? { token: result.token, ids: result.ids.slice(), expires: Date.now() + result.ttl * 1000 } : null;
      apply.disabled = !approved || !S.csrf;
      output.prepend(note(allowed ? `后端已核验 ${result.ids.length} 个固定对象 · 预计 ${bytesLabel(result.estimated_bytes)} · 有效 ${result.ttl} 秒。选择改变必须重新预览。` : `清理禁用：${text(result.reason, '预览未返回有效 token / ids / ttl')}`, allowed ? '' : 'warning'));
      if (allowed && list(result.items).length) output.prepend(cleanupItems(result.items));
    }, 'primary', true);
    function invalidate() {
      approved = null; apply.disabled = true;
      preview.disabled = busy || !S.csrf || !selectedIds().length || selectedIds().length > 32;
      output.replaceChildren(note('选择已变化或预览过期，必须重新预览（上限 32 个对象）。'));
    }
    const objects = Array.isArray(S.state?.containers) ? S.state.containers : [];
    const rows = objects.map((c) => {
      const box = input('checkbox'); box.value = text(c.id, '');
      const allowed = c.classification === 'adopted' && c.readonly === false && ['exited', 'created'].includes(c.status) && !capabilities(c).includes('rollback') && /^[a-f0-9]{64}$/.test(c.id) && dockerAvailable() === true && !S.stateError;
      box.disabled = !allowed; box.setAttribute('aria-label', `选择清理 ${text(c.name || c.id)}${allowed ? '' : '，不可选'}`);
      checks.push({ id: c.id, input: box }); box.addEventListener('change', invalidate);
      return [box, c.name || c.id, c.id, statusBadge(c.status), allowed ? '快照初筛通过，仍须服务端预览重新核验' : `不可选：${text(c.reason, '未接管、运行中或受回退保护')}`];
    });
    candidates.append(rows.length ? table(['选择', '对象', '完整 ID', '状态', '保护 / 原因'], rows) : empty('没有容器快照候选，不生成示例对象。'));
    append(clean, candidates, preview, output, append(node('div', 'actions'), apply), execution); root.append(clean);
    root.append(imagesCleanupPanel(), journalPanel(), dockerPrunePanel());
  }

  function dockerPrunePanel() {
    const p = panel('Docker 构建缓存与未引用镜像 · 扫描 → 确认清理');
    const summary = node('div'); const items = node('div'); const out = node('div'); const execution = node('div');
    let scan = null; let approved = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError && dockerAvailable() === true;
    const labels = { build_cache: '构建缓存', dangling_image: '悬空镜像（无标签）', unused_image: '未被容器引用的镜像' };
    const draw = () => {
      items.replaceChildren(); summary.replaceChildren();
      if (!scan) { items.append(empty('尚未扫描可回收空间。')); return; }
      const rows = list(scan.items).map((item) => [
        text(labels[item.type] || item.type),
        item.type === 'build_cache' ? `buildkit · ${number(item.count, 0)} 条缓存记录` : `${list(item.tags).join(', ') || '（无标签）'} · ${text(item.id)}`,
        bytesLabel(item.size_bytes), bytesLabel(item.shared_bytes), bytesLabel(item.reclaimable_bytes)
      ]);
      items.append(rows.length ? table(['类型', '对象', '大小', '共享层', '可回收'], rows) : empty('本次扫描未发现可回收的构建缓存或未引用镜像。'));
      const usage = obj(scan.usage);
      summary.append(kv([
        ['预计可回收合计', bytesLabel(scan.estimated_bytes)],
        ['docker system df · 镜像层占用', bytesLabel(usage.layers_bytes)],
        ['docker system df · 构建缓存占用', bytesLabel(usage.build_cache_bytes)],
        ['受保护对象（不清理）', `${number(list(scan.protected).length, 0)} 个`]
      ]));
      if (list(scan.protected).length) summary.append(table(['受保护镜像', '标签', '大小', '保护原因'], list(scan.protected).slice(0, 16).map((row) => [text(row.id), list(row.tags).join(', ') || '（无标签）', bytesLabel(row.size_bytes), text(row.reason)])));
      summary.append(note(text(scan.scope, '构建缓存、悬空镜像与未引用镜像；不含容器、卷与日志；删除不可回滚。')));
    };
    const scanButton = button('扫描可回收空间', async () => {
      if (busy || !allowed()) return;
      approved = null; busy = true; sync();
      const result = await runAt(out, 'disk.scan', {}, 'Docker 可回收空间扫描');
      busy = false;
      scan = result?.ok === true && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0 && Array.isArray(result.items) ? result : null;
      approved = scan ? { token: scan.token, expires: Date.now() + scan.ttl * 1000 } : null;
      if (scan) out.prepend(note(`扫描完成 · 预计可回收 ${bytesLabel(scan.estimated_bytes)} · 清理预览有效 ${scan.ttl} 秒，过期须重新扫描。`));
      draw(); sync();
    }, 'primary');
    const clean = button('清理构建缓存与未引用镜像', async () => {
      if (!approved || Date.now() >= approved.expires || !scan) { invalidate(); return; }
      const params = { token: approved.token, confirm: true };
      if (!await confirmAction('Docker 构建缓存与未引用镜像清理 · 高风险确认', `将删除本次扫描列出的 ${list(scan.items).length} 项对象（预计可回收 ${bytesLabel(scan.estimated_bytes)}）。正在被容器使用的镜像、HA 系统镜像、本地已批准 digest 与回退事务镜像受保护，不会被清理；不含容器、卷与日志。删除不可回滚，未引用镜像如需使用须重新拉取。执行结果未知时不要自动重复提交。`, params)) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; busy = true; sync();
      try {
        const result = await runAt(execution, 'disk.prune', params, 'Docker 构建缓存与未引用镜像清理');
        if (result && typeof result === 'object') {
          const status = outcome(result);
          const before = obj(result.usage_before); const after = obj(result.usage_after);
          execution.prepend(note(status === 'unknown'
            ? `结果未知：已处理 ${list(result.removed).length} 项，但 ${text(result.reason, 'docker system df 回读失败')}。实际释放量未知，请重新扫描核对，不要立即重复清理。`
            : status === 'completed'
              ? `已清理 ${list(result.removed).length} 项 · 实际释放 ${bytesLabel(result.freed_bytes)} · 构建缓存回收 ${bytesLabel(result.cache_reclaimed_bytes)}。镜像层占用 ${bytesLabel(before.layers_bytes)} → ${bytesLabel(after.layers_bytes)}，构建缓存 ${bytesLabel(before.build_cache_bytes)} → ${bytesLabel(after.build_cache_bytes)}。`
              : `清理未全部完成：已处理 ${list(result.removed).length} 项 · ${text(result.reason, '后端未说明原因')}。请重新扫描核对。`, status === 'completed' ? '' : 'warning'));
        }
      } finally { busy = false; sync(); }
      scan = null; draw();
    }, 'danger-button', true);
    function invalidate() { approved = null; out.replaceChildren(note('扫描已过期，必须重新扫描后才能清理。')); sync(); }
    function sync() {
      scanButton.disabled = busy || !allowed();
      clean.disabled = busy || !allowed() || !approved;
    }
    append(p, note('扫描只读取 docker system df 与镜像清单并生成 30 秒有效的清理预览；清理仅作用于预览列出的对象，执行时再次核验保护与指纹，目标变化即拒绝。', 'warning'), append(node('div', 'toolbar'), scanButton), summary, items, out, append(node('div', 'actions'), clean), execution);
    sync(); draw(); if (allowed()) scanButton.click();
    return p;
  }

  function imagesCleanupPanel() {
    const p = panel('镜像清理 · 选择未保护镜像 → 预览 → 确认');
    p.append(note('被容器使用、带 io.hass.* 标签的 HA 系统镜像、本地已批准 digest 与回退事务备份镜像受保护，不可选。仅删除明确选择的镜像 ID（1–32 个）；不删除容器、卷、日志或 HA 数据。', 'warning'));
    const summary = node('div'); const out = node('div'); const candidates = node('div'); const execution = node('div');
    let rows = []; let approved = null; let busy = false; let checks = [];
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError && dockerAvailable() === true;
    const selectedIds = () => checks.filter((x) => x.input.checked && !x.input.disabled).map((x) => x.id);
    function invalidate() {
      approved = null; apply.disabled = true;
      preview.disabled = busy || !allowed() || !selectedIds().length || selectedIds().length > 32;
      out.replaceChildren(note('选择已变化或预览过期，必须重新预览（上限 32 个镜像）。'));
    }
    function draw() {
      checks = [];
      const tableRows = rows.map((r) => {
        const box = input('checkbox'); box.value = String(r.id);
        const selectable = r.protected !== true && /^sha256:[a-f0-9]{64}$/.test(String(r.id));
        box.disabled = !selectable || !allowed();
        box.setAttribute('aria-label', `选择清理镜像 ${text(list(r.tags)[0] || r.id)}${selectable ? '' : '，受保护不可选'}`);
        checks.push({ id: String(r.id), input: box }); box.addEventListener('change', invalidate);
        return [box, list(r.tags).join('\n') || '（无标签 · dangling）', String(r.id), bytesLabel(r.size_bytes), bytesLabel(r.shared_bytes), r.protected === true ? `受保护：${text(r.reason, '原因未提供')}` : '可清理 · 仍须服务端预览核验'];
      });
      candidates.replaceChildren(tableRows.length ? table(['选择', '标签', '镜像 ID', '大小', '共享', '保护 / 原因'], tableRows) : empty('尚未读取镜像清单，或引擎未返回镜像。'));
    }
    async function load() {
      if (busy || !allowed()) return;
      busy = true; approved = null; sync();
      summary.replaceChildren(note('正在读取 Docker 镜像清单与层占用…'));
      try {
        const result = await action('images.list', {}, '镜像清单');
        if (result?.ok === true && Array.isArray(result.images)) {
          rows = result.images.slice(0, 256).map((r) => obj(r));
          summary.replaceChildren(kv([['镜像层总占用', bytesLabel(result.layers_bytes)], ['未保护镜像可回收（估算）', bytesLabel(result.reclaimable_bytes)]]));
        } else { rows = []; summary.replaceChildren(resultBlock(result)); }
      } catch (error) { rows = []; summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); draw(); }
    }
    const loadButton = button('读取镜像清单', load, '', true);
    const preview = button('生成镜像清理预览', async () => {
      const ids = selectedIds();
      if (busy || !allowed() || !ids.length || ids.length > 32) return;
      approved = null; busy = true; sync();
      const result = await runAt(out, 'images.preview', { ids }, '镜像清理预览');
      busy = false;
      if (result?.ok === true && validToken(result.token) && Array.isArray(result.ids) && JSON.stringify(result.ids) === JSON.stringify(ids) && typeof result.ttl === 'number' && result.ttl > 0) {
        approved = { token: result.token, ids: result.ids.slice(), expires: Date.now() + result.ttl * 1000 };
        out.prepend(note(`后端已核验 ${result.ids.length} 个镜像 · 预计释放 ${bytesLabel(result.estimated_bytes)} · 有效 ${result.ttl} 秒。选择改变必须重新预览。`));
        if (list(result.items).length) out.prepend(cleanupItems(result.items));
      }
      sync();
    }, 'primary', true);
    const apply = button('确认删除已预览镜像', async () => {
      if (!approved || Date.now() >= approved.expires || JSON.stringify(selectedIds()) !== JSON.stringify(approved.ids)) { invalidate(); return; }
      const params = { token: approved.token };
      if (!await confirmAction('镜像清理', '不可逆删除。仅删除服务端 token 绑定的未保护镜像；执行时再次核验保护与指纹，目标变化即拒绝。删除后如需再用须重新拉取。执行结果未知时不自动重复。', { ids: approved.ids })) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; sync();
      checks.forEach((x) => { x.input.disabled = true; });
      await runAt(execution, 'images.clean', params, '镜像清理');
      await load();
    }, 'danger-button', true);
    function sync() {
      loadButton.disabled = busy || !allowed();
      preview.disabled = busy || !allowed() || !selectedIds().length || selectedIds().length > 32;
      apply.disabled = busy || !allowed() || !approved;
    }
    append(p, append(node('div', 'toolbar'), loadButton), summary, candidates, preview, out, append(node('div', 'actions'), apply), execution);
    sync(); draw(); if (allowed()) load();
    return p;
  }

  function journalPanel() {
    const p = panel('Journal 日志清理 · vacuum');
    const summary = node('div'); const out = node('div'); const execution = node('div');
    let approved = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const mode = select([['size', '按大小上限（MiB）'], ['time', '按保留天数']]);
    const value = input('number', ''); value.min = '32'; value.max = '4096'; value.step = '1';
    const bounds = () => mode.value === 'size' ? [32, 4096] : [1, 90];
    const validValue = () => { const [lo, hi] = bounds(); return /^\d+$/.test(value.value) && Number(value.value) >= lo && Number(value.value) <= hi; };
    function invalidate() { approved = null; out.replaceChildren(note('输入已变化或预览过期，必须重新预览。')); sync(); }
    async function load() {
      if (busy || !allowed()) return;
      busy = true; approved = null; sync();
      summary.replaceChildren(note('正在读取 journalctl --disk-usage…'));
      try {
        const result = await action('journal.status', {}, 'journal 用量');
        summary.replaceChildren(result?.ok === true ? kv([['当前 journal 占用', bytesLabel(result.usage_bytes)]]) : resultBlock(result));
      } catch (error) { summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    const loadButton = button('读取 journal 用量', load, '', true);
    const preview = button('生成清理预览', async () => {
      if (busy || !allowed() || !validValue()) return;
      approved = null; busy = true; sync();
      const result = await runAt(out, 'journal.preview', { mode: mode.value, value: Number(value.value) }, 'journal 清理预览');
      busy = false;
      if (result?.ok === true && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0) {
        approved = { token: result.token, expires: Date.now() + result.ttl * 1000 };
        out.prepend(note(`预览有效 ${result.ttl} 秒：当前 ${bytesLabel(result.usage_bytes)} · ${text(result.target)}。仅清理已归档日志，活动日志不受影响。`));
      }
      sync();
    }, 'primary', true);
    const apply = button('确认清理 journal', async () => {
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      const params = { token: approved.token, confirm: true };
      if (!await confirmAction('journal 日志清理', '将执行 journalctl vacuum，永久删除超出上限的已归档日志；执行后回读实际用量。被清理的历史日志无法恢复，排查问题前请先导出需要的日志。', params)) return;
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      approved = null; sync();
      await runAt(execution, 'journal.clean', params, 'journal 日志清理');
      await load();
    }, 'danger-button', true);
    function sync() {
      const [lo, hi] = bounds(); value.min = String(lo); value.max = String(hi);
      loadButton.disabled = busy || !allowed();
      mode.disabled = value.disabled = busy || !allowed();
      preview.disabled = busy || !allowed() || !validValue();
      apply.disabled = busy || !allowed() || !approved;
    }
    mode.addEventListener('change', () => { value.value = ''; invalidate(); });
    value.addEventListener('input', invalidate);
    append(p, note('vacuum 仅删除已归档 journal 文件：按大小上限 32–4096 MiB，或按保留天数 1–90 天。不清理 HA / 容器日志文件。'), append(node('div', 'toolbar'), loadButton), summary, append(node('div', 'toolbar'), field('清理方式', mode), field('数值', value), preview, apply), out, execution);
    sync(); if (allowed()) load();
    return p;
  }

  function logSources() {
    const declared = list(obj(S.state?.settings).log_sources).map((s) => [String(s.id), text(s.name || s.id)]);
    const unique = new Map([...declared, ...LOG_SOURCES]);
    if (!unique.has(S.logs.source)) unique.set(S.logs.source, S.logs.source);
    return [...unique].slice(0, 128);
  }
  function logSourceAllowed(source) { return LOG_SOURCES.some(([id]) => id === source); }
  function openLogs(source) { S.logs.source = String(source || 'host'); S.logs.paused = false; S.logs.text = ''; S.logs.at = null; location.hash = '#logs'; if (S.page === 'logs') renderPage(); }
  function renderBackups(root) {
    const p = panel('HA 备份与恢复'); const out = node('div'); const listOut = node('div');
    let rows = Array.isArray(S.backups.rows) ? S.backups.rows.slice(0, 128) : [];
    let busy = false;
    const can = () => !!S.csrf && S.authenticated && !S.stateError;
    const refresh = button('刷新备份列表', () => load());
    const nameInput = input('text', '', 64); nameInput.placeholder = '备份名称（字母/数字/空格/._-）'; nameInput.autocomplete = 'off';
    const typeSelect = select([['full', '完整备份'], ['partial', '部分备份（加载项 / 目录）']]);
    const addonsInput = input('text', '', 512); addonsInput.placeholder = '部分备份：加载项 slug，逗号分隔（可留空）'; addonsInput.autocomplete = 'off';
    const foldersInput = input('text', '', 256); foldersInput.placeholder = '部分备份：目录 homeassistant,share,media,ssl,addons/local（逗号分隔）'; foldersInput.autocomplete = 'off';
    const createSubmit = button('创建备份', async () => {
      if (busy || !can()) return;
      const name = nameInput.value.trim();
      if (!/^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$/.test(name)) { out.replaceChildren(note('备份名称格式无效。', 'danger')); return; }
      const params = { name, confirm: true };
      if (typeSelect.value === 'partial') {
        const addons = addonsInput.value.split(',').map((v) => v.trim()).filter(Boolean);
        const folders = foldersInput.value.split(',').map((v) => v.trim()).filter(Boolean);
        if (!addons.length && !folders.length) { out.replaceChildren(note('部分备份至少填写一个加载项 slug 或目录。', 'danger')); return; }
        if (addons.some((v) => !/^[a-z0-9][a-z0-9_-]{0,79}$/.test(v))) { out.replaceChildren(note('加载项 slug 格式无效。', 'danger')); return; }
        if (folders.some((v) => !['homeassistant', 'share', 'media', 'ssl', 'addons/local'].includes(v))) { out.replaceChildren(note('目录只能是 homeassistant/share/media/ssl/addons/local。', 'danger')); return; }
        if (addons.length) params.addons = addons;
        if (folders.length) params.folders = folders;
      }
      if (!await confirmAction('创建 HA 备份', '将调用官方 HA CLI 创建备份；备份过程可能占用磁盘与 I/O，结果以宿主任务实际返回为准。', params)) return;
      busy = true; sync();
      try {
        const result = await runAt(out, 'backups.create', params, '创建备份');
        if (result?.ok === true) await load();
      } finally { busy = false; sync(); }
    }, 'primary');
    async function load() {
      if (busy || !S.authenticated) return;
      busy = true; sync(); out.replaceChildren(note('正在读取备份列表…'));
      try {
        const result = await action('backups.list', {}, '备份列表');
        if (result?.ok !== true) { out.replaceChildren(resultBlock(result)); return; }
        const raw = Array.isArray(result.backups) ? result.backups : [];
        rows = raw.slice(0, 128).map((item) => obj(item)).filter((item) => typeof item.slug === 'string' && /^[a-z0-9][a-z0-9_-]{0,79}$/.test(item.slug));
        S.backups.rows = rows; S.backups.at = Date.now();
        out.replaceChildren(note(`已读取 ${rows.length} 个备份；仅显示元数据，不下载或展示凭据。`));
        draw();
      } catch (error) { out.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    function draw() {
      listOut.replaceChildren(rows.length ? table(['名称', 'Slug', '时间', '类型', '大小', '操作'], rows.map((r) => {
        const slug = r.slug;
        const restore = button('恢复', async () => {
          if (!await confirmAction('恢复 HA 备份', `将调用官方 HA CLI 恢复备份 ${slug}。恢复会覆盖当前配置/数据，可能重启 Core 或加载项；请先确认当前数据已另行备份，结果未知时不要重复提交。`, { slug })) return;
          const result = await runAt(out, 'backups.restore', { slug, confirm: true }, '恢复备份');
          if (result?.ok === true) await load();
        }, 'danger-button', !can() || busy);
        const remove = button('删除', async () => {
          if (!await confirmAction('删除 HA 备份', `将调用官方 HA CLI 删除备份 ${slug}；此操作不可撤销。`, { slug })) return;
          const result = await runAt(out, 'backups.remove', { slug, confirm: true }, '删除备份');
          if (result?.ok === true) await load();
        }, 'danger-button', !can() || busy);
        return [text(r.name, slug), slug, time(r.date), text(r.type, 'N/A'), bytesLabel(Number(r.size)), append(node('div', 'actions'), restore, remove)];
      })) : empty('尚未读取备份列表，或当前没有备份。不会用示例填充。'));
    }
    function sync() {
      refresh.disabled = createSubmit.disabled = busy || !can();
      nameInput.disabled = typeSelect.disabled = busy || !can();
      const partial = typeSelect.value === 'partial';
      addonsInput.disabled = foldersInput.disabled = !partial || busy || !can();
      draw();
    }
    typeSelect.addEventListener('change', sync);
    const createPanel = panel('创建备份');
    createPanel.append(append(node('div', 'form-grid'), field('备份名称', nameInput), field('类型', typeSelect), field('加载项 slug（部分备份）', addonsInput, 'full'), field('目录（部分备份）', foldersInput, 'full')), append(node('div', 'form-actions'), createSubmit), note('完整备份不附加 addons/folders；部分备份需已安装 CLI 声明对应选项，否则后端只读拒绝。恢复与删除均需显式确认，结果未知不自动重试。', 'warning'));
    p.append(append(node('div', 'toolbar'), refresh), out, listOut);
    root.append(createPanel, p);
    draw(); sync(); if (!S.backups.at && S.authenticated) load();
  }
  function diagnosticsPanel() {
    const p = panel('系统诊断 · 原生只读');
    const section = select([['overview', '总览（HA CLI 信息）'], ['host', '宿主信息'], ['network', '网络信息'], ['resolution', '修复建议 / issues'], ['jobs', '后台任务'], ['supervisor', 'Supervisor'], ['core', 'Core'], ['os', 'OS 信息 / 启动槽'], ['mounts', '挂载点'], ['time', '时间 / 时区'], ['storage', '存储 / swap / 启动槽']]);
    const out = node('div'); const read = button('读取诊断', async () => {
      if (!S.authenticated || !S.csrf) return;
      read.disabled = true; out.replaceChildren(note('正在读取公开 HA CLI 与宿主只读信息…'));
      try {
        const result = await action('diagnostics.read', { section: section.value }, `系统诊断 · ${section.value}`);
        out.replaceChildren(resultBlock(result));
        if (result?.ok === true && result.data) out.append(node('pre', 'result-code', safeJSON(result.data, 65536)));
      } catch (error) { out.replaceChildren(note(error.message, 'danger')); }
      finally { read.disabled = !S.authenticated || !S.csrf; }
    }, 'primary');
    p.append(append(node('div', 'toolbar'), field('诊断分区', section), read), out, note('诊断仅调用公开 HA CLI 与只读宿主文件/命令；单个来源不可用时按分区降级，不绕过 Supervisor token。'));
    return p;
  }
  function renderLogs(root) {
    const p = panel('日志工作区'); const layout = node('div', 'log-layout'); const sources = node('div', 'source-list');
    sources.setAttribute('role', 'group'); sources.setAttribute('aria-label', '日志来源');
    logSources().forEach(([id, label]) => {
      const supported = logSourceAllowed(id);
      const b = button(supported ? label : `${label} · 来源未支持`, () => { S.logs.source = id; S.logs.text = ''; S.logs.at = null; S.logs.paused = false; renderPage(); }, '', !supported);
      if (!supported) b.title = '后端仅接受 host/kernel/core/supervisor/docker/ssh/journal/manager；此来源不会发送请求。';
      b.setAttribute('aria-pressed', String(id === S.logs.source)); sources.append(b);
    });
    const work = node('div'); const lines = input('number', S.logs.lines); lines.min = '1'; lines.max = String(MAX_LOG_LINES);
    const filter = input('search', S.logs.filter, 128); filter.placeholder = '服务端文本过滤，不执行正则 / 命令';
    const controls = node('form', 'toolbar');
    const submit = node('button', '', '应用过滤'); submit.type = 'submit';
    controls.addEventListener('submit', (event) => {
      event.preventDefault(); const count = Number(lines.value);
      if (!Number.isInteger(count) || count < 1 || count > MAX_LOG_LINES) { announce('日志行数必须为 1–500。'); lines.focus(); return; }
      S.logs.lines = count; S.logs.filter = filter.value; S.logs.text = ''; S.logs.at = null; readLogs(true);
    });
    submit.disabled = !logSourceAllowed(S.logs.source) || !S.csrf;
    append(controls, field('关键词 / 级别文本', filter), field('行数（上限 500）', lines, 'compact'), submit);
    const pause = button(S.logs.paused ? '恢复读取' : '暂停读取', () => {
      S.logs.paused = !S.logs.paused; pause.textContent = S.logs.paused ? '恢复读取' : '暂停读取';
      if (!S.logs.paused) readLogs(); updateLogDisplay();
    });
    pause.id = 'logs-pause';
    const follow = button('恢复读取并回到底部跟随', () => { S.logs.paused = false; pause.textContent = '暂停读取'; S.logs.follow = true; const out = $('log-output'); out.scrollTop = out.scrollHeight; updateLogDisplay(); readLogs(); });
    const download = button('下载当前限量日志', async () => {
      if (!S.logs.text) { announce('尚无日志可下载。'); return; }
      if (!await confirmAction('下载原始日志', '日志可能包含应用自行输出的密码、token 与个人信息。仅下载当前过滤后的限量文本，不能保证自动脱敏覆盖所有秘密；分享前人工核对。', { source: S.logs.source, lines: S.logs.lines, truncated: S.logs.truncated })) return;
      const blob = new Blob([`来源：${S.logs.source}\n读取时间：${time(S.logs.at)}\n仅当前过滤 / 限量快照；可能含敏感信息。\n\n${S.logs.text}`], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob); const a = node('a'); a.href = url; a.download = `rock5b-logs-${Date.now()}.txt`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    const out = node('pre', 'log-output'); out.id = 'log-output'; out.tabIndex = 0; out.setAttribute('aria-label', '日志输出（非实时朗读），可滚动；上滚停止尾跟随');
    out.addEventListener('scroll', () => { if (out.scrollHeight - out.scrollTop - out.clientHeight > 32) { S.logs.follow = false; updateLogDisplay(false); } });
    const meta = node('p', 'log-meta'); meta.id = 'log-meta';
    append(work, controls, append(node('div', 'toolbar'), pause, follow, download), out, meta, note('最多 500 行 / 256 KiB 文本；每 2 秒限量读取一次快照，并非无界日志流。暂停停止轮询；上滚停止尾跟随；“恢复读取并回到底部跟随”恢复原有定时读取，不创建额外轮询。时间 / 级别可作为关键词过滤，合同未提供独立结构化时间过滤。'));
    append(layout, sources, work); p.append(layout); root.append(p);
    const diagnostic = panel('诊断上下文', link('主动进入独立终端 →', 'terminal'));
    diagnostic.append(note('终端默认关闭。HA / Docker 故障只降级对应来源，保留宿主 journal、内核与宿主终端；不自动安装 shell、启动容器或维修。'));
    root.append(diagnostic, diagnosticsPanel()); updateLogDisplay(); if (!S.logs.paused) readLogs();
  }
  async function readLogs(manual = false) {
    if (!S.authenticated || !S.csrf || !logSourceAllowed(S.logs.source) || S.page !== 'logs' || S.logs.busy || (!manual && (S.logs.paused || document.hidden))) return;
    S.logs.busy = true; const params = { source: S.logs.source, lines: S.logs.lines, filter: S.logs.filter };
    const generation = S.sessionGeneration;
    try {
      // Background read-only log polls use the action endpoint, but do not flood the task list.
      const response = await api('/api/action', 'POST', { operation: 'logs.read', params });
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      const r = obj(response.result);
      if (!response.result || outcome(r) === 'failed') throw new Error(text(r.error || r.reason, '日志读取失败，未返回有效 result。'));
      if (params.source !== S.logs.source || params.filter !== S.logs.filter || params.lines !== S.logs.lines || (S.logs.paused && !manual)) return;
      const raw = r.ok === true && Array.isArray(r.lines) && r.lines.every((v) => typeof v === 'string') ? r.lines.join('\n') : null;
      if (raw === null) throw new Error(text(r.reason, 'N/A · 此来源没有返回日志文本。'));
      const split = raw.split('\n');
      const encoded = new TextEncoder().encode(split.slice(-MAX_LOG_LINES).join('\n'));
      S.logs.truncated = r.truncated === true || encoded.byteLength > MAX_TEXT || split.length > MAX_LOG_LINES;
      S.logs.text = new TextDecoder().decode(encoded.slice(-MAX_TEXT)); S.logs.at = Date.now(); updateLogDisplay();
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      if (params.source === S.logs.source && $('log-output')) {
        $('log-meta').textContent = `读取失败：${error.message}。${S.logs.at ? `保留的旧日志读取于 ${time(S.logs.at)}` : '尚无日志'}`;
        if (!S.logs.text) $('log-output').textContent = `N/A · ${error.message}`;
      }
    } finally { if (generation === S.sessionGeneration) S.logs.busy = false; }
  }
  function updateLogDisplay(replace = true) {
    const out = $('log-output'); if (!out) return;
    if (!logSourceAllowed(S.logs.source)) {
      out.textContent = 'N/A · 后端不支持此日志来源；请求与轮询已禁用，请选择固定来源。';
      $('log-meta').textContent = `${S.logs.source} · 只读`; return;
    }
    if (replace) out.textContent = S.logs.text || (S.logs.at !== null ? S.logs.filter ? '已成功读取；当前过滤无匹配日志。' : '已成功读取；此来源当前返回空日志。' : '等待日志读取；无数据不是空日志证明。');
    if (replace && S.logs.follow) out.scrollTop = out.scrollHeight;
    $('log-meta').textContent = `${S.logs.source} · ${S.logs.paused ? '已暂停读取' : '每 2 秒限量轮询'} · ${S.logs.follow ? '尾跟随' : '尾跟随已暂停'} · ${S.logs.at ? `获取于 ${time(S.logs.at)}` : '尚未获取'}${S.logs.truncated ? ' · 已截断：只显示 / 下载限量尾部' : ''}`;
  }

  let terminalResources = null;
  function resetTerminalResources() {
    terminalResources = null;
    S.terminal.unavailable = '';
  }
  function loadTerminalResources() {
    if (S.demo) {
      terminalResources = null;
      S.terminal.unavailable = '隔离演示不开放真实 PTY；本地 xterm 资源未加载，不请求缺失的 vendor 文件。';
      return Promise.resolve(false);
    }
    if (terminalResources) return terminalResources;
    // Load only on the terminal page; failed loads are not memoized so retry/re-entry can recover.
    const load = (tag, path) => new Promise((resolve, reject) => {
      const resource = node(tag);
      const timer = setTimeout(() => reject(new Error('本地终端资源加载超时')), 10000);
      resource.addEventListener('load', () => { clearTimeout(timer); resolve(); }, { once: true });
      resource.addEventListener('error', () => { clearTimeout(timer); reject(new Error('本地 xterm / addon-fit 资源未打包或加载失败')); }, { once: true });
      if (tag === 'script') resource.src = path;
      else { resource.rel = 'stylesheet'; resource.href = path; }
      document.head.append(resource);
    });
    const promise = (async () => {
      try {
        if (typeof window.Terminal !== 'function') await load('script', '/vendor/xterm.js');
        if (typeof window.FitAddon?.FitAddon !== 'function') await load('script', '/vendor/addon-fit.js');
        await load('link', '/vendor/xterm.css');
        if (typeof window.Terminal !== 'function' || typeof window.FitAddon?.FitAddon !== 'function') throw new Error('本地终端资源未提供要求的 Terminal / FitAddon 接口');
        S.terminal.unavailable = ''; return true;
      } catch (error) {
        S.terminal.unavailable = `${error.message}。终端禁用，不模拟；可重试加载资源。`; return false;
      }
    })();
    terminalResources = promise;
    promise.then((ok) => { if (!ok && terminalResources === promise) terminalResources = null; }, () => { if (terminalResources === promise) terminalResources = null; });
    return promise;
  }
  function renderTerminal(root) {
    const t = S.terminal; const p = panel('终端');
    const options = [['host', '宿主（root）']];
    list(S.state?.containers).forEach((c) => { if (terminalTargetable(c)) options.push([String(c.id), `${text(c.name || c.id)}（容器）`]); });
    // Only eligible targets are listed (no "状态未知" placeholder); a stale selection falls back to host.
    const dropped = t.target && t.target !== 'host' && !options.some(([id]) => id === t.target) ? t.target : '';
    if (dropped) t.target = 'host';
    const target = select(options, t.target || 'host'); target.id = 'terminal-target';
    const permission = node('p', 'small muted'); permission.id = 'terminal-permission';
    const form = node('form'); const connect = node('button', 'danger-button', '连接'); connect.type = 'submit'; connect.id = 'terminal-connect';
    const status = node('p', 'small muted', '未连接'); status.id = 'terminal-status';
    const viewport = node('div', 'terminal-viewport'); viewport.id = 'terminal-viewport';
    const exitFocus = button('移出终端焦点', () => $('terminal-close').focus()); exitFocus.id = 'terminal-focus-exit';
    const close = button('断开连接', () => closeTerminal('已断开连接。')); close.id = 'terminal-close';
    const retry = button('重试加载终端资源', () => { resetTerminalResources(); renderPage(); }); retry.id = 'terminal-retry'; retry.hidden = !t.unavailable || S.demo;
    const int = button('发送 Ctrl+C', () => sendTerminal({ type: 'signal', signal: 'INT' })); int.id = 'terminal-int';
    const term = button('结束会话进程', async () => {
      if (await confirmAction('结束会话进程', '终止当前命令行的进程组，正在运行的命令会被中断。', { target: t.target })) sendTerminal({ type: 'signal', signal: 'TERM' });
    }, 'danger-button'); term.id = 'terminal-term';
    const updateTarget = () => {
      t.target = target.value;
      const c = list(S.state?.containers).find((v) => String(v.id) === target.value);
      permission.textContent = target.value === 'host' ? '以 root 身份进入宿主命令行，可以执行任意命令。' : `进入容器 ${text(c?.name || target.value)} 的命令行，权限与容器本身相同。`;
      const blocked = target.value !== 'host' && (dockerAvailable() !== true || !terminalTargetable(c));
      const available = typeof window.Terminal === 'function' && typeof window.FitAddon?.FitAddon === 'function';
      connect.disabled = blocked || !available || !!t.unavailable || !S.csrf || t.connecting || !!t.ws;
      if ($('terminal-retry')) $('terminal-retry').hidden = !t.unavailable || S.demo;
      if (!available || t.unavailable) {
        const reason = t.unavailable || '正在加载终端组件…';
        viewport.replaceChildren(empty(reason)); status.textContent = reason;
      } else if (blocked) status.textContent = `目标不可用：${text(c?.reason, dockerAvailable() === false ? 'Docker 不可达' : '容器未运行或没有 shell')}。`;
      else status.textContent = '未连接';
    };
    target.addEventListener('change', updateTarget);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (connect.disabled || t.connecting || t.ws) return;
      t.connecting = true; connect.disabled = true; target.disabled = true;
      const generation = ++t.generation; const selectedTarget = target.value;
      status.textContent = '正在连接…';
      try {
        const grant = await api('/api/terminal/grant', 'POST', { target: selectedTarget });
        if (generation !== t.generation || S.page !== 'terminal' || !S.authenticated) return;
        if (typeof grant.ticket !== 'string' || !grant.ticket || grant.ticket.length > 8192) throw new Error('后端没有返回有效的一次性终端 ticket。');
        startTerminal(grant.ticket, selectedTarget, generation);
      } catch (error) {
        if (generation === t.generation) { status.textContent = `无法连接：${error.message}`; t.connecting = false; target.disabled = false; connect.disabled = !S.csrf; }
      }
    });
    append(form, append(node('div', 'form-grid'), field('连接目标', target)), S.demo ? note('隔离演示不提供真实命令行。') : node('div'), append(node('div', 'form-actions'), connect));
    append(p, permission, form, status, append(node('div', 'toolbar'), exitFocus, close, retry, int, term), viewport, note('终端内容不录制。Shift+Tab 可离开终端输入，或使用上方“移出终端焦点”；离开此页会断开连接。'));
    if (dropped) p.append(note(`先前选择的终端目标 ${text(dropped)} 已不在可选列表（容器已停止、身份未识别或没有 shell），已改回宿主；请重新选择目标。`, 'warning'));
    root.append(p); updateTarget(); updateTerminalControls();
    loadTerminalResources().then(() => { if (S.page === 'terminal' && target.isConnected && !t.ws && !t.connecting) { updateTarget(); updateTerminalControls(); } });
  }
  const TERMINAL_RESUME_WINDOW = 50000;
  const TERMINAL_RESUME_INTERVAL = 1000;
  const TERMINAL_RESIZE_DELAY = 200;
  const TERMINAL_RESUME_GONE = '连接中断，正在尝试接回会话…';
  const TERMINAL_RESUME_FAILED = '会话无法接回，请重新连接';
  const TERMINAL_REASONS = {
    ticket: '授权已失效，请重新点击连接', limit: '终端会话数量已达上限，请先断开其他终端',
    container_missing: '容器不存在，请到容器页刷新列表', container_not_running: '容器未运行，请先启动容器',
    container_unmanaged: '容器身份未经确认，不能进入终端', container_identity: '容器身份无效',
    unavailable: '维护服务暂不可用，请稍后重试', closed: '连接已中断，请重新连接',
  };
  function terminalTargetLabel(target) {
    if (target === 'host') return '宿主（root）';
    const c = list(S.state?.containers).find((v) => String(v.id) === String(target));
    return `容器 ${text(c?.name || target)}`;
  }
  function startTerminal(ticket, target, generation) {
    const t = S.terminal;
    try {
      t.term = new window.Terminal({ cursorBlink: false, fontFamily: 'ui-monospace, Consolas, monospace', fontSize: 13, scrollback: 2000, convertEol: false, screenReaderMode: true, theme: { background: '#0c1117', foreground: '#d6e3f3', cursor: '#72d4ec' } });
      t.fit = new window.FitAddon.FitAddon(); t.term.loadAddon(t.fit);
      t.term.attachCustomKeyEventHandler((event) => {
        if (event.type === 'keydown' && event.key === 'Tab' && event.shiftKey) {
          event.preventDefault(); $('terminal-focus-exit')?.focus(); return false;
        }
        return true;
      });
      $('terminal-viewport').replaceChildren(); t.term.open($('terminal-viewport')); t.fit.fit();
      t.target = target; t.resizeSent = '';
      t.disposables.push(t.term.onData((data) => {
        if (data.length > 16384) { announce('单次终端输入超过 16 KiB，已拒绝。'); return; }
        sendTerminal({ type: 'input', data });
      }));
      t.observer = new ResizeObserver(fitTerminal); t.observer.observe($('terminal-viewport'));
      openTerminalSocket(ticket, generation, false);
    } catch (error) { closeTerminal(`终端初始化失败：${error.message}`); }
  }
  // 首次授权与断线接回共用同一条 WS：仅第一帧的票据来源不同（授权票据 / resume 票据）。
  function openTerminalSocket(ticket, generation, resuming) {
    const t = S.terminal; const target = t.target;
    const url = new URL('/api/terminal', location.href); url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    // Ticket is sent once in the first frame. Never put it in URL, DOM, storage or task records.
    const ws = new WebSocket(url.href); t.ws = ws;
    ws.addEventListener('open', () => {
      if (generation !== t.generation || !S.authenticated) { ws.close(); return; }
      ws.send(JSON.stringify({ ticket })); ticket = '';
      $('terminal-status').textContent = resuming ? TERMINAL_RESUME_GONE : '正在建立会话…';
    });
    ws.addEventListener('message', (event) => {
      if (generation !== t.generation) return;
      if (typeof event.data !== 'string' || event.data.length > MAX_TEXT) { closeTerminal('终端帧无效或超过 256 KiB，连接已关闭。'); return; }
      let message;
      try { message = JSON.parse(event.data); } catch { closeTerminal('终端协议无法解析，连接已关闭。'); return; }
      if (message.type === 'attached') {
        // 每次成功连接（含接回）都会带来新的 resume 票据，始终以最新一帧为准。
        t.resume = typeof message.resume === 'string' && message.resume && message.resume.length <= 8192 ? message.resume : '';
        if (resuming) {
          // 接回的 PTY 已存在，后端不会重发 ready；attached 即表示接回成功。
          t.ready = true; t.connecting = false; clearInterval(t.resumeTimer); t.resumeTimer = 0;
          $('terminal-status').textContent = `已连接 · ${terminalTargetLabel(target)}`;
          announce('终端会话已接回。');
        }
        // 接回后的 PTY 可能保留旧尺寸：attach 之后强制重发一次当前尺寸。
        sendTerminalResize(true); updateTerminalControls();
      } else if (message.type === 'ready') {
        t.ready = true; t.connecting = false;
        $('terminal-status').textContent = `已连接 · ${terminalTargetLabel(target)}`;
        $('session-terminal').hidden = false; $('session-terminal').textContent = `终端已连接 · ${terminalTargetLabel(target)} · 离开此页会断开`;
        fitTerminal(); updateTerminalControls(); t.term?.focus(); announce('终端已就绪。');
      } else if (message.type === 'output' && typeof message.data === 'string') {
        if (message.data.length > MAX_TEXT || t.outputPending + message.data.length > 1048576) { closeTerminal('终端输出积压超过 1 MiB，已断开连接。'); return; }
        const size = message.data.length; t.outputPending += size;
        t.term?.write(message.data, () => { if (generation === t.generation) t.outputPending = Math.max(0, t.outputPending - size); });
      } else if (message.type === 'closed') {
        closeTerminal(`会话已结束${message.reason ? `：${text(message.reason)}` : ''}。`, true);
      } else if (typeof message.error === 'string') {
        closeTerminal(`无法连接：${TERMINAL_REASONS[message.code] || text(message.error, '后端拒绝了连接')}${TERMINAL_REASONS[message.code] ? `（${text(message.error)}）` : ''}`, true);
      } else { closeTerminal('收到无法识别的终端数据，已断开连接。'); }
    });
    ws.addEventListener('error', () => {
      if (generation !== t.generation || resuming) return;
      const blocked = Date.now() - (S.cspBlocked?.at || 0) < 5000 && S.cspBlocked?.uri?.startsWith('ws');
      $('terminal-status').textContent = blocked
        ? '浏览器安全策略阻止了 WebSocket 连接（CSP connect-src）。请更新固件，或换用最新版 Chrome / Edge / Firefox。'
        : '无法建立 WebSocket 连接：网络不通、服务未运行或被浏览器拦截。';
    });
    ws.addEventListener('close', (event) => {
      // closeTerminal 会先递增 generation，因此走到这里的一律不是前端主动关闭。
      if (generation !== t.generation) return;
      if (!resuming) t.resumeAt = Date.now();
      const remaining = TERMINAL_RESUME_WINDOW - (Date.now() - t.resumeAt);
      // 1008 表示后端拒绝接回（票据已用 / 过期 / 会话失效），不再重试。
      if (t.resume && event.code !== 1008 && remaining > 0) scheduleTerminalResume(event.code, remaining);
      else closeTerminal(`${resuming || t.resume ? `${TERMINAL_RESUME_FAILED}；` : ''}${event.code === 1008 ? '后端拒绝了连接：授权或登录已失效，请重新连接。' : `连接已断开（${event.code}）。`}`, resuming);
    });
  }
  // 断线接回：每秒重试一次，直到 50 秒窗口结束；终端画面保留，期间不发送输入。
  function scheduleTerminalResume(code, remaining) {
    const t = S.terminal; const generation = t.generation;
    const ws = t.ws; t.ws = null; t.ready = false; t.connecting = true;
    if (ws && ws.readyState < WebSocket.CLOSING) ws.close(1000, 'client closed');
    $('terminal-status').textContent = `${TERMINAL_RESUME_GONE}（${code}，剩余 ${Math.ceil(remaining / 1000)} 秒）`;
    updateTerminalControls();
    clearInterval(t.resumeTimer); t.resumeTimer = setInterval(() => {
      if (generation !== t.generation || !t.resume || !S.authenticated) { stopTerminalResume(); return; }
      const left = TERMINAL_RESUME_WINDOW - (Date.now() - t.resumeAt);
      if (left <= 0) { closeTerminal(`${TERMINAL_RESUME_FAILED}；接回窗口已到（${TERMINAL_RESUME_WINDOW / 1000} 秒）。`); return; }
      if (t.ws && t.ws.readyState < WebSocket.CLOSING) return;
      openTerminalSocket(t.resume, generation, true);
    }, TERMINAL_RESUME_INTERVAL);
  }
  function stopTerminalResume() {
    const t = S.terminal; clearInterval(t.resumeTimer); t.resumeTimer = 0;
    const ws = t.ws; t.ws = null; if (ws && ws.readyState < WebSocket.CLOSING) ws.close(1000, 'client closed');
    t.resume = '';
  }
  function sendTerminal(frame) {
    const t = S.terminal;
    if (!t.ready || t.ws?.readyState !== WebSocket.OPEN) return false;
    if (t.ws.bufferedAmount > MAX_TEXT) { closeTerminal('终端发送缓冲超过 256 KiB，已关闭；不重放积压输入。'); return false; }
    t.ws.send(JSON.stringify(frame)); return true;
  }
  // 只有尺寸与上次已发送的不同（或强制）时才发送 resize。
  function sendTerminalResize(force = false) {
    const t = S.terminal;
    const cols = Math.min(400, Math.max(2, t.term?.cols || 0)); const rows = Math.min(200, Math.max(1, t.term?.rows || 0));
    if (!t.term || cols < 2 || rows < 1) return;
    const size = `${cols}x${rows}`;
    if (!force && size === t.resizeSent) return;
    if (sendTerminal({ type: 'resize', cols, rows })) t.resizeSent = size;
  }
  function fitTerminal() {
    const t = S.terminal;
    if (!t.term || !t.fit || !$('terminal-viewport')) return;
    try {
      t.fit.fit();
      // 连续变化时用定时器合并，最多每 200 毫秒发送一次。
      if (t.resizeTimer) return;
      t.resizeTimer = setTimeout(() => { t.resizeTimer = 0; if (t.ready) sendTerminalResize(); }, TERMINAL_RESIZE_DELAY);
    }
    catch { if ($('terminal-status')) $('terminal-status').textContent = '终端尺寸适配失败；请关闭后手动重新授权，不自动新建。'; }
  }
  function closeTerminal(reason, backendClosed = false) {
    const t = S.terminal; t.generation++; t.ready = false; t.connecting = false;
    clearInterval(t.resumeTimer); t.resumeTimer = 0; t.resume = ''; t.resumeAt = 0;
    clearTimeout(t.resizeTimer); t.resizeTimer = 0; t.resizeSent = '';
    t.observer?.disconnect(); t.observer = null;
    t.disposables.forEach((d) => d.dispose()); t.disposables = [];
    const ws = t.ws; t.ws = null;
    if (ws && ws.readyState < WebSocket.CLOSING) ws.close(1000, 'client closed');
    t.term?.dispose(); t.term = null; t.fit = null; t.outputPending = 0;
    $('session-terminal').hidden = true; $('session-terminal').textContent = '';
    if ($('terminal-status')) $('terminal-status').textContent = reason || '会话已结束；未自动重连。';
    if ($('terminal-viewport')) $('terminal-viewport').replaceChildren(empty(backendClosed ? reason : '未连接'));
    updateTerminalControls();
  }
  function updateTerminalControls() {
    const t = S.terminal;
    ['terminal-int', 'terminal-term'].forEach((id) => { if ($(id)) $(id).disabled = !t.ready; });
    if ($('terminal-close')) $('terminal-close').disabled = !t.ws && !t.connecting;
    if ($('terminal-target')) $('terminal-target').disabled = !!t.ws || t.connecting;
    if ($('terminal-connect')) {
      const target = $('terminal-target')?.value || t.target;
      const c = list(S.state?.containers).find((v) => String(v.id) === target);
      const blocked = target !== 'host' && (dockerAvailable() !== true || !terminalTargetable(c));
      const available = typeof window.Terminal === 'function' && typeof window.FitAddon?.FitAddon === 'function';
      $('terminal-connect').disabled = blocked || !available || !!t.ws || t.connecting || !!t.unavailable || !S.csrf;
    }
  }

  function renderSettings(root) {
    const settings = obj(S.state?.settings); const manager = obj(settings.manager);
    const p = panel('管理器与会话');
    // settings = {fields, log_sources, ssh, version, manager:{username, listen, port, protocol}}: no session / log-retention values are collected.
    p.append(kv([['管理器版本', settings.version || settings.manager_version], ['登录身份', manager.username || settings.username || settings.account || (S.demo ? '隔离演示账号' : '独立管理员 · 未提供名称')], ['监听', manager.listen || settings.listen || settings.listen_address || '全部网卡 (0.0.0.0 / ::)'], ['协议', manager.protocol || 'HTTP'], ['端口', manager.port || 58765]]));
    p.append(note('管理器使用 HTTP 本地访问，默认监听所有网卡和 IP、端口 58765；默认账号 admin，首次登录后可在下方修改账号、密码和端口。HTTP 登录凭据在局域网内明文传输，请仅在可信本地网络使用。', 'warning'));
    root.append(p);

    const editable = !S.demo && manager.editable !== false;
    const cred = panel('修改登录账号与密码');
    const credForm = node('form');
    const cur = input('password', '', 256); cur.autocomplete = 'current-password';
    const user = input('text', text(manager.username || 'admin'), 32); user.autocomplete = 'username';
    const next = input('password', '', 256); next.autocomplete = 'new-password';
    const confirm = input('password', '', 256); confirm.autocomplete = 'new-password';
    const credOut = node('div');
    const credSubmit = button('保存账号 / 密码', null, 'primary', !editable || !S.csrf);
    credForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (credSubmit.disabled) return;
      if (next.value && next.value.length < 12) { credOut.replaceChildren(note('新密码至少 12 个字符。', 'danger')); return; }
      if (next.value !== confirm.value) { credOut.replaceChildren(note('两次输入的新密码不一致。', 'danger')); return; }
      if (!await confirmAction('修改管理器账号或密码', '保存后当前网页会话将全部注销，需要使用新账号密码重新登录。', { username: user.value, password: next.value ? '[已填写]' : '[保持不变]' })) return;
      credSubmit.disabled = true; credOut.replaceChildren(note('正在提交…'));
      try {
        const result = await api('/api/manager/credentials', 'POST', { current_password: cur.value, username: user.value, password: next.value });
        cur.value = ''; next.value = ''; confirm.value = '';
        const r = obj(result.result);
        if (r.ok !== true) { credOut.replaceChildren(note(text(r.reason, '修改被拒绝'), 'danger')); credSubmit.disabled = false; return; }
        credOut.replaceChildren(note('账号/密码已更新，请重新登录。', 'warning'));
        expireSession();
        $('gate-status').textContent = '账号或密码已更新，请使用新凭据重新登录。';
      } catch (error) { credOut.replaceChildren(note(error.message, 'danger')); credSubmit.disabled = false; }
    });
    credForm.append(append(node('div', 'form-grid'), field('当前密码', cur), field('用户名（1–32 位字母或数字）', user), field('新密码（至少 12 字符；留空则不变）', next), field('确认新密码', confirm)), append(node('div', 'form-actions'), credSubmit), credOut);
    cred.append(credForm, note(editable ? '凭据仅提交到本机管理器，不写入任务记录或审计详情。' : '隔离演示不修改真实凭据。'));
    root.append(cred);

    const portPanel = panel('修改 HTTP 监听端口');
    const portForm = node('form');
    const portInput = input('number', String(manager.port || 58765), 5); portInput.min = '1024'; portInput.max = '65535';
    const portOut = node('div');
    const portSubmit = button('保存并切换端口', null, 'primary', !editable || !S.csrf);
    portForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (portSubmit.disabled) return;
      const port = Number(portInput.value);
      if (!Number.isInteger(port) || port < 1024 || port > 65535 || port === 4357 || port === 8123) { portOut.replaceChildren(note('端口必须在 1024–65535，且不能为 4357 或 8123。', 'danger')); return; }
      if (!await confirmAction('修改管理器监听端口', '保存后管理器将约 2 秒后重启监听；当前连接会断开，请使用新端口重新访问。若切换失败后端会尝试恢复旧端口。', { port })) return;
      portSubmit.disabled = true; portOut.replaceChildren(note('正在保存…'));
      try {
        const result = await api('/api/manager/listener', 'POST', { port });
        const r = obj(result.result);
        if (r.ok !== true) { portOut.replaceChildren(note(text(r.reason, '修改被拒绝'), 'danger')); portSubmit.disabled = false; return; }
        const host = location.hostname.includes(':') && !location.hostname.startsWith('[') ? `[${location.hostname}]` : location.hostname;
        const target = `http://${host}:${r.port || port}/`;
        const linkNode = node('a', '', target); linkNode.href = target;
        portOut.replaceChildren(note(`端口已保存为 ${r.port || port}，服务将在约 2 秒后切换监听；请通过 `), linkNode, note(' 重新访问。'));
      } catch (error) { portOut.replaceChildren(note(error.message, 'danger')); portSubmit.disabled = false; }
    });
    portForm.append(append(node('div', 'form-grid'), field('HTTP 端口（1024–65535）', portInput)), append(node('div', 'form-actions'), portSubmit), portOut);
    portPanel.append(portForm, note('监听范围固定为全部网卡和 IP（0.0.0.0 / ::）；修改端口后浏览器当前页面会断开，需使用新地址重新登录。'));
    root.append(portPanel);

    const audit = panel('操作审计'); const records = list(settings.audit || settings.audit_events);
    audit.append(records.length ? table(['时间', '对象 / 动作', '实际结果', '说明'], records.slice(0, 50).map((r) => [time(r.time || r.timestamp), `${text(r.target)} / ${text(r.operation)}`, statusBadge(r.status), text(r.reason || r.message)])) : empty('N/A · 后端未提供审计。顶部任务仅是本次会话的响应记录，不冒充持久审计。'));
    root.append(audit);
    if (S.demo) {
      const demo = panel('隔离演示 · 故障场景');
      demo.append(note('仅演示后端支持 demo.scenario。此控件不在真实会话出现，不停止真实 HA / Docker。'));
      const scenario = select([['normal', '正常场景'], ['ha-offline', 'HA / Core 不可达'], ['cli-offline', 'CLI 不可达'], ['supervisor-offline', 'Supervisor 不可达'], ['docker-offline', 'Docker 不可达'], ['metrics-offline', '指标采集不可达'], ['npu-partial', 'NPU 缺核'], ['rebuild-failure', '独立容器重建失败'], ['uninitialized', '未初始化入口'], ['login', '只读登录入口']]);
      const output = node('div'); const apply = button('切换演示 fixture', async () => {
        apply.disabled = true;
        const result = await runAt(output, 'demo.scenario', { name: scenario.value }, '演示场景切换');
        if (result?.ok === true) { await bootstrap(); if (S.authenticated) { await fetchState(false); await fetchMetrics(); } }
        apply.disabled = !S.csrf;
      }, 'primary', !S.csrf);
      append(demo, append(node('div', 'toolbar'), field('演示 fixture', scenario), apply), output); root.append(demo);
    }
  }

  $('confirm-check').addEventListener('change', () => { $('confirm-submit').disabled = !$('confirm-check').checked; });
  $('confirm-form').addEventListener('submit', (event) => { event.preventDefault(); if ($('confirm-check').checked) finishConfirm(true); });
  $('confirm-cancel').addEventListener('click', () => finishConfirm(false));
  $('confirm-dialog').addEventListener('cancel', (event) => { event.preventDefault(); finishConfirm(false); });
  $('task-toggle').addEventListener('click', () => { renderTasks(); $('task-dialog').showModal(); });
  $('tasks-close').addEventListener('click', () => { $('task-dialog').close(); $('task-toggle').focus(); });
  $('bootstrap-retry').addEventListener('click', bootstrap);
  $('login-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const submit = $('login-form').querySelector('button[type="submit"]');
    if (S.demo || S.bootstrapBusy || submit.disabled || $('login-form').hidden) return;
    submit.disabled = true;
    const username = $('username').value; const password = $('password').value; $('password').value = '';
    $('gate-status').textContent = '正在验证独立会话…';
    try {
      const result = await api('/api/login', 'POST', { username, password });
      if (typeof result.csrf !== 'string' || !result.csrf) throw new Error('登录响应未提供 CSRF；不能建立写会话。');
      S.csrf = result.csrf; enterConsole();
    } catch (error) { $('gate-status').textContent = error.message; }
    finally { submit.disabled = S.demo; $('password').value = ''; }
  });
  $('logout').addEventListener('click', async () => {
    $('logout').disabled = true;
    let revoked = false; let failure = '';
    try {
      await api('/api/logout', 'POST', {}); revoked = true;
    } catch (error) {
      failure = error.message;
    } finally {
      expireSession();
      if (revoked) {
        $('gate-status').textContent = '已退出独立会话。终端连接已关闭，维护任务结果仍须核对。';
      } else {
        $('connection-banner').hidden = false; $('connection-banner').textContent = `退出未确认：${failure}。不能声称服务端会话已撤销。`;
        $('gate-status').textContent = `本地会话已清理；退出未确认：${failure}。不能声称服务端会话已撤销。`;
      }
      $('logout').disabled = false;
    }
  });
  $('refresh').addEventListener('click', async () => {
    if ($('page-content').querySelector('form') && !['logs', 'terminal'].includes(S.page)) {
      if (!await confirmAction('刷新页面快照', '刷新会重置当前页尚未保存的编辑、预览或清理选择；不会取消已提交的维护任务。', { page: PAGES[S.page][0] })) return;
    }
    $('refresh').disabled = true;
    await Promise.all([fetchState(S.page !== 'terminal' && S.page !== 'logs'), fetchMetrics()]);
    if (S.page === 'logs') readLogs(true);
    $('refresh').disabled = false;
  });
  $('nav-toggle').addEventListener('click', () => {
    setSidebarOpen(!$('sidebar').classList.contains('open'), true);
  });
  $('nav-close').addEventListener('click', () => setSidebarOpen(false, true));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && mobileNav.matches && $('sidebar').classList.contains('open')) {
      event.preventDefault(); setSidebarOpen(false, true);
    }
  });
  if (mobileNav.addEventListener) mobileNav.addEventListener('change', () => setSidebarOpen(false));
  setSidebarOpen(false);
  window.addEventListener('hashchange', () => navigate());
  document.addEventListener('securitypolicyviolation', (event) => { S.cspBlocked = { at: Date.now(), uri: String(event.blockedURI || ''), directive: String(event.effectiveDirective || '') }; });
  window.addEventListener('pagehide', () => { disposeSSH?.(); disposeSSH = null; S.active = false; closeTerminal('页面已关闭。'); });
  window.addEventListener('pageshow', () => { if (!S.active) { S.active = true; bootstrap(); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && S.authenticated) { fetchMetrics(); fetchState(false); } });
  setInterval(() => {
    if (!S.active || !S.authenticated) return;
    updateGlobal(); if (!fresh()) updateMetricNodes();
    if (!document.hidden) { fetchMetrics(); if (S.page === 'logs') readLogs(); }
  }, 2000);
  setInterval(() => { if (S.active && S.authenticated && !document.hidden) { fetchState(false); refreshJobs(); } }, 10000);
  bootstrap();
})();
