// 首页的提醒：哪些事该处理了、请模型核对、有新情况时弹桌面通知。只在网页开着时有用。

const count = document.getElementById("count"), notify = document.getElementById("notify");

// 一家公司现在要处理的事：到了价位的，和到了日子的。done 表示今天已经处理过，只留着显示结果。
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
  if (!item.done) button(item.key === "buy" || item.key === "sell" ? "知道了，今天不再提醒" : "知道了", () => seen(report.code, item.key));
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

async function seen(code, key) {
  try {
    await post(`/api/reports/${code}/seen`, { key });
    refresh();
  } catch (error) {
    say(error.message);
  }
}

// 写明有几件事，标签页标题也带上件数；同一件事同一天只弹一次通知。
function remind(reports, prices) {
  const open = reports.flatMap((r) => things(r, prices[r.code]).filter((x) => !x.done).map((x) => ({ ...x, code: r.code, name: r.name })));
  count.hidden = !open.length;
  count.textContent = `有 ${open.length} 件事要处理，排在最前面。`;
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
