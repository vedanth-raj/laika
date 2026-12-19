// Pluto website. The listening field: fine lines of air that part around your pointer, ripple where you tap,
// sink as you scroll, tilt with a phone, and move with your voice (only after you press the mic; nothing is recorded or sent).
// Light by design: one canvas, everything else is transform/opacity, and it all stops when the tab is hidden.
(() => {
  const root = document.documentElement;
  root.classList.add("js");
  const STATIC = /[?&]static\b/.test(location.search);
  const mqReduce = matchMedia("(prefers-reduced-motion: reduce)");
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  let paused = store.get("pluto-motion") === "off";
  const still = () => STATIC || mqReduce.matches || paused;
  const css = getComputedStyle(root);
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
  const wait = ms => new Promise(r => setTimeout(r, ms));

  // ---- Your own system's download comes first ----
  const ua = navigator.userAgent, phone = /iPhone|iPad|Android/i.test(ua);
  const os = phone ? "" : /Mac OS X|Macintosh/i.test(ua) ? "mac" : /Windows/i.test(ua) ? "windows" : "";
  if (os) {
    document.querySelectorAll(".ctas").forEach(box => {
      const mine = box.querySelector(`[data-os=${os}]`);
      if (!mine) return;
      box.prepend(mine);
      box.querySelectorAll("[data-os]").forEach(b => { b.classList.toggle("primary", b === mine); b.classList.toggle("ghost", b !== mine); });
    });
    const oses = document.querySelector(".oses"), card = oses && oses.querySelector(`[data-os=${os}]`);
    if (card) {
      oses.prepend(card);
      card.classList.add("mine");
      oses.querySelectorAll(".osc").forEach(c => {
        const b = c.querySelector(".btn");
        if (b) { b.classList.toggle("primary", c === card); b.classList.toggle("ghost", c !== card); }
      });
    }
    // "Download free" at the top: the Microsoft Store on Windows, the zip on a Mac
    const nav = document.querySelector("[data-mine]"), dl = card && (card.querySelector("a[data-store]") || card.querySelector("a[download]"));
    if (nav && dl) {
      nav.href = dl.href;
      if (dl.hasAttribute("download")) nav.setAttribute("download", dl.getAttribute("download"));
      else { nav.removeAttribute("download"); nav.rel = "noopener"; }
    }
    const lines = document.querySelector(".lines"), own = lines && lines.querySelector(`.ln[data-os=${os}]`);
    if (own) lines.prepend(own);
  } else if (phone) {
    const n = document.getElementById("osnote");
    if (n) n.textContent = "Pluto runs on Windows and Mac computers. Open this page on yours to install it.";
  }

  // ---- Copy the one line to paste ----
  document.querySelectorAll("button[data-copy]").forEach(b => b.addEventListener("click", async () => {
    const code = document.getElementById(b.dataset.copy);
    try { await navigator.clipboard.writeText(code.textContent); b.textContent = "Copied"; }
    catch { getSelection().selectAllChildren(code); b.textContent = "Selected"; }
    setTimeout(() => { b.textContent = "Copy"; }, 1800);
  }));

  // ---- Nav firms up once you scroll ----
  const navEl = document.getElementById("nav") || document.querySelector(".nav");
  if (navEl) {
    const onScroll = () => navEl.classList.toggle("scrolled", scrollY > 8 || document.body.classList.contains("quiet"));
    addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  // ---- One reveal, visible without script ----
  const rvs = [...document.querySelectorAll(".rv")];
  if (STATIC || mqReduce.matches || !("IntersectionObserver" in window)) rvs.forEach(el => el.classList.add("in"));
  else {
    rvs.forEach(el => {
      const sibs = [...el.parentElement.children].filter(c => c.classList.contains("rv"));
      el.style.setProperty("--i", Math.min(sibs.indexOf(el), 6));
    });
    const io = new IntersectionObserver(es => es.forEach(e => {
      if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
    }), { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    rvs.forEach(el => io.observe(el));
  }

  // ---- Pluto Control screens ----
  const tabs = [...document.querySelectorAll(".tab")], shots = document.querySelectorAll(".shot img");
  const pick = (b, focus) => {
    tabs.forEach(x => { const on = x === b; x.setAttribute("aria-selected", on); x.tabIndex = on ? 0 : -1; });
    shots.forEach(im => { const on = im.dataset.name === b.dataset.shot; if (on) im.loading = "eager"; im.classList.toggle("on", on); });
    if (focus) b.focus();
  };
  tabs.forEach((b, i) => {
    b.addEventListener("click", () => pick(b));
    b.addEventListener("keydown", e => {
      const n = tabs.length, j = { ArrowRight: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, Home: 0, End: n - 1 }[e.key];
      if (j !== undefined) { e.preventDefault(); pick(tabs[j], true); }
    });
  });

  // ================= The listening field =================
  const Field = (() => {
    const cv = document.getElementById("field");
    if (!cv || !cv.getContext) return null;
    const ctx = cv.getContext("2d");
    if (!ctx) return null;
    const quiet = document.body.classList.contains("quiet");
    const LINE = token("--field-line", "rgba(226,228,236,.15)"), HOT = token("--field-hot", "rgba(242,180,128,.9)");
    const lowEnd = (navigator.hardwareConcurrency || 8) <= 4;
    let W = 0, H = 0, dpr = 1, gap = 15, step = 8, rows = 0, cols = 0;
    const P = { x: -9999, y: -9999, tx: -9999, ty: -9999, on: false, moved: 0, energy: 0 };
    const rings = [];
    const tilt = { x: 0, y: 0, tx: 0, ty: 0 };
    let lastY = scrollY, scrollE = 0, vl = 0, vlTarget = 0, bands = null;
    let raf = 0, last = 0, t = 0, frame = 0, live = false;

    function size(force) {
      const w = innerWidth, h = innerHeight;
      if (!force && w === W && Math.abs(h - H) < 90) return false;
      W = w; H = h;
      dpr = Math.min(devicePixelRatio || 1, lowEnd ? 1.25 : 1.75);
      const ch = H + 140;  // a little extra so a phone's address bar never uncovers the bottom
      cv.style.width = W + "px"; cv.style.height = ch + "px";
      cv.width = Math.round(W * dpr); cv.height = Math.round(ch * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      gap = W < 640 ? 18 : lowEnd ? 17 : 15;
      step = W < 640 ? 10 : lowEnd ? 10 : 8;
      rows = Math.ceil(ch / gap) + 4;
      cols = Math.ceil(W / step) + 3;
      return true;
    }

    // Pluto itself: a planet you never fully see, drawn by the lines that flow around it
    let spanV = 1;
    const measure = () => { spanV = Math.max(1, document.documentElement.scrollHeight - innerHeight); };
    const span = () => spanV;
    // how far down the page you are, as 0 at the top and the bottom and 1 in the middle
    const depth = sy => Math.sin(Math.PI * clamp(sy / span(), 0, 1));
    function planet(sy) {
      const narrow = W < 700;
      const r = narrow ? Math.min(W * 0.62, H * 0.34) : Math.min(W * 0.36, H * 0.5);
      // its edge rises at the bottom of the first screen, sets while you read, and rises again at the end
      return { x: W * 0.5 + tilt.x * W * 0.12, y: H * (narrow ? 0.84 : 0.8) + r * 1.05 + depth(sy) * H * 0.95 + tilt.y * H * 0.05, r };
    }

    function draw(time, sy, pointer) {
      ctx.clearRect(0, 0, W, H + 140);
      const pl = planet(sy), r2 = pl.r * pl.r, reach = 6.76 * r2;
      const amp = 1 + scrollE;
      const phase = sy * 0.0025;
      const pOn = pointer && P.on;
      const rp = 14 + 40 * P.energy, rp2 = rp * rp, wake = 12 * P.energy;
      const vOn = vl > 0.01;
      ctx.globalAlpha = quiet ? 0.5 : 1 - 0.4 * clamp(sy / Math.max(H, 1), 0, 1) * clamp((span() - sy) / Math.max(H, 1), 0, 1);
      ctx.lineWidth = 1;
      if (pOn) {
        const g = ctx.createRadialGradient(P.x, P.y, 0, P.x, P.y, 200 + 140 * P.energy);
        g.addColorStop(0, HOT); g.addColorStop(1, LINE);
        ctx.strokeStyle = g;
      } else ctx.strokeStyle = LINE;
      const band = x => (bands ? bands[clamp(Math.floor((x / W) * bands.length), 0, bands.length - 1)] : 0.5);

      for (let r = 0; r < rows; r++) {
        const y0 = r * gap - gap * 2;
        if (y0 > pl.y - 6) break;  // never draw through the planet's middle
        ctx.beginPath();
        let px = 0, py = 0;
        for (let c = 0; c < cols; c++) {
          let x = c * step - step, y = y0;
          // the air breathes, a little more while you scroll
          y += amp * (2 * Math.sin(x * 0.0055 + time * 0.32 + r * 0.42 + phase) + 1.2 * Math.sin(x * 0.012 - time * 0.21 + r * 0.17));
          // a phone tilts the air like water
          y += (x - W / 2) * tilt.x * 0.08;
          // flow around the planet
          let dx = x - pl.x, dy = y - pl.y, d2 = dx * dx + dy * dy;
          if (d2 < reach) {
            const d = Math.sqrt(d2) || 1, push = pl.r * Math.exp(-d2 / r2);
            x += (dx / d) * push; y += (dy / d) * push;
            if (vOn) { const rim = (d + push - pl.r * 1.3) / 70; y += vl * 22 * Math.exp(-rim * rim) * band(x) * Math.sin(time * 22 + x * 0.05 + r); }
          }
          // part around the pointer, with a wake while it moves
          if (pOn) {
            dx = x - P.x; dy = y - P.y; d2 = dx * dx + dy * dy;
            if (d2 < 160000) {
              const d = Math.sqrt(d2) || 1, push = rp * Math.exp(-d2 / rp2);
              x += (dx / d) * push; y += (dy / d) * push;
              if (wake > 0.05) y += wake * Math.sin(d * 0.085 - time * 11) * Math.exp(-d2 / 28800);
            }
          }
          // ripples from taps
          for (let k = 0; k < rings.length; k++) {
            const g = rings[k];
            dx = x - g.x; dy = y - g.y;
            const d = Math.sqrt(dx * dx + dy * dy) || 1, off = d - g.r;
            if (off > -90 && off < 90) { const f = g.a * Math.exp(-(off * off) / 1352); x += (dx / d) * f; y += (dy / d) * f; }
          }
          if (vOn) y += vl * 3 * Math.sin(x * 0.03 + time * 13 + r * 1.3);
          if (c === 0 || Math.abs(x - px) > 60 || Math.abs(y - py) > 60) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          px = x; py = y;
        }
        ctx.stroke();
      }
    }

    function tick(now) {
      raf = 0;
      if (!live) return;
      const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
      last = now;
      t += dt;
      const k = 1 - Math.exp(-dt * 14);
      P.x += (P.tx - P.x) * k; P.y += (P.ty - P.y) * k;
      P.energy = clamp(P.energy * Math.exp(-dt * 2.2) + P.moved * 0.0025, 0, 1); P.moved = 0;
      const sy = scrollY, sv = sy - lastY; lastY = sy;
      scrollE = clamp(scrollE * Math.exp(-dt * 3) + Math.abs(sv) * 0.01, 0, 3);
      tilt.x += (tilt.tx - tilt.x) * (1 - Math.exp(-dt * 5)); tilt.y += (tilt.ty - tilt.y) * (1 - Math.exp(-dt * 5));
      vl += (vlTarget - vl) * (1 - Math.exp(-dt * 18));
      for (let i = rings.length - 1; i >= 0; i--) {
        const g = rings[i], age = t - g.born;
        if (age > 1.8) { rings.splice(i, 1); continue; }
        g.r = age * 520; g.a = g.amp * (1 - age / 1.8) ** 2;
      }
      const idle = P.energy < 0.01 && !rings.length && vl < 0.01 && scrollE < 0.05 && Math.abs(tilt.tx - tilt.x) < 0.01;
      if (++frame % 30 === 0) measure();
      if (!idle || frame % 2 === 0) draw(t, sy, true);  // resting air is drawn at half rate to save battery
      raf = requestAnimationFrame(tick);
    }

    function start() { if (live || document.hidden) return; live = true; last = 0; raf = requestAnimationFrame(tick); }
    function stop() { live = false; if (raf) cancelAnimationFrame(raf); raf = 0; }
    function update() {
      measure();
      if (still()) { stop(); draw(0, 0, false); }
      else start();
    }

    size(true);
    update();
    addEventListener("resize", () => { measure(); if (size()) { if (still()) draw(0, 0, false); } }, { passive: true });
    document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); else update(); });

    addEventListener("pointermove", e => {
      if (!P.on) { P.x = e.clientX; P.y = e.clientY; }
      P.moved += Math.hypot(e.clientX - P.tx, e.clientY - P.ty) * (P.on ? 1 : 0);
      P.tx = e.clientX; P.ty = e.clientY; P.on = true;
    }, { passive: true });
    document.addEventListener("pointerleave", () => { P.on = false; });
    // a finger lifts off: the lines close up again
    const lift = e => { if (e.pointerType !== "mouse") P.on = false; };
    addEventListener("pointerup", lift, { passive: true });
    addEventListener("pointercancel", lift, { passive: true });
    addEventListener("blur", () => { P.on = false; });

    const ring = (x, y, amp = 12) => {
      if (still()) return;
      rings.push({ x, y, amp, a: amp, r: 0, born: t });
      if (rings.length > 6) rings.shift();
    };
    const ringAt = (el, amp) => { const b = el.getBoundingClientRect(); ring(b.left + b.width / 2, b.top + b.height / 2, amp); };

    let askedTilt = false;
    addEventListener("pointerdown", e => {
      ring(e.clientX, e.clientY, e.pointerType === "touch" ? 16 : 12);
      // iPhones ask once before a page may read tilt; only ask on a tap on empty space
      if (!askedTilt && typeof DeviceOrientationEvent !== "undefined" && typeof DeviceOrientationEvent.requestPermission === "function"
          && !e.target.closest("a,button,input,summary,label,code")) {
        askedTilt = true;
        DeviceOrientationEvent.requestPermission().catch(() => {});
      }
    }, { passive: true });
    addEventListener("deviceorientation", e => {
      if (e.gamma == null) return;
      const angle = (screen.orientation && screen.orientation.angle) || 0;
      const side = angle === 90 ? e.beta : angle === 270 || angle === -90 ? -e.beta : e.gamma;
      const fwd = angle === 90 || angle === 270 || angle === -90 ? 0 : e.beta - 45;
      tilt.tx = clamp(side / 40, -1, 1); tilt.ty = clamp(fwd / 40, -1, 1);
    }, { passive: true });
    document.addEventListener("focusin", e => {
      const el = e.target;
      if (el instanceof Element && el.matches(":focus-visible")) ringAt(el, 8);
    });

    return {
      update, ring, ringAt,
      voice(level, b) { vlTarget = still() ? 0 : level; bands = b; },
    };
  })();

  // Rows of things to say: the one you're reading lights up, and the air answers
  const rows = [...document.querySelectorAll(".row")];
  rows.forEach(row => row.addEventListener("pointerenter", e => {
    if (e.pointerType === "mouse" && Field) Field.ringAt(row.querySelector("q") || row, 7);
  }));
  if (rows.length && "IntersectionObserver" in window) {
    const lit = new IntersectionObserver(es => es.forEach(e => e.target.classList.toggle("lit", e.isIntersecting)),
      { rootMargin: "-46% 0px -46% 0px" });
    rows.forEach(r => lit.observe(r));
  }

  // ================= The console: a working copy of Pluto Control's chat =================
  const Con = (() => {
    const box = document.getElementById("console");
    if (!box) return null;
    const log = document.getElementById("cLog"), stateEl = document.getElementById("cState"), form = document.getElementById("cForm");
    const input = document.getElementById("cText"), mic = document.getElementById("cMic"), fine = document.getElementById("cFine");
    const chips = [...document.querySelectorAll("#chips button")];
    const lineCv = document.getElementById("cLine"), lctx = lineCv && lineCv.getContext("2d");
    const HOT = token("--field-hot", "rgba(242,180,128,.9)"), DIM = token("--field-line", "rgba(226,228,236,.15)");
    const FINE = fine ? fine.textContent : "";
    let busy = false, touched = false, inView = true, autoTimer = 0, autoI = 0;
    let speak = 0, level = 0, lineRaf = 0, lw = 0, lh = 0, lt = 0;

    const setState = (s, label) => { box.dataset.state = s; stateEl.textContent = label; };
    const note = text => { if (fine) fine.textContent = text; };

    // the small listening line above the input
    function sizeLine() {
      if (!lctx) return;
      const d = Math.min(devicePixelRatio || 1, 2);
      lw = lineCv.clientWidth; lh = lineCv.clientHeight;
      lineCv.width = Math.round(lw * d); lineCv.height = Math.round(lh * d);
      lctx.setTransform(d, 0, 0, d, 0, 0);
    }
    function drawLine() {
      lineRaf = 0;
      if (!lctx) return;
      level += (speak - level) * 0.22;
      lt += 0.016;
      lctx.clearRect(0, 0, lw, lh);
      const mid = lh / 2, a = level * lh * 0.42;
      lctx.lineWidth = 1.5;
      lctx.strokeStyle = level > 0.03 ? HOT : DIM;
      lctx.beginPath();
      for (let x = 0; x <= lw; x += 3) {
        const env = Math.sin((Math.PI * x) / lw);
        const y = mid + a * env * (0.62 * Math.sin(x * 0.09 + lt * 14) + 0.38 * Math.sin(x * 0.23 - lt * 9));
        if (x === 0) lctx.moveTo(x, y); else lctx.lineTo(x, y);
      }
      lctx.stroke();
      if (level > 0.004 || speak > 0) lineRaf = requestAnimationFrame(drawLine);
    }
    const kickLine = () => { if (!lineRaf) lineRaf = requestAnimationFrame(drawLine); };
    if (lctx) { sizeLine(); drawLine(); addEventListener("resize", () => { sizeLine(); kickLine(); }, { passive: true }); }

    const CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
    function add(kind, text) {
      const p = document.createElement("p");
      p.className = "msg " + kind;
      if (kind === "act") { p.innerHTML = CHECK; p.append(document.createTextNode(text)); }
      else p.textContent = text;
      log.append(p);
      while (log.children.length > 7) log.firstElementChild.remove();
    }

    const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
    const tidy = s => s.replace(/[.!?]+$/, "").trim();
    function answer(raw) {
      const text = tidy(raw.replace(/^\s*(hey|hi|ok|okay)\s+pluto[\s,]*/i, ""));
      const low = text.toLowerCase();
      let m;
      if (!low) return { reply: "Yes? I’m listening." };
      if (/\b(pay|buy|order|purchase|transfer|send money)\b/.test(low)) return { reply: "That one waits for your yes. I’d show you exactly what I’m about to do first." };
      if (/\b(password|otp|card number|pin)\b/.test(low)) return { reply: "I never type passwords, codes or card numbers. That stays with you." };
      if ((m = low.match(/^find (?:my )?(.+?) and open it$/))) return { reply: `Found it. Opening your ${m[1]}.`, act: `Opened ${m[1]}` };
      if ((m = low.match(/^(?:set )?(?:a )?timer for (.+)$/))) return { reply: `Timer set for ${m[1]}.`, act: `Timer: ${m[1]}` };
      if ((m = low.match(/^turn (on|off) (?:the )?(.+)$/))) return { reply: `${cap(m[2])} is ${m[1]}.`, act: `${cap(m[2])} ${m[1]}` };
      if ((m = low.match(/^turn (?:the )?(.+) (on|off)$/))) return { reply: `${cap(m[1])} is ${m[2]}.`, act: `${cap(m[1])} ${m[2]}` };
      if ((m = text.match(/^play (.+?)(?: on youtube)?$/i))) return { reply: `Playing ${m[1]} on YouTube.`, act: "YouTube is playing" };
      if ((m = text.match(/^(?:open|launch|start) (?:the )?(.+)$/i))) { const app = m[1].replace(/\b(app|application)\b/i, "").trim() || m[1]; return { reply: `Opening ${app}.`, act: `${cap(app)} is open` }; }
      if ((m = text.match(/^(?:search(?: for)?|look up|google) (.+)$/i))) return { reply: `Searching for ${m[1]}.`, act: "Results are open" };
      if ((m = low.match(/^remember (?:that )?(.+)$/))) return { reply: "Got it. I’ll remember that.", act: "Saved to memory" };
      if (/(screen|this page|look at)/.test(low)) return { reply: "I’d look the moment you let me see. Until then, my eyes stay closed." };
      if (/^(hi|hello|hey|yo)\b/.test(low)) return { reply: "Hi. What should we do?" };
      if (/\b(who are you|what are you|what can you do)\b/.test(low)) return { reply: "I’m Pluto. I open, click and type things on your laptop while you talk." };
      if (/\b(delete|remove|erase)\b/.test(low)) return { reply: "I’d check with you first unless that’s exactly what you asked for." };
      return { reply: "On your laptop I’d get on that right away. This page is only a preview." };
    }

    async function typeOut(text) {
      if (still()) { input.value = text; return; }
      input.value = "";
      speak = 0.55; kickLine();
      for (const ch of text) {
        input.value += ch;
        speak = 0.35 + Math.random() * 0.5;
        await wait(34);
      }
      speak = 0;
    }

    async function run(text, typed) {
      text = text.trim();
      if (!text || busy) return;
      busy = true;
      setState("listening", "Listening");
      if (!typed) await typeOut(text);
      input.value = "";
      add("me", text);
      if (Field) Field.ringAt(box, 14);
      setState("working", "Working on it");
      await wait(still() ? 120 : 480);
      const { reply, act } = answer(text);
      add("pl", reply);
      if (act) { await wait(still() ? 60 : 260); add("act", act); }
      setState("", stream ? "Listening to you" : "Ready");
      busy = false;
    }

    // Tap a chip, or type your own
    chips.forEach(b => b.addEventListener("click", () => {
      stopAuto();
      chips.forEach(c => c.removeAttribute("aria-current"));
      b.setAttribute("aria-current", "true");
      run(b.textContent);
    }));
    form.addEventListener("submit", e => { e.preventDefault(); stopAuto(); run(input.value, true); });
    input.addEventListener("focus", stopAuto);
    box.addEventListener("pointerdown", () => { touched = true; });

    // On its own, it shows a few tasks while you watch, then waits for you
    function stopAuto() { touched = true; clearTimeout(autoTimer); }
    function autoNext(delay) {
      clearTimeout(autoTimer);
      if (touched || still() || autoI >= chips.length) return;
      autoTimer = setTimeout(async () => {
        if (touched || still() || !inView || document.hidden) { autoNext(1500); return; }
        const b = chips[autoI++];
        chips.forEach(c => c.removeAttribute("aria-current"));
        b.setAttribute("aria-current", "true");
        await run(b.textContent);
        autoNext(4200);
      }, delay);
    }
    if ("IntersectionObserver" in window) new IntersectionObserver(es => { inView = es[0].isIntersecting; }, { threshold: 0.4 }).observe(box);
    autoNext(1600);

    // ---- The mic: only moves the lines. Nothing is recorded, played back or sent. ----
    let stream = null, actx = null, analyser = null, timeData = null, freqData = null, micRaf = 0, micTimer = 0;
    let loudFor = 0, quietFor = 0, talked = false, lastT = 0, heardN = 0;
    const HEARD = [
      "I heard you. On your laptop, I’d act on that right away.",
      "Loud and clear. In the app, your words turn into clicks and typing.",
      "Got it. Get Pluto, and it really does what you just said.",
    ];
    const bandsOut = new Float32Array(24);

    async function micOn() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { note("This browser can’t share a mic with the page. The lines still follow your pointer."); return; }
      stopAuto();
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      } catch {
        stream = null;
        note("The mic is blocked for this page. The lines still follow your pointer.");
        return;
      }
      const AC = window.AudioContext || window.webkitAudioContext;
      actx = new AC();
      analyser = actx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.72;
      actx.createMediaStreamSource(stream).connect(analyser);  // never connected to the speakers, never stored
      timeData = new Uint8Array(analyser.fftSize);
      freqData = new Uint8Array(analyser.frequencyBinCount);
      mic.setAttribute("aria-pressed", "true");
      mic.title = "Stop listening";
      setState("listening", "Listening to you");
      note("Listening on this page only. Nothing is recorded or sent. Press the mic again to stop.");
      micTimer = setTimeout(micOff, 45000);
      lastT = performance.now();
      micLoop();
    }

    function micLoop() {
      micRaf = 0;
      if (!analyser) return;
      const now = performance.now(), dt = Math.min(0.1, (now - lastT) / 1000); lastT = now;
      analyser.getByteTimeDomainData(timeData);
      let sum = 0;
      for (let i = 0; i < timeData.length; i++) { const v = (timeData[i] - 128) / 128; sum += v * v; }
      const lvl = clamp((Math.sqrt(sum / timeData.length) - 0.01) * 9, 0, 1);
      analyser.getByteFrequencyData(freqData);
      for (let b = 0; b < bandsOut.length; b++) bandsOut[b] = (freqData[1 + b * 2] + freqData[2 + b * 2]) / 510;
      if (Field) Field.voice(lvl, bandsOut);
      speak = lvl; kickLine();
      // when you finish saying something, Pluto answers
      if (lvl > 0.2) { loudFor += dt; quietFor = 0; if (loudFor > 0.3) talked = true; }
      else if (lvl < 0.08) {
        loudFor = 0;
        if (talked && (quietFor += dt) > 0.7 && !busy) { talked = false; quietFor = 0; add("pl", HEARD[heardN++ % HEARD.length]); }
      }
      micRaf = requestAnimationFrame(micLoop);
    }

    function micOff() {
      clearTimeout(micTimer);
      if (micRaf) cancelAnimationFrame(micRaf);
      micRaf = 0;
      if (stream) stream.getTracks().forEach(tr => tr.stop());
      if (actx) actx.close().catch(() => {});
      stream = actx = analyser = null;
      speak = 0; talked = false; loudFor = quietFor = 0;
      if (Field) Field.voice(0, null);
      mic.setAttribute("aria-pressed", "false");
      mic.title = "Let this page hear you";
      if (!busy) setState("", "Ready");
      note(FINE);
    }

    mic.addEventListener("click", () => { if (stream) micOff(); else micOn(); });
    document.addEventListener("visibilitychange", () => { if (document.hidden && stream) micOff(); });

    return { update() { if (still()) stopAuto(); } };
  })();

  // ---- The wave button pauses all motion (and remembers) ----
  const mbtn = document.getElementById("motion");
  const syncMotion = () => {
    if (mbtn) { mbtn.setAttribute("aria-pressed", String(paused)); mbtn.title = paused ? "Play the moving lines" : "Pause the moving lines"; }
    if (Field) Field.update();
    if (Con) Con.update();
  };
  if (mbtn) mbtn.addEventListener("click", () => { paused = !paused; store.set("pluto-motion", paused ? "off" : null); syncMotion(); });
  if (mqReduce.addEventListener) mqReduce.addEventListener("change", syncMotion);
  syncMotion();
})();
