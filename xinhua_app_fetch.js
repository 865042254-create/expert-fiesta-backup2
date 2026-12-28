// 新华社 App 全栏目抓取器（零第三方依赖，仅用 Node 内置 crypto / https）
// 遍历 App 全部栏目，只要标题含关键词（由 Python 侧过滤）即返回
// 接口 POST https://xhpfmapi.xinhuaxmt.com/v600/core/columnnewslist
// 请求体与响应均使用 3DES-ECB + PKCS7 + Base64，密钥 = MD5("Xinhuamm@2018") 十六进制串前 24 字节
// 栏目目录 POST /v600/core/nav（动态获取，失败时用内置兜底列表）
// 只保留近 3 天新闻，避免 App 停更栏目里的历史缓存被误推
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

function post(path, plain, encrypted, timeoutMs) {
  return new Promise((resolve) => {
    const body = JSON.stringify(encrypted ? { param: enc(JSON.stringify(plain)) } : plain);
    const req = https.request(
      {
        hostname: 'xhpfmapi.xinhuaxmt.com',
        path,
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
            resolve(encrypted ? (outer.data ? JSON.parse(dec(outer.data)) : {}) : outer);
          } catch (e) {
            resolve({});
          }
        });
      }
    );
    req.setTimeout(timeoutMs || 10000, () => req.destroy(new Error('timeout')));
    req.on('error', () => resolve({}));
    req.write(body);
    req.end();
  });
}

// 内置兜底栏目（nav 动态获取失败时使用）+ 核心时政频道
const FALLBACK_CIDS = [
  '25295', '23140', '470', '502', '480', '462', '479', '463', '3173', '3172',
  '461', '464', '16561', '235', '17873', '276257', '27419', '12663', '17577',
];

// 近 N 天内视为近期（当日 releasedate 形如 "21:58"，历史形如 "26-12-27"）
function isRecent(rd, maxDays) {
  if (!rd) return false;
  if (/^\d{2}:\d{2}$/.test(rd)) return true;
  const m = /^(\d{2})-(\d{2})-(\d{2})$/.exec(rd);
  if (!m) return false;
  const y = 2000 + Number(m[1]);
  const mo = Number(m[2]);
  const da = Number(m[3]);
  const dt = new Date(y, mo - 1, da);
  const now = new Date();
  const days = (now - dt) / 86400000;
  return days >= -1 && days <= (maxDays || 3);
}

// 并发控制
async function mapLimit(items, limit, fn) {
  const results = [];
  let idx = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (idx < items.length) {
      const i = idx++;
      results[i] = await fn(items[i]);
    }
  });
  await Promise.all(workers);
  return results;
}

(async () => {
  // 1) 动态获取 App 全部栏目目录
  const nav = await post('/v600/core/nav', { clientLable: 'h5', clientVer: '9.0.0' }, true, 10000);
  const cidSet = new Set(FALLBACK_CIDS);
  for (const key of ['order_data', 'data']) {
    for (const col of nav[key] || []) {
      if (col && col.id != null) cidSet.add(String(col.id));
    }
  }
  const cids = Array.from(cidSet);

  // 2) 扫描任务：核心时政频道 25295 翻 2 页，其余栏目翻 1 页
  const tasks = [];
  for (const cid of cids) {
    tasks.push({ cid, pn: 1 });
    if (cid === '25295') tasks.push({ cid, pn: 2 });
  }

  // 3) 并发抓取 + 近期过滤
  const batches = await mapLimit(tasks, 8, async (t) => {
    const o = await post(
      '/v600/core/columnnewslist',
      { cid: t.cid, pn: t.pn, clientVer: '8.8.2', clientLable: 'h5', source: 0, userID: '' },
      true,
      8000
    );
    const out = [];
    for (const n of o.newsList || []) {
      if (!isRecent(n.releasedate, 3)) continue;
      const title = n.topic || '';
      const url = n.shareurl || n.detailurl || '';
      if (title && url) {
        out.push({ title, url, releasedate: n.releasedate || '', id: n.id });
      }
    }
    return out;
  });

  // 4) 按链接去重输出
  const byUrl = {};
  for (const arr of batches) {
    for (const it of arr) {
      if (!byUrl[it.url] || it.title.length > byUrl[it.url].title.length) {
        byUrl[it.url] = it;
      }
    }
  }
  process.stdout.write(JSON.stringify(Object.values(byUrl)));
})();
