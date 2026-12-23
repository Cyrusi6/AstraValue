// 首页上半部分：输入公司名发起研报，显示正在写的那一份走到哪了。

const ask = document.getElementById("ask"), company = document.getElementById("company"), button = ask.querySelector("button");
const replyBox = document.getElementById("reply"), jobBox = document.getElementById("job");
const STATUS = { running: "正在写", done: "写完了", stopped: "已停", failed: "没写成" };
let shown = "";

function say(text, label, action) {
  replyBox.replaceChildren();
  if (!text) return;
  const line = add(replyBox, "p", "warn");
  add(line, "span", "", text);
  if (label) add(line, "button", "button", label).onclick = action;
}

async function send(rewrite) {
  const name = company.value.trim();
  if (!name) return say("先输入公司名或代码。");
  say("");
  button.disabled = true;
  button.textContent = "正在找这家公司";
  try {
    const reply = await post("/api/job", { company: name, rewrite });
    if (reply.confirm) return say(reply.confirm, "确定重写", () => send(true));
    company.value = "";
    drawJob(reply);
  } catch (error) {
    say(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "写研报";
  }
}

async function act(action) {
  try {
    drawJob(await post("/api/job/" + action));
    say("");
  } catch (error) {
    say(error.message);
  }
}

function drawJob(job) {
  const now = JSON.stringify(job);
  if (now === shown) return; // 没变化就不重画，免得正要点的按钮被换掉
  shown = now;
  jobBox.replaceChildren();
  if (!job) return;
  const box = add(jobBox, "section", "card job"), head = add(box, "div", "head");
  add(head, "h2", "", job.name);
  add(head, "span", "rating " + job.status, STATUS[job.status]);
  const start = new Date(job.started * 1000);
  add(head, "span", "soft", `${start.getMonth() + 1} 月 ${start.getDate()} 日 ${String(start.getHours()).padStart(2, "0")}:${String(start.getMinutes()).padStart(2, "0")} 开始`);

  const at = job.steps.indexOf(job.step), steps = add(box, "ol", "steps");
  job.steps.forEach((name, i) => {
    const li = add(steps, "li", job.status === "done" || i < at ? "past" : i === at ? "now" : "", name);
    if (i === at && job.status !== "done") li.setAttribute("aria-current", "step");
  });
  if (job.status === "running") add(box, "p", "soft", job.note ? "最近：" + job.note : "刚启动，还没有消息");
  if (job.message) add(box, "p", "message", job.message);

  const addAction = (label, action) => (add(box, "button", "button", label).onclick = () => act(action));
  if (job.status === "running") addAction("停掉", "stop");
  if (job.status === "failed" || job.status === "stopped") addAction("接着写", "resume");
  if (job.status === "done") add(box, "a", "button", "看研报").href = "/read/" + job.code;
  if (job.status !== "running") addAction("收起", "clear");
}

async function refreshJob() {
  const before = shown && JSON.parse(shown);
  try {
    const job = await get("/api/job");
    drawJob(job);
    if (before && before.status === "running" && job && job.status !== "running") refresh(); // 刚写完，让下面的列表也更新
  } catch (error) {
    // 后端停了，下面的列表会提示
  }
}

ask.onsubmit = (event) => { event.preventDefault(); send(false); };
setInterval(() => { if (!document.hidden && shown && JSON.parse(shown)?.status === "running") refreshJob(); }, 4000);
