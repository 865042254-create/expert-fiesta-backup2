// 新华社 App 时政频道抓取器（零第三方依赖，仅用 Node 内置 crypto / https）
// 接口 POST https://xhpfmapi.xinhuaxmt.com/v600/core/columnnewslist
// 请求体与响应均使用 3DES-ECB + PKCS7，密钥 = MD5("Xinhuamm@2018") 十六进制串前 24 字节
// 用法: node xinhua_app_fetch.js <cid> [pn]，输出 JSON 数组 [{title,url,releasedate,id}, ...]
'use strict';
const crypto = require('crypto');
const https = require('https');

const KEY = Buffer.from(
  crypto.createHash('md5').update('Xinhuamm@2018').digest('hex').slice(0, 24),
  'utf8'
);
const enc = (s) => {
  const c = crypto.createCipheriv('des-ede3-ecb', KEY, null);
  return Buffer.concat([c.update(s, 'utf8'), c.final()]).toString('base64');
};
const dec = (s) => {
  const c = crypto.createDecipheriv('des-ede3-ecb', KEY, null);
  return Buffer.concat([c.update(Buffer.from(s, 'base64')), c.final()]).toString('utf8');
};

function fetch(cid, pn) {
  return new Promise((resolve, reject) => {
    const plain = JSON.stringify({
      cid: String(cid),
      pn: Number(pn) || 1,
      clientVer: '8.8.2',
      clientLable: 'h5',
      source: 0,
      userID: '',
    });
    const body = JSON.stringify({ param: enc(plain) });
    const req = https.request(
      {
        hostname: 'xhpfmapi.xinhuaxmt.com',
        path: '/v600/core/columnnewslist',
        method: 'POST',
        headers: {
          'User-Agent': 'Mozilla/5.0',
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(body),
        },
      },
      (res) => {
        let d = '';
        res.on('data', (c) => (d += c));
        res.on('end', () => {
          try {
            const outer = JSON.parse(d);
            if (!outer.data) return resolve([]);
            const obj = JSON.parse(dec(outer.data));
            const list = obj.newsList || [];
            resolve(
              list
                .map((n) => ({
                  title: n.topic || '',
                  url: n.shareurl || n.detailurl || '',
                  releasedate: n.releasedate || '',
                  id: n.id,
                }))
                .filter((x) => x.title && x.url)
            );
          } catch (e) {
            reject(e);
          }
        });
      }
    );
    req.setTimeout(20000, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.write(body);
    req.end();
  });
}

const cid = process.argv[2] || '25295';
const pn = process.argv[3] || '1';
fetch(cid, pn)
  .then((arr) => process.stdout.write(JSON.stringify(arr)))
  .catch((e) => {
    process.stderr.write(String(e && e.message ? e.message : e));
    process.exit(1);
  });
