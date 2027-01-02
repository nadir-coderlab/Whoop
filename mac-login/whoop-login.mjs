// يجدد دخول WHOOP من الماك: يفتح نافذة Chrome على موقع WHOOP وتسجل دخولك فيها بنفسك.
// بعدها ينقل الدخول لأسرار GitHub (سر WHOOP_LOGIN) ويشغّل السحب.
//
// السكربت ما يشوف الباسورد ولا الرمز: يقرأ بس كوكيز جلسة WHOOP بعد ما يكتمل الدخول،
// ولا يطبعها ولا يحفظها في ملف. والنافذة بملف متصفح مؤقت ينحذف في النهاية.
//
//   node whoop-login.mjs        يحتاج Node 22+ و gh مسجل دخوله

import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

const REPO = "nadir-coderlab/Whoop";
const WAIT_MINUTES = 90;
const BROWSERS = [
  process.env.WHOOP_BROWSER,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fail = (msg) => { throw new Error(msg); };

function gh(args, input) {
  const r = spawnSync("gh", args, { input, encoding: "utf8" });
  if (r.status !== 0) fail(`gh ${args[0]} ${args[1]}: ${(r.stderr || r.error?.message || "").trim()}`);
  return r.stdout;
}

const freePort = () => new Promise((resolve, reject) => {
  const s = createServer().once("error", reject);
  s.listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => resolve(port)); });
});

// اتصال بالمتصفح نفسه (مو بصفحة الدخول): يعطينا قائمة الكوكيز فقط
async function connect(port, isClosed) {
  for (let i = 0; i < 120; i++) {
    if (isClosed()) fail("المتصفح انقفل قبل لا يفتح");
    try {
      const info = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
      const ws = new WebSocket(`ws://127.0.0.1:${port}${new URL(info.webSocketDebuggerUrl).pathname}`);
      await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
      let id = 0;
      const waiting = new Map();
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        waiting.get(m.id)?.(m.result ?? {});
        waiting.delete(m.id);
      };
      return (method) => Promise.race([
        new Promise((ok) => { waiting.set(++id, ok); ws.send(JSON.stringify({ id, method })); }),
        sleep(5000).then(() => ({})),
      ]);
    } catch { await sleep(250); }
  }
  return fail("المتصفح ما رد");
}

function pickLogin(cookies) {
  const get = (name) => cookies.find((c) => c.name === name && /(^|\.)whoop\.com$/.test(c.domain) && c.value)?.value;
  const access = get("whoop-auth-token"), refresh = get("whoop-auth-refresh-token");
  if (!access || !refresh) return null;
  try {
    const claims = JSON.parse(Buffer.from(decodeURIComponent(access).split(".")[1], "base64url").toString());
    return claims.client_id ? { refresh_token: decodeURIComponent(refresh), client_id: claims.client_id } : null;
  } catch { return null; }
}

async function login() {
  const browser = BROWSERS.find((b) => b && existsSync(b)) ?? fail("ما لقيت Chrome على الماك");
  const port = await freePort();
  const profile = mkdtempSync(join(tmpdir(), "whoop-login-"));
  const child = spawn(browser, [
    `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
    "--no-first-run", "--no-default-browser-check", "--new-window", "https://app.whoop.com/",
  ], { stdio: "ignore" });
  let closed = false;
  child.once("exit", () => { closed = true; }).once("error", () => { closed = true; });
  const cleanup = () => {
    if (!closed) child.kill();
    try { rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch { /* ينحذف مع ملفات النظام المؤقتة */ }
  };
  for (const [sig, code] of [["SIGINT", 130], ["SIGTERM", 143], ["SIGHUP", 129]]) {
    process.once(sig, () => { cleanup(); process.exit(code); });
  }
  try {
    const send = await connect(port, () => closed);
    console.log("النافذة مفتوحة. سجل دخولك في WHOOP وانتظر.");
    const end = Date.now() + WAIT_MINUTES * 60_000;
    while (Date.now() < end) {
      if (closed) fail("النافذة انقفلت قبل لا يكتمل الدخول. شغّل الملف مرة ثانية.");
      const found = pickLogin((await send("Storage.getCookies")).cookies ?? []);
      if (found) {
        await send("Browser.close");
        for (let i = 0; i < 30 && !closed; i++) await sleep(100);
        return found;
      }
      await sleep(1000);
    }
    return fail("انتهى الوقت بدون تسجيل دخول. شغّل الملف مرة ثانية.");
  } finally { cleanup(); }
}

try {
  gh(["auth", "status"]);
  const found = await login();
  console.log("اكتمل الدخول. أنقله إلى GitHub...");
  gh(["secret", "set", "WHOOP_LOGIN", "--repo", REPO], JSON.stringify(found));
  gh(["workflow", "run", "whoop.yml", "--repo", REPO, "--ref", "main"]);
  console.log("✓ تم. السحب بدأ والصفحة تتحدث خلال دقايق. تقدر تقفل هذي النافذة.");
  process.exit(0);
} catch (e) {
  console.error(`✗ ${e.message}`);
  process.exit(1);
}
