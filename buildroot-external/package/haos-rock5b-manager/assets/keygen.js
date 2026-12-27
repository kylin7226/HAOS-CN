(function () {
  'use strict';
  const encoder = new TextEncoder();

  function bytes(value) {
    if (typeof value === 'string') return encoder.encode(value);
    return new Uint8Array(value);
  }

  function concat(parts) {
    const items = parts.map(bytes);
    const total = items.reduce((sum, item) => sum + item.length, 0);
    const result = new Uint8Array(total);
    let offset = 0;
    for (const item of items) { result.set(item, offset); offset += item.length; }
    return result;
  }

  function u32(value) {
    return new Uint8Array([(value >>> 24) & 255, (value >>> 16) & 255, (value >>> 8) & 255, value & 255]);
  }

  function sshString(value) {
    const data = bytes(value);
    return concat([u32(data.length), data]);
  }

  function base64(data) {
    const items = bytes(data);
    let text = '';
    for (let i = 0; i < items.length; i += 8192) {
      text += String.fromCharCode.apply(null, Array.from(items.subarray(i, i + 8192)));
    }
    return btoa(text);
  }

  function wrap(value, size) {
    const lines = [];
    for (let i = 0; i < value.length; i += size) lines.push(value.slice(i, i + size));
    return lines.join('\n');
  }

  async function generateEd25519(comment) {
    const nacl = globalThis.nacl;
    if (!nacl?.sign || typeof nacl.sign.keyPair !== 'function') {
      throw new Error('密钥生成组件未加载；请刷新页面重试。');
    }
    const clean = String(comment || 'haos-rock5b').replace(/[^A-Za-z0-9_.@-]/g, '').slice(0, 80) || 'haos-rock5b';
    const pair = nacl.sign.keyPair();
    const secret = pair.secretKey;
    const pubRaw = pair.publicKey;
    if (!(secret instanceof Uint8Array) || secret.length !== 64 || !(pubRaw instanceof Uint8Array) || pubRaw.length !== 32
        || !pubRaw.every((value, index) => secret[index + 32] === value)) {
      secret?.fill?.(0);
      throw new Error('密钥生成组件返回的密钥格式不正确；未生成任何密钥。');
    }
    const check = new Uint8Array(crypto.getRandomValues(new Uint32Array(1)).buffer);
    let privateSection = concat([check, check, sshString('ssh-ed25519'), sshString(pubRaw), sshString(secret), sshString(clean)]);
    let pad = 1;
    while (privateSection.length % 8 !== 0) {
      privateSection = concat([privateSection, new Uint8Array([pad])]);
      pad += 1;
    }
    const pubBlob = concat([sshString('ssh-ed25519'), sshString(pubRaw)]);
    const body = concat([encoder.encode('openssh-key-v1\0'), sshString('none'), sshString('none'),
      sshString(new Uint8Array(0)), u32(1), sshString(pubBlob), sshString(privateSection)]);
    const result = {
      publicKey: 'ssh-ed25519 ' + base64(pubBlob) + ' ' + clean,
      privateKey: '-----BEGIN OPENSSH PRIVATE KEY-----\n' + wrap(base64(body), 70) + '\n-----END OPENSSH PRIVATE KEY-----\n',
      comment: clean
    };
    secret.fill(0); privateSection.fill(0); body.fill(0);
    return result;
  }

  globalThis.HAOSKeyGen = { generateEd25519: generateEd25519 };
})();
