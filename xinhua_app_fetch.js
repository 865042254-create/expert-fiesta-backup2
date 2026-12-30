// 新华社 App 抓取器：只抓「要闻」「时政」两个栏目（零第三方依赖）
// 接口 POST https://xhpfmapi.xinhuaxmt.com/v708/core/indexlist（明文 JSON，无需 3DES）
//   要闻: columnid=470,   columntype=4001
//   时政: columnid=25295, columntype=4016
//   学习: columnid=23140, columntype=4019（总书记报道/第一观察/近镜头集中地）
// 输出 JSON 数组 [{title,url,releasedate,id}, ...]，按 url 去重
'use strict';
const https = require('https');

function post(path, plain) {
  return new Promise((resolve) => {
    const body = JSON.stringify(plain);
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
            resolve(JSON.parse(d));
          } catch (e) {
            resolve({});
          }
        });
      }
    );
    req.setTimeout(12000, () => req.destroy(new Error('timeout')));
    req.on('error', () => resolve({}));
    req.write(body);
    req.end();
  });
}

// 只保留当日（releasedate 形如 "21:58"）或近 3 天（"26-12-27"）新闻，屏蔽历史专题/缓存
function isRecent(rd, maxDays) {
  if (!rd) return false;
  if (/^\d{2}:\d{2}$/.test(rd)) return true;
  const m = /^(\d{2})-(\d{2})-(\d{2})$/.exec(rd);
  if (!m) return false;
  const dt = new Date(2000 + Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const days = (new Date() - dt) / 86400000;
  return days >= -1 && days <= (maxDays || 3);
}

const COLUMNS = [
  { name: '要闻', columnid: 470, columntype: 4001 },
  { name: '时政', columnid: 25295, columntype: 4016 },
  { name: '学习', columnid: 23140, columntype: 4019 },
];

(async () => {
  const byUrl = {};
  for (const col of COLUMNS) {
    for (let pn = 1; pn <= 2; pn++) {
      const o = await post('/v708/core/indexlist', {
        columnid: col.columnid,
        columntype: col.columntype,
        pn,
        clientVer: '9.0.0',
        clientLable: 'h5',
      });
      const list = (o.data && o.data.data) || [];
      for (const n of list) {
        if (!isRecent(n.releasedate, 3)) continue;
        const title = n.topic || '';
        const url = n.shareurl || n.detailurl || '';
        if (title && url && (!byUrl[url] || title.length > byUrl[url].title.length)) {
          byUrl[url] = { title, url, releasedate: n.releasedate || '', id: n.id };
        }
      }
      if (!list.length) break;
    }
  }
  process.stdout.write(JSON.stringify(Object.values(byUrl)));
})();
