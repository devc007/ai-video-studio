"use strict";
// A relative path works in every environment. Do not put a host name here.
const API = "/api";

const $ = (id) => document.getElementById(id);
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  (b) => b.toString(16).padStart(2, "0")).join("");
let generateKey = newKey(); // The same key is sent again until the server accepts the job.

async function call(method, path, body, headers = {}) {
  const response = await fetch(API + path, {
    method,
    headers: body ? { "Content-Type": "application/json", ...headers } : headers,
    body: body && JSON.stringify(body),
  });
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail
      : response.status === 429 ? "Too many requests. Wait and try again" : "Check your input and try again";
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return data;
}

// The server asks for a small calculation before a sign-up. It makes mass sign-ups slower.
async function solve({ challenge, bits }) {
  const encoder = new TextEncoder();
  for (let n = 0; ; n++) {
    const hash = await crypto.subtle.digest("SHA-256", encoder.encode(`${challenge}:${n}`));
    if (new DataView(hash).getUint32(0) >>> (32 - bits) === 0) return { challenge, answer: String(n) };
  }
}

const say = (text) => { $("message").textContent = text; };

let page = 1;
let templateId = null;
async function loadTemplates(newPage) {
  try {
    const data = await call("GET", `/templates?page=${newPage}`);
    page = data.page;
    $("page").textContent = `Page ${page} of ${data.pages}`;
    $("previous").disabled = page <= 1;
    $("next").disabled = page >= data.pages;
    $("templates").replaceChildren(...data.items.map((item) => {
      const card = document.createElement("button");
      const category = document.createElement("small");
      category.textContent = item.category;
      card.type = "button";
      card.append(item.name, category);
      card.setAttribute("aria-pressed", item.id === templateId);
      card.addEventListener("click", () => {
        templateId = item.id;
        generateKey = newKey();
        $("chosen").textContent = item.name;
        for (const other of $("templates").children) other.setAttribute("aria-pressed", other === card);
      });
      return card;
    }));
  } catch (error) { say(error.message); }
}
$("previous").addEventListener("click", () => loadTemplates(page - 1));
$("next").addEventListener("click", () => loadTemplates(page + 1));

function show(loggedIn) {
  if (loggedIn && $("studio").hidden) loadTemplates(1);
  $("auth").hidden = loggedIn;
  $("studio").hidden = !loggedIn;
}

async function refresh() {
  try {
    const [me, jobs] = await Promise.all([call("GET", "/me"), call("GET", "/jobs")]);
    show(true);
    $("who").textContent = me.email;
    $("available").textContent = me.available;
    $("reserved").textContent = me.reserved;
    $("jobs").replaceChildren(...jobs.map((job) => {
      const row = document.createElement("tr");
      const status = job.error && job.status === "failed" ? `failed: ${job.error}` : job.status;
      for (const text of [job.id.slice(0, 8), job.prompt, status, job.attempts]) {
        const cell = document.createElement("td");
        cell.textContent = text; // textContent prevents HTML injection
        row.append(cell);
      }
      row.children[2].className = job.status;
      const cell = document.createElement("td");
      if (job.status === "succeeded") {
        const link = document.createElement("a");
        link.href = `${API}/jobs/${job.id}/video`;
        link.textContent = "Download";
        cell.append(link);
      }
      row.append(cell);
      return row;
    }));
  } catch (error) {
    if (error.status === 401) show(false);
    else say(error.message);
  }
}

$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const action = event.submitter?.value ?? "login";
    if (action === "signup") say("Bot check. Wait a moment...");
    const proof = action === "signup" ? await solve(await call("GET", "/challenge")) : {};
    await call("POST", `/${action}`,
      { email: $("email").value, password: $("password").value, ...proof });
    $("password").value = "";
    say("");
    await refresh();
  } catch (error) { say(error.message); }
});

$("generate-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const job = await call("POST", "/generate", { prompt: $("prompt").value, template_id: templateId },
      { "Idempotency-Key": generateKey });
    generateKey = newKey();
    say(`Job ${job.job_id.slice(0, 8)} is in the queue.`);
    await refresh();
  } catch (error) { say(error.message); }
});
$("prompt").addEventListener("input", () => { generateKey = newKey(); });

$("logout").addEventListener("click", async () => {
  await call("POST", "/logout").catch(() => {});
  say("");
  show(false);
});

refresh();
setInterval(() => { if (!$("studio").hidden) refresh(); }, 3000);
