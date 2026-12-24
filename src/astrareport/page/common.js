// 两个页面共用：取数据、写文字、画现价和买卖价位的位置。文字一律用 textContent 写入，不当网页代码执行。

async function get(url, options = {}) {
  const reply = await fetch(url, { cache: "no-store", ...options });
  const data = await reply.json();
  if (!reply.ok) throw new Error(data.detail || "没有取到");
  return data;
}

// 发起、停止这类会改变东西的请求。带上自定义请求头，后端才认是自己的网页发的。
const post = (url, body = {}) =>
  get(url, { method: "POST", headers: { "Content-Type": "application/json", "X-AstraReport": "1" }, body: JSON.stringify(body) });

function add(parent, tag, className, text) {
  const element = parent.appendChild(document.createElement(tag));
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

const yuan = (x) => x.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + " 元";
const percent = (x) => Math.abs(x * 100).toFixed(1) + "%";
const deadline = (day) => day.slice(0, 4) + " 年 " + Number(day.slice(5, 7)) + " 月 " + Number(day.slice(8)) + " 日";

// 大字写现价和当天涨跌；没取到现价时写研报用的那个价。
function drawPrice(parent, report, now) {
  const box = add(parent, "div", "price");
  add(box, "strong", "", (now || report).price.toLocaleString("zh-CN", { minimumFractionDigits: 2 }));
  if (!now) return add(box, "span", "", "写稿时的股价，元");
  const text = (now.change > 0 ? "+" : now.change < 0 ? "−" : "") + (Math.abs(now.change) * 100).toFixed(2) + "%";
  add(box, "span", now.change > 0 ? "up" : now.change < 0 ? "down" : "", text);
  add(box, "span", "", "　现价，元");
}

// 左边一段是买入区，右边一段是卖出区，圆点是现价。
function drawBar(parent, report, now) {
  const { price, buy, sell } = now || report, label = now ? "现价" : "写稿时";
  const low = Math.min(buy, price), high = Math.max(sell, price), pad = (high - low) * 0.25;
  const at = (x) => ((x - low + pad) / (high - low + 2 * pad)) * 100;
  const bar = add(parent, "div", "bar");
  bar.setAttribute("role", "img");
  bar.setAttribute("aria-label", `${label} ${yuan(price)}，${yuan(buy)}以下可以买，${yuan(sell)}以上开始卖`);
  add(bar, "i", "buy").style.width = at(buy) + "%";
  add(bar, "i", "sell").style.width = 100 - at(sell) + "%";
  add(bar, "b").style.left = at(price) + "%";
  const mark = (name, x, text) => {
    const span = add(bar, "span", name, text);
    span.style.left = at(x) + "%";
    span.style.transform = `translateX(-${at(x)}%)`; // 越靠边越往里收，不会超出卡片
  };
  mark("now", price, label);
  mark("buy", buy, `${yuan(buy)}以下买`);
  mark("sell", sell, `${yuan(sell)}以上卖`);
}

// 除息后买卖价跟着降，写清降了多少，免得和研报正文对不上。
function payoutNote(report, now) {
  if (!now.payouts_known) return "写稿后有没有除息没查到，买卖价还是写稿时的。";
  if (!now.payouts.length) return "";
  const days = now.payouts.map((p) => `${deadline(p.date)}每股派 ${yuan(p.cash)}` + (p.extra ? `、送转 ${p.extra} 股` : ""));
  return `已除息：${days.join("；")}。买入价从 ${yuan(report.buy)}调到 ${yuan(now.buy)}，卖出价从 ${yuan(report.sell)}调到 ${yuan(now.sell)}。`;
}

// 上次核对的结果。text 是模型写的理由，点开才看。
function drawCheck(parent, check) {
  if (!check) return;
  const box = add(parent, "div", "check");
  add(box, "p", "", `${deadline(check.day)}${check.by === "你" ? "，你看过了" : `，${check.by} 核对：${check.result}`}`);
  if (check.action) add(box, "p", "", check.action);
  if (check.text) {
    const more = add(box, "details");
    add(more, "summary", "", "看理由");
    add(more, "p", "", check.text);
  }
}

// 要看的一件事哪天到：公司约了披露日的写那一天，没约的是研报写的最晚日期。
const when = (item) => deadline(item.on) + (item.appointed ? "（公司约定的披露日）" : "前");

// 一条公告：日期、能点开原文的标题，以及核对过的结果。返回这一行，方便再加按钮。
function drawNotice(parent, notice) {
  const row = add(parent, "li"), link = add(row, "a", "", notice.title);
  row.prepend(Object.assign(document.createElement("span"), { className: "soft", textContent: notice.date + "　" }));
  link.href = notice.url;
  link.target = "_blank";
  drawCheck(row, notice.check);
  return row;
}

// 一句话说清现在处在什么位置。
function signal(now) {
  if (now.state === "buy") return "到买入价了。买之前先看研报里写的条件是否还成立。";
  if (now.state === "sell") return "到卖出价了。卖之前先看研报里写的条件和数量。";
  return `再跌 ${percent(now.to_buy)} 到买入价，再涨 ${percent(now.to_sell)} 到卖出价`;
}
