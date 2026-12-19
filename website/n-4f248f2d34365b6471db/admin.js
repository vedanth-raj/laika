/* Pluto in numbers: signs the maker in (Amazon Cognito), reads the sums, draws them. Nothing is kept but the sign-in pass, for
   this tab only. The server checks who you are; this page only shows what it answers. */
"use strict";
const REGION = "ap-south-1", CLIENT = "eh2v026vp0pbcfhpii6dfbu3p", NUMBERS = "https://si4ccvf2wg.execute-api.ap-south-1.amazonaws.com/numbers";
const RELEASES = "https://api.github.com/repos/vedanth-raj/Pluto/releases?per_page=100";
const $ = id => document.getElementById(id), qs = new URLSearchParams(location.search), demo = qs.has("demo");
if (/^(light|dark)$/.test(qs.get("theme") || "")) document.documentElement.dataset.theme = qs.get("theme");
let last = null;
const NAMES = {wake: "“Hey Pluto”", question: "Questions", live: "Live talks", hand: "Quick hands", show: "Show me where", open: "Opening things", quick: "Quick commands", timer: "Timers",
  routine: "Routines", browser: "Browser jobs", desktop: "Jobs in apps", offline_job: "Offline jobs", build: "Building projects", document: "Documents", screen: "Screen questions", memory: "Memory",
  jobs: "Job search", phone: "From the phone", dictation: "Dictation", addon: "Add-ons", chat_app: "Chats"};
const num = n => n >= 1e6 ? (n / 1e6).toFixed(1).replace(".0", "") + "M" : n >= 1e4 ? (n / 1e3).toFixed(1).replace(".0", "") + "K" : Number(n).toLocaleString("en-IN");
const share = (a, all) => all ? Math.round(100 * a / all) + "%" : "0%";
const many = (n, one, more) => num(n) + " " + (n === 1 ? one : more || one + "s");
const day = d => new Date(d + "T00:00:00Z").toLocaleDateString("en-IN", {day: "numeric", month: "short", timeZone: "UTC"});
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

/* ---- the small box that follows the mouse ---- */
function tip(node, lines) {
  const show = e => { const t = $("tip"); t.replaceChildren(...lines.map((l, i) => { const d = el("div"); d.append(i ? document.createTextNode(l) : el("b", "", l)); return d; }));
    const r = node.getBoundingClientRect(), x = e.clientX || r.left + r.width / 2, y = e.clientY || r.top; t.classList.add("on");
    t.style.left = Math.max(8, Math.min(x + 14, innerWidth - t.offsetWidth - 8)) + "px"; t.style.top = Math.max(8, y - t.offsetHeight - 12) + "px"; };
  node.addEventListener("mousemove", show); node.addEventListener("focus", show);
  node.addEventListener("mouseleave", () => $("tip").classList.remove("on")); node.addEventListener("blur", () => $("tip").classList.remove("on"));
}

/* ---- columns: two parts on top of each other, one column a day ---- */
function columns(box, days, a, b, nameA, nameB, wide) {
  wide = wide && box.clientWidth > 700;  // (on a phone: fewer day labels, and letters big enough to read)
  const W = wide ? 1100 : 520, H = 220, L = 36, B = 24, T = 14, most = Math.max(4, ...days.map(d => d[a] + d[b]));
  const step = [1, 2, 5].flatMap(k => [k, k * 10, k * 100, k * 1000, k * 10000]).sort((x, y) => x - y).find(s => most / s <= 4) || Math.ceil(most / 4), top = Math.ceil(most / step) * step;
  const y = v => T + (H - T - B) * (1 - v / top), w = (W - L) / days.length, bw = Math.min(24, w * .68), NS = "http://www.w3.org/2000/svg";
  const s = (tag, at, text) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); if (text !== undefined) e.textContent = text; return e; };
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": `${nameA} and ${nameB}, each day`});
  for (let v = 0; v <= top; v += step) { svg.append(s("line", {x1: L, x2: W, y1: y(v), y2: y(v), class: v ? "grid" : "base"}), s("text", {x: L - 8, y: y(v) + 4, "text-anchor": "end"}, num(v))); }
  const cap = (x, y0, h, r) => h <= 0 ? "" : `M${x},${y0 + h}V${y0 + Math.min(r, h)}Q${x},${y0} ${x + Math.min(r, bw / 2)},${y0}H${x + bw - Math.min(r, bw / 2)}Q${x + bw},${y0} ${x + bw},${y0 + Math.min(r, h)}V${y0 + h}Z`;
  days.forEach((d, i) => {
    const x = L + i * w + (w - bw) / 2, g = s("g", {class: "col"}), ya = y(d[a]), yb = y(d[a] + d[b]), gap = d[a] && d[b] ? 2 : 0;
    const hit = s("rect", {class: "hit", x: L + i * w, y: T, width: w, height: H - T - B, tabindex: 0, role: "img", "aria-label": `${day(d.day)}: ${nameA} ${d[a]}, ${nameB} ${d[b]}`});
    g.append(hit, s("path", {class: "f1", d: cap(x, ya, y(0) - ya, d[b] ? 0 : 4)}), s("path", {class: "f2", d: cap(x, yb, ya - yb - gap, 4)}));
    if ((days.length - 1 - i) % (wide ? 5 : 7) === 0) g.append(s("text", {x: L + i * w + w / 2, y: H - 6, "text-anchor": "middle"}, i === days.length - 1 ? "Today" : day(d.day)));
    tip(g, [day(d.day), `${nameA}: ${num(d[a])}`, `${nameB}: ${num(d[b])}`]); tip(hit, [day(d.day), `${nameA}: ${num(d[a])}`, `${nameB}: ${num(d[b])}`]); svg.append(g);
  });
  box.replaceChildren(svg);
}
function bars(box, rows, none) {
  if (!rows.length) return box.replaceChildren(el("div", "none", none));
  const most = Math.max(...rows.map(r => r.value));
  box.replaceChildren(...rows.map(r => { const b = el("div", "bar"), t = el("div", "t"), i = el("i"); i.style.width = 100 * r.value / most + "%"; t.append(i);
    b.append(el("span", "n", r.name), t, el("b", "", num(r.value))); tip(b, [r.name, ...r.tip]); return b; }));
}
function parts(title, a, b, note) {
  const out = [], row = el("div", "row"), all = a + b; row.append(el("b", "", title), el("span", "", note)); out.push(row);
  const seg = el("div", "seg"); if (!all) { out.push(el("div", "none", "Nothing yet")); return out; }
  for (const [n, v, c] of [["Windows", a, "s1"], ["Mac", b, "s2"]]) if (v) { const i = el("i", c, v / all > .16 ? `${n} ${share(v, all)}` : ""); i.style.flex = v; tip(i, [n, `${num(v)} (${share(v, all)})`]); seg.append(i); }
  out.push(seg); const t = el("div", "row"); t.append(el("span", "", "Windows " + num(a)), el("span", "", "Mac " + num(b))); out.push(t); return out;
}

function draw(x, d) {
  last = [x, d];
  $("gate").hidden = true; $("page").hidden = false; $("again").hidden = demo; $("out").hidden = demo; $("sample").hidden = !demo;
  $("when").textContent = "As of " + new Date(x.made * 1000).toLocaleString("en-IN", {day: "numeric", month: "short", hour: "numeric", minute: "2-digit"});
  const rated = Object.values(x.stars).reduce((a, b) => a + b, 0), avg = rated ? Object.entries(x.stars).reduce((a, [s, n]) => a + s * n, 0) / rated : 0;
  const tiles = [["Active in the last 30 days", x.mau, `${many(x.new30, "new computer")} in that time`], ["Today", x.dau, "yesterday " + num(x.yesterday)], ["Last 7 days", x.wau, share(x.dau, x.wau) + " of them today"], ["Computers so far", x.computers, "that share numbers"],
    ["Downloads", d.ok ? d.total : "–", d.ok ? "Windows " + num(d.windows) + ", Mac " + num(d.mac) : "GitHub didn't answer"], ["Accounts", x.accounts, "signed up"], ["Rating", rated ? avg.toFixed(1) : "–", rated ? "of 5, from " + num(rated) : "no stars yet"]];
  $("tiles").replaceChildren(...tiles.map(([n, v, s], i) => { const t = el("div", i ? "tile" : "tile hero"); t.append(el("span", "", n), el("b", "", typeof v === "number" ? num(v) : v), el("small", "", s)); return t; }));
  const any = x.days.some(q => q.windows + q.mac);
  if (any) { columns($("daily"), x.days, "windows", "mac", "Windows", "Mac", true); columns($("newback"), x.days, "back", "new", "Returning", "New"); }
  else for (const id of ["daily", "newback"]) $(id).replaceChildren(el("div", "none", "Nothing yet. It fills up once people with Pluto 1.3 say yes to sharing usage numbers."));
  $("systems").replaceChildren(...parts("Active computers", x.systems.windows || 0, x.systems.mac || 0, "last 30 days"), ...(d.ok ? (p => (p[0].classList.add("gap"), p))(parts("Downloads", d.windows, d.mac, "all versions")) : []));
  bars($("features"), x.features.map(f => ({name: NAMES[f.name] || f.name, value: f.times, tip: [many(f.times, "time"), many(f.people, "computer")]})).slice(0, 12), "Nothing used yet");
  bars($("versions"), Object.entries(x.versions).map(([v, n]) => ({name: "Pluto " + v, value: n, tip: [many(n, "computer"), share(n, x.mau) + " of active ones"]})), "No versions yet");
  const s = $("stars"); s.replaceChildren();
  if (rated) { const a = el("div", "avg"); a.append(el("b", "", avg.toFixed(1)), el("span", "", "of 5 stars, from " + many(rated, "rating"))); const b = el("div", "bars");
    bars(b, [5, 4, 3, 2, 1].map(k => ({name: k + (k > 1 ? " stars" : " star"), value: x.stars[k] || 0, tip: [many(x.stars[k] || 0, "rating"), share(x.stars[k] || 0, rated)]})), ""); s.append(a, b); }
  else s.append(el("div", "none", "No stars yet"));
  const f = x.feedback, kinds = [["idea", "feature request"], ["problem", "bug report"], ["love", "thank-you"], ["other", "other message"]].filter(([k]) => f[k]).map(([k, n]) => many(f[k], n));
  if (kinds.length) { const p = el("p", "small", "Mails: " + kinds.join(", ")); p.style.marginTop = "14px"; s.append(p); }
  const e = $("errors"); if (!x.errors.length) e.replaceChildren(el("div", "none", "No errors reported"));
  else { const t = el("table"), h = el("tr"); for (const c of ["Where, and what kind", "Times", "Computers"]) h.append(el("th", "", c)); t.append(h);
    for (const r of x.errors) { const tr = el("tr"); tr.append(el("td", "mono", r.name.replace(/ crash$/, " (Pluto stopped)")), el("td", "", num(r.times)), el("td", "", num(r.people))); t.append(tr); } e.replaceChildren(t); }
  const t = $("table"), h = el("tr"); for (const c of ["Day", "Windows", "Mac", "New", "Returning"]) h.append(el("th", "", c));
  t.replaceChildren(h, ...[...x.days].reverse().map(q => { const tr = el("tr"); for (const v of [day(q.day), q.windows, q.mac, q.new, q.back]) tr.append(el("td", "", String(v))); return tr; }));
}

/* ---- made-up numbers, for ?demo ---- */
function sample() {
  let r = 7; const rnd = () => (r = (r * 16807) % 2147483647) / 2147483647, days = [], now = Date.now();
  for (let i = 29; i >= 0; i--) { const g = 10 + (29 - i) * 1.9, w = Math.round(g * (.8 + rnd() * .35)), m = Math.round(g * .34 * (.7 + rnd() * .5)), n = Math.round((w + m) * (.1 + rnd() * .12));
    days.push({day: new Date(now - i * 864e5).toISOString().slice(0, 10), windows: w, mac: m, new: n, back: w + m - n}); }
  const f = [["wake", 4120, 201], ["question", 2980, 188], ["quick", 1740, 160], ["open", 1512, 171], ["live", 986, 92], ["timer", 720, 118], ["browser", 655, 84], ["hand", 590, 61], ["screen", 310, 55], ["desktop", 268, 49], ["memory", 144, 38], ["build", 61, 17]];
  return {made: now / 1000 | 0, accounts: 64, computers: 312, dau: days[29].windows + days[29].mac, yesterday: days[28].windows + days[28].mac, wau: 141, mau: 226, new30: 187, days, systems: {windows: 169, mac: 57}, versions: {"1.3.0": 181, "1.2.5": 45},
    features: f.map(([name, times, people]) => ({name, times, people})), errors: [{name: "voice.py:210 OSError", times: 9, people: 4}, {name: "cdp.py:118 TimeoutError", times: 5, people: 3}, {name: "pluto.py:0 crash", times: 2, people: 2}],
    stars: {5: 31, 4: 12, 3: 4, 2: 1, 1: 1}, feedback: {idea: 14, problem: 9, love: 11, other: 3}};
}

async function downloads() {
  try { const r = await fetch(RELEASES, {headers: {Accept: "application/vnd.github+json"}}); if (!r.ok) throw 0; let windows = 0, mac = 0;
    for (const rel of await r.json()) for (const a of rel.assets) { if (/mac/i.test(a.name)) mac += a.download_count; else if (/\.(exe|zip)$/i.test(a.name)) windows += a.download_count; }
    return {ok: true, windows, mac, total: windows + mac}; } catch (e) { return {ok: false}; }
}
async function load() {
  if (demo) return draw(sample(), {ok: true, windows: 540, mac: 131, total: 671});
  const pass = sessionStorage.getItem("plutoPass"); if (!pass) { $("gate").hidden = false; return; }
  $("again").disabled = true;
  try { const [r, d] = await Promise.all([fetch(NUMBERS, {headers: {Authorization: "Bearer " + pass}}), downloads()]);
    if (r.status === 401 || r.status === 403) { sessionStorage.removeItem("plutoPass"); $("page").hidden = true; $("gate").hidden = false;
      $("err").textContent = r.status === 403 ? "That account isn't the maker's: use the one with your feedback address." : "Please sign in again."; return; }
    if (!r.ok) throw 0; draw(await r.json(), d);
  } catch (e) { if ($("page").hidden) { $("gate").hidden = false; $("err").textContent = "The numbers didn't come. Is the internet on?"; } else $("when").textContent = "Couldn't refresh just now"; }
  finally { $("again").disabled = false; }
}
$("signin").onsubmit = async e => {
  e.preventDefault(); $("err").textContent = ""; $("go").disabled = true;
  try { const r = await fetch(`https://cognito-idp.${REGION}.amazonaws.com/`, {method: "POST", headers: {"Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth"},
      body: JSON.stringify({AuthFlow: "USER_PASSWORD_AUTH", ClientId: CLIENT, AuthParameters: {USERNAME: $("mail").value.trim(), PASSWORD: $("pw").value}})}), j = await r.json();
    if (!r.ok || !j.AuthenticationResult) { $("err").textContent = /NotConfirmed/.test(j.__type || "") ? "Confirm that account in Pluto first, with the code from the mail." : "That address and password don't match."; return; }
    sessionStorage.setItem("plutoPass", j.AuthenticationResult.IdToken); $("pw").value = ""; await load();
  } catch (x) { $("err").textContent = "The sign-in service didn't answer. Is the internet on?"; } finally { $("go").disabled = false; }
};
const redraw = () => last && draw(...last); let was = innerWidth;
addEventListener("resize", () => { if ((was > 760) !== (innerWidth > 760)) { was = innerWidth; redraw(); } });
$("again").onclick = load; $("out").onclick = () => { sessionStorage.removeItem("plutoPass"); location.reload(); };
load();
