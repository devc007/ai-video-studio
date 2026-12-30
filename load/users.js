// 50 users at the same time. run.py starts this file; see docs/LOAD_TEST.md.
import http from "k6/http";
import exec from "k6/execution";
import { sleep } from "k6";
import { Counter } from "k6/metrics";

const SITE = __ENV.SITE;
const WINDOW = Number(__ENV.WINDOW);      // seconds in which users wait for their video
const USERS = JSON.parse(open("/data/users.json"));
const CREATE_AT = 15;                     // all users click Generate Video at this second

const steps = {};
for (const step of ["login", "create", "refresh", "burst"]) steps[step] = new Counter(`step_${step}`);

export const options = {
  scenarios: {
    journey: { executor: "per-vu-iterations", vus: USERS.length, iterations: 1,
               maxDuration: `${WINDOW + 60}s`, exec: "journey" },
    // After the window: 50 users send 9 more jobs each, without a pause.
    burst: { executor: "per-vu-iterations", vus: USERS.length, iterations: 9,
             startTime: `${WINDOW + 30}s`, maxDuration: "60s", exec: "burst" },
  },
  // One result for each step and status code
  thresholds: Object.fromEntries(["login", "create", "refresh", "burst"].flatMap((step) =>
    [`http_req_duration{step:${step}}`].map((name) => [name, ["max>=0"]]))
    .concat(["login", "create", "refresh", "burst"].flatMap((step) =>
      ["200", "202", "402", "429", "500", "502", "503", "504", "0"].map((code) =>
        [`step_${step}{status:${code}}`, ["count>=0"]])))),
  summaryTrendStats: ["count", "med", "p(95)", "max"],
};

function send(step, method, path, body, token, key) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Cookie = `session=${token}`;
  if (key) headers["Idempotency-Key"] = key;
  const reply = http.request(method, `${SITE}/api${path}`, body && JSON.stringify(body),
    { headers, tags: { step }, timeout: "30s" });
  steps[step].add(1, { status: String(reply.status) });
  return reply;
}

export function journey() {
  // iterationInTest is different for each user. The VU number is not reliable with two scenarios.
  const user = USERS[exec.scenario.iterationInTest];
  send("login", "POST", "/login", { email: user.email, password: user.password });

  // Each step is measured separately. A user with a failed login continues with a session
  // from the setup, so a login problem does not hide a problem in the next step.
  sleep(Math.max(0, CREATE_AT - exec.instance.currentTestRunDuration / 1000));
  const job = send("create", "POST", "/generate", { prompt: "fictional load test" }, user.token, `first-${user.email}`);
  const id = job.status === 202 ? job.json("job_id") : null;

  // The web page refreshes the credits and the job list every 3 seconds.
  while (exec.instance.currentTestRunDuration / 1000 < CREATE_AT + WINDOW) {
    sleep(3);
    send("refresh", "GET", "/me", null, user.token);
    const list = send("refresh", "GET", "/jobs", null, user.token);
    if (id && list.status === 200 && list.json().some((j) => j.id === id && j.status === "succeeded")) break;
  }
}

export function burst() {
  const n = exec.scenario.iterationInTest;
  const user = USERS[n % USERS.length];
  send("burst", "POST", "/generate", { prompt: "fictional load test" }, user.token,
    `burst-${n}-${user.email}`);
}

export function handleSummary(data) {
  return { "/data/k6.json": JSON.stringify(data.metrics) };
}
