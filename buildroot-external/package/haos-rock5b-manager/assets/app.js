'use strict';

(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_TEXT = 262144;
  const MAX_LOG_LINES = 500;
  const METRIC_TTL = 6000;
  const TEMPERATURE = /^(?:thermal[._]|(?:cpu|gpu|npu)[._].*(?:temperature|temp))/i;
  const PAGES = {
    overview: ['总览', 'HOST / OVERVIEW', '先确认宿主，再定位组件。监控不会自动触发维护操作。'],
    system: ['系统配置', 'HOST / CONFIGURATION', '固定参数、逐服务环境与网络。预览差异后再保存。'],
    access: ['SSH 与 TTY', 'HOST / RESCUE ACCESS', '保留公钥救援与主串口；网页终端需单独授权。'],
    hardware: ['硬件', 'HOST / HARDWARE', '按实际设备与指标源展示；驱动存在不等于加速任务通过。'],
    containers: ['容器', 'WORKLOAD / CONTAINERS', '区分 HA 受管、独立与未知对象，不绕过 Supervisor。'],
    disks: ['磁盘', 'STORAGE / DISKS', '先预览，后确认。HA 数据、卷、备份与回退资产受保护。'],
    files: ['文件', 'HOST / FILES', '命名 root 内的浏览、编辑与受限传输；不跟随符号链接，不递归删除。'],
    logs: ['日志与诊断', 'DIAGNOSTICS / LOGS', '限量读取，故障按组件降级；原始日志可能包含敏感信息。'],
    terminal: ['终端', 'MAINTENANCE / TERMINAL', '真实 PTY · 默认不连接 · 不自动重连或重放输入。'],
    settings: ['管理设置', 'MANAGER / SETTINGS', '独立会话、监听、证书元信息与审计，不显示私钥。']
  };
  const CONFIG = [
    ['host.hostname', '主机名', '基础参数', '主机名；由后端核验范围'],
    ['host.timezone', '时区', '基础参数', 'IANA 时区名称'],
    ['host.ntp', 'NTP', '基础参数', '由后端返回允许值'],
    ['network.ipv4', 'IPv4 配置', '网络', '仅固定网络参数；不得输入命令'],
    ['network.gateway', '网关', '网络', '实际接口对应网关'],
    ['network.dns', 'DNS', '网络', '由后端核验地址格式'],
    ['services.manager.log_level', '管理器日志级别', '服务与环境', '仅已确认消费者读取的服务字段'],
    ['services.manager.no_proxy', '管理器 NO_PROXY', '服务与环境', '不修改 OTA 信任设置，不进行 shell 展开'],
    ['ssh.enabled', 'SSH 启用状态', 'SSH', 'true / false；保持公钥认证'],
    ['ssh.port', 'SSH 端口', 'SSH', '1024–65535；不得与其他监听冲突'],
    ['ssh.public_key', 'SSH 公钥', 'SSH', '公钥文本；保护最后救援密钥及 CONFIG 来源'],
    ['manager.session_timeout', '会话空闲期限', '管理器', '以服务端允许范围与单位为准'],
    ['manager.listen_address', '监听地址', '管理器', '明确局域网接口；变更须宿主回退保护'],
    ['manager.listen_port', '监听端口', '管理器', 'HTTPS 监听端口'],
    ['manager.log_retention_days', '日志保留天数', '管理器', '仅管理器已关闭的归档日志']
  ];
  const OPERATIONS = new Set([
    'logs.read', 'config.preview', 'config.apply', 'ha.action',
    'container.inspect', 'container.adopt', 'container.action', 'container.preview',
    'container.rebuild', 'container.rollback', 'disk.preview', 'disk.clean', 'tasks.read', 'demo.scenario',
    'ota.status', 'ota.check', 'ota.install'
  ]);
  const ASYNC_OPERATIONS = new Set(['config.apply', 'ha.action', 'container.adopt', 'container.action', 'container.rebuild', 'container.rollback', 'disk.clean', 'ota.check', 'ota.install']);
  const CORE_VERSION = /^[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})(?:b[0-9]{1,3})?$/;
  const OTA_VERSION = /^(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.[1-9][0-9]{0,5}$/;
  const LOG_SOURCES = [['host', '宿主 journal'], ['kernel', '内核'], ['core', 'Home Assistant Core'], ['supervisor', 'Supervisor'], ['docker', 'Docker 服务'], ['ssh', 'SSH'], ['journal', 'Journal'], ['manager', '管理器']];
  const validToken = (value) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value);
  const S = {
    authenticated: false, demo: false, csrf: '', page: 'overview', state: null, sessionGeneration: 0,
    metrics: null, stateError: '', metricError: '', stateAt: null,
    stateBusy: false, metricsBusy: false, bootstrapBusy: false,
    tasks: [], taskSeq: 0, taskReads: 0, renderSeq: 0, active: true, rollbackTokens: new Map(), rebuildTargets: new Map(),
    systemTab: '系统信息', hardwareTab: '全部', selectedContainer: '',
    ota: { result: null, at: null, busy: false, reason: '尚未成功读取 OTA 状态或检查更新' },
    // Non-secret mutation uncertainty survives navigation; only ssh.snapshot clears it.
    ssh: { needsRefresh: false },
    logs: { source: 'host', lines: 200, filter: '', paused: false, follow: true, busy: false, text: '', at: null, truncated: false },
    addons: { rows: [], at: null, busy: false },
    files: { roots: [], rootsLoaded: false, root: 'data', path: '', entries: [], total: 0, nextCursor: null, showHidden: false, busy: false, error: '', editor: null, renaming: null, upload: null, message: '', messageKind: '' },
    terminal: { term: null, fit: null, ws: null, target: '', ready: false, connecting: false, observer: null, disposables: [], outputPending: 0, generation: 0, unavailable: '' }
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
  function timestamp(value) {
    if (value === null || value === undefined || value === '') return null;
    const ms = typeof value === 'number' ? (value < 1e12 ? value * 1000 : value) : Date.parse(value);
    return Number.isFinite(ms) ? ms : null;
  }
  function number(value, digits = 1) {
    return typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits: digits }) : 'N/A';
  }
  function statusBadge(value, prefix = '') {
    const raw = text(value, 'unknown').toLowerCase();
    const labels = {
      running: '运行中', active: '运行中', online: '可达', available: '可用', healthy: '健康', ok: '有效',
      success: '成功', succeeded: '成功', completed: '完成', failed: '失败', error: '错误', offline: '不可达',
      unavailable: '不可用', stopped: '已停止', exited: '已退出', inactive: '未运行', degraded: '降级',
      unknown: '未知 · 待核对', submitting: '已提交 · 等待响应', submitted: '已受理 · 等待执行', failure: '失败', pending: '已受理', accepted: '已受理', queued: '排队中', stale: '已过期',
      readonly: '只读', 'read-only': '只读', unsupported: '未支持', uninitialized: '未初始化',
      unconfirmed: '结果待确认', 'manual-intervention': '需人工处理', paused: '已暂停'
    };
    const good = ['active', 'online', 'available', 'healthy', 'ok', 'success', 'succeeded', 'completed'];
    const bad = ['failed', 'failure', 'error', 'offline', 'unavailable', 'unhealthy'];
    const kind = good.includes(raw) ? 'good' : bad.includes(raw) ? 'bad' : ['running', 'pending', 'accepted', 'queued'].includes(raw) ? 'info' : 'warn';
    return node('span', `badge ${kind}`, `${prefix}${labels[raw] || text(value)}`);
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
  function table(headers, rows, caption) {
    const wrap = node('div', 'table-wrap'); wrap.tabIndex = 0;
    wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', caption || headers.join('、'));
    const t = node('table');
    if (caption) t.append(node('caption', '', caption));
    const tr = node('tr'); headers.forEach((label) => { const th = node('th', '', label); th.scope = 'col'; tr.append(th); });
    t.append(append(node('thead'), tr));
    const body = node('tbody');
    rows.forEach((cells) => {
      const row = node('tr');
      cells.forEach((cell) => row.append(append(node('td'), cell instanceof Node ? cell : node('span', '', text(cell)))));
      body.append(row);
    });
    t.append(body); wrap.append(t); return wrap;
  }
  function field(label, control, className = '') {
    const div = node('div', `field ${className}`);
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
  function resultBlock(result, title = '服务端返回结果') {
    const block = node('div', 'result-block');
    append(block, node('h3', '', title), statusBadge(outcome(result)), node('pre', 'result-code', safeJSON(result)));
    return block;
  }
  function outcome(result) {
    const r = obj(result);
    if (r.task && typeof r.task === 'object') return taskOutcome(r.task);
    if (r.task_status === 'failure') return 'failed';
    if (r.task_status === 'unknown') return 'unknown';
    if (r.error || r.success === false || r.ok === false || r.disabled === true || r.readonly === true || (typeof r.exit_code === 'number' && r.exit_code !== 0)) return 'failed';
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
    if (method !== 'GET' && !S.demo && location.protocol !== 'https:') throw new Error('真实凭据与维护请求仅通过 HTTPS 发送；请检查管理器 TLS。');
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
      announce(`${title}：${task.status === 'completed' ? '服务端明确返回完成' : task.status === 'failed' ? '服务端返回失败' : '已收到结果，请核对详情'}`);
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
  function renderTasks() {
    $('task-count').textContent = String(S.tasks.length);
    if ($('tasks-list').contains(document.activeElement)) return;
    const rows = S.tasks.map((t) => {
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
    S.tasks.forEach((t) => {
      if (!t.resolve) return;
      t.status = 'unknown'; t.result = { status: 'unknown', reason: '会话失效不代表任务取消；重新登录后核对宿主任务。' };
      settleTask(t, t.result);
    });
    S.tasks = []; S.taskSeq = 0; S.taskReads = 0;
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
    const divisor = unit === 'Hz' ? 1000000 : unit === 'kHz' ? 1000 : 1;
    return { value: typeof m?.value === 'number' ? m.value / divisor : null, unit: divisor === 1 ? unit : 'MHz' };
  }
  function findMetric(pattern, { device, kind } = {}) {
    return S.metrics?.metrics.find((m) => pattern.test(String(m.id)) && (device === undefined || String(m.device || '') === String(device)) && (!kind || metricKind(m) === kind)) || null;
  }
  function metricCard(title, pattern, { device, kind, missingReason, unit } = {}) {
    const p = node('section', 'panel metric-card');
    p.dataset.metricPattern = pattern.source;
    if (device !== undefined) p.dataset.metricDevice = String(device);
    if (kind) p.dataset.metricKind = kind;
    if (missingReason) p.dataset.missingReason = missingReason;
    if (unit) p.dataset.metricUnit = unit;
    append(p, node('h3', 'metric-label', title), node('div', 'metric-value'), node('div', 'metric-meta'), node('div', 'metric-reason'));
    updateMetricCard(p); return p;
  }
  function updateMetricCard(p) {
    const m = findMetric(new RegExp(p.dataset.metricPattern, 'i'), { device: p.dataset.metricDevice, kind: p.dataset.metricKind });
    const reason = !m && fresh() && p.dataset.missingReason ? p.dataset.missingReason : metricReason(m);
    const reading = metricReading(m);
    const value = p.querySelector('.metric-value');
    value.replaceChildren(node('span', '', reason ? 'N/A' : number(reading.value)), node('span', 'metric-unit', reading.unit || p.dataset.metricUnit || ''));
    p.querySelector('.metric-meta').textContent = `${text(m?.device, '设备未提供')} · ${text(m?.source, '来源未提供')} · ${time(S.metrics?.sample_time)}`;
    p.querySelector('.metric-reason').textContent = reason || text(m.reason, '有效采样；无自动调节');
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
  function updateMetricNodes() {
    const hardware = $('hardware-readings');
    if (hardware && !hardware.contains(document.activeElement) && !hardware.querySelector('[data-paused="true"]') && hardware.dataset.identity !== hardwareIdentity()) renderHardwareReadings(hardware);
    document.querySelectorAll('[data-npu-summary]').forEach(updateNPUSummary);
    document.querySelectorAll('[data-metric-pattern]').forEach(updateMetricCard);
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
  function updateGlobal() {
    const host = obj(S.state?.host);
    $('hostname').textContent = text(host.hostname, 'Rock 5B');
    const status = $('global-status');
    const ha = serviceMatch('core'); const supervisor = serviceMatch('supervisor'); const docker = serviceMatch('docker');
    status.replaceChildren(statusBadge(S.stateError ? 'unavailable' : S.state ? 'available' : 'unknown', '宿主 API · '), statusBadge(serviceStatus(ha), 'HA · '), statusBadge(serviceStatus(supervisor), 'Supervisor · '), statusBadge(serviceStatus(docker), 'Docker · '));
    $('freshness').textContent = fresh() ? `采样 ${time(S.metrics.sample_time)}${S.demo ? ' · 演示样本' : ''}` : `N/A · ${metricReason(null)}`;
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
    const [title, kicker, description] = PAGES[S.page];
    $('page-title').textContent = title; $('page-kicker').textContent = kicker; $('page-description').textContent = description;
    document.title = `${title} · Rock 5B 宿主管理`;
    if (S.page === 'terminal' && $('terminal-viewport')) return;
    disposeSSH?.(); disposeSSH = null;
    const root = $('page-content'); root.replaceChildren(); root.setAttribute('aria-busy', 'false');
    root.append(node('p', 'small muted', `页面对象快照：${S.stateAt ? time(S.stateAt) : '尚未获取'} · 顶部状态与指标自动更新；详情 / 编辑通过刷新或重新进入更新，不重置正在操作的表单。`));
    if (!S.state && !['terminal', 'logs', 'files'].includes(S.page)) root.append(note(S.stateError || '正在获取状态；以下 N/A 不是零值。', S.stateError ? 'warning' : ''));
    const renderers = { overview: renderOverview, system: renderSystem, access: renderAccess, hardware: renderHardware, containers: renderContainers, disks: renderDisks, files: renderFiles, logs: renderLogs, terminal: renderTerminal, settings: renderSettings };
    renderers[S.page](root);
  }

  const FILE_TRANSFER_LIMIT = 8 * 1024 * 1024;
  function bytesLabel(value) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return 'N/A';
    const units = ['B', 'KiB', 'MiB']; let n = value; let i = 0;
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
    if (!S.demo && location.protocol !== 'https:') { filesMessage('下载仅通过 HTTPS 发送', 'danger'); renderPage(); return; }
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
      listing.append(table(['名称', '类型', '大小', '修改时间', '操作'], rows, '目录条目；符号链接与特殊文件不可编辑'));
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

  function renderOverview(root) {
    const host = obj(S.state?.host);
    const id = panel('宿主身份', statusBadge(S.stateError ? 'unavailable' : S.state ? 'available' : 'unknown', '快照 API · '));
    id.append(identity([['板型 / 主机名', `${text(host.board, 'N/A · 后端未提供板型')} / ${text(host.hostname)}`], ['OS / 发行修订', `${text(host.os_version)} / ${text(host.revision)}`], ['内核 / 架构', `${text(host.kernel)} / ${text(host.architecture)}`], ['运行时间', text(host.uptime, 'N/A · 未提供运行时间')]]));
    if (host.reason) id.append(note(host.reason));
    root.append(id);
    root.append(append(node('div', 'grid four'), metricCard('CPU · 总体使用率', /^(cpu[._]usage|cpu[._]total[._]usage|cpu[._]total|cpu_usage_percent)$/i), metricCard('内存 · 使用量 / 比例', /^(memory[._]used[._]percent|memory[._]usage|memory[._]used|memory_usage_percent)$/i), metricCard('数据盘 · 已用空间', /^(disk[._]usage|disk[._]used[._]percent|data[._]usage|disk_usage_percent)$/i), metricCard('CPU · 温度', TEMPERATURE, { kind: 'cpu' })));
    root.append(append(node('div', 'grid two'), trend('CPU 短期趋势', /^(cpu[._]usage|cpu[._]total[._]usage|cpu[._]total|cpu_usage_percent)$/i), trend('温度短期趋势', TEMPERATURE, { kind: 'cpu' })));
    const components = panel('组件状态', link('进入日志与诊断 →', 'logs'));
    const services = list(S.state?.services);
    if (!services.length) components.append(empty('N/A · 后端未提供组件状态。宿主与应用故障应分别核对。'));
    else components.append(table(['组件', '状态', '版本', '原因 / 最近错误', '检查'], services.map((s) => [text(s.id), statusBadge(serviceStatus(s)), text(s.version), text(s.reason, '未提供异常原因'), button(LOG_SOURCES.some(([id]) => id === s.id) ? '查看日志' : '日志来源未支持', () => openLogs(s.id), 'small-button', !LOG_SOURCES.some(([id]) => id === s.id))]), '状态来自最近一次宿主快照；不是自动维修建议'));
    root.append(components);
    const events = panel('近期事件');
    const auditEvents = list(obj(S.state?.settings).audit).map((a) => ({ time: a.time, target: a.target || 'host', message: `${text(a.operation)} · ${text(a.status)}` }));
    const records = list(S.state?.events || obj(S.state?.settings).events || auditEvents);
    events.append(records.length ? table(['时间', '对象', '事件'], records.slice(0, 20).map((e) => [time(e.time || e.sample_time), text(e.target || e.source), text(e.message || e.reason)])) : empty('后端未提供近期事件；前端不生成虚构的运行记录。'));
    root.append(events);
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
    if (tableTarget && !tableTarget.contains(document.activeElement)) tableTarget.replaceChildren(table(['采样时间', '数值', '状态 / 原因'], points.slice(-120).map((v) => [time(v.t), v.value === null ? 'N/A' : number(v.value), v.value === null ? v.reason : '有效历史样本']), '最近 120 个历史点；图表上限 15 分钟'));
  }

  function configDescriptor(key) {
    return obj(obj(obj(S.state?.settings).fields)[key]);
  }
  function configEditor(keys, title = '固定参数编辑与预览') {
    const p = panel(title); const choices = CONFIG.filter(([key]) => keys.includes(key));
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
      const readonly = !S.demo || d.supported !== true || d.editable !== true || d.readonly === true;
      value.readOnly = readonly; value.disabled = readonly; preview.disabled = readonly || !S.csrf;
      current.textContent = `当前：${d.sensitive ? '[已遮蔽；留空不回传]' : text(d.current ?? d.value)} · 持久配置：${d.sensitive ? '[已遮蔽]' : text(d.persistent)} · 生效：${text(d.effect || d.apply_mode, '以预览结果为准')}`;
      reason.textContent = readonly ? `只读 / 未支持：${text(d.reason, '后端未开放此字段写入')}` : `${choice?.[3] || ''}。${d.supported === true || d.editable === true ? '仍须预览；保存不等于已经生效。' : '后端未声明可写能力，仅允许请求预览；明确支持之前不能保存。'}`;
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
      const writable = S.demo && r.ok === true && r.supported === true && r.readonly === false;
      previewOutput.prepend(note(writable ? `允许保存 · 生效方式：${text(r.effect || r.apply_mode, '后端未声明；需核对实际结果')}。${text(r.reason, '没有提供额外原因')}` : `只读 / 未支持 / 能力未确认：${text(r.reason || result.reason, '后端未明确声明此字段可写，保存已禁用')}`, writable ? '' : 'warning'));
      approved = writable ? params : null; apply.disabled = !approved || !S.csrf;
    });
    async function save() {
      if (!approved || key.value !== approved.key || value.value !== approved.value) return;
      const params = { ...approved };
      const risky = /^(network\.|ssh\.|manager\.listen_)/.test(params.key);
      if (!await confirmAction('保存参数修改', risky ? '此修改可能中断连接。必须核对预览中宿主自动回退、旧/新地址和确认路径；原连接在线不代表新配置可达。没有后端防失联能力时不要执行。' : '只提交此字段。保存不会自动重启服务或宿主，请核对返回中的持久化与生效结论。', params)) return;
      apply.disabled = true;
      const result = await runAt(applyOutput, 'config.apply', params, '保存参数');
      approved = null;
      if (result) {
        const r = obj(result);
        if (r.rollback_deadline || r.rollback_seconds || r.confirmation_required) applyOutput.prepend(note(`宿主回退保护：截止 ${time(r.rollback_deadline)} / ${text(r.rollback_seconds)} 秒。旧连接 ${text(r.old_address)} → 新连接 ${text(r.new_address)}。本合同未提供独立网络确认操作，请按后端返回的正式路径确认；无法确认则等待宿主回退。`, 'warning'));
        else if (risky) applyOutput.prepend(note('未收到宿主回退与新连接确认信息，不宣称网络/SSH已安全生效。请通过救援入口核对。', 'warning'));
      }
    }
    append(form, append(node('div', 'form-grid'), field('固定字段', key), field('新值（仅提交此字段）', value)), current, reason, append(node('div', 'form-actions'), preview, apply), previewOutput, applyOutput);
    p.append(form); sync(); return p;
  }
  function parameterTable(keys) {
    return table(['参数 / 所属对象', '当前值', '持久配置', '范围 / 状态 / 原因', '生效方式'], CONFIG.filter(([key]) => keys.includes(key)).map(([key, label, , range]) => {
      const d = configDescriptor(key);
      const writable = S.demo && d.supported === true && d.editable === true && d.readonly === false;
      return [append(node('div'), node('strong', '', label), node('span', 'muted mono', key)), d.sensitive ? '[已遮蔽]' : text(d.current ?? d.value), d.sensitive ? '[已遮蔽]' : text(d.persistent), append(node('div'), statusBadge(writable ? 'available' : 'readonly'), node('span', 'muted', text(d.reason, writable ? text(d.range, range) : '后端未确认此字段可写'))), text(d.effect || d.apply_mode, 'N/A · 未提供')];
    }));
  }
  function renderSystem(root) {
    const labels = ['系统信息', '基础参数', '网络', '服务与环境', 'OS 更新'];
    root.append(tabs(labels, S.systemTab, (tab) => { S.systemTab = tab; renderPage(); }));
    const host = obj(S.state?.host);
    if (S.systemTab === '系统信息') {
      const p = panel('系统信息');
      p.append(kv([['主机名', host.hostname], ['板型', host.board], ['OS / 版本', host.os_version], ['发行修订', host.revision], ['内核', host.kernel], ['架构', host.architecture], ['运行时间', host.uptime], ['启动槽位', host.slot], ['驱动 / 媒体组件', host.components || obj(S.state?.hardware).versions]]));
      p.append(note('接口返回与组件存在仅是状态证据，不代表 GPU 渲染、NPU 推理、媒体或 OTA 已实测通过。'));
      root.append(p); return;
    }
    if (S.systemTab === 'OS 更新') { root.append(otaPanel()); return; }
    const group = S.systemTab;
    const keys = CONFIG.filter(([, , g]) => g === group).map(([key]) => key);
    const p = panel(group === '网络' ? '实际网络接口' : group === '服务与环境' ? '逐服务参数与环境' : '当前参数');
    if (group === '网络') {
      const interfaces = list(host.network || host.interfaces);
      p.append(interfaces.length ? table(['接口', '状态', '地址', '网关', 'DNS', '来源'], interfaces.map((n) => [n.name || n.id, statusBadge(n.status), text(n.addresses || n.address || n.ipv4), n.gateway, text(n.dns), n.source])) : empty('N/A · 未发现网络接口或后端未提供网络信息。'));
      p.append(note('网络变更须宿主计时回退与新连接验证。本页面不将浏览器倒计时冒充宿主回退，不凭原连接在线确认新配置。', 'warning'));
    } else if (group === '服务与环境') p.append(note('仅固定服务字段；禁止全局环境注入、任意 unit、LD_PRELOAD、PYTHONPATH。敏感值遮蔽，未修改值不回传。'));
    p.append(parameterTable(keys)); root.append(p, configEditor(keys));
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
      if (!await confirmAction('OS 安装 · 二次风险确认', '此操作安装已核验的宿主 stable 镜像，可能中断服务。请先备份；A/B 不保护共享 boot / SPL 与数据。安装不会自动重启，本控制台也不发出重启操作。结果未知时先读取任务与状态，不重复安装。', params)) return;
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
    sync(); return p;
  }

  function sshEditor() {
    const p = panel('SSH · 结构化救援事务');
    let snapshot = obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    let pending = snapshot.pending; let approved = null; let busy = false; let disposed = false;
    let rollbackAttempted = false; let inputRevision = 0;
    // Confirmation codes belong only to this mounted component, never to S.tasks or storage.
    let confirmationCode = ''; let codeTransaction = ''; let codePhase = '';
    const summary = node('div'); const keysView = node('div'); const transactions = node('div');
    const reason = note('', 'warning'); const validation = node('p', 'small muted');
    const previewOutput = node('div'); const execution = node('div'); const codeView = node('div');
    execution.setAttribute('role', 'status'); execution.setAttribute('aria-live', 'polite');
    const form = node('form');
    const enabled = select([['', '未提供配置 · 不可编辑'], ['true', '启用 SSH · 公钥认证'], ['false', '停用 SSH · 独立操作']]);
    const port = input('number'); port.min = '1024'; port.max = '65535'; port.step = '1';
    const addKeys = node('textarea'); addKeys.rows = 4; addKeys.maxLength = 32768;
    addKeys.autocomplete = 'off'; addKeys.spellcheck = false;
    addKeys.placeholder = 'ssh-ed25519 AAAA… public-key-comment（每行一条公钥）';
    const removals = new Map();
    const live = () => !disposed && S.active && S.authenticated && S.page === 'access' && p.isConnected;
    const authorized = () => live() && !!S.csrf;
    const latest = () => obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    const writable = (s) => s.ok === true && s.supported === true && s.readonly === false && s.fixture === S.demo;
    const transactionId = (value) => typeof value === 'string' && value.length > 0 && value.length <= 256;
    const phaseLabel = (phase) => ({ armed: '已保存恢复记录', trial: '等待新 SSH 连接确认', final: '等待收口后的第二次新连接确认', disable: '等待独立 HTTPS 重新认证确认', recovery_required: '需人工恢复', committed: '已提交', rolled_back: '已回退' }[phase] || text(phase, '阶段未提供'));
    function clearCode() { confirmationCode = ''; codeTransaction = ''; codePhase = ''; codeView.replaceChildren(); }
    disposeSSH = () => { disposed = true; approved = null; clearCode(); addKeys.value = ''; };
    function editReason() {
      if (!authorized()) return '会话未授权或组件已离开；修改已禁用。';
      if (busy) return '正在等待同步 SSH 响应；不等待普通 Tasks，不自动重试。';
      if (pending || latest().pending) return '已有 SSH 事务；禁止新预览 / 应用，仍可显式回退。';
      if (S.ssh.needsRefresh) return '事务结果尚需核对。请手动“刷新SSH状态”，不重复应用。';
      if (S.stateError) return '宿主快照不可达；先恢复连接并刷新状态。';
      if (!writable(snapshot) || !writable(latest())) return `只读 / 生产门禁未通过：${text(snapshot.reason, '后端未同时声明 supported:true 与 readonly:false')}。`;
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
      const result = {};
      if (configured.enabled !== true) result.enabled = true;
      if (value !== configured.port) result.port = value;
      const lines = addKeys.value.trim() ? addKeys.value.trim().split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : [];
      const publicKey = /^(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256)[ \t]+[A-Za-z0-9+/]+={0,2}(?:[ \t]+[^\r\n]*)?$/;
      if (lines.some((line) => !publicKey.test(line) || /PRIVATE[ \t]+KEY/i.test(line))) throw new Error('只接受逐行 OpenSSH 公钥，不接收密码、私钥、命令或 authorized_keys 选项；最终格式由宿主核验。');
      if (lines.length) result.add_keys = lines;
      const remove = [...removals].filter(([, entry]) => entry.control.checked && !entry.locked).map(([fingerprint]) => fingerprint).sort();
      if (remove.length) result.remove_keys = remove;
      if (!Object.keys(result).length) throw new Error('尚无修改；请先修改端口或增删公钥。');
      return result;
    }
    function syncButtons() {
      if (!live()) { clearCode(); return; }
      const blocked = editReason(); let valid = false;
      try { changes(); valid = true; validation.textContent = enabled.value === 'false' ? '停用仅提交 enabled:false；端口与密钥不会混入事务。请保留串口救援。' : '仅提交修改字段；公钥解析、来源冲突与救援保护由宿主再次核验。'; }
      catch (error) { validation.textContent = error.message; }
      enabled.disabled = !!blocked;
      port.disabled = addKeys.disabled = !!blocked || enabled.value !== 'true';
      removals.forEach(({ control, locked }) => { control.disabled = !!blocked || enabled.value !== 'true' || locked; });
      preview.disabled = !!blocked || !valid;
      apply.disabled = !!blocked || !approved || !valid;
      refresh.disabled = !authorized() || busy;
      rollback.disabled = !authorized() || busy || rollbackAttempted || !transactionId(pending?.id);
      if (proof) proof.disabled = !authorized() || busy || rollbackAttempted || snapshot.fixture !== true || !confirmationCode || pending?.id !== codeTransaction || pending?.phase !== codePhase;
      reason.textContent = blocked || (S.demo ? '隔离 fixture 可编辑；模拟结果不改变本机或实机 SSH。' : '仅按宿主明确开放的能力编辑；生产写入门禁由后端再次核验。');
    }
    function invalidate() {
      inputRevision++; approved = null;
      previewOutput.replaceChildren(note('输入 / 选择已更改，旧预览失效；必须重新预览。'));
      syncButtons();
    }
    function renderEvidence(resetInputs = false) {
      summary.replaceChildren(statusBadge(snapshot.status), kv([['环境', snapshot.fixture === true ? '隔离 fixture · 非实机' : '生产 / 非 fixture'], ['当前启用', typeof snapshot.enabled === 'boolean' ? snapshot.enabled ? '启用' : '停用' : 'N/A'], ['当前端口', snapshot.port], ['监听端口（快照）', list(snapshot.listening_ports).join(' / ') || '无监听 / 未提供'], ['持久配置启用', typeof snapshot.configured?.enabled === 'boolean' ? snapshot.configured.enabled ? '启用' : '停用' : 'N/A'], ['持久配置端口', snapshot.configured?.port], ['认证方式', '仅公钥认证；不开放密码登录'], ['快照原因', snapshot.reason]]));
      if (S.ssh.needsRefresh) summary.append(note('以上仍是旧快照。事务响应不是运行状态回读，请手动刷新。', 'warning'));
      if (resetInputs) {
        enabled.value = typeof snapshot.configured?.enabled === 'boolean' ? String(snapshot.configured.enabled) : '';
        port.value = text(snapshot.configured?.port, ''); addKeys.value = ''; removals.clear();
        const keys = list(snapshot.public_keys);
        const lockedFingerprints = new Set(keys.filter((key) => key.readonly !== false || key.protected !== false || key.verified !== true).map((key) => key.fingerprint));
        keysView.replaceChildren(keys.length ? table(['选择删除', '算法 / 公钥指纹', '注释', '来源', '验证 / 保护'], keys.map((key) => {
          const fingerprint = key.fingerprint;
          const locked = typeof fingerprint !== 'string' || !fingerprint || lockedFingerprints.has(fingerprint);
          const control = input('checkbox'); control.checked = false; control.disabled = true;
          control.setAttribute('aria-label', `选择删除公钥 ${text(fingerprint)}${locked ? ' · 受保护 / 只读 / 未验证，不可直接删除' : ''}`);
          if (!removals.has(fingerprint)) removals.set(fingerprint, { control, locked });
          else { control.disabled = true; control.setAttribute('aria-label', `重复来源公钥 ${text(fingerprint)}；使用首条指纹选择`); }
          control.addEventListener('change', invalidate);
          return [control, append(node('div'), node('span', '', key.algorithm), node('p', 'mono', fingerprint)), key.comment || '无注释', key.source, `${key.verified === true ? '已验证' : '未验证'} · ${key.protected === true ? '救援钥保护' : key.readonly !== false ? '来源只读' : '宿主复核后可删除'}`];
        }), '按公钥指纹删除；只读 / 受保护 / 未验证条目不可直接勾选') : note('未提供公钥清单；不会擅自删除或导出密钥。'));
        const sources = list(snapshot.sources);
        keysView.append(sources.length ? table(['配置来源', '存在', '可读取', '原因'], sources.map((source) => [source.id, typeof source.present === 'boolean' ? source.present ? '是' : '否' : 'N/A', typeof source.readable === 'boolean' ? source.readable ? '是' : '否' : 'N/A', source.reason])) : note('来源状态未提供；以宿主拒绝冲突与救援保护为准。'));
      }
      transactions.replaceChildren();
      if (pending) transactions.append(note('待确认事务：不是已安全生效。现有网页连接在线不证明新 SSH 可达。', 'warning'), kv([['事务 ID', pending.id], ['阶段（宿主返回）', phaseLabel(pending.phase)], ['宿主剩余秒数（读取时）', Number.isFinite(pending.remaining_seconds) ? `${pending.remaining_seconds} 秒` : 'N/A · 未提供'], ['旧端口 → 新端口（快照）', `${text(pending.old_port)} → ${text(pending.new_port)}`], ['原因', pending.reason]]));
      else transactions.append(note(S.ssh.needsRefresh ? '待确认状态未知；先刷新快照，不推断超时或恢复。' : '此快照没有 pending 事务；不是后续状态保证。'));
      const last = snapshot.last_transaction;
      if (last) transactions.append(node('h3', '', '最近事务 / 恢复证据'), kv([['事务 ID', last.id], ['阶段', phaseLabel(last.phase)], ['已恢复', last.restored === true ? '宿主明确报告已恢复' : last.restored === false ? '宿主未报告恢复成功' : 'N/A · 未提供恢复结论'], ['原因', last.reason]]));
      transactions.append(node('p', 'small muted', '秒数只展示宿主最后返回值，不运行网页倒计时。网页不是守护进程；到期不自动确认、重试或宣称已恢复。请手动刷新SSH状态核对。'));
    }
    // SSH broker calls return synchronously; bypass generic Tasks so one-time codes
    // cannot enter task parameters/results. Never retry a mutation automatically.
    async function request(operation, params) {
      if (!authorized() || !['ssh.snapshot', 'ssh.preview', 'ssh.apply', 'ssh.rollback', 'demo.sshproof'].includes(operation) || (operation === 'demo.sshproof' && !S.demo)) throw new Error('SSH 操作未获授权。');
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
    }
    const refresh = button('刷新SSH状态', async () => {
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
    });
    const preview = node('button', '', '预览 SSH 差异'); preview.type = 'submit';
    const apply = button('应用已预览 SSH 事务', async () => {
      if (editReason() || !approved) return;
      const evidence = approved; const revision = inputRevision;
      if (!await confirmAction('SSH 事务 · 显式风险确认', enabled.value === 'false' ? '停用 SSH 会失去 SSH 救援连接，仅提交 enabled:false。必须保留可用串口救援。生产门禁未通过时宿主拒绝；未知结果不自动重试。' : '端口或密钥变更可能断开救援访问。请核对差异、保留旧救援钥与串口；原网页在线不是新 SSH 连接证明。应用后须核对宿主回退保护，并从真实新 SSH 连接运行固定确认工具。fixture 仅模拟，不代表实机生效。', evidence.diff)) return;
      if (!live() || editReason() || approved !== evidence || inputRevision !== revision) return;
      approved = null; busy = true; S.ssh.needsRefresh = true; clearCode(); syncButtons();
      try {
        const result = await request('ssh.apply', { preview_token: evidence.token, confirm: true });
        if (!live()) return;
        if (result.ok === true && result.readonly !== true && result.disabled !== true && result.fixture === S.demo && result.status === 'awaiting_confirmation' && transactionId(result.transaction?.id)) {
          pending = { ...result.transaction };
          execution.replaceChildren(note(`${S.demo ? '隔离 fixture' : '宿主'}返回等待确认；不宣称 SSH 已安全生效。${text(result.reason, '')}`, 'warning'));
          showCode(result);
          if (!confirmationCode) execution.append(note('未收到有效一次性确认码；只能刷新状态或回退，不自动重新应用。', 'warning'));
        } else execution.replaceChildren(note(`未确认应用生效 / 只读 / 生产禁用：${text(result.reason, '未得到完整待确认事务合同')}。请刷新 SSH 状态。`, 'warning'));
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
    form.addEventListener('input', (event) => { if ([enabled, port, addKeys].includes(event.target)) invalidate(); });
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
    append(form, append(node('div', 'form-grid'), field('SSH 启用 / 停用', enabled), field('SSH 端口（1024–65535）', port), field('添加公钥（仅 public key，每行一条；不接收私钥或密码）', addKeys, 'full')), keysView,
      note('readonly / protected 公钥不能直接勾选删除。救援钥替换必须先添加新公钥并完成新连接确认，再另起事务删除可删除的旧钥；CONFIG 等来源冲突由宿主拒绝，不能用混合增删绕过保护。', 'warning'), validation, reason,
      append(node('div', 'form-actions'), preview, apply), previewOutput);
    append(p, summary, form, node('h3', '', '事务 / 宿主回退状态'), transactions,
      note(S.demo ? '模拟按钮仅调用 fixture 的内部新会话证明，不接收 SSH 密码或真实凭据；每阶段均需手动确认，非实机。' : '生产没有网页“新 SSH 确认”按钮。应从真实新 SSH 连接运行宿主固定确认工具；当前生产门禁未通过，确认路径禁用。不能用原连接或网页会话代替新连接证明。', 'warning'),
      append(node('div', 'actions'), refresh, rollback, proof), execution, codeView);
    renderEvidence(true);
    // Initial controls are disabled until the returned section has been mounted.
    queueMicrotask(() => { if (live()) syncButtons(); });
    return p;
  }

  function renderAccess(root) {
    const host = obj(S.state?.host);
    root.append(sshEditor());
    const tty = panel('TTY 与救援控制台', link('明确授权后进入网页终端 →', 'terminal'));
    const devices = list(host.tty || host.ttys || obj(S.state?.hardware).tty);
    tty.append(devices.length ? table(['设备', '用途', '当前参数', '状态 / 原因'], devices.map((d) => [d.device || d.id || d.name, d.purpose || d.role, text(d.parameters || d.baud), text(d.reason, '只读；本合同未提供 TTY 参数写入')])) : empty('N/A · 后端未提供 TTY 发现结果。'));
    tty.append(note('计划规定主救援串口 ttyS2 / 1500000 与启动控制台首版只读。这是救援约束，不是当前设备采集值；不会自动连接或发送字符。'));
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
    const wrap = table(['指标 / 设备', '值 / 单位', '状态 / 原因', '来源', '采样时间'], [], '同一宿主快照；N/A 不等于 0，频率与吞吐不推算利用率');
    const body = wrap.querySelector('tbody'); body.id = 'metric-table-body';
    renderMetricRows(body); p.append(wrap); root.append(p);
    const info = obj(S.metrics?.info);
    const rows = [];
    [['devfreq', info.devfreq_drivers], ['DRM', info.drm_drivers], ['温区', info.thermal_types]].forEach(([category, entries]) => {
      Object.entries(obj(entries)).slice(0, 256).forEach(([id, driver]) => {
        if (!hardwareMatches({ id: category === '温区' ? `thermal.${id}` : id, device: text(driver, '') })) return;
        rows.push([category, id, text(driver, 'N/A · 未提供类型 / 驱动'), category === '温区' ? '类型来自 thermal/type；不猜测物理节点关联' : '驱动版本 N/A · 采集器尚未提供；节点对应关系未验证']);
      });
    });
    const devices = panel('只读监控节点与驱动身份');
    devices.append(rows.length ? table(['类别', '节点 / sysfs 身份', '驱动名称 / 温区类型', '版本 / 关联状态'], rows) : empty(`N/A · ${metricReason(null) || '未提供节点身份信息'}`));
    devices.append(note('节点身份来自采集快照，有效性见顶部状态；动态发现 card / render 编号，节点存在不代表加速已通过。'));
    root.append(devices);
  }
  function renderHardware(root) {
    const labels = ['全部', 'CPU', 'GPU', 'NPU', 'MPP / VPU', 'RGA', '温控'];
    root.append(tabs(labels, S.hardwareTab, (tab) => { S.hardwareTab = tab; renderPage(); }));
    const readings = node('div'); readings.id = 'hardware-readings'; renderHardwareReadings(readings); root.append(readings);
    const devices = panel('参数设备与组件身份'); const hardware = S.state?.hardware;
    const entries = Array.isArray(hardware) ? hardware : [];
    const visible = entries.filter((d) => hardwareMatches({ id: d.id, device: `${d.kind} ${text(obj(obj(S.metrics?.info).devfreq_drivers)[d.id], '')}` }));
    devices.append(visible.length ? table(['设备身份', '类型', 'governor', '当前频率', '频率范围 / 可用值', '状态 / 原因'], visible.map((d) => [d.id, text(d.kind), text(d.governor), d.kind === 'cpu' ? `${number(d.current_khz, 0)} kHz` : d.kind === 'devfreq' ? `${number(metricReading({ value: d.current_hz, unit: 'Hz' }).value)} MHz` : 'N/A', d.kind === 'cpu' ? `${number(d.min_khz, 0)}–${number(d.max_khz, 0)} kHz · 可用 ${text(d.available_frequencies)} · ${text(d.available_governors)}` : text(d.available_frequencies), `${d.readonly === false ? '运行时能力' : '只读'} · ${text(d.reason)}`])) : empty('N/A · 未提供该类参数设备清单；不代表监控节点不存在。'));
    root.append(devices);
    const tuning = panel('参数与统计开关 · 与监控隔离');
    append(tuning, note('两线风扇没有 RPM 传感器，PWM 不证明转动；NPU 各核心、MPP 各引擎、RGA 各调度器分别展示。GPU 没有整设备 busy 来源时利用率 N/A。'), note('CPU 运行时写入仅在隔离 fixture 中可用；生产后端已在边界禁用 CPU 写入（持久恢复与板端验收未完成），网页不暴露生产 CPU 写入口。GPU / devfreq / 风扇 / MPP interval / Panthor profiling 写入仍只读，不更改热保护。', 'warning'), button('GPU / 风扇 / MPP 写入 · 只读', null, '', true));
    root.append(tuning);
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
    const metrics = S.metrics?.metrics.filter(hardwareMatches) || [];
    const rows = metrics.map((m) => {
      const reason = metricReason(m); const reading = metricReading(m); const row = node('tr');
      [append(node('div'), node('span', '', metricTitle(m)), node('span', 'mono', m.id), node('span', 'muted mono', text(m.device, '设备未提供'))), `${reason ? 'N/A' : number(reading.value)} ${reading.unit}`, reason || '有效采样', text(m.source, 'N/A · 来源未提供'), time(S.metrics.sample_time)].forEach((v) => row.append(append(node('td'), v instanceof Node ? v : node('span', '', v))));
      return row;
    });
    if (!rows.length) { const row = node('tr'); const cell = node('td', '', `N/A · ${metricReason(null)}`); cell.colSpan = 5; row.append(cell); rows.push(row); }
    body.replaceChildren(...rows);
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
    const fixed = target === 'core' ? ['info', 'check', 'start', 'stop', 'restart', 'update', 'options'] : target === 'supervisor' ? ['info', 'restart', 'update'] : [];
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
    root.append(p, detail);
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
    append(ha, append(node('div', 'toolbar'), field('目标', target), field('操作', act), field('Core 版本（可选）', version)), options, reason, submit, output, note('addon options 明确禁用：CLI 5.6.0 缺少此命令，不能绕过 CLI 注入 token / API。受管 addon / plugin 未发现正式身份与能力时仅只读，不凭容器名字推断操作。'), button('addon options · 后端未支持', null, '', true)); sync(); root.append(ha);

    const addons = panel('加载项（Add-ons）· 官方 HA CLI');
    const addonOut = node('div'); const addonTable = node('div'); const addonResult = node('div');
    let addonRows = Array.isArray(S.addons.rows) ? S.addons.rows.slice(0, 128) : [];
    let addonBusy = false;
    const addonSelect = select([]);
    const addonAct = select([['info', '读取信息'], ['status', '读取实际状态'], ['logs', '日志'], ['start', '启动'], ['stop', '停止'], ['restart', '重启'], ['update', '官方渠道更新']]);
    const addonLines = input('number', 100); addonLines.min = '1'; addonLines.max = '500';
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
      const slug = addonSelect.value;
      if (!/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug) || slug === 'self') return null;
      const params = { target: 'addon', action: addonAct.value, slug };
      if (params.action === 'logs') {
        const lines = Number(addonLines.value);
        if (!Number.isInteger(lines) || lines < 1 || lines > 500) return null;
        params.lines = lines;
      }
      return params;
    }
    function syncAddon() {
      const busy = addonBusy || S.addons.busy; const available = addonAvailable(); const current = addonSelect.value;
      addonSelect.replaceChildren(...addonRows.map((r) => { const o = node('option', '', `${r.name} · ${r.slug}`); o.value = r.slug; return o; }));
      if (addonRows.some((r) => r.slug === current)) addonSelect.value = current;
      addonSelect.disabled = busy || !available || !addonRows.length;
      addonAct.disabled = busy || !available || !addonRows.length;
      const logging = addonAct.value === 'logs';
      addonLines.disabled = !logging || busy || !available || !addonRows.length || !S.csrf;
      addonLoad.disabled = busy || !available;
      addonSubmit.disabled = busy || !requestAddonParams();
      addonReason.textContent = !available ? '不可用：Supervisor 未声明可用信息，或会话缺少 CSRF；不绕过 HA CLI 直接操作受管容器。' : !addonRows.length ? '尚无加载项清单，请刷新列表；不凭容器名称推断 addon。' : logging && !requestAddonParams() ? '日志行数必须为 1–500 的整数。' : '仅经官方 HA CLI 执行固定动作；启动 / 停止 / 重启 / 更新会再次确认并回读实际引擎状态。addon 更新只走官方默认渠道，不接受任意版本 pin；options 明确禁用。';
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
        if (addons.isConnected) { drawAddons(); syncAddon(); }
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
          const mutation = ['start', 'stop', 'restart', 'update'].includes(params.action);
          await runAt(addonResult, 'ha.action', params, `加载项操作 · ${params.slug} ${params.action}`, mutation ? `目标加载项 ${params.slug}。启动 / 停止 / 重启 / 官方更新可能中断加载项或 HA；仅走官方 HA CLI，不接受任意版本 pin 或 options 写入。请先备份并等待后台任务实际结果。` : null);
        }
      } finally { addonBusy = false; syncAddon(); }
    }, 'primary');
    addonSelect.addEventListener('change', syncAddon); addonAct.addEventListener('change', syncAddon); addonLines.addEventListener('input', syncAddon);
    append(addons, note('加载项清单与操作仅通过官方 HA CLI；运行中的对应容器可直接进入终端并预选，不读取或修改 addon options，不通过 Docker 启停受管容器。'), append(node('div', 'toolbar'), addonLoad), addonOut, addonTable, append(node('div', 'toolbar'), field('加载项', addonSelect), field('操作', addonAct), field('日志行数（1–500）', addonLines, 'compact')), addonReason, addonSubmit, addonResult);
    drawAddons(); syncAddon(); root.append(addons);
    if (!S.addons.at && addonAvailable()) loadAddons();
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
    const actions = node('div', 'actions'); append(actions, inspect, button('容器日志 · 后端来源未支持', null, '', true), button('选择此终端目标', () => { S.terminal.target = id; location.hash = '#terminal'; }, '', c.status !== 'running' || !['managed', 'independent'].includes(c.category)));
    p.append(note('日志来源只支持固定宿主 / HA 服务；本合同不支持 container:ID。'));
    ['start', 'stop', 'restart'].forEach((act) => {
      const labels = { start: '启动', stop: '停止', restart: '重启' };
      const allowed = kind === 'independent' && isAllowed(c, act) && !!S.csrf;
      const b = button(labels[act], async () => {
        b.disabled = true;
        await runAt(output, 'container.action', { id, action: act }, `容器${labels[act]}`, `目标 ${id}。${labels[act]}可能中断应用；请核对独立身份和持久数据。`);
        b.disabled = !allowed;
      }, act === 'stop' ? 'danger-button' : '', !allowed); actions.append(b);
    });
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
    append(form, append(node('div', 'form-grid'), field('候选 ARM64 固定镜像', image), field('其他配置 · 只读与原因', config)), append(node('div', 'form-actions'), preview, rebuild, rollback), rollbackReason, output, execution);
    p.append(form); syncRollback(); return p;
  }

  function renderDisks(root) {
    const p = panel('磁盘 / 分区 / 挂载');
    const entries = Array.isArray(S.state?.disks) ? S.state.disks : [];
    p.append(entries.length ? table(['设备标识', '挂载点', '容量 / 可用（字节）', 'inode（后端字段 / 数量）', '保护 / 原因'], entries.map((d) => {
      const inodes = Object.entries(d).filter(([key]) => /inode/i.test(key));
      return [d.id, d.mount, `${number(d.total_bytes, 0)} / ${number(d.free_bytes, 0)}`, inodes.length ? inodes.map(([key, value]) => `${key}: ${typeof value === 'number' && Number.isFinite(value) && value >= 0 ? number(value, 0) : 'N/A · 未提供有效数值'}`).join(' · ') : 'N/A · 当前快照未提供 inode 采样', text(d.reason, '文件系统只读；不提供格式化或卷删除')];
    })) : empty('N/A · 未提供挂载数据，不推测容量或健康状态。'));
    root.append(p);
    const occupancy = panel('占用分类 / SMART'); occupancy.append(note('N/A · 后端快照未提供占用分类或 SMART 健康数据；容量与 inode 仅按实际返回字段展示，不推断磁盘健康。')); root.append(occupancy);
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
      output.prepend(note(allowed ? `后端已核验 ${result.ids.length} 个固定对象 · 预计 ${number(result.estimated_bytes, 0)} 字节 · 有效 ${result.ttl} 秒。选择改变必须重新预览。` : `清理禁用：${text(result.reason, '预览未返回有效 token / ids / ttl')}`, allowed ? '' : 'warning'));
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
  }

  function logSources() {
    const declared = list(obj(S.state?.settings).log_sources).map((s) => [String(s.id), text(s.name || s.id)]);
    const unique = new Map([...declared, ...LOG_SOURCES]);
    if (!unique.has(S.logs.source)) unique.set(S.logs.source, S.logs.source);
    return [...unique].slice(0, 128);
  }
  function logSourceAllowed(source) { return LOG_SOURCES.some(([id]) => id === source); }
  function openLogs(source) { S.logs.source = String(source || 'host'); S.logs.paused = false; S.logs.text = ''; S.logs.at = null; location.hash = '#logs'; if (S.page === 'logs') renderPage(); }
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
    if (dockerAvailable() === false && /container:/.test(S.logs.source)) diagnostic.append(note('Docker 不可达，容器日志可能无法读取。请选择宿主 journal / Docker 服务日志。', 'warning'));
    root.append(diagnostic); updateLogDisplay(); if (!S.logs.paused) readLogs();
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
      $('log-meta').textContent = `${S.logs.source} · 只读 / 未支持`; return;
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
    const t = S.terminal; const p = panel('授权终端会话');
    const options = [['host', '宿主 · ROOT']];
    list(S.state?.containers).forEach((c) => { if (c.id) options.push([String(c.id), `${text(c.name || c.id)} · 容器`]); });
    if (t.target && !options.some(([id]) => id === t.target)) options.push([t.target, `${t.target} · 状态未知`]);
    const target = select(options, t.target || 'host'); target.id = 'terminal-target';
    const permission = node('div', 'terminal-permission'); permission.id = 'terminal-permission';
    const password = input('password', '', 1024); password.autocomplete = 'off'; password.id = 'terminal-password'; password.required = !S.demo;
    const check = input('checkbox'); check.id = 'terminal-confirm'; check.required = true;
    const label = node('label', 'check-row'); label.htmlFor = check.id; append(label, check, node('span', '', '我已选择目标，并理解此会话可执行任意目标权限命令；关闭连接不保证收回脱离会话的作业'));
    const form = node('form'); const connect = node('button', 'danger-button', '重新认证并授权连接'); connect.type = 'submit'; connect.id = 'terminal-connect';
    const status = node('p', 'small muted', '未连接 · 未创建 PTY'); status.id = 'terminal-status';
    const viewport = node('div', 'terminal-viewport'); viewport.id = 'terminal-viewport';
    const exitFocus = button('移出终端焦点', () => $('terminal-close').focus()); exitFocus.id = 'terminal-focus-exit';
    const close = button('关闭会话', () => closeTerminal('用户关闭连接；已请求关闭 WebSocket，等待后端 PTY 回收结果。')); close.id = 'terminal-close';
    const retry = button('重试加载终端资源', () => { resetTerminalResources(); renderPage(); }); retry.id = 'terminal-retry'; retry.hidden = !t.unavailable || S.demo;
    const int = button('发送 INT', () => sendTerminal({ type: 'signal', signal: 'INT' })); int.id = 'terminal-int';
    const term = button('发送 TERM', async () => {
      if (await confirmAction('发送 TERM', '终止当前目标 PTY 进程组可能中断前台维护操作；不保证终止脱离会话的作业。', { target: t.target })) sendTerminal({ type: 'signal', signal: 'TERM' });
    }, 'danger-button'); term.id = 'terminal-term';
    const updateTarget = () => {
      t.target = target.value;
      permission.textContent = target.value === 'host' ? 'ROOT / 宿主 · 任意 root 命令不受普通参数白名单保护。仅 HTTPS / WSS，单独重新认证；默认不录入终端输出。' : `容器 / ${target.value} · 权限由容器配置决定；无 shell、停止或引擎失效时不能连接。不自动启动 / 安装。`;
      password.value = ''; check.checked = false;
      const c = list(S.state?.containers).find((v) => String(v.id) === target.value);
      const blocked = target.value !== 'host' && (dockerAvailable() !== true || c?.status !== 'running' || !['managed', 'independent'].includes(c?.category));
      const available = typeof window.Terminal === 'function' && typeof window.FitAddon?.FitAddon === 'function';
      connect.disabled = blocked || !available || !!t.unavailable || !S.csrf || t.connecting || !!t.ws;
      if ($('terminal-retry')) $('terminal-retry').hidden = !t.unavailable || S.demo;
      if (!available || t.unavailable) {
        const reason = t.unavailable || '正在核验本地 xterm / addon-fit 资源；完成前终端不可用，不创建 PTY。';
        viewport.replaceChildren(empty(reason)); status.textContent = reason;
      } else if (blocked) status.textContent = `目标不可用：${text(c?.reason, dockerAvailable() === false ? 'Docker 不可达' : '容器未运行或没有 shell')}。`;
      else status.textContent = '未连接 · 需要你主动授权，不自动创建会话';
    };
    target.addEventListener('change', updateTarget);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (!check.checked || connect.disabled || t.connecting || t.ws) return;
      if (location.protocol !== 'https:' && !S.demo) { status.textContent = '真实终端仅允许 HTTPS / WSS；请检查管理器 TLS。'; password.value = ''; return; }
      t.connecting = true; connect.disabled = true; target.disabled = true;
      const generation = ++t.generation; const selectedTarget = target.value;
      status.textContent = '正在请求一次性授权；尚未创建终端。';
      const credential = password.value; password.value = '';
      try {
        const grant = await api('/api/terminal/grant', 'POST', { password: credential, confirm: true, target: selectedTarget });
        if (generation !== t.generation || S.page !== 'terminal' || !S.authenticated) return;
        if (typeof grant.ticket !== 'string' || !grant.ticket || grant.ticket.length > 8192) throw new Error('后端没有返回有效的一次性终端 ticket。');
        startTerminal(grant.ticket, selectedTarget, generation);
      } catch (error) { if (generation === t.generation) { status.textContent = `授权 / 连接失败：${error.message}`; t.connecting = false; target.disabled = false; connect.disabled = !S.csrf; } }
      finally { password.value = ''; check.checked = false; }
    });
    append(form, append(node('div', 'form-grid'), field('明确选择目标', target), S.demo ? note('隔离演示无需输入凭据；PTY 是否可用由演示后端明确返回。') : field('重新输入管理员密码（不自动填写）', password)), label, connect);
    append(p, permission, form, status, append(node('div', 'toolbar'), exitFocus, close, retry, int, term), viewport, note('终端不自动录制输入输出。Shift+Tab 可离开终端输入，或使用上方“移出终端焦点”；无全局快捷键抢占 PTY 按键。离开此页会关闭当前连接，不自动重放命令。'));
    root.append(p); updateTarget(); updateTerminalControls();
    loadTerminalResources().then(() => { if (S.page === 'terminal' && target.isConnected && !t.ws && !t.connecting) { updateTarget(); updateTerminalControls(); } });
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
      const url = new URL('/api/terminal', location.href); url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      // Ticket is sent once in the first frame. Never put it in URL, DOM, storage or task records.
      const ws = new WebSocket(url.href); t.ws = ws; t.target = target;
      ws.addEventListener('open', () => {
        if (generation !== t.generation || !S.authenticated) { ws.close(); return; }
        ws.send(JSON.stringify({ ticket })); ticket = '';
        $('terminal-status').textContent = 'WebSocket 已连接，等待后端 ready；尚未声明 PTY 可用。';
      });
      ws.addEventListener('message', (event) => {
        if (generation !== t.generation) return;
        if (typeof event.data !== 'string' || event.data.length > MAX_TEXT) { closeTerminal('终端帧无效或超过 256 KiB，连接已关闭。'); return; }
        let message;
        try { message = JSON.parse(event.data); } catch { closeTerminal('终端协议无法解析，连接已关闭。'); return; }
        if (message.type === 'ready') {
          t.ready = true; t.connecting = false;
          $('terminal-status').textContent = `真实 PTY 就绪 · ${target === 'host' ? 'ROOT / 宿主' : `容器 / ${target}`}`;
          $('session-terminal').hidden = false; $('session-terminal').textContent = `终端已授权 · ${target === 'host' ? 'ROOT / 宿主' : target} · 任意目标权限命令；离页关闭，不自动重连。`;
          fitTerminal(); updateTerminalControls(); t.term.focus(); announce('终端已就绪；请核对目标权限。');
        } else if (message.type === 'output' && typeof message.data === 'string') {
          if (message.data.length > MAX_TEXT || t.outputPending + message.data.length > 1048576) { closeTerminal('终端输出背压超过 1 MiB，已关闭连接防止积压。'); return; }
          const size = message.data.length; t.outputPending += size;
          t.term.write(message.data, () => { if (generation === t.generation) t.outputPending = Math.max(0, t.outputPending - size); });
        } else if (message.type === 'closed') {
          closeTerminal(`后端结束会话：${text(message.reason, '未提供 PTY 回收原因；请核对审计')}`, true);
        } else { closeTerminal('收到未支持的终端帧，已关闭连接。'); }
      });
      ws.addEventListener('error', () => { if (generation === t.generation && $('terminal-status')) $('terminal-status').textContent = '终端连接错误；不会自动重连。请核对后端会话。'; });
      ws.addEventListener('close', (event) => {
        if (generation === t.generation) closeTerminal(`连接结束（${event.code}）。${event.reason ? text(event.reason) : '未收到后端 PTY 回收确认；不会自动重连。'}`);
      });
      t.disposables.push(t.term.onData((data) => {
        if (data.length > 16384) { announce('单次终端输入超过 16 KiB，已拒绝。'); return; }
        sendTerminal({ type: 'input', data });
      }));
      t.observer = new ResizeObserver(fitTerminal); t.observer.observe($('terminal-viewport'));
      updateTerminalControls();
    } catch (error) { closeTerminal(`终端初始化失败：${error.message}`); }
  }
  function sendTerminal(frame) {
    const t = S.terminal;
    if (!t.ready || t.ws?.readyState !== WebSocket.OPEN) return false;
    if (t.ws.bufferedAmount > MAX_TEXT) { closeTerminal('终端发送缓冲超过 256 KiB，已关闭；不重放积压输入。'); return false; }
    t.ws.send(JSON.stringify(frame)); return true;
  }
  function fitTerminal() {
    const t = S.terminal;
    if (!t.term || !t.fit || !$('terminal-viewport')) return;
    try { t.fit.fit(); if (t.ready) sendTerminal({ type: 'resize', cols: Math.min(400, Math.max(2, t.term.cols)), rows: Math.min(200, Math.max(1, t.term.rows)) }); }
    catch { if ($('terminal-status')) $('terminal-status').textContent = '终端尺寸适配失败；请关闭后手动重新授权，不自动新建。'; }
  }
  function closeTerminal(reason, backendClosed = false) {
    const t = S.terminal; t.generation++; t.ready = false; t.connecting = false;
    t.observer?.disconnect(); t.observer = null;
    t.disposables.forEach((d) => d.dispose()); t.disposables = [];
    const ws = t.ws; t.ws = null;
    if (ws && ws.readyState < WebSocket.CLOSING) ws.close(1000, 'client closed');
    t.term?.dispose(); t.term = null; t.fit = null; t.outputPending = 0;
    $('session-terminal').hidden = true; $('session-terminal').textContent = '';
    if ($('terminal-status')) $('terminal-status').textContent = reason || '会话已结束；未自动重连。';
    if ($('terminal-viewport')) $('terminal-viewport').replaceChildren(empty(backendClosed ? reason : '未连接 · 终端输出未留存；PTY 回收需后端确认。'));
    if ($('terminal-password')) $('terminal-password').value = '';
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
      const blocked = target !== 'host' && (dockerAvailable() !== true || c?.status !== 'running' || !['managed', 'independent'].includes(c?.category));
      const available = typeof window.Terminal === 'function' && typeof window.FitAddon?.FitAddon === 'function';
      $('terminal-connect').disabled = blocked || !available || !!t.ws || t.connecting || !!t.unavailable || !S.csrf;
    }
  }

  function renderSettings(root) {
    const settings = obj(S.state?.settings); const p = panel('管理器与会话');
    p.append(kv([['管理器版本', settings.version || settings.manager_version], ['登录身份', settings.username || settings.account || (S.demo ? '隔离演示账号' : '独立管理员 · 未提供名称')], ['会话期限', settings.session_expires || settings.session_timeout], ['监听', settings.listen || settings.listen_address], ['TLS 证书指纹', obj(settings.tls).fingerprint], ['证书有效期', obj(settings.tls).expires_at], ['日志保留', settings.log_retention_days]]));
    p.append(note('仅显示证书元信息。单管理员账号初始化与密码变更不在本网页 API 合同中，使用宿主本地 root 工具 haos-rock5b-manager init / passwd；不导出凭据、私钥或 HA token。'));
    root.append(p, configEditor(CONFIG.filter(([, , g]) => g === '管理器').map(([key]) => key), '管理器固定设置'));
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
  window.addEventListener('pagehide', () => { disposeSSH?.(); disposeSSH = null; S.active = false; closeTerminal('页面已关闭。'); });
  window.addEventListener('pageshow', () => { if (!S.active) { S.active = true; bootstrap(); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && S.authenticated) { fetchMetrics(); fetchState(false); } });
  setInterval(() => {
    if (!S.active || !S.authenticated) return;
    updateGlobal(); if (!fresh()) updateMetricNodes();
    if (!document.hidden) { fetchMetrics(); if (S.page === 'logs') readLogs(); }
  }, 2000);
  setInterval(() => { if (S.active && S.authenticated && !document.hidden) fetchState(false); }, 10000);
  bootstrap();
})();
