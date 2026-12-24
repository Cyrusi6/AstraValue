// 显示模型做事的过程：想了什么、说了什么、用了什么工具、拿回什么结果。样子参照三家自己的命令行：
// 一条竖线串下来，工具调用只占一行，点开看完整命令和返回内容。

const feedBox = document.createElement("details"), feedTitle = add(feedBox, "summary"), flow = add(feedBox, "div", "flow");
const waiting = document.createElement("p");
feedBox.className = "feed";
waiting.className = "item waiting";
let feedJob = null, feedMark = "", drawn = [], latest = null; // drawn：已经画出来的每一条；latest：自动展开着的那段思考

const ICONS = {
  think: "M8 2.2a4 4 0 0 0-2.3 7.3c.5.4.8.9.8 1.5h3c0-.6.3-1.1.8-1.5A4 4 0 0 0 8 2.2zM6.5 13.5h3",
  say: "M3 3.5h10v7H7.5L5 13v-2.5H3z",
  read: "M4 2.5h5l3 3v8H4zM9 2.5v3h3",
  write: "M3 13l.6-2.6L10.8 3.2l2 2L5.6 12.4z",
  run: "M3 4.5L6.5 8 3 11.5M8 12h5",
  search: "M7 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM10 10l3.5 3.5",
  web: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM2.5 8h11M8 2.5c-3 3.5-3 7.5 0 11 3-3.5 3-7.5 0-11z",
  plan: "M3 4.5l1 1 1.5-2M3 10.5l1 1 1.5-2M8 4.5h5M8 10.5h5",
  other: "M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
};

function icon(parent, name) {
  const svg = parent.appendChild(document.createElementNS("http://www.w3.org/2000/svg", "svg"));
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.appendChild(document.createElementNS(svg.namespaceURI, "path")).setAttribute("d", ICONS[name] || ICONS.other);
}

// 模型爱用 ** 和反引号标重点，换成加粗和等宽字；链接只留文字；其余原样显示。
function rich(parent, text) {
  for (const part of text.replace(/\[([^\]\n]+)\]\([^)\s]+\)/g, "$1").split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/)) {
    if (/^\*\*.+\*\*$/.test(part)) add(parent, "b", "", part.slice(2, -2));
    else if (/^`.+`$/.test(part)) add(parent, "code", "", part.slice(1, -1));
    else parent.append(part);
  }
}

function drawTool(item) {
  const long = item.detail.includes("\n") || item.detail.length > 60, more = long || item.output; // 一行写不下，或者有返回内容，才值得点开
  const box = document.createElement(more ? "details" : "div"), line = add(box, more ? "summary" : "div", "line");
  box.className = `item tool ${item.state}`;
  icon(line, item.act);
  add(line, "b", "", item.title);
  add(line, "code", "", item.detail.replace(/\s+/g, " ").slice(0, 200));
  add(line, "span", "soft", item.state === "running" ? "正在做" : item.state === "failed" ? "出错" : item.lines ? `${item.lines} 行` : "");
  if (more) {
    if (long) add(box, "pre", "given", item.detail);
    if (item.output) add(box, "pre", "", item.output);
  }
  return box;
}

function drawItem(item) {
  if (item.kind === "tool") return drawTool(item);
  const box = document.createElement(item.kind === "think" ? "details" : "div");
  box.className = "item " + item.kind;
  if (item.kind === "who") {
    logo(box, Object.keys(WRITERS).find((id) => item.title.includes(WRITERS[id])));
    add(box, "b", "", item.title);
  } else if (item.kind === "step") {
    box.textContent = item.title;
  } else {
    const line = add(box, item.kind === "think" ? "summary" : "div", "line"); // 思考平时只露出前三行，点一下看全
    icon(line, item.kind);
    rich(add(line, "div", "words"), item.text);
  }
  return box;
}

function drawFeed(items) {
  const following = flow.scrollHeight - flow.scrollTop - flow.clientHeight < 60; // 停在最底下才跟着往下走，往回翻时不打扰
  items.forEach((item, i) => {
    const text = JSON.stringify(item);
    if (drawn[i] && drawn[i].text === text) return;
    const box = drawItem(item);
    if (drawn[i]) {
      box.open = drawn[i].box.open;
      drawn[i].box.replaceWith(box);
    } else flow.insertBefore(box, waiting.parentNode === flow ? waiting : null);
    drawn[i] = { text, box };
  });
  const last = items.at(-1), running = feedJob.status === "running";
  if (latest && latest !== drawn.at(-1)?.box) latest.open = false;
  latest = running && last?.kind === "think" ? drawn.at(-1).box : null;
  if (latest) latest.open = true;
  waiting.textContent = feedJob.who ? `${feedJob.who} 正在想` : "程序正在处理这一步";
  if (running && last?.state !== "running") flow.append(waiting);
  else waiting.remove();
  const tools = items.filter((x) => x.kind === "tool").length, thoughts = items.filter((x) => x.kind === "think").length;
  feedTitle.textContent = "过程" + (tools ? `　用了 ${tools} 次工具` : "") + (thoughts ? `，想了 ${thoughts} 段` : "");
  if (following) flow.scrollTop = flow.scrollHeight;
}

async function refreshFeed() {
  if (!feedJob) return;
  const asked = feedJob.started;
  try {
    const reply = await get("/api/job/feed?seen=" + feedMark);
    if (!feedJob || feedJob.started !== asked) return; // 等回信时已经换了一件事
    if (reply.items) feedBox.items = reply.items;
    feedMark = reply.mark;
    drawFeed(feedBox.items || []);
  } catch (error) {
    // 后端停了，首页的列表会提示
  }
}

// 进度卡片每次重画时把过程面板放进去。做着的时候展开，做完了收起来。
function putFeed(parent, job) {
  if (!feedJob || feedJob.started !== job.started) {
    flow.replaceChildren();
    [feedMark, drawn, latest, feedBox.items] = ["", [], null, null];
  }
  if (!feedJob || feedJob.started !== job.started || feedJob.status !== job.status) feedBox.open = job.status !== "done";
  const place = flow.scrollTop;
  feedJob = job;
  parent.append(feedBox);
  flow.scrollTop = place;
  refreshFeed();
}

feedBox.addEventListener("toggle", () => { if (feedBox.open) flow.scrollTop = flow.scrollHeight; });
setInterval(() => { if (!document.hidden && feedJob?.status === "running" && feedBox.isConnected) refreshFeed(); }, 1500);
