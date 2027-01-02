'use strict';

(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_TEXT = 262144;
  const MAX_LOG_LINES = 500;
  const METRIC_TTL = 6000;
  const TEMPERATURE = /^(?:thermal[._]|(?:cpu|gpu|npu)[._].*(?:temperature|temp))/i;
  const PAGES = {
    overview: ['概览', '宿主、Home Assistant 与各组件的当前状态。'],
    system: ['系统配置', '主机名、时区、网络与固定参数。'],
    access: ['SSH 与 TTY', 'SSH 启用/停用、公钥管理与新连接确认，以及只读救援串口清单。'],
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
    'mirrors.status', 'mirrors.preview', 'mirrors.apply', 'pip.status', 'pip.preview', 'pip.apply', 'pip.rollback', 'auth.list', 'auth.reset', 'core.safe_restart',
    'metrics.token',
    'store.list', 'store.add', 'store.remove', 'recorder.status', 'recorder.preview', 'recorder.apply',
    'time.sync', 'netcheck.run', 'supervisor.recover', 'ssh.purge_keys',
    'disk.scan', 'supervisor.channels', 'health.history', 'repair.history', 'jobs.status',
    'disk.prune', 'recorder.maintain', 'core.upgrade', 'supervisor.channel'
  ]);
  const ASYNC_OPERATIONS = new Set(['config.apply', 'ha.action', 'container.adopt', 'container.action', 'container.rebuild', 'container.rollback', 'disk.clean', 'ota.check', 'ota.install', 'ota.url_install', 'backups.create', 'backups.restore', 'backups.remove', 'service.action', 'host.power', 'network.apply', 'official.versions', 'repair.status', 'repair.check', 'repair.apply', 'images.clean', 'journal.clean', 'mirrors.apply', 'pip.apply', 'pip.rollback', 'auth.reset', 'core.safe_restart', 'store.add', 'store.remove', 'recorder.apply', 'time.sync', 'supervisor.recover', 'ssh.purge_keys', 'disk.prune', 'recorder.maintain', 'core.upgrade', 'supervisor.channel']);
  const CORE_VERSION = /^[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})(?:b[0-9]{1,3})?$/;
  const UPGRADE_VERSION = /^[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})$/;
  const OTA_VERSION = /^(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.[1-9][0-9]{0,5}$/;
  const LOG_SOURCES = [['host', '宿主日志'], ['kernel', '内核'], ['core', 'Home Assistant Core'], ['supervisor', 'Supervisor'], ['docker', 'Docker 服务'], ['ssh', 'SSH'], ['journal', '系统 Journal'], ['manager', '管理器']];
  const OP_LABELS = {
    'logs.read': '读取日志', 'config.preview': '检查参数变更', 'config.apply': '保存参数', 'ha.action': 'Home Assistant 操作',
    'container.inspect': '读取容器详情', 'container.images': '读取镜像版本', 'container.adopt': '接管独立容器', 'container.action': '容器操作',
    'container.preview': '检查容器变更', 'container.rebuild': '重建容器', 'container.rollback': '回退容器配置',
    'disk.preview': '检查空间清理', 'disk.clean': '清理容器', 'disk.scan': '扫描可回收空间', 'disk.prune': '清理可回收空间',
    'tasks.read': '读取任务结果', 'demo.scenario': '切换演示场景', 'ota.status': '读取 OTA 状态', 'ota.check': '检查更新',
    'ota.install': '安装候选版本', 'ota.url_install': '从网址安装系统', 'backups.list': '读取备份列表', 'backups.create': '创建备份',
    'backups.restore': '恢复备份', 'backups.remove': '删除备份', 'service.action': '服务操作', 'host.power': '宿主电源操作',
    'slots.status': '读取启动槽位', 'slots.switch': '切换启动槽位', 'diagnostics.read': '读取诊断', 'network.status': '读取网络配置',
    'network.preview': '检查网络变更', 'network.apply': '应用网络变更', 'network.confirm': '确认新连接可达',
    'official.versions': '读取官方版本', 'repair.status': '读取官方修复建议', 'repair.check': 'Supervisor 健康检查', 'repair.apply': '应用官方修复建议',
    'images.list': '读取镜像清单', 'images.preview': '检查镜像清理', 'images.clean': '清理镜像', 'journal.status': '读取系统日志用量',
    'journal.preview': '检查系统日志清理', 'journal.clean': '清理系统日志', 'mirrors.status': '读取镜像源状态', 'mirrors.preview': '检查换源变更',
    'mirrors.apply': '应用镜像源', 'pip.status': '读取 Core pip 源状态', 'pip.preview': '检查 Core pip 源变更',
    'pip.apply': '应用 Core pip 源', 'pip.rollback': '回滚 Core pip 源', 'auth.list': '读取 Home Assistant 用户', 'auth.reset': '重置 Home Assistant 密码', 'core.safe_restart': 'Core 安全模式重启',
    'store.list': '读取加载项仓库', 'store.add': '添加加载项仓库', 'store.remove': '删除加载项仓库', 'recorder.status': '读取历史数据保留天数',
    'recorder.preview': '检查历史数据保留天数变更', 'recorder.apply': '修改历史数据保留天数', 'time.sync': '同步时间', 'netcheck.run': '运行网络检查',
    'supervisor.recover': 'Supervisor 启动修复', 'ssh.purge_keys': '清空全部 SSH 公钥', 'supervisor.channels': '读取更新通道',
    'ssh.snapshot': '读取 SSH 状态', 'ssh.preview': '检查 SSH 变更', 'ssh.apply': '应用 SSH 变更', 'ssh.rollback': '撤销未完成的 SSH 变更',
    'ssh.confirm_disable': '确认停用 SSH', 'manager.credentials': '修改登录账号或密码', 'manager.listener': '修改监听端口', 'snapshot': '读取宿主快照',
    'health.history': '读取健康历史', 'repair.history': '读取修复历史', 'jobs.status': '读取后台任务', 'recorder.maintain': '整理历史数据库',
    'core.upgrade': '升级 Core 到指定版本', 'supervisor.channel': '切换 Supervisor 更新通道',
    'demo.sshproof': '模拟新连接确认', 'metrics.token': '管理只读监控令牌'
  };
  const opLabel = (operation) => OP_LABELS[operation] || text(operation, '未提供操作');
  const validToken = (value) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value);
  const S = {
    authenticated: false, demo: false, csrf: '', page: 'overview', state: null, sessionGeneration: 0, cspBlocked: null,
    metrics: null, stateError: '', metricError: '', stateAt: null,
    stateBusy: false, metricsBusy: false, bootstrapBusy: false,
    tasks: [], taskSeq: 0, taskReads: 0, renderSeq: 0, active: true, rollbackTokens: new Map(), rebuildTargets: new Map(),
    systemTab: '系统信息', hardwareTab: '全部', hardwareMetrics: null, trendSelection: {}, taskLimit: 20, selectedContainer: '',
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
    logs: { source: 'host', sources: null, lines: 200, filter: '', paused: false, follow: true, busy: false, text: '', at: null, truncated: false },
    addons: { rows: [], at: null, busy: false },
    backups: { rows: [], at: null, busy: false },
    files: { roots: [], rootsLoaded: false, root: 'data', path: '', entries: [], total: 0, nextCursor: null, showHidden: false, busy: false, error: '', editor: null, renaming: null, upload: null, message: '', messageKind: '' },
    terminal: { target: '', unavailable: '' }
  };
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
  let openPickerKey = '';
  function multiSelect(options, selected, onChange, { label = '选择', allLabel = '全部', className = '', exclusive = '', key = '' } = {}) {
    const pickerKey = key || className || label;
    const chosen = new Set(selected);
    const summary = node('span', 'ms-summary');
    const details = node('details', `multi-select ${className}`.trim());
    details.dataset.pickerKey = pickerKey;
    if (openPickerKey === pickerKey) details.open = true;
    const list = node('div', 'ms-list');
    const syncSummary = () => {
      const names = options.filter(([id]) => chosen.has(id)).map(([, name]) => name);
      summary.textContent = !chosen.size || chosen.size === options.length ? allLabel
        : names.slice(0, 2).join('、') + (names.length > 2 ? ` 等 ${names.length} 项` : '');
    };
    options.forEach(([id, name, disabled = false]) => {
      const check = input('checkbox'); check.disabled = disabled;
      check.checked = chosen.has(id);
      check.setAttribute('aria-label', name);
      check.addEventListener('change', () => {
        if (details.open) openPickerKey = pickerKey;
        if (check.checked) {
          if (exclusive && id === exclusive) chosen.clear();
          else if (exclusive) chosen.delete(exclusive);
          chosen.add(id);
        } else {
          chosen.delete(id);
          if (!chosen.size && !disabled) { chosen.add(id); check.checked = true; }
        }
        syncSummary();
        onChange(options.filter(([id]) => chosen.has(id)).map(([id]) => id));
      });
      const row = node('label', 'check-field'); row.append(check, node('span', '', name));
      list.append(row);
    });
    syncSummary();
    const toggle = node('summary', '', `${label}：`); toggle.append(summary);
    toggle.addEventListener('click', () => {
      if (details.open) { if (openPickerKey === pickerKey) openPickerKey = ''; return; }
      openPickerKey = pickerKey;
      document.querySelectorAll('.multi-select[open]').forEach((other) => { if (other !== details) other.open = false; });
    });
    details.append(toggle, list);
    return details;
  }
  document.addEventListener('click', (event) => {
    const inside = event.target?.closest?.('.multi-select');
    document.querySelectorAll('.multi-select[open]').forEach((details) => {
      if (details === inside) return;
      details.open = false;
      if (openPickerKey === details.dataset.pickerKey) openPickerKey = '';
    });
    if (!inside) openPickerKey = '';
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const open = [...document.querySelectorAll('.multi-select[open]')];
    if (!open.length) return;
    open.forEach((details) => { details.open = false; });
    openPickerKey = '';
    open[0].querySelector('summary')?.focus();
  });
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
  async function runAt(destination, operation, params, title) {
    destination.replaceChildren(note('请求已提交，等待服务端结果；不会自动重试。'));
    try {
      const result = await action(operation, params, title);
      destination.replaceChildren(resultBlock(result));
      if (outcome(result) === 'completed') fetchState(false);
      return result;
    } catch (error) { destination.replaceChildren(note(error.message, 'danger')); return null; }
  }
  function confirmAction() { return Promise.resolve(true); }
  function renderTasks(force = false) {
    $('task-count').textContent = String(S.tasks.length);
    const active = document.activeElement;
    const focusWrap = !force && $('tasks-list').contains(active) ? active.closest('[data-task-seq]') : null;
    const focusKey = focusWrap ? `${focusWrap.dataset.taskSeq}:${active.dataset.taskFocus || ''}` : '';
    const visible = S.tasks.slice(0, S.taskLimit);
    const rows = visible.map((t) => {
      const item = node('article', 'task-item');
      item.dataset.taskSeq = String(t.id);
      append(item, append(node('div', 'task-title'), node('strong', '', t.title), statusBadge(t.status)), node('p', 'small muted', `${time(t.at)} · ${opLabel(t.operation)}`), link('返回对应工作区', t.page));
      const details = node('details');
      append(details, node('summary', '', '参数与实际返回'), node('pre', 'result-code', `${t.params}\n\n${t.result ? safeJSON(t.result) : '等待响应；尚未确认执行完成'}`));
      item.append(details);
      if (t.serverId) {
        const readButton = button('读取任务结果', () => readTask(t, true), 'small-button', t.reading || !S.csrf || S.taskReads >= 2);
        readButton.dataset.taskFocus = 'read';
        item.append(node('p', 'small mono muted', `宿主任务 ID：${t.serverId}`), readButton);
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
    if (S.taskReads >= 2 && S.tasks.some((t) => t.serverId)) rows.push(note('同时最多读取 2 个宿主任务结果，请等待当前读取完成后再点「读取任务结果」。'));
    $('tasks-list').replaceChildren(...(rows.length ? rows : [empty('尚无任务。保留执行中的任务及最近响应，不是完整宿主审计。')]));
    if (focusKey) {
      const [seq, kind] = focusKey.split(':');
      const target = kind ? $('tasks-list').querySelector(`[data-task-seq="${seq}"] [data-task-focus="${kind}"]`) : $('tasks-list').querySelector(`[data-task-seq="${seq}"] summary`);
      target?.focus?.({ preventScroll: true });
    }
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
    S.authenticated = false; S.csrf = ''; destroyTerminalUI();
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
    S.tasks = []; S.taskSeq = 0; S.taskReads = 0; S.taskLimit = 20;
    S.state = null; S.stateAt = null; S.stateError = ''; S.stateBusy = false;
    S.metrics = null; S.metricError = ''; S.metricsBusy = false;
    S.selectedContainer = '';
    S.logs = { source: 'host', lines: 200, filter: '', paused: false, follow: true, busy: false, text: '', at: null, truncated: false };
    S.addons = { rows: [], at: null, busy: false };
    S.backups = { rows: [], at: null, busy: false };
    S.files = { roots: [], rootsLoaded: false, root: 'data', path: '', entries: [], total: 0, nextCursor: null, showHidden: false, busy: false, error: '', editor: null, renaming: null, upload: null, message: '', messageKind: '' };
    resetTerminalResources();
    $('page-content')?.replaceChildren(); $('tasks-list')?.replaceChildren();
    if ($('task-count')) $('task-count').textContent = '0';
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
    document.querySelectorAll('[data-multi-trend]').forEach(updateMultiTrend);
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
    if (S.page === 'terminal' && page !== 'terminal') destroyTerminalUI();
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
    if (info.vfat) params.confirm = true;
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
  async function filesMutate(name, params, title) {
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
  function filesVfatConfirm(info, params) {
    if (info.vfat) params.confirm = true;
    return Promise.resolve(true);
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
          actions.push(button('删除', () => filesMutate('delete', { root: f.root, path, confirm: true }, `删除 ${e.name}`), 'small-button'));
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
          await filesVfatConfirm(info, params);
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
        await filesVfatConfirm(info, params);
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
        if (ed.dirty && !window.confirm('放弃未保存修改？')) return;
        f.editor = null; renderPage();
      }, 'small-button'));
      if (ed.readOnlyView) {
        editorPanel.append(note(ed.reason, 'warning'));
        editorPanel.append(button('下载该文件', () => filesDownload(ed.root, ed.path)));
      } else {
        const meta = kv([['大小', bytesLabel(ed.size)], ['换行', text(ed.newline, 'N/A')], ['SHA-256', ed.sha256 ? `${ed.sha256.slice(0, 16)}…` : '新文件'], ['状态', ed.dirty ? '未保存' : '已同步']]);
        const statusValue = meta.lastElementChild;
        editorPanel.append(meta);
        if (!ed.editable) {
          editorPanel.append(note('该文件不可编辑（只读 root 或硬链接）；可下载查看。', 'warning'));
          editorPanel.append(button('下载该文件', () => filesDownload(ed.root, ed.path)));
        }
        const area = node('textarea', 'file-editor'); area.value = ed.content; area.spellcheck = false;
        area.readOnly = !ed.editable;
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
      p.append(note(`Supervisor 当前为 ${supervisorStatus}。`, 'warning'));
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
      const apply = (id, title) => runAt(output, 'repair.apply', { suggestion_id: id, confirm: true }, `应用官方修复建议 · ${title || id}`);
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
        await runAt(output, 'ha.action', { target: 'supervisor', action: 'restart' }, '修复 Supervisor');
      }, 'primary', !canSupervisorRestart),
      button('修复 Supervisor 仓库 / 容器', async () => {
        await runAt(output, 'ha.action', { target: 'supervisor', action: 'repair' }, '修复 Supervisor 仓库 / 容器');
      }, '', !canSupervisorRepair),
      button('检查 Core 配置', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'check' }, '检查 Core 配置');
      }, '', !canCoreCheck),
      button('启动 Core', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'start' }, '启动 Home Assistant Core');
      }, '', !canCoreStart),
      button('重启 Core', async () => {
        await runAt(output, 'ha.action', { target: 'core', action: 'restart' }, '重启 Home Assistant Core');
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
        await runAt(output, 'core.safe_restart', { confirm: true }, 'Core 安全模式重启');
      }, '', !canCoreRestart),
      button('修复 Supervisor 启动', async () => {
        await runAt(output, 'supervisor.recover', { confirm: true }, 'Supervisor 启动修复');
      }, '', !allowed)
    );
    p.append(actions, advanced, output, suggestions, note(''));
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
      output.append(note('切换会立即重启，请先确认目标槽已 mark-good。', 'warning'));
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
      await runAt(output, 'slots.switch', { slot, confirm: true }, `切换到 ${slot} 槽并重启`);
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
      busy = true; sync();
      try { await runAt(output, 'host.power', { action, confirm: true }, label); }
      finally { busy = false; sync(); }
    };
    const reboot = button('重启宿主', () => act('reboot'), 'danger-button', !S.csrf || !S.authenticated);
    const shutdown = button('关闭宿主', () => act('shutdown'), 'danger-button', !S.csrf || !S.authenticated);
    const sync = () => { reboot.disabled = shutdown.disabled = busy || !S.csrf || !S.authenticated; };
    append(p, note('操作会中断管理页面。', 'warning'), append(node('div', 'actions'), reboot, shutdown), output);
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
    root.append(multiTrend('指标趋势 · 近 15 分钟', {
      stateKey: 'overview', options: trendMetrics,
      defaultSelected: ['cpu.total', ...trendMetrics().filter((m) => TEMPERATURE.test(m.id)).slice(0, 1).map((m) => m.id)]
    }));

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
    const auditPanel = audit.length ? append(panel('操作审计'), table(['时间', '对象 / 动作', '结果'], audit.slice(0, 10).map((a) => [time(a.time), `${text(a.target || '宿主')} / ${opLabel(a.operation)}`, statusBadge(a.status)]))) : null;
    append(details, node('summary', '', '技术细节'), append(node('div', 'fold-body'), identityPanel, storage, auditPanel));
    root.append(details);
  }
  function pointsForMetric(metric) {
    const history = Array.isArray(S.metrics?.history) ? S.metrics.history : [];
    const points = [];
    const id = String(metric?.id || '');
    const rawUnit = text(metric?.unit, '');
    const unit = rawUnit ? metricReading({ unit: rawUnit, value: 0 }).unit : '';
    const add = (v, stamp) => {
      const t = timestamp(stamp);
      const valid = ['ok', 'valid', 'available'].includes(String(v.status || '').toLowerCase()) && typeof v.value === 'number' && Number.isFinite(v.value);
      const matches = valid && v.unit === rawUnit;
      if (t !== null && t >= Date.now() - 900000 && t <= Date.now() + 5000) points.push({ t, value: matches ? metricReading(v).value : null, unit, reason: text(v.reason, matches ? '' : '采样无效或单位变化') });
    };
    history.forEach((sample) => {
      if (Array.isArray(sample.metrics)) {
        const m = sample.metrics.find((v) => v.id === id);
        if (m) add(m, sample.sample_time);
        else add({ status: 'missing', value: null, reason: '该采样缺少设备指标' }, sample.sample_time);
      } else if (sample.id === id && String(sample.device || '') === String(metric.device || '')) {
        if (Array.isArray(sample.points)) sample.points.slice(-900).forEach((p) => add(p, p.sample_time));
        else add(sample, sample.sample_time);
      }
    });
    return points.sort((a, b) => a.t - b.t).slice(-900);
  }
  function trendMetrics() {
    const history = Array.isArray(S.metrics?.history) ? S.metrics.history : [];
    const current = new Map((S.metrics?.metrics || []).map((m) => [String(m.id), m]));
    const samples = new Map();
    history.forEach((sample) => (Array.isArray(sample.metrics) ? sample.metrics : []).forEach((m) => {
      if (!samples.has(String(m.id))) samples.set(String(m.id), m);
    }));
    return [...samples].map(([id, sample]) => current.get(id) || { id, unit: text(sample.unit, '') });
  }
  function trendMetricLabel(m) {
    const npu = /^npu\.core([0-9]+)$/.exec(m.id);
    if (npu) return `NPU Core ${npu[1]} 负载`;
    const cpu = /^cpu\.([0-9]+)$/.exec(m.id);
    if (cpu) return `CPU${cpu[1]} 使用率`;
    if (m.id === 'cpu.total') return 'CPU 总使用率';
    if (m.id === 'memory.used_percent') return '内存使用率';
    return metricTitle(m);
  }
  function chosenTrendIds(p) {
    const all = p.trendOptions();
    if (!all.length) return [];
    const saved = Array.isArray(S.trendSelection[p.trendStateKey]) ? S.trendSelection[p.trendStateKey].filter((id) => all.some((m) => m.id === id)) : [];
    if (saved.length) return saved;
    const defaults = all.filter((m) => p.trendDefault.includes(m.id)).map((m) => m.id);
    return (defaults.length ? defaults : all.slice(0, 1).map((m) => m.id)).slice(0, 4);
  }
  function multiTrend(title, { stateKey, options, defaultSelected = [], label = '显示指标' }) {
    const pause = button('暂停趋势', () => {
      p.dataset.paused = p.dataset.paused === 'true' ? 'false' : 'true';
      const paused = p.dataset.paused === 'true';
      pause.textContent = paused ? '恢复趋势' : '暂停趋势';
      pause.setAttribute('aria-pressed', p.dataset.paused);
      p.querySelectorAll('.legend-item').forEach((item) => {
        item.disabled = paused;
        item.title = paused ? '趋势已暂停，恢复后可切换' : '点击切换该指标';
      });
      if (paused) {
        const caption = p.querySelector('.chart-caption');
        if (caption && !caption.textContent.includes('已暂停')) caption.textContent += ' · 已暂停';
      } else updateMultiTrend(p);
    }, 'small-button');
    pause.setAttribute('aria-pressed', 'false');
    const p = panel(title, pause);
    p.dataset.multiTrend = stateKey;
    p.trendOptions = options; p.trendDefault = defaultSelected; p.trendStateKey = stateKey;
    const picker = node('div', 'toolbar'); const legend = node('div', 'chart-legend');
    p.renderPicker = () => {
      picker.replaceChildren(multiSelect(p.trendOptions().map((m) => [m.id, trendMetricLabel(m)]), chosenTrendIds(p), (ids) => {
        S.trendSelection[stateKey] = ids; updateMultiTrend(p);
      }, { label, allLabel: '全部指标', key: `trend:${stateKey}` }));
    };
    append(p, picker, legend, node('div', 'trend-graphic'), node('p', 'chart-caption', '仅显示后端最近 15 分钟历史；无效与间断不插值。'));
    const details = node('details'); append(details, node('summary', '', '数值表与采样原因'), node('div', 'trend-table'));
    p.append(details);
    p.renderPicker();
    updateMultiTrend(p);
    return p;
  }
  function updateMultiTrend(p, rerenderPicker = false) {
    if (p.dataset.paused === 'true') return;
    if (rerenderPicker) p.renderPicker();
    const all = p.trendOptions();
    const series = chosenTrendIds(p).map((id) => all.find((m) => m.id === id)).filter(Boolean);
    const legend = p.querySelector('.chart-legend');
    if (legend) {
      const legendSig = JSON.stringify(series.map((m) => m.id));
      if (legend.dataset.sig !== legendSig) {
        legend.dataset.sig = legendSig;
        legend.replaceChildren(...series.map((m, idx) => {
      const b = button('', () => {
        S.trendSelection[p.trendStateKey] = series.length > 1 ? series.filter((s) => s.id !== m.id).map((s) => s.id) : [m.id];
        updateMultiTrend(p, true);
      }, 'legend-item');
      b.append(node('span', `series-dot series-${idx % 12}`), node('span', '', trendMetricLabel(m)), node('span', 'muted mono', text(m.unit, '')));
      b.title = '点击切换该指标';
      return b;
      }));
      }
    }
    const graphic = p.querySelector('.trend-graphic'); const tableTarget = p.querySelector('.trend-table');
    const caption = p.querySelector('.chart-caption');
    const data = series.map((m) => ({ m, points: pointsForMetric(m) }));
    const valid = data.flatMap((s) => s.points.filter((v) => v.value !== null));
    if (!valid.length) {
      graphic.replaceChildren(empty('N/A · 所选指标无有效历史样本。不会生成模拟曲线。'));
      if (tableTarget) tableTarget.replaceChildren(note('历史样本缺失或协议未提供可用值。'));
      if (caption) caption.textContent = '仅显示后端最近 15 分钟历史；无效与间断不插值。';
      return;
    }
    const NS = 'http://www.w3.org/2000/svg';
    const svgNode = (tag, attributes) => { const n = document.createElementNS(NS, tag); Object.entries(attributes).forEach(([k, v]) => n.setAttribute(k, String(v))); return n; };
    const svg = svgNode('svg', { viewBox: '0 0 560 160', role: 'img', 'aria-label': `短期趋势，${series.length} 条指标，${valid.length} 个有效样本；具体数值见下方表格`, class: 'chart' });
    const max = Math.max(...valid.map((v) => v.value)); const min = Math.min(...valid.map((v) => v.value)); const range = max - min || Math.max(Math.abs(max) * .1, 1);
    const allTimes = data.flatMap((s) => s.points.map((v) => v.t));
    const start = Math.min(...allTimes); const end = Math.max(Math.max(...allTimes), start + 2000);
    const x = (t) => 48 + (t - start) / (end - start) * 500; const y = (v) => 132 - (v - min) / range * 108;
    [24, 78, 132].forEach((cy) => svg.append(svgNode('line', { x1: 48, x2: 548, y1: cy, y2: cy, class: 'chart-grid' })));
    [max, min].forEach((v, i) => { const label = svgNode('text', { x: 0, y: i ? 136 : 24 }); label.textContent = number(v); svg.append(label); });
    data.forEach((s, idx) => {
      let d = ''; let previous = null;
      s.points.forEach((point) => {
        if (point.value === null) { previous = null; return; }
        d += `${previous && point.t - previous.t <= METRIC_TTL ? 'L' : 'M'}${x(point.t).toFixed(2)},${y(point.value).toFixed(2)} `;
        previous = point;
      });
      if (d) svg.append(svgNode('path', { d, class: `chart-line series-${idx % 12}` }));
      const single = s.points.filter((v) => v.value !== null);
      if (single.length === 1) svg.append(svgNode('circle', { cx: x(single[0].t), cy: y(single[0].value), r: 3, class: `chart-point series-${idx % 12}` }));
    });
    graphic.replaceChildren(svg);
    if (caption) caption.textContent = `${time(start)} — ${time(end)} · ${series.map((m) => `${trendMetricLabel(m)}（${text(m.unit, '单位未提供')}）`).join('、')} · ${fresh() ? '后端历史' : '历史快照，当前采集已过期'} · 间断不插值`;
    if (tableTarget && !tableTarget.contains(document.activeElement)) {
      const times = [...new Set(allTimes)].sort((a, b) => a - b).slice(-120);
      const byTime = data.map((s) => new Map(s.points.map((v) => [v.t, v])));
      const headers = ['采样时间', ...series.map((m) => `${trendMetricLabel(m)}（${text(m.unit, '单位未提供')}）`)];
      const cellValue = (t, idx) => { const v = byTime[idx].get(t); return v && v.value !== null ? number(v.value) : v?.reason || 'N/A'; };
      const existingTable = tableTarget.querySelector('table');
      const tableSig = JSON.stringify(headers);
      if (!existingTable || existingTable.dataset.series !== tableSig) {
        const wrap = table(headers, [], '最近 120 个历史点；图表上限 15 分钟');
        const body = wrap.querySelector('tbody');
        times.forEach((t) => {
          const tr = node('tr'); tr.dataset.t = String(t);
          [time(t), ...series.map((m, idx) => cellValue(t, idx))].forEach((v, index) => {
            const td = node('td'); td.dataset.label = headers[index] || ''; td.append(node('span', '', v)); tr.append(td);
          });
          body.append(tr);
        });
        tableTarget.replaceChildren(wrap);
        const built = tableTarget.querySelector('table');
        if (built) built.dataset.series = tableSig;
      } else {
        // Rows are keyed by immutable sample time; a rolling window only adds/removes edge rows,
        // so in-place sync avoids rebuilding the table (and its scroll height) every poll.
        const body = existingTable.querySelector('tbody');
        const old = new Map();
        body.querySelectorAll('tr[data-t]').forEach((tr) => old.set(tr.dataset.t, tr));
        const frag = document.createDocumentFragment();
        times.forEach((t) => {
          const values = [time(t), ...series.map((m, idx) => cellValue(t, idx))];
          let tr = old.get(String(t));
          if (tr) { old.delete(String(t)); }
          else {
            tr = node('tr'); tr.dataset.t = String(t);
            values.forEach((v, index) => { const td = node('td'); td.dataset.label = headers[index] || ''; td.append(node('span', '', v)); tr.append(td); });
          }
          frag.append(tr);
        });
        body.replaceChildren(frag);
      }
    }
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
      try { await quietRead(state, operation, title); }
      finally { state.busy = false; state.sync?.(); state.draw?.(); }
    };
    const refresh = button('刷新', load, 'small-button');
    const sync = () => { refresh.disabled = state.busy || !S.csrf || !S.authenticated; };
    state.sync = sync;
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
    S.jobs.draw?.();
  }
  function jobsPanel() {
    const p = panel('Supervisor 后台任务'); const out = node('div');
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
        return [text(j.name), text(j.reference, '未提供'), [text(j.phase), text(j.stage, '未提供阶段')].filter(Boolean).join(' / '), wrap,
          errors.length ? errors.map((e) => text(e.message || e.type, '错误详情未提供')).join('；') : '无'];
      })));
    };
    const reader = readPanel(S.jobs, 'jobs.status', 'Supervisor 后台任务'); reader.draw(draw);
    reader.refresh.textContent = '读取后台任务';
    append(p, append(node('div', 'toolbar'), reader.refresh), out);
    p.append(note('任务进度来自 Supervisor 上报。'));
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
    const p = panel('修复历史'); const out = node('div');
    const draw = () => {
      out.replaceChildren();
      if (S.repairHistory.error) out.append(note(S.repairHistory.error, 'danger'));
      const r = obj(S.repairHistory.result);
      if (r.ok !== true) { out.append(empty(S.repairHistory.error ? '修复历史读取失败。' : '尚未读取修复历史。')); return; }
      const entries = list(r.entries).slice().reverse();
      out.append(note(`共 ${number(r.total, 0)} 条 · ${text(r.reason, '')}`));
      if (!entries.length) { out.append(empty('暂无修复记录：尚未执行 Supervisor 健康检查、应用官方修复建议或 Supervisor 启动修复。')); return; }
      out.append(table(['时间', '操作', '结果'], entries.map((e) => [time(e.time), opLabel(e.operation), statusBadge(e.status === 'success' ? 'success' : e.status)])));
    };
    const reader = readPanel(S.repairHistory, 'repair.history', '修复历史'); reader.draw(draw);
    reader.refresh.textContent = '刷新修复历史';
    append(p, append(node('div', 'toolbar'), reader.refresh), out, note('最近的管理器操作记录。'));
    reader.sync(); draw(); if (!S.repairHistory.at) reader.load();
    return p;
  }
  function networkPanel() {
    const p = panel('网络配置');
    const statusOut = node('div'); const out = node('div'); const execution = node('div');
    const iface = select([['', '读取后选择接口']]);
    const method = select([['auto', '自动获取地址（DHCP）'], ['static', '手动设置静态地址'], ['disabled', '停用 IPv4'], ['keep', '不修改 IPv4（仅变更 IPv6）']]);
    const address = input('text', '', 32); address.placeholder = '192.168.1.50/24'; address.autocomplete = 'off';
    const gateway = input('text', '', 32); gateway.placeholder = '192.168.1.1'; gateway.autocomplete = 'off';
    const dns = input('text', '', 64); dns.placeholder = '192.168.1.1, 1.1.1.1'; dns.autocomplete = 'off';
    // IPv6 fields are sent only when the user picks an IPv6 method; auto / disabled carry no static fields.
    const ipv6Method = select([['', '不修改 IPv6'], ['auto', '自动获取 IPv6'], ['manual', '手动设置静态 IPv6'], ['disabled', '停用 IPv6']]);
    const ipv6Address = input('text', '', 64); ipv6Address.placeholder = 'fd00::10（不含前缀长度）'; ipv6Address.autocomplete = 'off';
    const ipv6Prefix = input('number', '64', 3); ipv6Prefix.min = '1'; ipv6Prefix.max = '128'; ipv6Prefix.step = '1';
    const ipv6Gateway = input('text', '', 64); ipv6Gateway.placeholder = 'fd00::1'; ipv6Gateway.autocomplete = 'off';
    const ipv6Dns = input('text', '', 96); ipv6Dns.placeholder = 'fd00::53, fd00::54'; ipv6Dns.autocomplete = 'off';
    const isIPv6 = (value) => typeof value === 'string' && value.length <= 45 && /^[0-9A-Fa-f:]+$/.test(value) && /^[0-9A-Fa-f]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:]*$/.test(value) && !value.includes(':::');
    const form = node('form'); const reason = note('');
    const apply = node('button', '', '应用'); apply.type = 'submit';
    const confirmOut = node('div');
    const refresh = button('读取网络配置', () => load(), 'small-button');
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
      apply.disabled = !ready;
      refresh.disabled = busy || !allowed();
      const r = obj(S.network.result);
      reason.textContent = r.fixture ? '隔离演示：不读取或修改宿主网络。' : text(r.reason, '');
    };
    const load = async () => {
      if (busy || !allowed()) return;
      busy = true; sync();
      try {
        S.network.result = await action('network.status', {}, '读取网络配置');
        S.network.at = Date.now(); S.network.error = '';
      } catch (error) { S.network.error = error.message; }
      finally { busy = false; draw(); sync(); }
    };
    const draw = () => {
      statusOut.replaceChildren();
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
      ])) : empty('N/A · 后端未提供网络接口列表。'));
      const pending = obj(r.pending_confirmation);
      if (pending.token) {
        statusOut.append(note(`新地址 ${text(pending.new_address, '自动')} 待确认 · 剩余 ${number(pending.seconds_left, 0)} 秒`, 'warning'));
        const confirmNew = button('确认', async () => {
          confirmNew.disabled = true;
          const result = await runAt(execution, 'network.confirm', { token: pending.token, confirm: true }, '确认网络新连接');
          // Readback decides: mismatches or an unreadable official config are a warning, never a claimed success.
          if (result && result.ok === true) {
            const keys = { method: 'IPv4 方式', address: 'IPv4 地址', gateway: 'IPv4 网关', dns: 'IPv4 DNS', ipv6_method: 'IPv6 方式', ipv6_address: 'IPv6 地址', ipv6_gateway: 'IPv6 网关', ipv6_dns: 'IPv6 DNS' };
            confirmOut.replaceChildren(result.readback_ok === false
              ? note(`配置待核对：${list(result.mismatches).map((key) => keys[key] || key).join('、') || '字段未提供'}`, 'warning')
              : note('已完成。'));
          }
          await load(); await fetchState(false);
        }, 'primary', !allowed());
        statusOut.append(confirmNew, confirmOut);
      }
    };
    function invalidate() { out.replaceChildren(); sync(); }
    iface.addEventListener('change', invalidate);
    method.addEventListener('change', invalidate);
    [address, gateway, dns].forEach((input) => input.addEventListener('input', invalidate));
    [ipv6Method].forEach((control) => control.addEventListener('change', invalidate));
    [ipv6Address, ipv6Prefix, ipv6Gateway, ipv6Dns].forEach((control) => control.addEventListener('input', invalidate));
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); const data = params(); if (busy || !allowed() || !data) return;
      busy = true; sync();
      try {
        const result = await runAt(out, 'network.preview', data, '检查网络变更');
        if (!result || JSON.stringify(data) !== JSON.stringify(params())) return;
        const ok = result.ok === true && result.supported === true && result.readonly === false && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0;
        if (!ok) { out.replaceChildren(note(text(result.reason, '应用未通过。'), 'warning')); return; }
        await runAt(execution, 'network.apply', { token: result.token, confirm: true }, '应用网络变更');
        await load(); await fetchState(false);
      } finally { busy = false; sync(); }
    });
    append(form, append(node('div', 'form-grid'), field('网络接口', iface), field('IPv4 方式', method), field('静态地址（CIDR）', address), field('网关（可选）', gateway), field('DNS（逗号分隔，可选）', dns),
      field('IPv6 方式（不修改则不提交 IPv6）', ipv6Method), field('IPv6 静态地址（手动设置时必填）', ipv6Address), field('IPv6 前缀长度（1–128）', ipv6Prefix), field('IPv6 网关（可选）', ipv6Gateway), field('IPv6 DNS（1–2 个，可选）', ipv6Dns)), reason, append(node('div', 'form-actions'), apply), out, execution);
    p.append(append(node('div', 'toolbar'), refresh), statusOut, form);
    sync(); draw(); if (!S.network.at && allowed()) load();
    return p;
  }
  function configDescriptor(key) {
    return obj(obj(obj(S.state?.settings).fields)[key]);
  }
  function configEditor(keys, title = '参数保存') {
    const p = panel(title);
    const choices = CONFIG.filter(([key]) => keys.includes(key)).filter(([key]) => { const d = configDescriptor(key); return d.supported === true && d.editable === true && d.readonly === false; });
    if (!choices.length) { p.append(empty('无可修改参数。')); return p; }
    const form = node('form'); const key = select(choices.map(([id, label]) => [id, label]));
    const value = input('text', '', 4096); value.autocomplete = 'off';
    const current = node('p', 'small mono muted'); const output = node('div');
    const apply = node('button', '', '保存'); apply.type = 'submit';
    let busy = false;
    const refreshCurrent = () => {
      const d = configDescriptor(key.value);
      current.textContent = `当前：${d.sensitive ? '******' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current ?? d.value)}`;
    };
    const sync = () => {
      const d = configDescriptor(key.value);
      const readonly = d.supported !== true || d.editable !== true || d.readonly === true;
      value.type = d.sensitive === true ? 'password' : 'text';
      value.disabled = readonly || busy;
      value.value = d.sensitive ? '' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current, '');
      apply.disabled = readonly || busy || !S.csrf;
      refreshCurrent();
    };
    key.addEventListener('change', sync);
    value.addEventListener('input', () => output.replaceChildren());
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (busy || value.disabled) return;
      const d = configDescriptor(key.value);
      if (d.sensitive && !value.value) { output.replaceChildren(note('请输入新值。', 'warning')); return; }
      const params = { key: key.value, value: value.value };
      busy = true; sync();
      try {
        const preview = await runAt(output, 'config.preview', params, '检查配置');
        if (!preview || key.value !== params.key || value.value !== params.value) return;
        if (preview.ok !== true || preview.supported !== true || preview.readonly !== false) { output.replaceChildren(note(text(preview.reason, '无法保存。'), 'warning')); return; }
        const result = await runAt(output, 'config.apply', params, '保存配置');
        if (result && outcome(result) === 'completed') { await fetchState(false); refreshCurrent(); }
      } finally { busy = false; sync(); }
    });
    append(form, append(node('div', 'form-grid'), field('配置参数', key), field('新值', value)), current, append(node('div', 'form-actions'), apply), output);
    p.append(form); sync(); return p;
  }
  function parameterTable(keys) {
    // 「生效方式」is only a real column for groups whose backend descriptors carry effect / apply_mode;
    // otherwise every cell would be a permanent "N/A".
    const rows = CONFIG.filter(([key]) => keys.includes(key)).map(([key, label, , range]) => {
      const d = configDescriptor(key);
      const writable = d.supported === true && d.editable === true && d.readonly === false;
      const cells = [append(node('div'), node('strong', '', label)), d.sensitive ? '[已遮蔽]' : Array.isArray(d.current) ? d.current.join(' ') : text(d.current ?? d.value), d.sensitive ? '[已遮蔽]' : text(d.persistent), append(node('div'), statusBadge(writable ? 'available' : 'readonly'), node('span', 'muted', text(d.reason, writable ? text(d.range, range) : '后端未确认此字段可写')))];
      return { cells, effect: d.effect || d.apply_mode };
    });
    const headers = ['参数 / 所属对象', '当前值', '持久配置', '范围 / 状态 / 原因'];
    const hasEffect = rows.some((row) => row.effect);
    return table(hasEffect ? [...headers, '生效方式'] : headers, rows.map((row) => hasEffect ? [...row.cells, text(row.effect, 'N/A · 未提供')] : row.cells));
  }
  function renderSystem(root) {
    const labels = ['系统信息', '基础参数', '网络', '服务与环境', 'OS 更新'];
    const groupSelect = select(labels.map((label) => [label, label]), S.systemTab);
    groupSelect.addEventListener('change', () => { S.systemTab = groupSelect.value; renderPage(); });
    root.append(append(node('div', 'toolbar'), field('配置分组', groupSelect)));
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
      root.append(p, networkPanel(), configEditor(keys)); return;
    }
    p.append(parameterTable(keys)); root.append(p, configEditor(keys));
    if (group === '服务与环境') root.append(mirrorsPanel(), pipPanel(), timeNetPanel());
  }

  function mirrorsPanel() {
    const p = panel('Docker 镜像源');
    const summary = node('div'); const output = node('div'); const execution = node('div');
    const editorWrap = node('div'); const reason = note('尚未读取镜像源状态。');
    let snapshot = null; let busy = false;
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
      output.replaceChildren();
      sync();
    }
    const apply = button('应用', async () => {
      if (busy || !allowed() || !validInput()) return;
      busy = true; sync();
      try {
        const result = await runAt(output, 'mirrors.preview', { mirrors: mirrorLines() }, '检查镜像源变更');
        if (!result || result.ok !== true || !validToken(result.token) || typeof result.ttl !== 'number' || result.ttl <= 0) {
          output.replaceChildren(note(text(result?.reason, '无法应用。'), 'warning')); return;
        }
        await runAt(execution, 'mirrors.apply', { token: result.token, confirm: true }, '应用镜像源');
        await load();
      } finally { busy = false; sync(); }
    }, 'primary', true);
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
      summary.replaceChildren();
      try {
        const result = await action('mirrors.status', {}, '镜像源状态');
        snapshot = result?.ok === true ? result : null;
        if (snapshot) {
          summary.replaceChildren(kv([
            ['配置值（daemon.json）', list(snapshot.configured).join('\n') || '（未配置镜像源）'],
            ['生效值（Docker info）', snapshot.effective_status === 'ok' ? list(snapshot.effective).join('\n') || '（无镜像源）' : 'N/A · Docker info 不可读'],
            ['持久化写入', snapshot.writable === true ? '可用' : '不可用']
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
      apply.disabled = busy || !allowed() || !writable || !validInput();
      reason.textContent = '';
    }
    editor.addEventListener('input', invalidate);
    editorWrap.append(field('镜像源列表（每行一个 https 根地址）', editor), append(node('div', 'actions'), apply), output, execution);
    append(p, append(node('div', 'toolbar'), loadButton), summary, reason, editorWrap);
    sync(); if (allowed()) load();
    return p;
  }

  function pipPanel() {
    const p = panel('Core pip 源（PyPI 镜像）');
    const summary = node('div'); const output = node('div'); const execution = node('div');
    const editorWrap = node('div'); const reason = note('尚未读取 Core pip 源状态。');
    let snapshot = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const url = input('text', '', 240); url.autocomplete = 'off'; url.spellcheck = false;
    url.placeholder = 'https://pypi.tuna.tsinghua.edu.cn/simple';
    url.setAttribute('aria-label', 'PyPI index-url，公网 https 地址');
    const validInput = () => /^https:\/\/\S+$/.test(url.value.trim());
    const preset = button('填入清华大学源', () => {
      url.value = text(snapshot?.preset, 'https://pypi.tuna.tsinghua.edu.cn/simple'); sync();
    }, 'small-button');
    function invalidate() { output.replaceChildren(); sync(); }
    const apply = button('预览并应用', async () => {
      if (busy || !allowed() || !validInput() || snapshot?.available !== true || snapshot?.writable !== true) return;
      busy = true; sync();
      try {
        const result = await runAt(output, 'pip.preview', { index_url: url.value.trim() }, '检查 Core pip 源变更');
        if (!result || result.ok !== true || !validToken(result.token) || typeof result.ttl !== 'number' || result.ttl <= 0) {
          output.replaceChildren(note(text(result?.reason, '无法应用。'), 'warning')); return;
        }
        await runAt(execution, 'pip.apply', { token: result.token, confirm: true }, '应用 Core pip 源');
        busy = false;
        await load();
      } finally { busy = false; sync(); }
    }, 'primary', true);
    const rollback = button('回滚上次修改', async () => {
      if (busy || !allowed() || snapshot?.available !== true || snapshot?.rollback_available !== true) return;
      busy = true; sync();
      try {
        await runAt(execution, 'pip.rollback', { confirm: true }, '回滚 Core pip 源');
        busy = false;
        await load();
      } finally { busy = false; sync(); }
    });
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
      summary.replaceChildren();
      try {
        const result = await action('pip.status', {}, 'Core pip 源状态');
        snapshot = result?.ok === true ? result : null;
        if (snapshot) {
          const currentText = snapshot.available === true
            ? (snapshot.current || (snapshot.current_hidden ? '已配置自定义/非受管地址（已隐藏）' : (snapshot.current_configured ? '已配置（已隐藏）' : '（未配置 index-url）')))
            : `N/A · ${text(snapshot.reason, 'Core 容器不可用')}`;
          const syncText = snapshot.managed === true ? (snapshot.in_sync === true ? '已一致' : '待对账 / 与持久目标不一致') : '未启用';
          summary.replaceChildren(kv([
            ['Core 容器 /etc/pip.conf', currentText],
            ['管理器持久目标', snapshot.desired || '（未启用持久固定）'],
            ['持久目标状态', syncText],
            ['清华大学源预设', snapshot.preset || 'N/A'],
            ['上次应用', snapshot.last_applied || '（无）'],
            ['可回滚到', snapshot.rollback_available === true
              ? (snapshot.previous || (snapshot.previous_hidden ? '移除 index-url（原值未保存）' : '（无 index-url）'))
              : '（无历史记录）']
          ]));
          if (snapshot.available === true && !url.value) url.value = snapshot.current || snapshot.desired || snapshot.preset || '';
        } else { summary.replaceChildren(resultBlock(result)); }
      } catch (error) { snapshot = null; summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    const loadButton = button('读取 Core pip 源状态', load);
    function sync() {
      const available = snapshot?.ok === true && snapshot.available === true && snapshot.writable === true;
      loadButton.disabled = busy || !allowed();
      preset.disabled = busy || !allowed();
      editorWrap.hidden = !available;
      apply.disabled = busy || !allowed() || !available || !validInput();
      rollback.disabled = busy || !allowed() || !available || snapshot?.rollback_available !== true;
      if (!allowed()) reason.textContent = '请先登录独立管理器并确保会话与 CSRF 有效。';
      else if (!snapshot) reason.textContent = '尚未读取状态或状态读取失败；修改入口保持禁用。';
      else if (!available) reason.textContent = text(snapshot.reason, 'Core 容器不可用；修改入口保持禁用。');
      else if (!validInput()) reason.textContent = '请输入公网 https PyPI index-url，例如 https://pypi.tuna.tsinghua.edu.cn/simple；不接受账号、查询参数或片段。';
      else reason.textContent = text(snapshot.reason, '写入 Core 容器内 /etc/pip.conf，并持久化目标用于容器重建/升级后自动恢复。');
    }
    url.addEventListener('input', invalidate);
    editorWrap.append(field('PyPI index-url（公网 https）', url), append(node('div', 'actions'), preset, apply, rollback), output, execution);
    append(p, append(node('div', 'toolbar'), loadButton), summary, reason, editorWrap);
    sync(); if (allowed()) load();
    return p;
  }

  function timeNetPanel() {
    const p = panel('时间同步与网络检查');
    const output = node('div'); const netOut = node('div');
    const allowed = () => !!S.csrf && S.authenticated;
    const sync = button('同步时间', async () => {
      await runAt(output, 'time.sync', { confirm: true }, '时间同步');
    }, 'primary', !allowed());
    const check = button('网络检查', async () => {
      if (!allowed()) return;
      check.disabled = true;
      netOut.replaceChildren();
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
    append(p, append(node('div', 'toolbar'), sync, check), output, netOut);
    return p;
  }

  function otaInstallReason() {
    const r = S.ota.result; const data = obj(r?.data); const version = obj(data.candidate).version;
    if (!S.authenticated || !S.csrf) return '会话未授权，安装已禁用';
    if (S.ota.busy) return '正在等待 OTA 响应 / 后台任务结果，安装已禁用';
    if (S.stateError) return '宿主快照不可达，须先恢复连接并核对任务';
    if (!r || r.ok !== true || outcome(r) !== 'completed') return S.ota.reason;
    if (r.status !== 'update_available') return '当前没有可安装的合格更新版本';
    if (typeof version !== 'string' || !OTA_VERSION.test(version) || version.split('.').some((part) => Number(part) > 65535)) return '候选版本格式无效，安装已禁用';
    if (data.reboot_pending_version) return '已有待重启版本；先核对安装状态，禁止重复安装';
    return '';
  }
  function otaPanel() {
    const p = panel('OS 更新');
    const summary = node('div'); const reason = note(''); const output = node('div');
    const read = button('刷新', () => readOTA('ota.status'));
    const check = button('检查更新', () => readOTA('ota.check'));
    const install = button('安装', async () => {
      if (otaInstallReason()) { sync(); return; }
      const evidence = S.ota.result;
      const params = { version: evidence.data.candidate.version, confirm: true };
      if (evidence !== S.ota.result || otaInstallReason()) { sync(); return; }
      S.ota.busy = true; S.ota.result = null; S.ota.reason = '安装已提交，需等待任务结果后重新读取状态'; sync();
      try { await runAt(output, 'ota.install', params, '宿主 OS 安装'); }
      finally { S.ota.busy = false; sync(); }
    }, 'danger-button', true);
    function sync() {
      const r = S.ota.result; const data = obj(r?.data); const candidate = obj(data.candidate);
      summary.replaceChildren(kv([['当前版本（OTA 返回）', text(data.current_version)], ['候选 stable 版本', text(candidate.version, 'N/A · 未提供候选')], ['待重启版本', text(data.reboot_pending_version, 'N/A · 未声明待重启版本')], ['OTA 状态', text(r?.status, '尚未读取')], ['检查时间（后端）', text(data.checked_at)], ['最近成功读取', S.ota.at ? time(S.ota.at) : '尚未成功读取']]));
      const blocked = otaInstallReason();
      reason.textContent = blocked;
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
    append(p, summary, append(node('div', 'actions'), read, check, install), reason, output);
    const urlPanel = node('div'); const urlForm = node('form');
    const urlInput = input('url', '', 2048); urlInput.placeholder = 'https://github.com/…/haos_rock5b_…raucb';
    const shaInput = input('text', '', 64); shaInput.placeholder = '64 位 SHA256（必填）'; shaInput.autocomplete = 'off';
    const verInput = input('text', '', 64); verInput.placeholder = '例如 19.0.0.4 或 19.0.dev523026564860001'; verInput.autocomplete = 'off';
    const urlOut = node('div'); let urlBusy = false;
    const urlSubmit = button('安装', async () => {
      if (urlBusy || !S.csrf || !S.authenticated) return;
      const url = urlInput.value.trim(); const sha256 = shaInput.value.trim().toLowerCase(); const version = verInput.value.trim();
      if (!/^https:\/\//i.test(url) || url.length > 2048) { urlOut.replaceChildren(note('仅接受 HTTPS 地址，最长 2048 字符。', 'danger')); return; }
      if (!/^[0-9a-f]{64}$/.test(sha256)) { urlOut.replaceChildren(note('SHA256 必须是 64 位十六进制摘要。', 'danger')); return; }
      if (!/^(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,3}(?:\.dev[0-9]{1,30})?$/.test(version)) { urlOut.replaceChildren(note('版本格式无效（例如 19.0.0.4 或 19.0.dev523026564860001）。', 'danger')); return; }
      urlBusy = true; syncUrl();
      try { await runAt(urlOut, 'ota.url_install', { url, sha256, version, confirm: true }, 'URL OTA 安装'); }
      finally { urlBusy = false; syncUrl(); }
    }, 'danger-button');
    const syncUrl = () => { urlSubmit.disabled = urlBusy || !S.csrf || !S.authenticated; };
    urlForm.append(append(node('div', 'form-grid'), field('OTA 包 HTTPS 地址', urlInput, 'full'), field('SHA256', shaInput), field('目标版本（可含 dev 后缀）', verInput)), append(node('div', 'form-actions'), urlSubmit), urlOut);
    urlPanel.append(node('h3', '', '指定地址安装'), urlForm);
    p.append(urlPanel); sync(); syncUrl(); return p;
  }

  function sshEditor() {
    const p = node('div', 'ssh-editor');
    let snapshot = obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    let pending = snapshot.pending; let busy = false; let disposed = false;
    let keyBusy = false; let confirmationCode = ''; let codeTransaction = ''; let codePhase = '';
    let keyPair = null; let confirmationCommand = ''; let pendingConfirmDisable = null;
    const statusLine = node('div', 'state-line');
    const keysView = node('div'); const keyResult = node('div', 'key-result'); keyResult.id = 'key-result';
    const formOut = node('div'); const pendingView = node('div'); const detailsView = node('div');
    const addKeys = node('textarea'); addKeys.rows = 3; addKeys.maxLength = 32768;
    addKeys.autocomplete = 'off'; addKeys.spellcheck = false;
    addKeys.placeholder = 'ssh-ed25519 AAAA… 注释（每行一条公钥）';
    const keyComment = input('text', 'haos-rock5b-web', 80);
    keyComment.setAttribute('aria-label', '生成密钥的注释');
    const keyUpload = input('file'); keyUpload.accept = '.pub,text/plain';
    keyUpload.setAttribute('aria-label', '上传 OpenSSH 公钥文件');
    const enabled = select([['', '未设置'], ['true', '启用 SSH'], ['false', '停用 SSH']]);
    const sshPassword = input('password', '', 256); sshPassword.autocomplete = 'current-password';
    sshPassword.setAttribute('aria-label', '当前管理员密码');
    const purgePassword = input('password', '', 256); purgePassword.autocomplete = 'current-password';
    purgePassword.setAttribute('aria-label', '当前管理员密码');
    const removals = new Map();
    sshPassword.addEventListener('input', () => {
      if (pendingConfirmDisable) pendingConfirmDisable.disabled = !authorized() || busy || !confirmationCode || !sshPassword.value;
    });
    const live = () => !disposed && S.active && S.authenticated && S.page === 'access' && p.isConnected;
    const authorized = () => live() && !!S.csrf;
    const latest = () => obj(obj(S.state?.host).ssh || obj(S.state?.settings).ssh);
    const writable = (s) => s.ok === true && s.supported === true && s.readonly === false && s.fixture === S.demo;
    const transactionId = (value) => typeof value === 'string' && !!value && value.length <= 256;
    const phaseLabel = (phase) => ({ armed: '已保存', trial: '待确认', final: '待确认', disable: '待确认', recovery_required: '需恢复', committed: '已完成', rolled_back: '已撤销' }[phase] || text(phase, '待确认'));
    const publicKeyLine = /^(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256)[ \t]+[A-Za-z0-9+/]+={0,2}(?:[ \t]+[^\r\n]*)?$/;
    const clearCode = () => { confirmationCode = ''; codeTransaction = ''; codePhase = ''; confirmationCommand = ''; };
    const warnLeave = (event) => { if (confirmationCode) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', warnLeave);
    disposeSSH = () => { disposed = true; clearCode(); window.removeEventListener('beforeunload', warnLeave); addKeys.value = ''; sshPassword.value = ''; purgePassword.value = ''; };
    async function request(operation, params) {
      if (!authorized() || !['ssh.snapshot', 'ssh.preview', 'ssh.apply', 'ssh.rollback', 'ssh.confirm_disable', 'ssh.purge_keys', 'demo.sshproof'].includes(operation) || (operation === 'demo.sshproof' && !S.demo)) throw new Error('操作未获授权。');
      const response = await api('/api/action', 'POST', { operation, params });
      if (!response.result || typeof response.result !== 'object' || Array.isArray(response.result)) throw new Error('响应不完整，请刷新状态。');
      return response.result;
    }
    function appendKeyLine(current, line) {
      const base = current.trim(); const clean = line.trim();
      return base ? `${base}\n${clean}` : clean;
    }
    async function copyText(value) {
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(value); return true; }
      const area = node('textarea', 'mono'); area.value = value; area.setAttribute('readonly', ''); area.style.position = 'fixed'; area.style.opacity = '0';
      document.body.append(area); area.select();
      const ok = document.execCommand('copy'); area.remove(); return ok;
    }
    function downloadKeyPair() {
      const blob = new Blob([keyPair.privateKey], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = node('a'); a.href = url; a.download = keyPair.name;
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    function showKeyResult(message) {
      if (!keyPair) { keyResult.replaceChildren(message ? note(message) : node('div')); return; }
      const copy = button('复制公钥', async () => {
        const ok = await copyText(keyPair.publicKey).catch(() => false);
        copy.textContent = ok ? '已复制' : '复制失败';
      });
      let shown = false;
      const reveal = button('查看私钥', () => {
        shown = !shown;
        const priv = $('key-private');
        if (shown && priv) priv.hidden = false;
        else if (priv) priv.hidden = true;
        else {
          const area = node('textarea', 'mono'); area.id = 'key-private'; area.value = keyPair.privateKey; area.readOnly = true; area.rows = 8; area.setAttribute('aria-label', '新生成的私钥');
          keyResult.append(area);
        }
        reveal.textContent = shown ? '隐藏私钥' : '查看私钥';
      });
      keyResult.replaceChildren(
        note(message || '密钥已生成，私钥已下载；公钥已填入，点「应用」即可生效。'),
        append(node('div', 'form-actions'), copy, button('下载私钥', () => downloadKeyPair()), reveal));
    }
    function changes() {
      if (!['true', 'false'].includes(enabled.value)) throw new Error('请选择启用或停用。');
      const configured = obj(snapshot.configured);
      if (enabled.value === 'false') {
        if (configured.enabled === false) throw new Error('SSH 已停用。');
        return { enabled: false };
      }
      const lines = addKeys.value.trim() ? addKeys.value.trim().split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : [];
      if (lines.some((line) => !publicKeyLine.test(line) || /PRIVATE[ \t]+KEY/i.test(line))) throw new Error('请填写逐行 OpenSSH 公钥。');
      const result = {};
      if (configured.enabled !== true) result.enabled = true;
      if (lines.length) result.add_keys = lines;
      if (!Object.keys(result).length) throw new Error('请先生成、粘贴或选择要添加的公钥。');
      return result;
    }
    function keyRemovable(key) {
      return key.readonly === false && key.protected === false && key.verified === true;
    }
    async function deleteKey(fingerprint) {
      if (busy || keyBusy || !authorized() || pending) return;
      const keys = list(snapshot.public_keys);
      const target = keys.find((key) => key.fingerprint === fingerprint);
      if (!target || !keyRemovable(target)) return;
      if (snapshot.configured?.enabled === true && keys.length <= 1) { formOut.replaceChildren(note('这是最后一把公钥；请先添加新公钥，应用后再删除。', 'warning')); return; }
      if (!window.confirm(`确认删除公钥 ${text(target.comment) || fingerprint}？提交后可在待确认事务里撤销。`)) return;
      await submitSshChanges({ remove_keys: [fingerprint] });
    }
    function renderKeys() {
      const keys = list(snapshot.public_keys);
      const lockedFingerprints = new Set(keys.filter((key) => !keyRemovable(key)).map((key) => key.fingerprint));
      removals.clear();
      keysView.replaceChildren(keys.length ? table(['公钥', '注释', '操作'], keys.map((key) => {
        const fingerprint = text(key.fingerprint, '');
        const locked = !fingerprint || lockedFingerprints.has(fingerprint);
        const control = button('删除', () => deleteKey(fingerprint), 'small-button');
        control.setAttribute('aria-label', `删除公钥 ${fingerprint}`);
        if (!removals.has(fingerprint)) removals.set(fingerprint, { control, locked });
        else control.disabled = true;
        return [append(node('div'), node('span', '', key.algorithm), node('p', 'mono', fingerprint)), key.comment || '—', locked ? node('span', 'muted', '—') : control];
      })) : empty('暂无公钥。'));
    }
    function renderPending() {
      pendingView.replaceChildren();
      if (!pending) return;
      const step = Number.isInteger(pending.step) && Number.isInteger(pending.steps) && pending.steps > 0 ? `（第 ${pending.step}/${pending.steps} 步）` : '';
      const rollback = button('撤销', async () => {
        if (!authorized() || busy || !transactionId(pending?.id)) return;
        const id = pending.id; busy = true; sync(); clearCode();
        try {
          const result = await request('ssh.rollback', { transaction_id: id, confirm: true });
          formOut.replaceChildren(note(result.ok === true && result.restored === true ? '已撤销。' : '撤销未完成，请刷新状态。', result.ok === true && result.restored === true ? '' : 'warning'));
          await reloadSnapshot(true);
        } catch { formOut.replaceChildren(note('撤销未完成，请刷新状态。', 'warning')); }
        finally { busy = false; if (live()) sync(); }
      }, '', true);
      const actions = [rollback]; pendingConfirmDisable = null; let complete = null;
      if (pending.phase === 'disable' && !S.demo) {
        sshPassword.value = '';
        pendingConfirmDisable = button('确认停用', async () => {
          if (!authorized() || busy || !confirmationCode || !sshPassword.value) return;
          const id = codeTransaction; const code = confirmationCode; const password = sshPassword.value;
          busy = true; sync(); clearCode();
          try {
            const result = await request('ssh.confirm_disable', { transaction_id: id, code, password });
            if (result.ok === true && result.status === 'committed') {
              announce('SSH 已停用。'); expireSession();
              $('gate-status').textContent = 'SSH 已停用，请重新登录。'; return;
            }
            formOut.replaceChildren(note('停用未完成，请刷新状态。', 'warning'));
          } catch { formOut.replaceChildren(note('停用未完成，请刷新状态。', 'warning')); }
          finally { sshPassword.value = ''; busy = false; if (live()) sync(); }
        }, 'danger-button', true);
        actions.push(pendingConfirmDisable, sshPassword);
      } else if (S.demo && confirmationCode && pending.id === codeTransaction && pending.phase === codePhase) {
        complete = button('完成确认', async () => {
          if (!authorized() || busy) return;
          const id = codeTransaction; const code = confirmationCode;
          busy = true; clearCode(); sync();
          try {
            const result = await request('demo.sshproof', { transaction_id: id, code });
            if (result?.ok === true && result.status === 'committed') formOut.replaceChildren(note('已完成。'));
            else showCode(result);
            await reloadSnapshot(true);
          } catch { formOut.replaceChildren(note('确认未完成，请刷新状态。', 'warning')); }
          finally { busy = false; if (live()) sync(); }
        }, 'primary', true);
        actions.push(complete);
      }
      const parts = [note(`待确认${step}`)];
      if (confirmationCommand) {
        const copy = button('复制命令', async () => {
          const ok = await copyText(confirmationCommand).catch(() => false);
          copy.textContent = ok ? '已复制' : '复制失败';
        });
        parts.push(note('用新密钥 SSH 登录后执行：'), node('pre', 'result-code', confirmationCommand), append(node('div', 'form-actions'), copy));
      }
      parts.push(append(node("div", "form-actions"), ...actions));
      pendingView.replaceChildren(...parts);
      rollback.disabled = !authorized() || busy || !transactionId(pending?.id);
      if (pendingConfirmDisable) pendingConfirmDisable.disabled = !authorized() || busy || !confirmationCode || !sshPassword.value;
      if (complete) complete.disabled = !authorized() || busy;
    }
    function showCode(result) {
      clearCode();
      if (typeof result.confirmation_code !== 'string' || !result.confirmation_code || result.confirmation_code.length > 256 || !pending) return;
      if (result.transaction && transactionId(result.transaction.id)) pending = { ...result.transaction };
      confirmationCode = result.confirmation_code; codeTransaction = pending.id; codePhase = pending.phase;
      if (!S.demo && pending.phase !== 'disable') confirmationCommand = `haos-manager ssh-confirm --transaction ${pending.id} --code ${confirmationCode}`;
      renderPending();
    }
    async function reloadSnapshot(force = false) {
      if (!authorized() || (busy && !force)) return;
      busy = true; sync();
      try {
        const result = await request('ssh.snapshot', {});
        if (!live()) return;
        if (result.ok !== true || !['active', 'inactive', 'unavailable'].includes(result.status)) throw new Error('状态读取失败。');
        if (confirmationCode && (result.pending?.id !== codeTransaction || result.pending?.phase !== codePhase)) clearCode();
        const hadConfiguration = typeof snapshot.configured?.enabled === 'boolean';
        const draftKeys = addKeys.value;
        snapshot = result; pending = result.pending; S.ssh.needsRefresh = false;
        if (S.state) { S.state.host = { ...obj(S.state.host), ssh: result }; S.state.settings = { ...obj(S.state.settings), ssh: result }; }
        renderKeys(); renderPending();
        if (hadConfiguration) { enabled.value = String(snapshot.configured?.enabled); addKeys.value = draftKeys; }
        renderDetails();
      } catch { if (live()) formOut.replaceChildren(note('刷新失败，请重试。', 'warning')); }
      finally { busy = false; if (live()) sync(); }
    }
    function renderDetails() {
      const keys = list(snapshot.public_keys);
      const rows = [['当前状态', typeof snapshot.enabled === 'boolean' ? snapshot.enabled ? '启用' : '停用' : '未知'], ['端口', snapshot.port], ['公钥数', keys.length], ['来源', list(snapshot.sources).map((s) => s.id).join('、') || '—']];
      detailsView.replaceChildren(kv(rows));
    }
    function sync() {
      if (!live()) return;
      const editable = writable(snapshot) && writable(latest()) && !pending && !latest().pending && !S.ssh.needsRefresh && !S.stateError && !busy;
      enabled.disabled = !editable; enabled.value = typeof snapshot.configured?.enabled === 'boolean' ? String(snapshot.configured.enabled) : '';
      addKeys.disabled = !editable || enabled.value !== 'true';
      generate.disabled = keyBusy || !editable;
      keyComment.disabled = keyUpload.disabled = keyBusy || !editable;
      removals.forEach(({ control, locked }) => { control.disabled = !editable || enabled.value !== 'true' || locked; });
      apply.disabled = !editable || keyBusy;
      refresh.disabled = !authorized() || busy;
      const purgeReady = !S.demo && snapshot.fixture === false && snapshot.purge_available === true && !pending && !S.ssh.needsRefresh;
      purgeBlock.hidden = !purgeReady; purgePassword.disabled = !purgeReady || busy;
      if (!purgeReady) purgePassword.value = '';
      if (purgeKeys) purgeKeys.disabled = !purgeReady || busy || !purgePassword.value;
      const last = snapshot.last_transaction;
      statusLine.replaceChildren(
        pill(snapshot.enabled === true ? 'good' : '', snapshot.enabled === true ? 'SSH 已启用' : snapshot.enabled === false ? 'SSH 已停用' : 'SSH 状态未知'),
        node('span', 'state-text', snapshot.enabled === true ? `端口 ${text(snapshot.port)} · ${list(snapshot.public_keys).length} 把公钥` : text(snapshot.reason, '')),
        node('span', 'state-meta', pending ? `待确认 · ${phaseLabel(pending.phase)}` : last ? `最近变更：${phaseLabel(last.phase)}` : ''));
      renderPending();
    }
    const generate = button('生成密钥对', async () => {
      if (busy || keyBusy || !authorized() || !window.HAOSKeyGen || !writable(snapshot)) return;
      keyBusy = true; sync();
      try {
        const pair = await window.HAOSKeyGen.generateEd25519(keyComment.value);
        if (!live()) return;
        keyPair = { ...pair, name: `haos-rock5b-ed25519-${new Date().toISOString().slice(0, 10)}.key` };
        addKeys.value = appendKeyLine(addKeys.value, pair.publicKey);
        downloadKeyPair();
        showKeyResult();
      } catch (error) { if (live()) keyResult.replaceChildren(note(`生成失败：${error.message}`, 'danger')); }
      finally { keyBusy = false; if (live()) sync(); }
    }, '', true);
    keyUpload.addEventListener('change', async () => {
      const file = keyUpload.files?.[0]; keyUpload.value = '';
      if (!file || busy || keyBusy || !authorized()) return;
      if (file.size > 65536) { keyResult.replaceChildren(note('文件过大。', 'danger')); return; }
      keyBusy = true; sync();
      try {
        const content = await file.text();
        if (!live()) return;
        const lines = content.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
        if (!lines.length || lines.some((line) => !publicKeyLine.test(line) || /PRIVATE[ \t]+KEY/i.test(line))) throw new Error('请选择 OpenSSH 公钥文件。');
        addKeys.value = lines.reduce((value, line) => appendKeyLine(value, line), addKeys.value);
        keyPair = null; showKeyResult(`已导入 ${lines.length} 把公钥，点「应用」即可生效。`);
      } catch (error) { if (live()) keyResult.replaceChildren(note(error.message, 'danger')); }
      finally { keyBusy = false; if (live()) sync(); }
    });
    async function submitSshChanges(requested) {
      busy = true; sync(); clearCode();
      try {
        const preview = await request('ssh.preview', { changes: requested });
        if (!live()) return;
        if (preview.ok !== true || preview.supported !== true || preview.readonly !== false || preview.fixture !== S.demo || typeof preview.preview_token !== 'string' || !preview.preview_token) throw new Error('检查未通过，请重试。');
        const result = await request('ssh.apply', { preview_token: preview.preview_token, confirm: true });
        if (!live()) return;
        if (result.ok === true && result.status === 'awaiting_confirmation' && transactionId(result.transaction?.id)) {
          pending = { ...result.transaction };
          if (Number.isInteger(result.step) && Number.isInteger(result.steps) && result.steps > 0) pending = { ...pending, step: result.step, steps: result.steps };
          S.ssh.needsRefresh = true;
          showCode(result);
          if (!confirmationCode) formOut.replaceChildren(note('请刷新状态后重试。', 'warning'));
          announce('SSH 变更已提交，待确认。');
        } else formOut.replaceChildren(note(text(result.reason, '应用未完成，请刷新状态。'), 'warning'));
        await reloadSnapshot(true);
      } catch (error) { if (live()) formOut.replaceChildren(note(error.message || '应用未完成，请刷新状态。', 'warning')); }
      finally { busy = false; if (live()) sync(); }
    }
    const apply = button('应用', async () => {
      if (busy || keyBusy || !authorized() || pending) return;
      let requested; try { requested = changes(); } catch (error) { formOut.replaceChildren(note(error.message, 'warning')); return; }
      await submitSshChanges(requested);
    }, 'primary', true);
    const refresh = button('刷新', reloadSnapshot, 'small-button', true);
    const purgeBlock = node('div'); purgeBlock.hidden = true;
    const purgeKeys = S.demo ? null : button('清空公钥', async () => {
      if (!authorized() || busy || !purgePassword.value || snapshot.purge_available !== true) return;
      const password = purgePassword.value; busy = true; purgePassword.value = ''; sync();
      try {
        const result = await request('ssh.purge_keys', { password });
        formOut.replaceChildren(note(result.ok === true ? '已清空。' : text(result.reason, '清空未完成。'), result.ok === true ? '' : 'warning'));
        await reloadSnapshot(true);
      } catch { if (live()) formOut.replaceChildren(note('清空未完成，请刷新状态。', 'warning')); }
      finally { busy = false; if (live()) sync(); }
    }, 'danger-button', true);
    append(purgeBlock, append(node('div', 'form-grid'), field('当前管理员密码', purgePassword)), append(node('div', 'form-actions'), purgeKeys));

    const keysPanel = panel('公钥', refresh);
    append(keysPanel, keysView,
      append(node('div', 'form-grid'), field('生成密钥的注释', keyComment), field('上传 .pub 文件', keyUpload)),
      field('粘贴 OpenSSH 公钥（每行一条）', addKeys, 'full'),
      append(node('div', 'form-actions'), generate, apply), keyResult, formOut);
    const detailsFold = node('details', 'fold');
    const settingsPanel = panel('更多设置');
    append(settingsPanel, append(node('div', 'form-grid'), field('SSH 开关', enabled)), detailsView, purgeBlock);
    append(detailsFold, node('summary', '', '更多设置'), append(node('div', 'fold-body'), settingsPanel));
    p.append(statusLine, pendingView, keysPanel, detailsFold);
    renderKeys(); renderDetails();
    queueMicrotask(() => { if (live()) sync(); });
    return p;
  }

  function renderAccess(root) {
    const host = obj(S.state?.host);
    root.append(sshEditor());
    const tty = panel('TTY 与救援串口', link('打开网页终端 →', 'terminal'));
    const devices = list(host.tty || host.ttys || obj(S.state?.hardware).tty);
    tty.append(devices.length ? table(['设备', '用途', '当前控制台', '串口参数', '说明'], devices.map((d) => {
      const params = obj(d.params);
      const detail = params.summary || (d.active_console === true ? '未获取' : '未配置');
      return [d.device || d.id || d.name, d.purpose || d.role, d.active_console === true ? '是' : d.active_console === false ? '否' : 'N/A', detail, text(d.reason, '只读')];
    })) : empty('后端未提供 TTY 发现结果。'));
    const consoleDevice = devices.find((d) => d.active_console === true || d.device === '/dev/ttyS2');
    const consoleParams = obj(consoleDevice?.params);
    if (consoleParams.cmdline || consoleParams.dropin) {
      const fold = node('details', 'fold');
      const rows = [['参数', consoleParams.summary || '未获取'], ['来源', consoleParams.source || '—'], ['驱动', consoleParams.driver || '—'], ['内核命令行', consoleParams.cmdline || '—'], ['getty 配置', consoleParams.dropin || '—']];
      fold.append(node('summary', '', `${consoleDevice?.device || '/dev/ttyS2'} 串口参数`), append(node('div', 'fold-body'), kv(rows)));
      tty.append(fold);
    }
    root.append(tty);
  }

  function hardwareMatches(m) {
    const active = Array.isArray(S.hardwareTab) ? S.hardwareTab : [S.hardwareTab];
    if (active.includes('全部')) return true;
    const match = (tab) => {
      if (['GPU', 'NPU'].includes(tab)) return metricKind(m) === tab.toLowerCase();
      if (tab === 'CPU') return metricKind(m) === 'cpu' || /memory|swap|zram|pressure/i.test(m.id);
      const patterns = { 'MPP / VPU': /mpp|vpu|vdec|venc|jpeg/i, RGA: /rga/i, 温控: /thermal|temperature|fan|pwm|cooling/i };
      return patterns[tab] ? patterns[tab].test(`${m.id} ${m.device}`) : false;
    };
    return active.some(match);
  }
  function hardwareShows(tab) {
    const active = Array.isArray(S.hardwareTab) ? S.hardwareTab : [S.hardwareTab];
    return active.includes('全部') || active.includes(tab);
  }
  function hardwareSelectedMetrics() {
    const matching = S.metrics?.metrics.filter(hardwareMatches) || [];
    const ids = Array.isArray(S.hardwareMetrics) ? S.hardwareMetrics.filter((id) => matching.some((m) => m.id === id)) : [];
    return ids.length ? ids.map((id) => matching.find((m) => m.id === id)) : matching.slice(0, 8);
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
    return JSON.stringify([S.hardwareTab, S.hardwareMetrics, S.metrics?.metrics.filter(hardwareMatches).map((m) => [m.id, m.device]), info.thermal_types, info.devfreq_drivers, info.drm_drivers]);
  }
  function renderHardwareReadings(root) {
    root.replaceChildren(); root.dataset.identity = hardwareIdentity();
    const matching = S.metrics?.metrics.filter(hardwareMatches) || [];
    const shown = hardwareSelectedMetrics();
    const picker = multiSelect(matching.map((m) => [m.id, metricTitle(m) === m.id ? m.id : `${metricTitle(m)} · ${m.id}`]), shown.map((m) => m.id), (ids) => {
      S.hardwareMetrics = ids; renderHardwareReadings(root);
    }, { label: '显示指标', allLabel: '全部', className: 'metric-picker', key: 'hardware-metrics' });
    root.append(append(node('div', 'toolbar'), picker));
    const cards = node('div', 'grid three');
    if (hardwareShows('NPU')) cards.append(npuSummaryCard());
    shown.forEach((m) => cards.append(metricCard(metricTitle(m), metricPattern(m.id), { device: m.device })));
    root.append(cards);
    const defaultTrend = () => {
      const options = trendMetrics().filter((m) => hardwareMatches(m));
      if (hardwareShows('NPU') && options.some((m) => /^npu\.core[0-9]+$/.test(m.id))) return options.filter((m) => /^npu\.core[0-9]+$/.test(m.id)).slice(0, 3).map((m) => m.id);
      if (hardwareShows('温控')) return options.filter((m) => TEMPERATURE.test(m.id)).slice(0, 3).map((m) => m.id);
      return options.filter((m) => m.id === 'cpu.total' || TEMPERATURE.test(m.id)).slice(0, 2).map((m) => m.id);
    };
    root.append(multiTrend('指标趋势 · 近 15 分钟', {
      stateKey: 'hardware',
      options: () => { const list = trendMetrics().filter((m) => hardwareMatches(m)); return list.length ? list : trendMetrics(); },
      defaultSelected: defaultTrend(), label: '显示曲线'
    }));
    const p = panel('设备指标 · 数字与来源');
    const wrap = table(['指标 / 设备', '值 / 单位', '状态 / 原因', '来源', '采样时间'], [], '同一宿主快照；仅显示所选指标；N/A 不等于 0，频率与吞吐不推算利用率', 'metric-table');
    const body = wrap.querySelector('tbody'); body.id = 'metric-table-body';
    p.append(wrap);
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
    p.append(zones.length ? table(['温区', '当前温度', '采样状态'], zones.map((m) => [text(m.id), readingLabel(m), metricReason(m) || '有效采样'])) : note('温度读数未提供。'));
    p.append(note('风扇档位由内核温控按温度自动调节；管理器只读监控，不提供手动调速。'));
    return p;
  }
  function renderHardware(root) {
    const labels = ['全部', 'CPU', 'GPU', 'NPU', 'MPP / VPU', 'RGA', '温控'];
    const active = Array.isArray(S.hardwareTab) ? S.hardwareTab : [S.hardwareTab];
    root.append(append(node('div', 'toolbar'),
      multiSelect(labels.map((label) => [label, label]), active, (ids) => {
        S.hardwareTab = ids.length === labels.length ? '全部' : ids;
        S.hardwareMetrics = null; S.trendSelection.hardware = null; renderPage();
      }, { label: '硬件分类', allLabel: '全部', className: 'category-picker', exclusive: '全部', key: 'hardware-category' })));
    const readings = node('div'); readings.id = 'hardware-readings'; renderHardwareReadings(readings); root.append(readings);
    const devices = panel('参数设备与组件身份'); const hardware = S.state?.hardware;
    const entries = Array.isArray(hardware) ? hardware : [];
    const visible = entries.filter((d) => hardwareMatches({ id: d.id, device: `${d.kind} ${text(obj(obj(S.metrics?.info).devfreq_drivers)[d.id], '')}` }));
    devices.append(visible.length ? table(['设备身份', '类型', 'governor', '当前频率', '频率范围 / 可用值', '状态 / 原因'], visible.map((d) => [d.id, text(d.kind), text(d.governor), d.kind === 'cpu' ? `${number(d.current_khz, 0)} kHz` : d.kind === 'devfreq' ? `${number(metricReading({ value: d.current_hz, unit: 'Hz' }).value)} MHz` : 'N/A', d.kind === 'cpu' ? `${number(d.min_khz, 0)}–${number(d.max_khz, 0)} kHz · 可用 ${text(d.available_frequencies)} · ${text(d.available_governors)}` : text(d.available_frequencies), `${d.readonly === false ? '运行时能力' : '只读'} · ${text(d.reason)}`])) : empty('N/A · 未提供该类参数设备清单；不代表监控节点不存在。'));
    root.append(devices);
    if (hardwareShows('全部') || hardwareShows('温控')) root.append(fanPanel(entries));
    if (hardwareShows('全部') || hardwareShows('CPU')) root.append(cpuEditor(entries));
  }
  function cpuEditor(entries) {
    const p = panel('CPU 调频策略');
    const policies = entries.filter((d) => d.kind === 'cpu' && typeof d.id === 'string' && /^policy[0-9]{1,3}$/.test(d.id));
    const policy = select(policies.map((d) => [d.id, d.id]));
    const governor = select([]); const low = input('number'); const high = input('number');
    low.step = high.step = '1';
    const form = node('form'); const reason = note(''); const output = node('div'); const execution = node('div');
    const submit = node('button', '', '应用'); submit.type = 'submit';
    let busy = false;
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
    function syncButtons() {
      const disabled = !enabled() || busy;
      policy.disabled = busy || !S.demo || !S.authenticated || !S.csrf || !policies.length;
      governor.disabled = low.disabled = high.disabled = disabled;
      submit.disabled = disabled || !changes();
    }
    function invalidate() { output.replaceChildren(); syncButtons(); }
    function syncPolicy() {
      output.replaceChildren(); execution.replaceChildren();
      const d = selected();
      governor.replaceChildren(...(Array.isArray(d?.available_governors) ? d.available_governors.map((v) => { const o = node('option', '', v); o.value = v; return o; }) : []));
      governor.value = text(d?.governor, ''); low.value = text(d?.min_khz, ''); high.value = text(d?.max_khz, '');
      low.min = high.min = text(d?.hardware_min_khz, ''); low.max = high.max = text(d?.hardware_max_khz, '');
      reason.textContent = !S.demo ? '生产只读' : enabled() ? '' : '只读';
      syncButtons();
    }
    policy.addEventListener('change', syncPolicy); governor.addEventListener('change', invalidate); low.addEventListener('input', invalidate); high.addEventListener('input', invalidate);
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); const requested = changes(); if (busy || !requested) return;
      busy = true; syncButtons();
      try {
        const result = await runAt(output, 'config.preview', { service: 'cpu', changes: requested }, '检查 CPU 调频修改');
        if (!enabled() || JSON.stringify(changes()) !== JSON.stringify(requested) || result?.ok !== true || result.readonly !== false || result.service !== 'cpu' || !/^[a-f0-9]{64}$/.test(result.revision) || JSON.stringify(result.changes) !== JSON.stringify(requested)) {
          output.replaceChildren(note(text(result?.reason, '无法应用。'), 'warning')); return;
        }
        await runAt(execution, 'config.apply', { service: 'cpu', changes: requested, revision: result.revision }, '保存 CPU 调频修改');
      } finally { busy = false; syncButtons(); }
    });
    append(form, append(node('div', 'form-grid'), field('CPU 调频域', policy), field('调频模式', governor), field('最小频率（kHz）', low), field('最大频率（kHz）', high)), reason, append(node('div', 'form-actions'), submit), output, execution);
    p.append(form); syncPolicy(); return p;
  }
  function renderMetricRows(body) {
    const labels = ['指标 / 设备', '值 / 单位', '状态 / 原因', '来源', '采样时间'];
    const metrics = hardwareSelectedMetrics();
    const rowSig = JSON.stringify(metrics.map((m) => [m.id, m.device ?? '']));
    // Same metric set: refresh only the changing cells; a full tbody rebuild resets
    // hover/selection and shifts the table height on every 2s poll.
    if (body.dataset.rowSig === rowSig) {
      const trs = body.querySelectorAll('tr');
      metrics.forEach((m, i) => {
        const tr = trs[i]; if (!tr) return;
        const reason = metricReason(m); const reading = metricReading(m);
        const values = [null, `${reason ? 'N/A' : `${number(reading.value)}${reading.unit ? ` ${reading.unit}` : ''}`}`, reason || '有效采样', text(m.source, 'N/A · 来源未提供'), time(S.metrics.sample_time)];
        tr.querySelectorAll('td').forEach((td, index) => { if (index && td.firstChild) td.firstChild.textContent = values[index]; });
      });
      return;
    }
    body.dataset.rowSig = rowSig;
    const rows = metrics.map((m) => {
      const reason = metricReason(m); const reading = metricReading(m); const row = node('tr');
      [append(node('div'), node('span', '', metricTitle(m)), node('span', 'mono', m.id), node('span', 'muted mono', text(m.device, '设备未提供'))), `${reason ? 'N/A' : `${number(reading.value)}${reading.unit ? ` ${reading.unit}` : ''}`}`, reason || '有效采样', text(m.source, 'N/A · 来源未提供'), time(S.metrics.sample_time)].forEach((v, index) => {
        const td = node('td'); td.dataset.label = labels[index] || '';
        td.append(v instanceof Node ? v : node('span', '', v)); row.append(td);
      });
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
    p.append(table(['指标', '值 / 单位（N/A 附原因）'], metrics.map(([label, key, unit]) => [label, resourceValue(c, key, unit)])), note('快照不是实时流。'));
    return p;
  }
  function haAllowed(service, target, act) {
    if (!service || S.stateError || service.disabled === true || service.readonly === true) return false;
    const fixed = target === 'core' ? ['info', 'check', 'start', 'stop', 'restart', 'update', 'options'] : target === 'supervisor' ? ['info', 'restart', 'update', 'repair'] : [];
    return fixed.includes(act) && capabilities(service).includes(act);
  }
  function renderContainers(root) {
    if (dockerAvailable() === false) root.append(note('Docker 不可达，容器指标暂不可用。', 'warning'));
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
    const options = node('details', 'fold');
    const optionsToggle = node('summary', '', 'Core 固定布尔选项');
    const optionsBody = node('div', 'fold-body');
    optionControls.forEach(({ key, control }) => optionsBody.append(field(`Core · ${key}`, control)));
    options.append(optionsToggle, optionsBody);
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
      try { await runAt(output, 'ha.action', params, `HA 支持操作 · ${params.target} ${params.action}`); }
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
    append(ha, append(node('div', 'toolbar'), field('目标', target), field('操作', act), field('Core 版本（可选）', version)), options, reason, submit, output, ); sync(); root.append(ha);

    const addons = panel('加载项（Add-ons）');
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
      addonAct.disabled = busy || !available;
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
              addonResult.replaceChildren(node('h3', '', `加载项日志 · ${params.slug}`), node('pre', 'result-code', result.lines.map((line) => text(line, '')).join('\n') || '（无日志行）'), note('分享前请核对日志内容。', 'warning'));
            } else addonResult.replaceChildren(resultBlock(result));
          } catch (error) { addonResult.replaceChildren(note(error.message, 'danger')); }
        } else {
          const mutation = ['start', 'stop', 'restart', 'update', 'install', 'uninstall'].includes(params.action);
          const result = await runAt(addonResult, 'ha.action', params, `加载项操作 · ${params.slug} ${params.action}`);
          if (result?.ok === true && ['install', 'uninstall'].includes(params.action)) loadAddons();
        }
      } finally { addonBusy = false; syncAddon(); }
    }, 'primary');
    addonSelect.addEventListener('change', syncAddon); addonAct.addEventListener('change', syncAddon); addonLines.addEventListener('input', syncAddon); addonVersion.addEventListener('input', syncAddon); addonInstall.addEventListener('input', syncAddon);
    append(addons, append(node('div', 'toolbar'), addonLoad), addonOut, addonTable, append(node('div', 'toolbar'), field('已安装加载项', addonSelect), field('操作', addonAct), field('新加载项标识（安装时使用）', addonInstall), field('目标版本（可选，更新时使用）', addonVersion), field('日志行数（1–500）', addonLines, 'compact')), addonReason, addonSubmit, addonResult);
    const official = panel('官方版本选择 · Core / Supervisor / 加载项');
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
    append(official, append(node('div', 'toolbar'), officialLoad), officialOut, officialTable);
    drawAddons(); syncAddon(); drawOfficial(); root.append(addons, official, storePanel(), authPanel(), recorderPanel(), coreUpgradePanel(), supervisorChannelPanel());
    if (!S.addons.at && addonAvailable()) loadAddons();
    if (!S.official.at && officialAllowed()) loadOfficial();
  }
  function storePanel() {
    const p = panel('加载项仓库');
    const out = node('div'); const tableOut = node('div'); const execution = node('div');
    let rows = []; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const url = input('url', '', 200); url.placeholder = 'https://github.com/owner/repo（公网 https 仓库地址）'; url.autocomplete = 'off';
    function draw() {
      tableOut.replaceChildren(rows.length ? table(['名称', 'Slug', '保护', '操作'], rows.map((r) => [
        text(r.name), text(r.slug), r.protected === true ? '官方 / 本地 · 受保护' : '可删除',
        r.protected === true ? node('span', 'muted', '—') : button('删除仓库', async () => {
          const slug = String(r.slug);
          await runAt(execution, 'store.remove', { slug, confirm: true }, `删除加载项仓库 · ${slug}`);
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
      await runAt(execution, 'store.add', { url: value, confirm: true }, '添加加载项仓库');
      await load();
    }, 'primary', true);
    const loadButton = button('读取仓库列表', load, '', true);
    function sync() {
      loadButton.disabled = busy || !allowed();
      add.disabled = busy || !allowed() || !/^https:\/\/\S+$/.test(url.value.trim());
      url.disabled = busy || !allowed();
    }
    url.addEventListener('input', sync);
    append(p, append(node('div', 'toolbar'), loadButton), out, tableOut, append(node('div', 'toolbar'), field('新仓库 https 地址', url), add), execution);
    sync(); draw(); if (allowed()) load();
    return p;
  }

  function authPanel() {
    const p = panel('重置 Home Assistant 用户密码');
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
      await runAt(execution, 'auth.reset', { username, password: password.value, confirm: true }, `重置 HA 密码 · ${username}`);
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
      reason.textContent = !users.length ? '先读取 HA 用户列表；不凭猜测提供用户名。' : !validPassword(password.value) ? '密码需 8–128 位且不含控制字符；最终由 HA 密码策略核验。' : password.value !== repeat.value ? '两次输入的密码不一致。' : '密码不会显示或记录。';
    }
    userSelect.addEventListener('change', sync); password.addEventListener('input', sync); repeat.addEventListener('input', sync);
    append(p, append(node('div', 'toolbar'), load), out, append(node('div', 'form-grid'), field('HA 用户', userSelect), field('新密码', password), field('重复新密码', repeat)), reason, append(node('div', 'actions'), submit), execution);
    sync();
    return p;
  }

  function recorderPanel() {
    const p = panel('历史数据保留天数');
    const summary = node('div'); const output = node('div'); const execution = node('div');
    let snapshot = null; let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const days = input('number', '', 3); days.min = '1'; days.max = '365'; days.step = '1';
    const validDays = () => /^\d+$/.test(days.value) && Number(days.value) >= 1 && Number(days.value) <= 365;
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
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
    const apply = button('应用', async () => {
      if (busy || !allowed() || !validDays()) return;
      busy = true; sync();
      try {
        const result = await runAt(output, 'recorder.preview', { days: Number(days.value) }, '检查保留天数变更');
        if (!result || result.ok !== true || !validToken(result.token) || typeof result.ttl !== 'number' || result.ttl <= 0) {
          output.replaceChildren(note(text(result?.reason, '无法应用。'), 'warning')); return;
        }
        await runAt(execution, 'recorder.apply', { token: result.token, confirm: true }, '应用历史数据保留天数');
        await load();
      } finally { busy = false; sync(); }
    }, 'primary', true);
    function invalidate() { output.replaceChildren(); sync(); }
    const loadButton = button('刷新', load, 'small-button', true);
    function sync() {
      loadButton.disabled = busy || !allowed();
      days.disabled = busy || !allowed();
      apply.disabled = busy || !allowed() || !validDays();
      analyze.disabled = reindex.disabled = busy || !allowed();
    }
    days.addEventListener('input', invalidate);
    const maintainOut = node('div');
    const maintain = (action, label) => button(label, async () => {
      if (busy || !allowed()) return;
      const params = { action, confirm: true };
      busy = true; sync();
      try {
        const result = await runAt(maintainOut, 'recorder.maintain', params, `recorder ${label}`);
        if (result && typeof result === 'object') {
          const status = outcome(result);
          maintainOut.prepend(note(status === 'unknown'
            ? `结果未知：${text(result.reason, '维护命令未在时限内返回')}。请稍后重新读取数据库大小并核对，不要立即重复提交。`
            : `数据库大小 ${bytesLabel(result.db_bytes_before)} → ${bytesLabel(result.db_bytes_after)} · 完整性检查：${result.integrity_ok === true ? '通过' : result.integrity_ok === false ? '未通过' : 'N/A · 未返回'} · 耗时 ${number(result.elapsed_seconds, 1)} 秒${text(result.db_path ? ` · ${result.db_path}` : '', '')} · ${text(result.reason, '')}`, status === 'completed' ? '' : 'warning'));
        }
        busy = false; await load();
      } finally { busy = false; sync(); }
    }, '', !allowed());
    const analyze = maintain('analyze', '分析数据库');
    const reindex = maintain('reindex', '重建数据库索引');
    append(p, append(node('div', 'toolbar'), loadButton), summary, append(node('div', 'toolbar'), field('保留天数（1–365）', days), apply), output, execution,
      node('h3', '', '数据库维护'), append(node('div', 'actions'), analyze, reindex), maintainOut);
    sync(); if (allowed()) load();
    return p;
  }

  function coreUpgradePanel() {
    const p = panel('升级 Home Assistant Core 到指定版本'); const output = node('div');
    const version = input('text', '', 32); version.autocomplete = 'off'; version.placeholder = '例如 2026.12.1（YYYY.M.N，不含 beta 后缀）';
    const reason = node('p', 'small muted');
    let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError && !!serviceMatch('core') && serviceMatch('core').disabled !== true && serviceMatch('core').readonly !== true;
    const valid = () => UPGRADE_VERSION.test(version.value.trim());
    const upgrade = button('升级到指定版本', async () => {
      if (busy || !allowed() || !valid()) { sync(); return; }
      const params = { version: version.value.trim(), confirm: true };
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
    append(p, note('升级前请确认已有完整备份。', 'warning'), append(node('div', 'toolbar'), field('目标 Core 版本（YYYY.M.N）', version), upgrade), reason, output);
    sync(); return p;
  }
  function supervisorChannelPanel() {
    const p = panel('Supervisor 更新通道'); const output = node('div'); const listing = node('div');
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
    append(p, append(node('div', 'toolbar'), refresh), listing, append(node('div', 'toolbar'), field('目标通道', channel), apply), output);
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
        output.replaceChildren(kv([['固定 ID', view.id], ['镜像引用', view.image], ['状态', view.status], ['健康检查', view.health], ['重启次数', number(view.restart_count, 0)], ['分类', view.classification], ['保护 / 原因', view.reason]]), note('仅展示固定身份与状态。'));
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
          await runAt(output, 'container.action', { id, action: act }, `容器${labels[act]}`);
          b.disabled = !allowed();
        }, act === 'stop' ? 'danger-button' : ''); actions.append(b);
      });
    } else actions.append(node('span', 'muted', kind === 'managed' ? 'HA 受管容器由 Supervisor 管理，请在 HA 中操作' : '未识别容器为只读；明确接管为独立容器后才提供启动 / 停止 / 重启'));
    p.append(actions);
    if (kind === 'unknown' || (kind === 'independent' && c.classification !== 'adopted')) {
      const adopt = button('明确接管为独立容器', async () => {
        adopt.disabled = true;
        await runAt(output, 'container.adopt', { id, confirm: true }, '接管独立容器');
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
    const p = panel('独立容器 · 更换固定镜像版本'); const id = String(c.id);
    p.append(note('仅允许替换为已在宿主安装、并经本地 ARM64 策略批准的 repo@sha256:digest。不可使用可变 tag，不自动 pull；其他配置由后端保留。'));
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
    config.value = '只读';
    const form = node('form'); const output = node('div'); const execution = node('div');
    const rollbackReason = note('');
    const rebuild = node('button', '', '应用'); rebuild.type = 'submit';
    let busy = false;
    form.addEventListener('submit', async (event) => {
      event.preventDefault(); if (busy || !S.csrf || !isAllowed(c, 'preview')) return;
      const candidate = image.value.trim();
      if (!candidate) { output.replaceChildren(note('请输入固定镜像 digest。', 'warning')); return; }
      busy = true; rebuild.disabled = true;
      try {
        const result = await runAt(output, 'container.preview', { id, image: candidate }, '检查容器更换镜像影响');
        if (!result || candidate !== image.value.trim()) return;
        const allowed = result.ok === true && result.supported === true && result.can_rebuild === true && validToken(result.token) && result.id === id && result.image === candidate && typeof result.ttl === 'number' && result.ttl > 0;
        if (!allowed) { output.replaceChildren(note(text(result?.reason, '无法应用。'), 'warning')); return; }
        await runAt(execution, 'container.rebuild', { token: result.token }, '独立容器重建');
        syncRollback();
      } finally { busy = false; rebuild.disabled = !isAllowed(c, 'preview') || !S.csrf; }
    });
    const rollback = button('回退配置 / 镜像', async () => {
      const token = S.rollbackTokens.get(id);
      if (!validToken(token)) { syncRollback(); return; }
      const params = { token };
      rollback.disabled = true;
      await runAt(execution, 'container.rollback', params, '容器配置回退');
      for (const [key, value] of S.rollbackTokens) if (value === token) S.rollbackTokens.delete(key);
      syncRollback();
    }, 'danger-button', true);
    function syncRollback() {
      const granted = validToken(S.rollbackTokens.get(id));
      rollback.disabled = !granted || !S.csrf || S.stateError !== '' || dockerAvailable() !== true;
      rollbackReason.textContent = granted ? '' : '回退暂不可用';
    }
    rebuild.disabled = !isAllowed(c, 'preview') || !S.csrf; image.disabled = rebuild.disabled;
    append(form, append(node('div', 'form-grid'), field('已批准镜像版本选择', imageSelect), field('目标固定镜像（ARM64）', image), field('其他配置 · 只读与原因', config)), append(node('div', 'form-actions'), loadImages, rebuild, rollback), rollbackReason, output, execution);
    p.append(form); syncRollback(); return p;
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
        officialOut.replaceChildren(resultBlock(result));
        if (result?.ok === true) officialOut.append(node('pre', 'result-code', safeJSON({ swap_official: data.swap_official, datadisk: data.datadisk, usage: data.usage }, 65536)));
      } catch (error) { officialOut.replaceChildren(note(error.message, 'danger')); }
      finally { officialLoad.disabled = !S.authenticated || !S.csrf; }
    }, 'primary');
    official.append(append(node('div', 'toolbar'), officialLoad), officialOut);
    root.append(p, official);
    const clean = panel('安全清理 · 容器');
    const output = node('div'); const candidates = node('div'); const execution = node('div');
    let busy = false; const checks = [];
    const selectedIds = () => checks.filter((x) => x.input.checked && !x.input.disabled).map((x) => x.id);
    const apply = button('删除', async () => {
      const ids = selectedIds();
      if (busy || !S.csrf || !ids.length || ids.length > 32) return;
      busy = true; apply.disabled = true;
      try {
        const result = await runAt(output, 'disk.preview', { ids }, '检查安全清理影响');
        if (!result || JSON.stringify(ids) !== JSON.stringify(selectedIds())) return;
        const allowed = result.ok === true && validToken(result.token) && Array.isArray(result.ids) && JSON.stringify(result.ids) === JSON.stringify(ids) && typeof result.ttl === 'number' && result.ttl > 0;
        if (!allowed) { output.replaceChildren(note(text(result?.reason, '无法删除。'), 'warning')); return; }
        await runAt(execution, 'disk.clean', { token: result.token }, '安全清理');
      } finally { busy = false; apply.disabled = busy || !S.csrf || !selectedIds().length || selectedIds().length > 32; }
    }, 'danger-button', true);
    const invalidate = () => { apply.disabled = busy || !S.csrf || !selectedIds().length || selectedIds().length > 32; };
    const objects = Array.isArray(S.state?.containers) ? S.state.containers : [];
    const rows = objects.map((c) => {
      const box = input('checkbox'); box.value = text(c.id, '');
      const allowed = c.classification === 'adopted' && c.readonly === false && ['exited', 'created'].includes(c.status) && !capabilities(c).includes('rollback') && /^[a-f0-9]{64}$/.test(c.id) && dockerAvailable() === true && !S.stateError;
      box.disabled = !allowed; box.setAttribute('aria-label', `选择清理 ${text(c.name || c.id)}${allowed ? '' : '，不可选'}`);
      checks.push({ id: c.id, input: box }); box.addEventListener('change', invalidate);
      return [box, c.name || c.id, c.id, statusBadge(c.status), allowed ? '可删除' : '不可选'];
    });
    candidates.append(rows.length ? table(['选择', '对象', '完整 ID', '状态', '保护 / 原因'], rows) : empty('没有容器快照候选，不生成示例对象。'));
    append(clean, candidates, append(node('div', 'actions'), apply), output, execution); invalidate(); root.append(clean);
    root.append(imagesCleanupPanel(), journalPanel(), dockerPrunePanel());
  }

  function dockerPrunePanel() {
    const p = panel('Docker 可回收空间');
    const summary = node('div'); const items = node('div'); const out = node('div'); const execution = node('div');
    let scan = null; let busy = false;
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
    };
    const scanButton = button('刷新', async () => {
      if (busy || !allowed()) return;
      busy = true; sync();
      const result = await runAt(out, 'disk.scan', {}, 'Docker 可回收空间扫描');
      busy = false;
      scan = result?.ok === true && validToken(result.token) && typeof result.ttl === 'number' && result.ttl > 0 && Array.isArray(result.items) ? { ...result, expires_at: Date.now() + result.ttl * 1000 } : null;
      draw(); sync();
    }, 'primary');
    const clean = button('清理构建缓存与未引用镜像', async () => {
      if (!approved || Date.now() >= approved.expires || !scan) { invalidate(); return; }
      const params = { token: approved.token, confirm: true };
      if (!approved || Date.now() >= approved.expires) { invalidate(); return; }
      busy = true; sync();
      try {
        const result = await runAt(execution, 'disk.prune', params, 'Docker 构建缓存与未引用镜像清理');
        if (result && typeof result === 'object') {
          const status = outcome(result);
          const before = obj(result.usage_before); const after = obj(result.usage_after);
          execution.prepend(note(status === 'completed' ? `已清理 ${list(result.removed).length} 项 · 释放 ${bytesLabel(result.freed_bytes)}` : text(result.reason, '清理未完成，请刷新后重试。'), status === 'completed' ? '' : 'warning'));
        }
      } finally { busy = false; sync(); }
      scan = null; draw();
    }, 'danger-button', true);
    function sync() {
      scanButton.disabled = busy || !allowed();
      clean.disabled = busy || !allowed() || !scan || !validToken(scan.token);
    }
    append(p, append(node('div', 'toolbar'), scanButton), summary, items, out, append(node('div', 'actions'), clean), execution);
    sync(); draw(); if (allowed()) scanButton.click();
    return p;
  }

  function imagesCleanupPanel() {
    const p = panel('镜像清理');
    const summary = node('div'); const out = node('div'); const candidates = node('div'); const execution = node('div');
    let rows = []; let busy = false; let checks = [];
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError && dockerAvailable() === true;
    const selectedIds = () => checks.filter((x) => x.input.checked && !x.input.disabled).map((x) => x.id);
    function invalidate() { apply.disabled = busy || !allowed() || !selectedIds().length || selectedIds().length > 32; }
    function draw() {
      checks = [];
      const tableRows = rows.map((r) => {
        const box = input('checkbox'); box.value = String(r.id);
        const selectable = r.protected !== true && /^sha256:[a-f0-9]{64}$/.test(String(r.id));
        box.disabled = !selectable || !allowed();
        box.setAttribute('aria-label', `选择清理镜像 ${text(list(r.tags)[0] || r.id)}${selectable ? '' : '，受保护不可选'}`);
        checks.push({ id: String(r.id), input: box }); box.addEventListener('change', invalidate);
        return [box, list(r.tags).join('\n') || '（无标签 · dangling）', String(r.id), bytesLabel(r.size_bytes), bytesLabel(r.shared_bytes), r.protected === true ? '受保护' : '可删除'];
      });
      candidates.replaceChildren(tableRows.length ? table(['选择', '标签', '镜像 ID', '大小', '共享', '保护 / 原因'], tableRows) : empty('尚未读取镜像清单，或引擎未返回镜像。'));
    }
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
      summary.replaceChildren();
      try {
        const result = await action('images.list', {}, '镜像清单');
        if (result?.ok === true && Array.isArray(result.images)) {
          rows = result.images.slice(0, 256).map((r) => obj(r));
          summary.replaceChildren(kv([['镜像层总占用', bytesLabel(result.layers_bytes)], ['未保护镜像可回收（估算）', bytesLabel(result.reclaimable_bytes)]]));
        } else { rows = []; summary.replaceChildren(resultBlock(result)); }
      } catch (error) { rows = []; summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); draw(); }
    }
    const loadButton = button('刷新', load, '', true);
    const apply = button('删除', async () => {
      const ids = selectedIds();
      if (busy || !allowed() || !ids.length || ids.length > 32) return;
      busy = true; sync();
      try {
        const result = await runAt(out, 'images.preview', { ids }, '检查镜像清理影响');
        if (!result || JSON.stringify(ids) !== JSON.stringify(selectedIds())) return;
        if (result.ok !== true || !validToken(result.token) || !Array.isArray(result.ids) || JSON.stringify(result.ids) !== JSON.stringify(ids) || typeof result.ttl !== 'number' || result.ttl <= 0) {
          out.replaceChildren(note(text(result?.reason, '无法删除。'), 'warning')); return;
        }
        await runAt(execution, 'images.clean', { token: result.token }, '镜像清理');
        await load();
      } finally { busy = false; sync(); }
    }, 'danger-button', true);
    function sync() {
      loadButton.disabled = busy || !allowed();
      apply.disabled = busy || !allowed() || !selectedIds().length || selectedIds().length > 32;
    }
    append(p, append(node('div', 'toolbar'), loadButton), summary, candidates, append(node('div', 'actions'), apply), out, execution);
    sync(); draw(); if (allowed()) load();
    return p;
  }

  function journalPanel() {
    const p = panel('系统日志清理（Journal）');
    const summary = node('div'); const out = node('div'); const execution = node('div');
    let busy = false;
    const allowed = () => !!S.csrf && S.authenticated && !S.stateError;
    const mode = select([['size', '按大小上限（MiB）'], ['time', '按保留天数']]);
    const value = input('number', ''); value.min = '32'; value.max = '4096'; value.step = '1';
    const bounds = () => mode.value === 'size' ? [32, 4096] : [1, 90];
    const validValue = () => { const [lo, hi] = bounds(); return /^\d+$/.test(value.value) && Number(value.value) >= lo && Number(value.value) <= hi; };
    function invalidate() { out.replaceChildren(); sync(); }
    async function load() {
      if (busy || !allowed()) return;
      busy = true; sync();
      summary.replaceChildren();
      try {
        const result = await action('journal.status', {}, 'journal 用量');
        summary.replaceChildren(result?.ok === true ? kv([['当前 journal 占用', bytesLabel(result.usage_bytes)]]) : resultBlock(result));
      } catch (error) { summary.replaceChildren(note(error.message, 'danger')); }
      finally { busy = false; sync(); }
    }
    const loadButton = button('刷新', load, '', true);
    const apply = button('清理', async () => {
      if (busy || !allowed() || !validValue()) return;
      busy = true; sync();
      try {
        const result = await runAt(out, 'journal.preview', { mode: mode.value, value: Number(value.value) }, '检查系统日志清理影响');
        if (!result || result.ok !== true || !validToken(result.token) || typeof result.ttl !== 'number' || result.ttl <= 0) {
          out.replaceChildren(note(text(result?.reason, '无法清理。'), 'warning')); return;
        }
        await runAt(execution, 'journal.clean', { token: result.token, confirm: true }, '系统日志清理');
        await load();
      } finally { busy = false; sync(); }
    }, 'danger-button', true);
    function sync() {
      const [lo, hi] = bounds(); value.min = String(lo); value.max = String(hi);
      loadButton.disabled = busy || !allowed();
      mode.disabled = value.disabled = busy || !allowed();
      apply.disabled = busy || !allowed() || !validValue();
    }
    mode.addEventListener('change', () => { value.value = ''; invalidate(); });
    value.addEventListener('input', invalidate);
    append(p, append(node('div', 'toolbar'), loadButton), summary, append(node('div', 'toolbar'), field('清理方式', mode), field('数值', value), apply), out, execution);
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
  function activeLogSources() { return Array.isArray(S.logs.sources) && S.logs.sources.length ? S.logs.sources : [S.logs.source]; }
  function logSourceLabel(id) { return logSources().find(([source]) => source === id)?.[1] || id; }
  function openLogs(source) { S.logs.source = String(source || 'host'); S.logs.sources = [S.logs.source]; S.logs.paused = false; S.logs.text = ''; S.logs.at = null; location.hash = '#logs'; if (S.page === 'logs') renderPage(); }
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
      busy = true; sync();
      try {
        const result = await runAt(out, 'backups.create', params, '创建备份');
        busy = false; sync();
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
          const result = await runAt(out, 'backups.restore', { slug, confirm: true }, '恢复备份');
          if (result?.ok === true) await load();
        }, 'danger-button', !can() || busy);
        const remove = button('删除', async () => {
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
    createPanel.append(append(node('div', 'form-grid'), field('备份名称', nameInput), field('类型', typeSelect), field('加载项 slug（部分备份）', addonsInput, 'full'), field('目录（部分备份）', foldersInput, 'full')), append(node('div', 'form-actions'), createSubmit), );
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
    p.append(append(node('div', 'toolbar'), field('诊断分区', section), read), out);
    return p;
  }
  function renderLogs(root) {
    const p = panel('日志工作区'); const layout = node('div', 'log-workspace');
    const sources = node('div', 'source-picker');
    sources.append(multiSelect(logSources().map(([id, label]) => [id, label, !logSourceAllowed(id)]), activeLogSources(), (ids) => {
      S.logs.sources = ids; S.logs.source = ids[0]; S.logs.text = ''; S.logs.at = null; S.logs.paused = false; renderPage();
    }, { label: '日志来源', allLabel: '全部来源', key: 'log-sources' }));
    const work = node('div'); const lines = input('number', S.logs.lines); lines.min = '1'; lines.max = String(MAX_LOG_LINES);
    const filter = input('search', S.logs.filter, 128); filter.placeholder = '服务端文本过滤，不执行正则 / 命令';
    const controls = node('form', 'toolbar');
    const submit = node('button', '', '应用过滤'); submit.type = 'submit';
    controls.addEventListener('submit', (event) => {
      event.preventDefault(); const count = Number(lines.value);
      if (!Number.isInteger(count) || count < 1 || count > MAX_LOG_LINES) { announce('日志行数必须为 1–500。'); lines.focus(); return; }
      S.logs.lines = count; S.logs.filter = filter.value; S.logs.text = ''; S.logs.at = null; readLogs(true);
    });
    submit.disabled = !activeLogSources().some(logSourceAllowed) || !S.csrf;
    append(controls, field('关键词 / 级别文本', filter), field('行数（上限 500）', lines, 'compact'), submit);
    const pause = button(S.logs.paused ? '恢复读取' : '暂停读取', () => {
      S.logs.paused = !S.logs.paused; pause.textContent = S.logs.paused ? '恢复读取' : '暂停读取';
      if (!S.logs.paused) readLogs(); updateLogDisplay();
    });
    pause.id = 'logs-pause';
    const follow = button('恢复读取并回到底部跟随', () => { S.logs.paused = false; pause.textContent = '暂停读取'; S.logs.follow = true; const out = $('log-output'); out.scrollTop = out.scrollHeight; updateLogDisplay(); readLogs(); });
    const download = button('下载当前限量日志', async () => {
      if (!S.logs.text) { announce('尚无日志可下载。'); return; }
      const blob = new Blob([`来源：${activeLogSources().filter(logSourceAllowed).map(logSourceLabel).join('、')}\n读取时间：${time(S.logs.at)}\n仅当前过滤 / 限量快照；可能含敏感信息。\n\n${S.logs.text}`], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob); const a = node('a'); a.href = url; a.download = `rock5b-logs-${Date.now()}.txt`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    const out = node('pre', 'log-output'); out.id = 'log-output'; out.tabIndex = 0; out.setAttribute('aria-label', '日志输出（非实时朗读），可滚动；上滚停止尾跟随');
    out.addEventListener('scroll', () => { if (out.scrollHeight - out.scrollTop - out.clientHeight > 32) { S.logs.follow = false; updateLogDisplay(false); } });
    const meta = node('p', 'log-meta'); meta.id = 'log-meta';
    append(work, controls, append(node('div', 'toolbar'), pause, follow, download), out, meta, note('最多 500 行 / 256 KiB，每 2 秒刷新一次。'));
    append(layout, sources, work); p.append(layout); root.append(p);
    const diagnostic = panel('诊断上下文', link('主动进入独立终端 →', 'terminal'));
    diagnostic.append(note('终端默认关闭。HA / Docker 故障只降级对应来源，保留宿主 journal、内核与宿主终端；不自动安装 shell、启动容器或维修。'));
    root.append(diagnostic, diagnosticsPanel()); updateLogDisplay(); if (!S.logs.paused) readLogs();
  }
  async function readLogs(manual = false) {
    const wanted = activeLogSources().filter(logSourceAllowed);
    if (!wanted.length || !S.authenticated || !S.csrf || S.page !== 'logs' || S.logs.busy || (!manual && (S.logs.paused || document.hidden))) return;
    S.logs.busy = true;
    const params = { lines: S.logs.lines, filter: S.logs.filter };
    const generation = S.sessionGeneration;
    const chunks = []; let truncated = false; let at = null;
    try {
      for (const source of wanted) {
        // Background read-only log polls use the action endpoint, but do not flood the task list.
        const response = await api('/api/action', 'POST', { operation: 'logs.read', params: { ...params, source } });
        if (generation !== S.sessionGeneration || !S.authenticated) return;
        const r = obj(response.result);
        if (!response.result || outcome(r) === 'failed') throw new Error(text(r.error || r.reason, `日志读取失败：${source}，未返回有效 result。`));
        if (params.filter !== S.logs.filter || params.lines !== S.logs.lines || (S.logs.paused && !manual) || JSON.stringify(wanted) !== JSON.stringify(activeLogSources().filter(logSourceAllowed))) return;
        const raw = r.ok === true && Array.isArray(r.lines) && r.lines.every((v) => typeof v === 'string') ? r.lines.join('\n') : null;
        if (raw === null) throw new Error(text(r.reason, `N/A · ${source} 没有返回日志文本。`));
        const split = raw.split('\n');
        const encoded = new TextEncoder().encode(split.slice(-MAX_LOG_LINES).join('\n'));
        truncated = truncated || r.truncated === true || encoded.byteLength > MAX_TEXT || split.length > MAX_LOG_LINES;
        const body = new TextDecoder().decode(encoded.slice(-MAX_TEXT));
        chunks.push(wanted.length > 1 ? `=== ${logSourceLabel(source)} ===\n${body}` : body);
        at = Date.now();
      }
      S.logs.text = chunks.join('\n\n'); S.logs.at = at; S.logs.truncated = truncated; updateLogDisplay();
    } catch (error) {
      if (generation !== S.sessionGeneration || !S.authenticated) return;
      if (chunks.length) {
        S.logs.text = `${chunks.join('\n\n')}\n\n=== 读取中断 ===\n${error.message}`;
        S.logs.at = at; S.logs.truncated = truncated; updateLogDisplay();
        if ($('log-meta')) $('log-meta').textContent = `部分来源读取失败：${error.message} · 已保留 ${chunks.length} 个来源的分段`;
      } else if ($('log-output')) {
        $('log-meta').textContent = `读取失败：${error.message}。${S.logs.at ? `保留的旧日志读取于 ${time(S.logs.at)}` : '尚无日志'}`;
        if (!S.logs.text) $('log-output').textContent = `N/A · ${error.message}`;
      }
    } finally { if (generation === S.sessionGeneration) S.logs.busy = false; }
  }
  function updateLogDisplay(replace = true) {
    const out = $('log-output'); if (!out) return;
    const wanted = activeLogSources().filter(logSourceAllowed);
    if (!wanted.length) {
      out.textContent = 'N/A · 后端不支持此日志来源；请求与轮询已禁用，请选择固定来源。';
      $('log-meta').textContent = `${wanted.join('、')} · 只读`; return;
    }
    if (replace) out.textContent = S.logs.text || (S.logs.at !== null ? S.logs.filter ? '已成功读取；当前过滤无匹配日志。' : '已成功读取；此来源当前返回空日志。' : '等待日志读取；无数据不是空日志证明。');
    if (replace && S.logs.follow) out.scrollTop = out.scrollHeight;
    $('log-meta').textContent = `${wanted.map(logSourceLabel).join('、')} · ${S.logs.paused ? '已暂停读取' : '每 2 秒限量轮询'} · ${S.logs.follow ? '尾跟随' : '尾跟随已暂停'} · ${S.logs.at ? `获取于 ${time(S.logs.at)}` : '尚未获取'}${S.logs.truncated ? ' · 已截断：只显示 / 下载限量尾部' : ''}`;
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
  let terminalUI = null;
  function destroyTerminalUI() {
    if (!terminalUI) return;
    try { terminalUI.destroy(); } catch (error) { /* ignore */ }
    terminalUI = null;
  }
  function renderTerminal(root) {
    const t = S.terminal; const p = panel('终端');
    const head = node('div', 'section-heading');
    head.append(node('h2', '', '交互式终端'));
    const standalone = node('a', 'small', '在新页面打开独立终端');
    standalone.href = '/terminal'; standalone.target = '_blank'; standalone.rel = 'noopener';
    head.append(standalone);
    const description = note('支持宿主 root 与运行中的受管/独立容器；会话在后台保留，可多窗口接入、重命名和关闭。终端内容不录制。');
    const mount = node('div', 'terminal-mount'); mount.id = 'terminal-app';
    const loader = node('p', 'small muted', '正在加载终端组件…'); loader.id = 'terminal-loader-status';
    const retry = button('重试加载终端资源', () => { resetTerminalResources(); renderPage(); }, 'small-button'); retry.id = 'terminal-retry'; retry.hidden = true;
    p.append(head, description, mount, loader, retry);
    root.append(p);
    if (S.demo) {
      t.unavailable = '隔离演示不开放真实 PTY；本地 xterm 资源未加载，不请求缺失的 vendor 文件。';
      loader.textContent = t.unavailable;
      mount.replaceChildren(empty(t.unavailable));
      return;
    }
    loadTerminalResources().then((ok) => {
      if (S.page !== 'terminal' || !mount.isConnected) return;
      if (!ok || !window.HaosTerminalUI) {
        const reason = t.unavailable || '终端组件加载失败，可重试加载资源。';
        loader.textContent = reason;
        mount.replaceChildren(empty(reason));
        retry.hidden = false;
        return;
      }
      loader.textContent = '';
      retry.hidden = true;
      destroyTerminalUI();
      terminalUI = window.HaosTerminalUI.mount(mount, {
        csrf: S.csrf,
        initialTarget: t.target || 'host',
        confirmAction: (title, message) => confirmAction(title, message),
        onTargetChange: (value) => { t.target = value; },
        onStatus: (value) => {
          if ($('terminal-loader-status')) $('terminal-loader-status').textContent = '';
          const banner = $('session-terminal');
          if (!banner) return;
          banner.hidden = !/^已连接/.test(value);
          banner.textContent = banner.hidden ? '' : `${value} · 离开此页会断开当前窗口，会话保留在后台`;
        },
      });
      // One-shot deep link: only an explicit "进入容器 / 选择此终端目标" click
      // pins the target; later plain visits attach the latest session again.
      t.target = '';
    });
  }

  function renderSettings(root) {
    const settings = obj(S.state?.settings); const manager = obj(settings.manager);
    const p = panel('管理器与会话');
    // settings = {fields, log_sources, ssh, version, manager:{username, listen, port, protocol}}: no session / log-retention values are collected.
    p.append(kv([['管理器版本', settings.version || settings.manager_version], ['登录身份', manager.username || settings.username || settings.account || (S.demo ? '隔离演示账号' : '独立管理员 · 未提供名称')], ['监听', manager.listen || settings.listen || settings.listen_address || '全部网卡 (0.0.0.0 / ::)'], ['协议', manager.protocol || 'HTTP'], ['端口', manager.port || 58765]]));
    p.append(note('默认账号 admin；首次登录后请修改密码。', 'warning'));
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
    cred.append(credForm, note(editable ? '' : S.demo ? '隔离演示不修改真实凭据。' : '当前后端禁用了账号密码修改。', S.demo ? '' : 'warning'));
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
    if (!editable) portPanel.append(note(S.demo ? '隔离演示不修改真实监听端口。' : '当前管理器后端禁用了监听端口修改；请通过宿主命令行调整后重新访问。', S.demo ? '' : 'warning'));
    root.append(portPanel);

    const tokenPanel = panel('只读监控令牌（HA Lovelace 数据源）');
    const tokenOut = node('div');
    const tokenView = node('p', 'mono result-code');
    tokenView.hidden = true;
    const tokenShow = button('读取令牌', async () => {
      tokenShow.disabled = true; tokenOut.replaceChildren();
      try {
        const result = await api('/api/action', 'POST', { operation: 'metrics.token', params: { action: 'status' } });
        const r = obj(result.result);
        if (r.ok !== true) throw new Error(text(r.reason, '读取失败'));
        const value = text(r.token, '');
        tokenView.hidden = !value; tokenView.textContent = value || '尚未生成令牌。';
      } catch (error) { tokenOut.replaceChildren(note(error.message, 'danger')); }
      finally { tokenShow.disabled = false; }
    }, 'small-button');
    const tokenRotate = button('生成新令牌', () => {
      if (!window.confirm('生成新令牌会使旧令牌立即失效，HA 侧需要更新地址。确认？')) return;
      metricsTokenMutation('rotate');
    }, 'small-button');
    const tokenRevoke = button('撤销令牌', () => {
      if (!window.confirm('撤销后 HA 将无法读取监控数据。确认？')) return;
      metricsTokenMutation('revoke');
    }, 'small-button', !editable);
    async function metricsTokenMutation(action) {
      tokenShow.disabled = tokenRotate.disabled = tokenRevoke.disabled = true; tokenOut.replaceChildren();
      try {
        const result = await api('/api/action', 'POST', { operation: 'metrics.token', params: { action } });
        const r = obj(result.result);
        if (r.ok !== true) throw new Error(text(r.reason, '操作未完成'));
        const value = text(r.token, '');
        tokenView.hidden = !value; tokenView.textContent = value || '令牌已撤销。';
        tokenOut.replaceChildren(note(action === 'rotate' ? '新令牌已生成；旧令牌已失效。' : '令牌已撤销。'));
      } catch (error) { tokenOut.replaceChildren(note(error.message, 'danger')); }
      finally { tokenShow.disabled = tokenRevoke.disabled = false; tokenRotate.disabled = false; }
    }
    tokenPanel.append(
      note('用该令牌构造只读地址：http://<板子IP>:<端口>/api/public/metrics?token=<令牌>，在 HA 的 configuration.yaml 用 rest + template 平台轮询生成传感器；仅提供 CPU / GPU / NPU / 温度 / 风扇 / 磁盘等只读指标，不能执行任何维护操作。'),
      append(node('div', 'form-actions'), tokenShow, tokenRotate, tokenRevoke), tokenView, tokenOut);
    root.append(tokenPanel);

    const audit = panel('操作审计'); const records = list(settings.audit || settings.audit_events);
    audit.append(records.length ? table(['时间', '对象 / 动作', '实际结果', '说明'], records.slice(0, 50).map((r) => [time(r.time || r.timestamp), `${text(r.target)} / ${opLabel(r.operation)}`, statusBadge(r.status), text(r.reason || r.message)])) : empty('N/A · 后端未提供审计。顶部任务仅是本次会话的响应记录，不冒充持久审计。'));
    root.append(audit);
    if (S.demo) {
      const demo = panel('隔离演示 · 故障场景');
      demo.append(note('仅演示后端支持 demo.scenario。此控件不在真实会话出现，不停止真实 HA / Docker。'));
      const scenario = select([['normal', '正常场景'], ['ha-offline', 'HA / Core 不可达'], ['cli-offline', 'CLI 不可达'], ['supervisor-offline', 'Supervisor 不可达'], ['docker-offline', 'Docker 不可达'], ['metrics-offline', '指标采集不可达'], ['metrics-recovered', '指标采集恢复'], ['npu-partial', 'NPU 缺核'], ['rebuild-failure', '独立容器重建失败'], ['uninitialized', '未初始化入口'], ['login', '只读登录入口']]);
      const output = node('div'); const apply = button('切换演示场景', async () => {
        apply.disabled = true;
        const result = await runAt(output, 'demo.scenario', { name: scenario.value }, '演示场景切换');
        if (result?.ok === true) { await bootstrap(); if (S.authenticated) { await fetchState(false); await fetchMetrics(); } }
        apply.disabled = !S.csrf;
      }, 'primary', !S.csrf);
      append(demo, append(node('div', 'toolbar'), field('演示场景', scenario), apply), output); root.append(demo);
    }
  }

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
  window.addEventListener('pagehide', () => { disposeSSH?.(); disposeSSH = null; S.active = false; destroyTerminalUI(); });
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
