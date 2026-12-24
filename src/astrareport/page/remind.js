// 首页的提醒：哪些事该处理了、写稿后出了什么新公告、请模型核对、有新情况时弹桌面通知。只在网页开着时有用。

const count = document.getElementById("count"), notify = document.getElementById("notify");

// 一家公司现在要处理的事：到了价位的，和到了日子的。done 表示已经处理过，只留着显示结果；old 表示写稿时就到价了，处理一次就够。
function things(report, now) {
  const dated = report.todo.map((x) => ({ ...x, text: `到日子了：${x.text}`, done: false }));
  if (!now || !now.hit) return dated;
  return [{ ...now.hit, text: `${now.hit.text}。${now.hit.key === "buy" ? "买" : "卖"}之前先核对研报写的条件。` }, ...dated];
}

function drawThing(parent, report, item) {
  const check = report.checks[item.key], box = add(parent, "div", "warn thing");
  add(box, "p", "", item.text);
  drawCheck(box, check);
  const row = add(box, "div", "row"), button = (label, action) => (add(row, "button", "button", label).onclick = action);
  if (check && check.rewrite) button("重写研报", () => begin(report.code, true));
  button(check && check.by !== "你" ? "再核对一次" : "让模型核对", () => askCheck(report.code, item.key));
  if (!item.done) button(item.old === false ? "知道了，今天不再提醒" : "知道了", () => seen(report.code, [item.key]));
}

const SHOWN = 4; // 新公告先列几条，其余点开看
const fresh = (report) => (report.news || []).filter((x) => !x.done);

// 写稿后的新公告。只列标题，要不要紧由用户点了再让模型核对。
function drawNews(parent, report) {
  if (report.news === null) add(parent, "p", "soft", "写稿后有没有新公告没查到，刷新页面再试一次。");
  const open = fresh(report);
  if (!open.length) return;
  const box = add(parent, "div", "thing news"), line = (list, notice) => {
    const row = drawNotice(list, notice), again = notice.check ? "再核对一次" : "让模型核对";
    add(row, "button", "link", again).onclick = () => askCheck(report.code, notice.key);
    if (notice.check && notice.check.rewrite) add(row, "button", "link", "重写研报").onclick = () => begin(report.code, true);
  };
  add(box, "p", "", `写稿后公司出了 ${open.length} 条新公告`);
  const first = add(box, "ul");
  for (const notice of open.slice(0, SHOWN)) line(first, notice);
  if (open.length > SHOWN) {
    const more = add(box, "details");
    add(more, "summary", "", `还有 ${open.length - SHOWN} 条`);
    const rest = add(more, "ul");
    for (const notice of open.slice(SHOWN)) line(rest, notice);
  }
  add(add(box, "div", "row"), "button", "button", "都看过了").onclick = () => seen(report.code, open.map((x) => x.key));
}

async function askCheck(code, key) {
  if (noOneUsable()) return;
  try {
    drawJob(await post(`/api/reports/${code}/check`, { key, writer: picked() }));
    say("");
  } catch (error) {
    say(error.message);
  }
  scrollTo({ top: 0, behavior: "smooth" });
}

async function seen(code, keys) {
  try {
    await post(`/api/reports/${code}/seen`, { keys });
    refresh();
  } catch (error) {
    say(error.message);
  }
}

// 写明有几件事，标签页标题也带上件数；同一件事同一天只弹一次通知。
function remind(reports, prices) {
  const open = reports.flatMap((r) => things(r, prices[r.code]).filter((x) => !x.done).map((x) => ({ ...x, code: r.code, name: r.name })));
  const news = reports.filter((r) => fresh(r).length).length; // 新公告只在网页上列出来，不算进件数，也不弹通知
  count.hidden = !open.length && !news;
  count.textContent = [open.length && `有 ${open.length} 件事要处理，排在最前面`, news && `${news} 家出了新公告`].filter(Boolean).join("；") + "。";
  document.title = (open.length ? `(${open.length}) ` : "") + "我的研报";
  notify.hidden = !("Notification" in window) || Notification.permission !== "default";
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const today = new Date().toDateString(), old = JSON.parse(localStorage.notified || "{}"), told = old.day === today ? old.keys : [];
  for (const x of open) {
    const key = x.code + x.key;
    if (told.includes(key)) continue;
    new Notification(x.name, { body: x.text, tag: key }).onclick = () => window.focus();
    told.push(key);
  }
  localStorage.notified = JSON.stringify({ day: today, keys: told });
}

notify.onclick = async () => {
  await Notification.requestPermission();
  refresh();
};

// 网页开着就每 5 分钟查一次，切到别的标签页也查；只在交易时间查。
setInterval(() => {
  const now = new Date(), minutes = now.getHours() * 60 + now.getMinutes();
  if (now.getDay() % 6 && minutes >= 9 * 60 + 25 && minutes <= 15 * 60 + 5) refresh();
}, 5 * 60 * 1000);
