(function () {
  'use strict';

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function loadAsset(tag, path) {
    return new Promise((resolve, reject) => {
      const resource = el(tag);
      const timer = setTimeout(() => reject(new Error('本地终端资源加载超时')), 10000);
      resource.addEventListener('load', () => { clearTimeout(timer); resolve(); }, { once: true });
      resource.addEventListener('error', () => { clearTimeout(timer); reject(new Error('本地 xterm / addon-fit 资源未打包或加载失败')); }, { once: true });
      if (tag === 'script') resource.src = path;
      else { resource.rel = 'stylesheet'; resource.href = path; }
      document.head.append(resource);
    });
  }

  async function ensureVendor() {
    if (typeof window.Terminal !== 'function') await loadAsset('script', '/vendor/xterm.js');
    if (typeof window.FitAddon?.FitAddon !== 'function') await loadAsset('script', '/vendor/addon-fit.js');
    if (!document.querySelector('link[href="/vendor/xterm.css"]')) await loadAsset('link', '/vendor/xterm.css');
    if (typeof window.Terminal !== 'function' || typeof window.FitAddon?.FitAddon !== 'function') {
      throw new Error('本地终端资源未提供要求的 Terminal / FitAddon 接口');
    }
  }

  async function boot() {
    const root = document.getElementById('terminal-root');
    if (!root) return;
    if (!window.HaosTerminalUI) {
      root.replaceChildren(el('p', 'muted', '终端组件未加载，请刷新页面重试。'));
      return;
    }
    try {
      const response = await fetch('/api/bootstrap', { credentials: 'same-origin', cache: 'no-store' });
      const bootstrap = await response.json();
      if (bootstrap.demo) {
        root.replaceChildren(el('p', 'muted', '隔离演示不开放真实宿主终端；真实 PTY 已由隔离测试验证。'));
        return;
      }
      if (!bootstrap.authenticated || typeof bootstrap.csrf !== 'string') {
        const box = el('div', 'terminal-login-hint');
        const message = el('p', 'muted', '当前未登录或登录会话已失效。请返回管理页登录后再打开独立终端。');
        const link = el('a', 'terminal-back', '前往管理页登录');
        link.href = '/';
        box.append(message, link);
        root.replaceChildren(box);
        return;
      }
      await ensureVendor();
      const query = new URLSearchParams(location.search);
      const initialTarget = query.get('target') || 'host';
      const app = window.HaosTerminalUI.mount(root, {
        csrf: bootstrap.csrf,
        standalone: true,
        initialTarget: initialTarget,
        confirmAction: (title, message) => Promise.resolve(window.confirm(`${title}\n\n${message}`)),
      });
      window.addEventListener('pagehide', () => {
        if (app) app.destroy();
      });
    } catch (error) {
      root.replaceChildren(el('p', 'muted', `无法加载终端：${error.message}`));
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
