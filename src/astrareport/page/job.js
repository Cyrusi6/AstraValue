// 首页上半部分：输入公司名、选谁来写、发起研报或重审，显示正在做的那一份走到哪了。

const ask = document.getElementById("ask"), company = document.getElementById("company"), button = ask.querySelector("button");
const replyBox = document.getElementById("reply"), jobBox = document.getElementById("job");
const STATUS = { write: { running: "正在写", done: "写完了", stopped: "已停", failed: "没写成" }, review: { running: "正在重审", done: "审完了", stopped: "已停", failed: "没审成" }, check: { running: "正在核对", done: "核对完了", stopped: "已停", failed: "没核对成" } };
const WRITERS = { claude: "Claude", gpt: "GPT", gemini: "Gemini" };
const writersBox = document.getElementById("writers");
let shown = "", asked = false; // asked：三家能不能用已经问过了

// 标志只是装饰，旁边都有名字，所以读屏时跳过。
const logo = (parent, id) => Object.assign(add(parent, "img", "logo"), { src: `/page/logo-${id}.svg`, alt: "" });
const picked = () => writersBox.querySelector("input:checked").value;

// 三个选项先显示出来，能不能用要问各家的程序，几秒后补上。
function drawWriters() {
  for (const [id, name] of Object.entries(WRITERS)) {
    const label = add(writersBox, "label"), radio = add(label, "input");
    Object.assign(radio, { type: "radio", name: "writer", value: id, checked: id === (localStorage.writer || "claude") });
    radio.onchange = () => (localStorage.writer = id);
    logo(label, id);
    add(label, "b", "", name);
    add(label, "span", "soft", "正在查能不能用");
  }
}

async function refreshWriters() {
  const show = (id, ready, text) => {
    const radio = writersBox.querySelector(`[value=${id}]`);
    radio.disabled = ready === false;
    radio.parentElement.classList.toggle("off", ready === false);
    radio.parentElement.querySelector("span").textContent = text.replace("，", "\n"); // 在逗号处分成两行
  };
  try {
    for (const one of await get("/api/models")) show(one.id, one.ready, one.text);
  } catch (error) {
    for (const id of Object.keys(WRITERS)) show(id, null, "没查到能不能用");
  }
  asked = true;
  if (writersBox.querySelector("input:checked").disabled) {
    const usable = writersBox.querySelector("input:not(:disabled)"); // 选着的那家用不了，先换到能用的，不改记住的选择
    if (usable) usable.checked = true;
  }
}

function say(text, label, action) {
  replyBox.replaceChildren();
  if (!text) return;
  const line = add(replyBox, "p", "warn");
  add(line, "span", "", text);
  if (label) add(line, "button", "button", label).onclick = action;
}

function noOneUsable() {
  const none = writersBox.querySelector("input:checked").disabled;
  if (!asked) say("正在查三家能不能用，过几秒再点。");
  else if (none) say("三家现在都用不了，原因写在各自的名字后面。");
  return !asked || none;
}

async function begin(name, rewrite) {
  if (!name) return say("先输入公司名或代码。");
  if (noOneUsable()) return;
  say("");
  button.disabled = true;
  button.textContent = "正在找这家公司";
  try {
    const reply = await post("/api/job", { company: name, writer: picked(), rewrite });
    if (reply.confirm) return say(reply.confirm, "确定重写", () => begin(name, true));
    company.value = "";
    drawJob(reply);
  } catch (error) {
    say(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "写研报";
  }
}

// 重审一份写好的研报：选中的那家改稿，另一家审。先说清会怎么做，点了确定才开始。
async function review(code, sure, writer = picked()) {
  scrollTo({ top: 0, behavior: "smooth" });
  if (noOneUsable()) return;
  try {
    const reply = await post(`/api/reports/${code}/review`, { writer, sure });
    if (reply.confirm) return say(reply.confirm, "开始重审", () => review(code, true, writer));
    drawJob(reply);
    say("");
  } catch (error) {
    say(error.message);
  }
}

async function act(action) {
  if (action === "resume" && noOneUsable()) return;
  if (action === "restore") say("正在退回旧稿，重新出网页和 PDF。");
  try {
    drawJob(await post("/api/job/" + action, action === "resume" ? { writer: picked() } : {}));
    say("");
    if (action === "restore") refresh();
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
  add(head, "span", "rating " + job.status, STATUS[job.kind][job.status]);
  const start = new Date(job.started * 1000);
  add(head, "span", "soft", `${start.getMonth() + 1} 月 ${start.getDate()} 日 ${String(start.getHours()).padStart(2, "0")}:${String(start.getMinutes()).padStart(2, "0")} 开始`);

  const at = job.steps.indexOf(job.step), steps = add(box, "ol", "steps");
  job.steps.forEach((name, i) => {
    const li = add(steps, "li", job.status === "done" || i < at ? "past" : i === at ? "now" : "", name);
    if (i === at && job.status !== "done") li.setAttribute("aria-current", "step");
  });
  if (job.message) add(box, "p", "message", job.message);
  putFeed(box, job);

  const row = add(box, "div", "row"), addAction = (label, action) => (add(row, "button", "button", label).onclick = () => act(action));
  if (job.status === "running") addAction("停掉", "stop");
  const cut = job.status === "failed" || job.status === "stopped";
  if (cut) addAction("接着做", "resume");
  if (job.status === "done") add(row, "a", "button", "看研报").href = "/read/" + job.code;
  if (cut && job.kind === "review") addAction("不审了，退回旧稿", "restore");
  else if (job.status !== "running") addAction("收起", "clear");
}

async function refreshJob() {
  const before = shown && JSON.parse(shown);
  try {
    const job = await get("/api/job");
    drawJob(job);
    if (before && before.status === "running" && job && job.status !== "running") refresh(); // 刚做完，让下面的列表也更新
  } catch (error) {
    // 后端停了，下面的列表会提示
  }
}

drawWriters();
ask.onsubmit = (event) => { event.preventDefault(); begin(company.value.trim(), false); };
setInterval(() => { if (!document.hidden && shown && JSON.parse(shown)?.status === "running") refreshJob(); }, 4000);
