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
    const detail = typeof data?.detail === "string" ? data.detail : "Check your input and try again";
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return data;
}

const say = (text) => { $("message").textContent = text; };

function show(loggedIn) {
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
    await call("POST", `/${event.submitter?.value ?? "login"}`,
      { email: $("email").value, password: $("password").value });
    $("password").value = "";
    say("");
    await refresh();
  } catch (error) { say(error.message); }
});

$("generate-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const job = await call("POST", "/generate", { prompt: $("prompt").value },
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
