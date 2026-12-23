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
    if (!globalThis.crypto || !crypto.subtle || typeof crypto.subtle.generateKey !== 'function') {
      throw new Error('当前浏览器不支持 WebCrypto Ed25519；请在本机使用 ssh-keygen 生成并粘贴公钥。');
    }
    const clean = String(comment || 'haos-rock5b').replace(/[^A-Za-z0-9_.@-]/g, '').slice(0, 80) || 'haos-rock5b';
    let pair;
    try {
      pair = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
    } catch (error) {
      throw new Error('当前浏览器不支持 Ed25519 密钥生成；请在本机使用 ssh-keygen -t ed25519 生成并粘贴公钥。');
    }
    const pubRaw = new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey));
    const pkcs8 = new Uint8Array(await crypto.subtle.exportKey('pkcs8', pair.privateKey));
    const prefix = [0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20];
    if (pubRaw.length !== 32 || pkcs8.length !== 48 || !prefix.every((value, index) => pkcs8[index] === value)) {
      throw new Error('浏览器导出的 Ed25519 密钥格式不受支持；未生成任何密钥。');
    }
    const seed = pkcs8.slice(16, 48);
    const pubBlob = concat([sshString('ssh-ed25519'), sshString(pubRaw)]);
    const check = new Uint8Array(crypto.getRandomValues(new Uint32Array(1)).buffer);
    let privateSection = concat([check, check, sshString('ssh-ed25519'), sshString(pubRaw),
      sshString(concat([seed, pubRaw])), sshString(clean)]);
    let pad = 1;
    while (privateSection.length % 8 !== 0) {
      privateSection = concat([privateSection, new Uint8Array([pad])]);
      pad += 1;
    }
    const body = concat([new TextEncoder().encode('openssh-key-v1\0'), sshString('none'),
      sshString('none'), sshString(new Uint8Array(0)), u32(1), sshString(pubBlob), sshString(privateSection)]);
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', pubBlob));
    const fingerprint = 'SHA256:' + base64(digest).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    seed.fill(0);
    pkcs8.fill(0);
    return {
      publicKey: 'ssh-ed25519 ' + base64(pubBlob) + ' ' + clean,
      privateKey: '-----BEGIN OPENSSH PRIVATE KEY-----\n' + wrap(base64(body), 70) +
        '\n-----END OPENSSH PRIVATE KEY-----\n',
      fingerprint: fingerprint,
      comment: clean
    };
  }

  globalThis.HAOSKeyGen = { generateEd25519: generateEd25519 };
})();
