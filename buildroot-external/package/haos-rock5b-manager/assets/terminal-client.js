(function () {
  'use strict';

  const REASONS = {
    ticket: '终端授权已失效，请重新连接',
    confirm: '终端授权缺少确认',
    target: '终端目标无效',
    owner: '终端身份无效',
    limit: '终端会话数量已达上限（最多 5 个）',
    container_missing: '容器不存在或信息不可读',
    container_not_running: '容器未运行，请先启动容器',
    container_unmanaged: '容器身份未经确认，不允许进入终端',
    container_identity: '容器身份无效',
    session: '终端会话不存在或无权访问',
    session_missing: '终端会话不存在或已结束',
    session_closed: '终端会话已结束',
    slow: '终端输出积压，当前窗口已暂停',
    unavailable: '维护服务不可用，请稍后重试',
    title: '会话名称无效',
  };
  const FONT_MIN = 11;
  const FONT_MAX = 20;
  const KEY_ITEMS = [
    ['Esc', '\u001b'], ['Tab', '\t'], ['Ctrl+C', '\u0003'], ['Ctrl+D', '\u0004'],
    ['Ctrl+Z', '\u001a'], ['Ctrl+L', '\u000c'], ['↑', '\u001b[A'], ['↓', '\u001b[B'],
    ['←', '\u001b[D'], ['→', '\u001b[C'], ['Home', '\u001b[H'], ['End', '\u001b[F'],
    ['PgUp', '\u001b[5~'], ['PgDn', '\u001b[6~'], ['-', '-'], ['/', '/'], ['|', '|'],
    ['~', '~'], ['_', '_'],
  ];

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function button(text, className, onClick) {
    const node = el('button', className || '', text);
    node.type = 'button';
    node.addEventListener('click', onClick);
    return node;
  }

  function loadFontSize() {
    try {
      const value = Number(localStorage.getItem('haos.terminal.fontSize'));
      if (Number.isFinite(value) && value >= FONT_MIN && value <= FONT_MAX) return Math.round(value);
    } catch (error) { /* storage may be unavailable */ }
    return 13;
  }

  function saveFontSize(value) {
    try { localStorage.setItem('haos.terminal.fontSize', String(value)); } catch (error) { /* ignore */ }
  }

  function mount(container, options) {
    options = options || {};
    const confirmAction = options.confirmAction || ((title, message) => Promise.resolve(window.confirm(`${title}\n\n${message}`)));
    const root = el('div', 'terminal-app' + (options.standalone ? ' standalone' : ''));
    const tabs = el('div', 'terminal-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', '终端会话列表');
    const targetSelect = el('select', 'terminal-target');
    targetSelect.id = 'terminal-target';
    targetSelect.setAttribute('aria-label', '终端目标');
    const newBtn = button('新建会话', 'primary', () => { createSession(); });
    newBtn.id = 'terminal-new';
    const top = el('div', 'terminal-top');
    top.append(tabs, targetSelect, newBtn);
    const detachBtn = button('断开连接', '', () => { detach(); });
    detachBtn.id = 'terminal-detach';
    const closeBtn = button('关闭会话', 'danger-button', () => { closeActive(); });
    closeBtn.id = 'terminal-close-session';
    const renameBtn = button('重命名', '', () => { renameActive(); });
    renameBtn.id = 'terminal-rename';
    const fullBtn = button('全屏', '', () => { toggleFullscreen(); });
    fullBtn.id = 'terminal-fullscreen';
    const copyBtn = button('复制', '', () => { copySelection(); });
    copyBtn.id = 'terminal-copy';
    const pasteBtn = button('粘贴', '', () => { openPaste(); });
    pasteBtn.id = 'terminal-paste';
    const fontDec = button('字号-', '', () => { changeFont(-1); });
    fontDec.id = 'terminal-font-dec';
    const fontInc = button('字号+', '', () => { changeFont(1); });
    fontInc.id = 'terminal-font-inc';
    const ctrlCBtn = button('Ctrl+C', '', () => { sendSignal('INT'); });
    ctrlCBtn.id = 'terminal-ctrl-c';
    const killBtn = button('结束进程', '', () => { sendSignal('TERM'); });
    killBtn.id = 'terminal-kill';
    const keybarToggle = button('快捷键', '', () => { toggleKeybar(); });
    keybarToggle.id = 'terminal-keybar-toggle';
    keybarToggle.setAttribute('aria-expanded', 'true');
    const actions = el('div', 'terminal-actions');
    actions.append(detachBtn, closeBtn, renameBtn, fullBtn, copyBtn, pasteBtn, fontDec, fontInc, ctrlCBtn, killBtn, keybarToggle);
    const status = el('div', 'terminal-status', '正在准备终端…');
    status.id = 'terminal-status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const viewport = el('div', 'terminal-viewport');
    viewport.id = 'terminal-viewport';
    const placeholder = el('div', 'terminal-placeholder', '正在准备终端…');
    placeholder.id = 'terminal-placeholder';
    viewport.append(placeholder);
    const keybar = el('div', 'terminal-keybar');
    keybar.id = 'terminal-keybar';
    keybar.setAttribute('role', 'group');
    keybar.setAttribute('aria-label', '常用终端按键');
    KEY_ITEMS.forEach(([label, data]) => {
      const key = button(label, 'terminal-key', () => { sendInput(data); });
      key.setAttribute('data-key', label);
      keybar.append(key);
    });
    const pastePanel = el('div', 'terminal-paste-panel');
    pastePanel.id = 'terminal-paste-panel';
    pastePanel.hidden = true;
    const pasteInput = el('textarea', 'terminal-paste-input');
    pasteInput.id = 'terminal-paste-input';
    pasteInput.setAttribute('aria-label', '待粘贴文本');
    pasteInput.placeholder = '在此粘贴文本（支持多行），然后点击发送到终端';
    const pasteSend = button('发送到终端', 'primary', () => { sendPasted(); });
    pasteSend.id = 'terminal-paste-send';
    const pasteCancel = button('取消', '', () => { closePaste(); });
    pasteCancel.id = 'terminal-paste-cancel';
    const pasteActions = el('div', 'terminal-paste-actions');
    pasteActions.append(pasteSend, pasteCancel);
    pastePanel.append(pasteInput, pasteActions);
    const note = el('p', 'terminal-note muted small', '会话由宿主 root 维护服务保留；断开连接不会结束进程，空闲 30 分钟后自动回收；最多同时保留 5 个会话。');
    root.append(top, actions, status, viewport, keybar, pastePanel, note);
    container.replaceChildren(root);

    const state = {
      targets: [],
      sessions: [],
      activeId: '',
      sessionId: '',
      target: options.initialTarget || 'host',
      title: '',
      ws: null,
      ready: false,
      connecting: false,
      switching: false,
      intentional: false,
      generation: 0,
      disposed: false,
      reconnectTimer: 0,
      reconnectDeadline: 0,
      pollTimer: 0,
      lastResize: '',
      fontSize: loadFontSize(),
      keybarVisible: true,
    };
    let term = null;
    let fit = null;
    let fitTimer = 0;
    let resizeObserver = null;
    let placeholderTimer = 0;

    function requestJson(url, method, body) {
      const init = { method: method || 'GET', credentials: 'same-origin', cache: 'no-store', headers: {} };
      if (init.method === 'POST') {
        init.headers['Content-Type'] = 'application/json';
        if (options.csrf) init.headers['X-CSRF-Token'] = options.csrf;
        init.body = JSON.stringify(body || {});
      }
      return fetch(url, init).then(async (response) => {
        let data = {};
        try { data = await response.json(); } catch (error) { data = {}; }
        if (!response.ok) {
          const message = typeof data.error === 'string' && data.error ? data.error : `请求失败（${response.status}）`;
          throw new Error(message);
        }
        return data;
      });
    }

    function setStatus(text) {
      status.textContent = String(text || '');
      if (options.onStatus) options.onStatus(status.textContent);
    }

    function setPlaceholder(text) {
      placeholder.textContent = String(text || '');
      placeholder.hidden = false;
    }

    function hidePlaceholder() {
      placeholder.hidden = true;
    }

    function targetLabel(identity) {
      const found = state.targets.find((item) => item.id === identity);
      if (found) return found.label || found.id;
      if (identity === 'host') return '宿主（root）';
      if (typeof identity === 'string' && identity.length === 64) return `容器 ${identity.slice(0, 12)}`;
      return identity || '未知目标';
    }

    function updateControls() {
      const connected = !!(state.ws && state.ws.readyState === WebSocket.OPEN && state.ready);
      const busy = state.connecting;
      detachBtn.disabled = !connected || busy;
      closeBtn.disabled = !state.activeId || busy;
      renameBtn.disabled = !state.activeId || busy;
      pasteBtn.disabled = !connected || busy;
      ctrlCBtn.disabled = !connected || busy;
      killBtn.disabled = !connected || busy;
      newBtn.disabled = busy;
      targetSelect.disabled = busy;
    }

    function renderTabs() {
      tabs.replaceChildren();
      if (!state.sessions.length) {
        tabs.append(el('span', 'terminal-tabs-empty muted small', '暂无会话'));
        return;
      }
      state.sessions.forEach((session) => {
        const active = session.id === state.activeId;
        const tab = el('div', 'terminal-tab' + (active ? ' active' : ''));
        const main = button(session.title || targetLabel(session.target), 'terminal-tab-main', () => { attachSession(session.id); });
        main.setAttribute('role', 'tab');
        main.setAttribute('aria-selected', active ? 'true' : 'false');
        main.title = `目标：${targetLabel(session.target)}${session.attached ? ` · ${session.attached} 个窗口已连接` : ''}`;
        const close = button('×', 'terminal-tab-close', (event) => {
          event.stopPropagation();
          closeSession(session.id);
        });
        close.setAttribute('aria-label', `关闭会话 ${session.title || session.target}`);
        close.title = '关闭会话并结束其中的进程';
        tab.append(main, close);
        tabs.append(tab);
      });
    }

    function populateTargets() {
      targetSelect.replaceChildren();
      state.targets.forEach((item) => {
        const option = el('option', '', item.label || item.id);
        option.value = item.id;
        targetSelect.append(option);
      });
      if (!state.targets.some((item) => item.id === state.target)) {
        state.target = state.targets.length ? state.targets[0].id : 'host';
      }
      targetSelect.value = state.target;
    }

    async function refreshTargets() {
      const data = await requestJson('/api/terminal/targets', 'GET');
      const list = data.result && Array.isArray(data.result.targets) ? data.result.targets : [];
      state.targets = list;
      populateTargets();
    }

    async function refreshSessions(silent) {
      try {
        const data = await requestJson('/api/terminal/sessions', 'GET');
        const list = data.result && Array.isArray(data.result.sessions) ? data.result.sessions : [];
        state.sessions = list;
        if (state.activeId && !state.ws && !list.some((item) => item.id === state.activeId)) {
          state.activeId = '';
          state.title = '';
        }
        renderTabs();
        updateControls();
        return list;
      } catch (error) {
        if (!silent) setStatus(`会话列表读取失败：${error.message}`);
        return state.sessions;
      }
    }

    function ensureTerminal() {
      if (term) return true;
      if (!window.Terminal || !window.FitAddon || !window.FitAddon.FitAddon) {
        setStatus('终端组件未加载，请刷新页面或重试加载资源');
        setPlaceholder('终端组件未加载；请刷新页面重试。');
        return false;
      }
      term = new window.Terminal({
        cursorBlink: true,
        fontSize: state.fontSize,
        fontFamily: 'ui-monospace, "SFMono-Regular", Consolas, "Liberation Mono", monospace',
        scrollback: 5000,
        convertEol: false,
        screenReaderMode: true,
        theme: {
          background: '#0b1017',
          foreground: '#e8eef5',
          cursor: '#6fd3ec',
          cursorAccent: '#0b1017',
          selectionBackground: '#2b5a6d',
        },
      });
      fit = new window.FitAddon.FitAddon();
      term.loadAddon(fit);
      term.open(viewport);
      term.onData((data) => { sendInput(data); });
      term.onResize(({ cols, rows }) => { sendResize(cols, rows); });
      if (window.ResizeObserver) {
        resizeObserver = new ResizeObserver(() => { fitSoon(); });
        resizeObserver.observe(viewport);
      }
      window.addEventListener('resize', fitSoon);
      document.addEventListener('fullscreenchange', onFullscreenChange);
      fitSoon();
      return true;
    }

    function fitNow() {
      if (state.disposed || !term || !fit) return;
      try { fit.fit(); } catch (error) { /* viewport may be hidden */ }
      if (state.ws && state.ws.readyState === WebSocket.OPEN && state.ready) {
        sendResize(term.cols, term.rows);
      }
    }

    function fitSoon() {
      if (state.disposed) return;
      window.clearTimeout(fitTimer);
      fitTimer = window.setTimeout(() => { fitTimer = 0; fitNow(); }, 80);
    }

    function onFullscreenChange() {
      if (!document.fullscreenElement) root.classList.remove('terminal-maximized');
      fitSoon();
    }

    function clearReconnect() {
      if (state.reconnectTimer) {
        window.clearTimeout(state.reconnectTimer);
        state.reconnectTimer = 0;
      }
    }

    function closeCurrentSocket(intentional) {
      state.intentional = !!intentional;
      const ws = state.ws;
      state.ws = null;
      state.ready = false;
      state.generation += 1;
      clearReconnect();
      if (ws) {
        try { ws.close(1000); } catch (error) { /* already closed */ }
      }
      updateControls();
    }

    function sendInput(data) {
      if (typeof data !== 'string' || !data) return;
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN || !state.ready) return;
      if (state.ws.bufferedAmount > 1024 * 1024) {
        setStatus('终端输入积压超过上限，请稍候再输入。');
        return;
      }
      state.ws.send(JSON.stringify({ type: 'input', data }));
    }

    function sendResize(cols, rows) {
      if (!Number.isInteger(cols) || !Number.isInteger(rows) || cols < 2 || rows < 2) return;
      const signature = `${cols}x${rows}`;
      if (signature === state.lastResize) return;
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN || !state.ready) return;
      state.lastResize = signature;
      state.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
    }

    function sendSignal(signal) {
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN || !state.ready) {
        setStatus('当前未连接终端，无法发送信号。');
        return;
      }
      state.ws.send(JSON.stringify({ type: 'signal', signal }));
      setStatus(signal === 'INT' ? '已发送 Ctrl+C（SIGINT）。' : '已发送结束进程信号（SIGTERM）。');
    }

    function refusalText(prefix, code, message) {
      const reason = REASONS[code] || '无法连接终端';
      const detail = message || reason;
      return detail.includes(reason) ? `${prefix}：${detail}` : `${prefix}：${reason}：${detail}`;
    }

    function handleFailure(message, code) {
      state.ready = false;
      state.connecting = false;
      closeCurrentSocket(true);
      const text = refusalText('无法连接', code, message);
      setStatus(text);
      setPlaceholder(text);
      if (code === 'session_missing' || code === 'session_closed') {
        state.activeId = '';
        state.title = '';
        renderTabs();
        refreshSessions(true);
      }
      updateControls();
    }

    function handleMessage(raw, generation) {
      if (generation !== state.generation || state.disposed) return;
      let message = null;
      try { message = JSON.parse(raw); } catch (error) { message = null; }
      if (!message || typeof message !== 'object') {
        setStatus('收到无法识别的终端数据，连接已关闭。');
        closeCurrentSocket(true);
        return;
      }
      if (message.type === 'attached') {
        setStatus('正在接入会话…');
        return;
      }
      if (message.type === 'ready') {
        // The server replays the session buffer after ready; clear the shared
        // xterm first so switching or reconnecting never mixes sessions.
        if (term) { try { term.reset(); } catch (error) { /* ignore */ } }
        state.sessionId = typeof message.session === 'string' ? message.session : '';
        state.activeId = state.sessionId;
        state.target = typeof message.target === 'string' ? message.target : state.target;
        state.title = typeof message.title === 'string' && message.title ? message.title : targetLabel(state.target);
        state.ready = true;
        state.connecting = false;
        state.reconnectDeadline = 0;
        state.lastResize = '';
        hidePlaceholder();
        if (state.sessionId && !state.sessions.some((item) => item.id === state.sessionId)) {
          state.sessions.push({
            id: state.sessionId, target: state.target, title: state.title,
            attached: Number(message.attached) || 1, alive: true,
          });
        }
        renderTabs();
        updateControls();
        setStatus(`已连接：${state.title}（${targetLabel(state.target)}）`);
        fitSoon();
        window.setTimeout(() => {
          if (state.disposed || !term) return;
          fitNow();
          try { term.focus(); } catch (error) { /* ignore */ }
        }, 60);
        if (term) sendResize(term.cols, term.rows);
        refreshSessions(true);
        return;
      }
      if (message.type === 'output') {
        if (term && typeof message.data === 'string') {
          try { term.write(message.data); } catch (error) { /* ignore */ }
        }
        return;
      }
      if (message.type === 'pong') return;
      if (message.type === 'closed') {
        const reason = typeof message.reason === 'string' && message.reason ? message.reason : '会话已结束';
        state.ready = false;
        state.connecting = false;
        state.sessionId = '';
        state.activeId = '';
        state.title = '';
        closeCurrentSocket(true);
        setStatus(`会话已结束：${reason}`);
        setPlaceholder('会话已结束；可点击“新建会话”重新打开。');
        renderTabs();
        updateControls();
        refreshSessions(true);
        return;
      }
      if (message.error) {
        handleFailure(typeof message.error === 'string' ? message.error : '', typeof message.code === 'string' ? message.code : '');
        return;
      }
      setStatus('收到无法识别的终端数据，连接已关闭。');
      closeCurrentSocket(true);
    }

    function handleClose(event, generation) {
      if (generation !== state.generation || state.disposed || state.intentional) return;
      state.ws = null;
      state.ready = false;
      if (!state.switching) state.connecting = false;
      updateControls();
      if (state.activeId) {
        scheduleReconnect();
      } else {
        setStatus(`连接已断开（${event && event.code ? event.code : '网络异常'}）；可点击“新建会话”重试。`);
        setPlaceholder('连接已断开；可点击“新建会话”重试。');
      }
    }

    function scheduleReconnect() {
      if (state.disposed || !state.activeId) return;
      const now = Date.now();
      if (!state.reconnectDeadline) state.reconnectDeadline = now + 30000;
      if (now >= state.reconnectDeadline) {
        state.reconnectDeadline = 0;
        state.activeId = '';
        state.title = '';
        renderTabs();
        updateControls();
        setStatus('连接已断开，自动恢复超时；请从会话列表重新接入或新建会话。');
        setPlaceholder('连接已断开；请从会话列表重新接入或新建会话。');
        return;
      }
      clearReconnect();
      setStatus('连接已断开，正在自动恢复会话…');
      const identity = state.activeId;
      state.reconnectTimer = window.setTimeout(async () => {
        state.reconnectTimer = 0;
        if (state.disposed || !state.activeId || state.activeId !== identity) return;
        try {
          const data = await requestJson('/api/terminal/grant', 'POST', { session: identity, target: state.target, confirm: true });
          if (state.disposed || !state.activeId || state.activeId !== identity || !data.ticket) return;
          openSocket(data.ticket, true);
        } catch (error) {
          if (state.disposed || state.activeId !== identity) return;
          const message = String(error.message || '');
          if (message.includes('不存在') || message.includes('已结束') || message.includes('无权') || message.includes('会话无效')) {
            state.activeId = '';
            state.title = '';
            state.reconnectDeadline = 0;
            renderTabs();
            updateControls();
            setStatus(`会话已结束：${message}`);
            setPlaceholder('会话已结束；可点击“新建会话”重新打开。');
            refreshSessions(true);
            return;
          }
          scheduleReconnect();
        }
      }, 1000);
    }

    function openSocket(ticket, reconnecting) {
      closeCurrentSocket(true);
      const generation = ++state.generation;
      state.intentional = false;
      state.connecting = true;
      state.lastResize = '';
      updateControls();
      const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/terminal`);
      state.ws = ws;
      ws.onopen = () => {
        if (generation !== state.generation || state.disposed) {
          try { ws.close(); } catch (error) { /* ignore */ }
          return;
        }
        try { ws.send(JSON.stringify({ ticket })); } catch (error) { handleFailure('无法发送授权', 'closed'); }
      };
      ws.onmessage = (event) => {
        if (typeof event.data !== 'string' || event.data.length > 1024 * 1024) {
          handleFailure('终端数据帧无效或过大', 'closed');
          return;
        }
        handleMessage(event.data, generation);
      };
      ws.onclose = (event) => { handleClose(event, generation); };
      ws.onerror = () => { /* onclose carries the failure */ };
      if (!reconnecting) setStatus('正在连接终端…');
    }

    async function createSession() {
      if (state.connecting || state.disposed) return;
      const target = targetSelect.value || state.target || 'host';
      state.connecting = true;
      updateControls();
      setStatus('等待确认新建终端会话…');
      let confirmed = false;
      try {
        confirmed = await confirmAction('新建终端会话', `将在“${targetLabel(target)}”上打开新的终端会话（root shell）。会话在后台保留，空闲 30 分钟自动回收，最多同时保留 5 个会话；关闭会话会结束其中进程。确认打开？`);
      } catch (error) { confirmed = false; }
      if (!confirmed || state.disposed) {
        state.connecting = false;
        updateControls();
        if (!state.ws && !state.activeId) {
          setStatus('未新建终端会话。');
          setPlaceholder('尚未打开终端会话；选择目标后点击“新建会话”。');
        }
        return;
      }
      state.switching = true;
      state.intentional = false;
      state.reconnectDeadline = 0;
      updateControls();
      setStatus('正在新建终端会话…');
      try {
        const data = await requestJson('/api/terminal/grant', 'POST', { target, confirm: true });
        if (state.disposed) return;
        if (!data.ticket) throw new Error('未获得终端授权');
        state.target = target;
        state.switching = false;
        closeCurrentSocket(true);
        state.connecting = true;
        state.activeId = '';
        state.sessionId = '';
        state.title = '';
        state.ready = false;
        renderTabs();
        updateControls();
        setPlaceholder('正在启动终端会话…');
        openSocket(data.ticket, false);
      } catch (error) {
        if (state.disposed) return;
        state.switching = false;
        state.connecting = false;
        updateControls();
        setStatus(`无法新建会话：${error.message}`);
        if (!state.ws) setPlaceholder(`无法新建会话：${error.message}`);
      }
    }

    async function attachSession(identity) {
      if (state.connecting || state.disposed) return;
      const session = state.sessions.find((item) => item.id === identity);
      if (!session) {
        setStatus('会话不存在或已结束，正在刷新会话列表…');
        await refreshSessions(true);
        return;
      }
      if (state.activeId === identity && state.ws && state.ready) {
        try { term.focus(); } catch (error) { /* ignore */ }
        return;
      }
      state.connecting = true;
      state.switching = true;
      state.intentional = false;
      state.reconnectDeadline = 0;
      updateControls();
      setStatus(`正在接入会话：${session.title || targetLabel(session.target)}…`);
      try {
        const data = await requestJson('/api/terminal/grant', 'POST', { session: identity, target: session.target, confirm: true });
        if (state.disposed) return;
        if (!data.ticket) throw new Error('未获得终端授权');
        state.switching = false;
        closeCurrentSocket(true);
        state.connecting = true;
        state.activeId = identity;
        state.sessionId = identity;
        state.target = session.target;
        state.title = session.title || targetLabel(session.target);
        state.ready = false;
        renderTabs();
        updateControls();
        setPlaceholder('正在接入已有会话…');
        openSocket(data.ticket, true);
      } catch (error) {
        if (state.disposed) return;
        state.switching = false;
        state.connecting = false;
        updateControls();
        setStatus(`无法接入会话：${error.message}`);
        if (!state.ws) setPlaceholder(`无法接入会话：${error.message}`);
        if (String(error.message).includes('不存在') || String(error.message).includes('已结束')) {
          refreshSessions(true);
        }
      }
    }

    function detach() {
      if (!state.ws && !state.connecting) {
        setStatus('当前没有活动连接。');
        return;
      }
      closeCurrentSocket(true);
      state.connecting = false;
      state.ready = false;
      updateControls();
      renderTabs();
      setStatus('已断开连接；会话仍在后台保留，可从会话列表重新接入。');
    }

    async function closeSession(identity) {
      const session = state.sessions.find((item) => item.id === identity);
      const title = session ? (session.title || targetLabel(session.target)) : '终端会话';
      const confirmed = await confirmAction('关闭终端会话', `关闭终端会话“${title}”？会话中的进程将结束，无法恢复。`);
      if (!confirmed) return;
      try {
        await requestJson('/api/terminal/close', 'POST', { session: identity });
      } catch (error) {
        setStatus(`关闭会话失败：${error.message}`);
        return;
      }
      if (state.activeId === identity) {
        closeCurrentSocket(true);
        state.activeId = '';
        state.sessionId = '';
        state.title = '';
        state.ready = false;
        state.connecting = false;
      }
      state.sessions = state.sessions.filter((item) => item.id !== identity);
      renderTabs();
      updateControls();
      setStatus(`已关闭会话：${title}`);
      if (!state.sessions.length) setPlaceholder('会话已关闭；可点击“新建会话”重新打开。');
      await refreshSessions(true);
    }

    function closeActive() {
      if (!state.activeId) {
        setStatus('请先选择一个会话。');
        return;
      }
      closeSession(state.activeId);
    }

    async function renameActive() {
      if (!state.activeId) {
        setStatus('请先选择一个会话。');
        return;
      }
      const current = state.title || targetLabel(state.target);
      const title = window.prompt('会话名称（1–40 个字符）', current);
      if (title === null) return;
      try {
        const data = await requestJson('/api/terminal/rename', 'POST', { session: state.activeId, title });
        const saved = data.result && typeof data.result.title === 'string' ? data.result.title : title.trim();
        state.title = saved;
        state.sessions = state.sessions.map((item) => item.id === state.activeId ? { ...item, title: saved } : item);
        renderTabs();
        setStatus(`会话已重命名为：${saved}`);
      } catch (error) {
        setStatus(`重命名失败：${error.message}`);
      }
    }

    function toggleFullscreen() {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
        return;
      }
      if (root.classList.contains('terminal-maximized')) {
        root.classList.remove('terminal-maximized');
        fitSoon();
        return;
      }
      root.classList.add('terminal-maximized');
      if (typeof root.requestFullscreen === 'function') {
        root.requestFullscreen().catch(() => { /* CSS fallback keeps fullscreen */ });
      }
      fitSoon();
    }

    function copySelection() {
      if (!term) {
        setStatus('终端尚未加载，无法复制。');
        return;
      }
      const selected = term.getSelection();
      if (!selected) {
        setStatus('请先选中要复制的文本。');
        return;
      }
      const fallback = () => {
        const area = document.createElement('textarea');
        area.value = selected;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.append(area);
        area.select();
        let ok = false;
        try { ok = document.execCommand('copy'); } catch (error) { ok = false; }
        area.remove();
        setStatus(ok ? '已复制到剪贴板。' : '复制失败；请手动选中文本复制。');
      };
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        navigator.clipboard.writeText(selected).then(() => setStatus('已复制到剪贴板。')).catch(fallback);
      } else {
        fallback();
      }
    }

    function openPaste() {
      if (!state.ws || !state.ready) {
        setStatus('当前未连接终端，无法粘贴。');
        return;
      }
      pastePanel.hidden = false;
      pasteInput.value = '';
      pasteInput.focus();
      if (navigator.clipboard && typeof navigator.clipboard.readText === 'function') {
        navigator.clipboard.readText().then((value) => {
          if (value && !pasteInput.value) pasteInput.value = value;
        }).catch(() => {});
      }
    }

    function closePaste() {
      pastePanel.hidden = true;
      pasteInput.value = '';
    }

    function sendPasted() {
      const value = pasteInput.value;
      if (!value) {
        setStatus('粘贴框为空；请先粘贴文本。');
        pasteInput.focus();
        return;
      }
      if (!state.ws || !state.ready) {
        setStatus('当前未连接终端，无法发送粘贴内容。');
        return;
      }
      if (typeof term.paste === 'function') term.paste(value);
      else sendInput(value);
      closePaste();
      try { term.focus(); } catch (error) { /* ignore */ }
      setStatus('已发送粘贴内容到终端。');
    }

    function changeFont(delta) {
      const next = Math.min(FONT_MAX, Math.max(FONT_MIN, state.fontSize + delta));
      if (next === state.fontSize) {
        setStatus(`字号已到边界（${FONT_MIN}–${FONT_MAX}）。`);
        return;
      }
      state.fontSize = next;
      saveFontSize(next);
      if (term) {
        term.options.fontSize = next;
        fitSoon();
      }
      setStatus(`终端字号：${next}px`);
    }

    function toggleKeybar() {
      state.keybarVisible = !state.keybarVisible;
      keybar.hidden = !state.keybarVisible;
      keybarToggle.setAttribute('aria-expanded', state.keybarVisible ? 'true' : 'false');
      fitSoon();
    }

    function onTargetChange() {
      state.target = targetSelect.value;
      if (options.onTargetChange) options.onTargetChange(state.target);
    }

    async function init() {
      targetSelect.addEventListener('change', onTargetChange);
      try {
        await refreshTargets();
      } catch (error) {
        setStatus(`终端目标读取失败：${error.message}`);
      }
      await refreshSessions(true);
      if (state.disposed) return;
      if (!ensureTerminal()) return;
      // An explicit target (e.g. "进入容器") must land on that target: reuse a
      // live session for it, otherwise create one; plain visits keep attaching
      // the most recent session.
      const wanted = typeof options.initialTarget === 'string' && options.initialTarget ? options.initialTarget : '';
      const match = wanted ? state.sessions.find((item) => item.target === wanted) : null;
      if (match) {
        await attachSession(match.id);
      } else if (wanted) {
        await createSession();
      } else if (state.sessions.length) {
        const latest = state.sessions.slice().sort((a, b) => (Number(b.last_activity) || 0) - (Number(a.last_activity) || 0))[0];
        await attachSession(latest.id);
      } else {
        await createSession();
      }
      if (state.disposed) return;
      state.pollTimer = window.setInterval(() => {
        if (!state.disposed) refreshSessions(true);
      }, 5000);
    }

    function destroy() {
      state.disposed = true;
      state.intentional = true;
      state.generation += 1;
      clearReconnect();
      if (state.pollTimer) {
        window.clearInterval(state.pollTimer);
        state.pollTimer = 0;
      }
      window.clearTimeout(fitTimer);
      window.clearTimeout(placeholderTimer);
      if (state.ws) {
        const ws = state.ws;
        state.ws = null;
        try { ws.close(1000); } catch (error) { /* ignore */ }
      }
      if (resizeObserver) {
        try { resizeObserver.disconnect(); } catch (error) { /* ignore */ }
        resizeObserver = null;
      }
      window.removeEventListener('resize', fitSoon);
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      if (term) {
        try { term.dispose(); } catch (error) { /* ignore */ }
        term = null;
        fit = null;
      }
      root.remove();
    }

    updateControls();
    renderTabs();
    init();

    return { destroy: destroy, element: root, state: state };
  }

  window.HaosTerminalUI = { mount: mount, reasons: REASONS };
})();
