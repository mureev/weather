/* CM Weather -- the one-shot diagnostic. Loaded on demand, never in the shell.
 *
 * This exists because of a specific failure: a layout bug that only happens on
 * one phone took six deploys, and each deploy asked its owner to look at
 * something and describe it. That loop does not converge. A desktop browser
 * cannot see the defect, and a person cannot be asked to measure a 16ms frame
 * gap by eye.
 *
 * So: tap the build hash, and this runs the whole battery once -- environment,
 * geometry, colours, the close button, and both animations sampled frame by
 * frame -- and prints a verdict per line. One screenshot answers everything a
 * session could otherwise spend four round trips asking.
 *
 * Not part of `SHELL_FILES` and not precached, so it costs a cold load exactly
 * nothing. Fetched over the same origin, so `default-src 'self'` is untouched.
 * The loader requests it by build and keeps one diagnostic in flight.
 *
 * The one measurement that matters most is **frame pacing**, not position. A
 * transition can report a perfect `translateY` series while nothing reaches
 * the glass, so what this looks for is gaps: if `requestAnimationFrame` stops
 * being called for 200ms, the main thread is busy and no frame can be painted,
 * whatever the computed style says. That distinguishes "the animation is
 * wrong" from "the animation is right and the phone is too busy to draw it",
 * which are different bugs with different fixes and look identical on video.
 */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  if (!$('diagnostic-style')) {
    const style = document.createElement('style');
    style.id = 'diagnostic-style';
    style.textContent = `#dbg{position:fixed;inset:0;z-index:200;overflow:auto;padding:max(14px,var(--safe-top))
  max(16px,env(safe-area-inset-right)) max(18px,env(safe-area-inset-bottom))
  max(16px,env(safe-area-inset-left));background:var(--bg);color:var(--fg)}
#dbg header{display:flex;align-items:center;justify-content:space-between;gap:12px;
  position:sticky;top:0;z-index:1;min-height:48px;background:var(--bg)}
#dbg h2{margin:0;color:var(--fg);font-size:22px;letter-spacing:-.02em;text-transform:none}
#dbg h2:focus{outline:none}
#dbg header button,.diag-comparison button{min-width:44px;min-height:44px;font-size:21px}
#dbg pre{margin:12px 0 0;padding:14px 12px;border-radius:14px;background:var(--card);
  font:11px/1.55 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.diag-try{min-height:44px;padding:0 14px;border-radius:11px;background:var(--card);
  color:var(--accent);font-size:14px;font-weight:650}
.diag-comparison{display:flex;position:fixed;z-index:70;right:14px;
  bottom:max(12px,env(safe-area-inset-bottom));padding:3px;border:1px solid var(--line);
  border-radius:13px;background:var(--bg);box-shadow:0 3px 20px #0005}
.diag-comparison button{padding:0 10px;border-radius:9px;font-size:13px;font-weight:620}
.diag-comparison button[aria-pressed="true"]{background:var(--card2);color:var(--accent)}
.diag-edge-probe{position:fixed;z-index:0;top:5px;left:0;right:0;height:30px;
  pointer-events:none;background:linear-gradient(90deg,var(--bg) 8px,transparent 8px,
    transparent calc(100% - 8px),var(--bg) calc(100% - 8px))}`;
    document.head.appendChild(style);
  }
  const rows = [];
  const OK = 1,
    BAD = 0,
    INFO = -1;
  const say = (verdict, label, value) => rows.push([verdict, label, String(value)]);
  const r1 = n => Math.round(n * 10) / 10;

  /* env() and the viewport units cannot be read from JS, and a custom
     property's computed value is its token stream rather than a length. Both
     have to be given to a box and measured back off it. */
  function lenOf(css) {
    const p = document.createElement('div');
    p.style.cssText = 'position:fixed;top:0;left:0;width:1px;visibility:hidden;' + 'pointer-events:none;height:' + css;
    document.documentElement.appendChild(p);
    const h = p.getBoundingClientRect().height;
    p.remove();
    return Math.round(h);
  }

  const box = sel => {
    const el = document.querySelector(sel);
    return el ? el.getBoundingClientRect() : null;
  };
  const rgb = (sel, prop) => {
    const el = sel === ':root' ? document.documentElement : document.querySelector(sel);
    return el ? getComputedStyle(el)[prop || 'backgroundColor'] : '-';
  };

  /* A colour as three 0-255 numbers, however it was spelt. A `color-mix()`
     computes to `color(srgb r g b)` and everything else to `rgb()`, so one
     colour in the two spellings is two different strings -- compare these. */
  function chans(s) {
    const m = /color\(srgb\s+([\d.e+-]+)\s+([\d.e+-]+)\s+([\d.e+-]+)/.exec(s || '');
    if (m) return [m[1], m[2], m[3]].map(v => parseFloat(v) * 255);
    const r = /rgba?\(([^)]*)\)/.exec(s || '');
    const n = r
      ? r[1]
          .split(/[\s,/]+/)
          .filter(Boolean)
          .slice(0, 3)
          .map(Number)
      : [];
    return n.length === 3 && n.every(isFinite) ? n : null;
  }
  const near = (a, b) => !!a && !!b && a.every((v, i) => Math.abs(v - b[i]) <= 1.5);
  const fmt = c => (c ? '(' + c.map(Math.round).join(',') + ')' : '-');
  /* What a colour value computes to: given to a box and read back, the same
     trick as `lenOf`. */
  function colourOf(css) {
    const p = document.createElement('div');
    p.style.color = css;
    document.documentElement.appendChild(p);
    const c = getComputedStyle(p).color;
    p.remove();
    return c;
  }
  const skyTop = () => chans(colourOf(getComputedStyle(document.documentElement).getPropertyValue('--sky1').trim()));
  /* Either signal, deliberately. The stylesheet keys off `display-mode`, iOS
     also says `navigator.standalone` -- and a phone on which those two
     disagree is a phone where the canvas rule silently did not apply, which
     the lines that use this are there to catch. */
  const installed = () => navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;

  /* ---- who paints the top of the screen -------------------------------
   * Written after two failed attempts at a band across the top of the phone
   * that no render here could reproduce. The rule in AGENTS.md is that a
   * complaint from the device gets a measurement from the device, and this is
   * the measurement: walk down the first 160 points of the screen and report
   * every place the *owner* of that pixel changes.
   *
   * Report the region Safari samples and the start of the artwork separately.
   */
  function skyBand() {
    say(INFO, '— верх экрана —', '');

    const inset = lenOf('env(safe-area-inset-top)');
    say(INFO, 'safe-area сверху', inset + 'pt');
    say(INFO, 'innerHeight / screen', window.innerHeight + ' / ' + screen.height);

    // This runs with the sheet up, so under the clock is the sky *behind the
    // scrim*, and the canvas iOS tints the blur with has to be that, not the
    // undimmed top of the sky (DECISIONS.md §41).
    if (installed()) {
      const s = parseFloat(getComputedStyle($('scrim')).opacity) || 0;
      const top = skyTop();
      const want = top && top.map(c => c * (1 - s));
      const got = chans(rgb(':root'));
      say(
        near(got, want) ? OK : BAD,
        'тон под часами',
        fmt(got) + '  /  ' + fmt(want) + '  (шторка ' + r1(s * 100) + '%)'
      );
    }

    for (const sel of ['.edge-top', '.wrap', '.sky-art']) {
      const b = box(sel);
      say(b ? INFO : BAD, 'rect ' + sel, b ? `top ${r1(b.top)} h ${r1(b.height)}  ${rgb(sel)}` : 'нет элемента');
    }
    const art = document.querySelector('.sky-art');
    const picture = art instanceof HTMLImageElement ? art : null;
    say(
      picture?.naturalWidth ? OK : BAD,
      'арт загружен',
      picture ? picture.naturalWidth + ' × ' + picture.naturalHeight : 'нет элемента'
    );

    // The walk. Only transitions are printed: a run of identical owners is
    // one line, so this stays short enough to photograph.
    const x = Math.round(window.innerWidth / 2);
    let last = null,
      runFrom = 0;
    const seen = [];
    for (let y = 0; y <= 160; y += 2) {
      const el = document.elementFromPoint(x, y);
      const id = el ? (el.id ? '#' + el.id : (el.getAttribute('class') || el.tagName).split(' ')[0]) : 'null';
      if (id !== last) {
        if (last !== null) seen.push(`${runFrom}-${y - 2}: ${last}`);
        last = id;
        runFrom = y;
      }
    }
    seen.push(`${runFrom}-160: ${last}`);
    say(INFO, 'кто сверху (x=центр)', seen.join('   '));
    say(seen.length <= 2 ? OK : INFO, 'смен владельца', seen.length - 1);
  }

  /* ---- the instrumented run ---------------------------------------------
   * Samples every animation frame for `ms`, recording the sheet's actual
   * translateY and whether it is visible. `performance.now()` deltas between
   * consecutive callbacks are the interesting part: a browser that is
   * reflowing cannot call this, so a gap here is a gap on screen.
   */
  function cause(error) {
    const name = error instanceof Error ? error.name : '';
    return ['SyntaxError', 'TypeError', 'InvalidStateError'].includes(name) ? name : 'unknown';
  }

  function watch(ms) {
    const failures = new Map();
    return new Promise(done => {
      const el = $('screen');
      const s = [];
      const t0 = performance.now();
      // One live declaration, resolved once per frame rather than twice.
      //
      // This is the observer effect, and it is large enough to matter: reading
      // a computed style forces a style recalculation, so an instrument that
      // reads two of them per frame reports the animation as jankier than it
      // is. The first version did exactly that and blamed the phone. Every
      // frame here costs one recalc, and `pacing` reports what that costs.
      const cs = getComputedStyle(el);
      const tick = () => {
        const now = performance.now() - t0;
        let y = NaN;
        try {
          y = new DOMMatrixReadOnly(cs.transform).m42;
        } catch (error) {
          const key = cause(error);
          failures.set(key, (failures.get(key) || 0) + 1);
        }
        s.push([now, y, cs.visibility === 'visible' ? 1 : 0]);
        if (now < ms) requestAnimationFrame(tick);
        else done(s);
      };
      requestAnimationFrame(tick);
    }).finally(() => {
      for (const [key, count] of failures) console.warn('frame transform', key, count);
    });
  }

  function pacing(name, s, expectFrom, expectTo) {
    if (!s.length) {
      say(BAD, name, 'кадров не записано');
      return;
    }
    let maxGap = 0,
      slow = 0;
    for (let i = 1; i < s.length; i++) {
      const g = s[i][0] - s[i - 1][0];
      if (g > maxGap) maxGap = g;
      if (g > 20) slow++;
    }
    const first = s[0],
      last = s[s.length - 1];
    const moved = s.filter(f => f[2] === 1);
    say(INFO, name + ': кадров', s.length + ' за ' + Math.round(last[0]) + 'ms');
    say(
      maxGap < 40 ? OK : BAD,
      name + ': макс. пауза',
      Math.round(maxGap) + 'ms' + (maxGap < 40 ? '' : '  ← главный поток занят')
    );
    say(slow <= 2 ? OK : BAD, name + ': кадров >20ms', slow);
    say(INFO, name + ': translateY', r1(first[1]) + ' → ' + r1(last[1]));
    if (moved.length) {
      say(
        Math.abs(moved[0][1] - expectFrom) < 40 ? OK : BAD,
        name + ': первый видимый Y',
        r1(moved[0][1]) + '  (ожидается ' + Math.round(expectFrom) + ')'
      );
    }
    say(
      Math.abs(last[1] - expectTo) < 12 ? OK : BAD,
      name + ': конечный Y',
      r1(last[1]) + '  (ожидается ' + Math.round(expectTo) + ')'
    );
  }

  function environment() {
    const vv = window.visualViewport;
    say(INFO, 'сборка', window.YW_BUILD || '-');
    for (const { id, at, ms, result } of window.YW_DIAGNOSTICS?.placeAttempts?.() || []) {
      say(INFO, 'выбор города', `${id} · ${new Date(at).toLocaleTimeString()} · ${result} · ${ms} ms`);
    }
    say(INFO, 'standalone', navigator.standalone === true);
    say(INFO, 'display-mode', matchMedia('(display-mode: standalone)').matches ? 'standalone' : 'browser');
    say(INFO, 'экран', screen.width + '×' + screen.height + '  dpr ' + window.devicePixelRatio);
    say(INFO, 'inner', window.innerWidth + '×' + window.innerHeight);
    say(
      INFO,
      'visual',
      vv ? Math.round(vv.width) + '×' + Math.round(vv.height) + ' @' + Math.round(vv.offsetTop) : '-'
    );
    say(INFO, 'env t/b', lenOf('env(safe-area-inset-top)') + ' / ' + lenOf('env(safe-area-inset-bottom)'));
    say(INFO, 'vh/dvh', lenOf('100vh') + ' / ' + lenOf('100dvh'));
    say(INFO, 'svh/lvh', lenOf('100svh') + ' / ' + lenOf('100lvh'));
    say(INFO, 'ниже вьюпорта', screen.height - window.innerHeight + 'pt');
    const canvas = rgb(':root'),
      sheet = rgb('#screen');
    const hidden = screen.height - window.innerHeight <= 0;
    say(
      canvas === sheet || hidden ? OK : BAD,
      'канва = лист',
      canvas + '  /  ' + sheet + (canvas !== sheet && hidden ? '  (канвы не видно)' : '')
    );
    if (installed()) {
      const top = skyTop();
      say(near(chans(canvas), top) ? OK : BAD, 'канва = верх неба', fmt(chans(canvas)) + '  /  ' + fmt(top));
      const ob = getComputedStyle(document.documentElement).overscrollBehaviorY;
      say(ob === 'none' ? OK : BAD, 'отскок (html)', ob);
    } else {
      say(near(chans(rgb('.edge-bot')), chans(canvas)) ? OK : BAD, 'edge-bot = канва', rgb('.edge-bot'));
    }
  }

  function chrome() {
    const c = box('#screen .close'),
      g = document.querySelector('#screen .close svg');
    const t = box('#screen-title');
    if (!c || !(g instanceof SVGSVGElement) || !t) {
      say(BAD, 'шапка', 'элементы не найдены');
      return;
    }
    // getBBox is the *ink*, not the box: a path that uses the middle of its
    // viewBox draws an icon smaller than its own width, which is how a 15px
    // glyph turned out to be a 7.5pt mark inside a 30pt circle.
    let ink = null;
    try {
      ink = g.getBBox();
    } catch (error) {
      console.warn('measure ink', cause(error));
    }
    const scale =
      ink && g.viewBox && g.viewBox.baseVal.width ? g.getBoundingClientRect().width / g.viewBox.baseVal.width : 1;
    say(c.width === 30 && c.height === 30 ? OK : BAD, 'круг', r1(c.width) + '×' + r1(c.height));
    if (ink) {
      const w = ink.width * scale;
      say(
        w / c.width > 0.33 && w / c.width < 0.5 ? OK : BAD,
        'крестик / круг',
        r1(w) + 'pt = ' + Math.round((w / c.width) * 100) + '%  (iOS ≈ 40%)'
      );
    }
    /* Centred on the **header**, grabber and all -- not on the title, and not
     * on the title's first line. Both of those were shipped and both read as
     * off: the header is taller than the title, and its padding is asymmetric
     * because the grabber needs room above.
     *
     * So the three gaps are measured against each other rather than against a
     * number in the stylesheet. Top, bottom and right come out equal or the
     * button is not where it claims to be, whatever `--nav-inset` says. */
    const bar = box('#screen .navbar');
    const gapTop = c.top - bar.top;
    const gapBot = bar.bottom - c.bottom;
    const gapRight = bar.right - c.right;
    say(Math.abs(gapTop - gapBot) < 1.5 ? OK : BAD, 'зазоры верх/низ', r1(gapTop) + ' / ' + r1(gapBot));
    say(Math.abs(gapRight - gapTop) < 2 ? OK : BAD, 'зазор справа', r1(gapRight) + '  (верт. ' + r1(gapTop) + ')');
    say(INFO, '--nav-inset', lenOf('var(--nav-inset)') + 'pt');
    // Kept as information rather than a verdict: the button is deliberately
    // *not* aligned to the title any more, so a non-zero number here is now
    // expected and only interesting if it is wild.
    const line = parseFloat(getComputedStyle(document.querySelector('#screen-title')).lineHeight);
    const firstLineMid = t.top + (isFinite(line) ? line : t.height) / 2;
    say(INFO, 'кнопка vs 1-я строка', r1(c.top + c.height / 2 - firstLineMid) + 'pt');
  }

  function geometry(detents) {
    say(INFO, 'детенты (top)', detents.map(d => Math.round(d)).join('  '));
    const b = box('#screen');
    say(
      b && b.bottom >= window.innerHeight - 1 ? OK : BAD,
      'низ листа',
      b ? r1(b.bottom) + '  (вьюпорт ' + window.innerHeight + ')' : '-'
    );
  }

  // An opt-in A/B test for the installed app's native status area. The probe
  // is behind the artwork and uses no extra inset. Desktop screenshots can
  // verify the geometry, but only an iPhone shows whether iOS changes its blur.
  function compareScrollEdge(english, opener) {
    const wrap = document.querySelector('.wrap');
    if (!(wrap instanceof HTMLElement)) return;
    const oldStyle = wrap.getAttribute('style');
    const controls = document.createElement('div');
    controls.id = 'edge-comparison';
    controls.className = 'diag-comparison';
    controls.setAttribute('role', 'group');
    controls.setAttribute('aria-label', english ? 'Status area comparison' : 'Сравнение верхнего края');
    let probe = null;
    const choose = on => {
      setPressed(on);
      if (on === Boolean(probe)) return;
      if (!on) {
        probe.remove();
        probe = null;
        if (oldStyle === null) wrap.removeAttribute('style');
        else wrap.setAttribute('style', oldStyle);
        return;
      }
      wrap.style.position = 'relative';
      wrap.style.zIndex = '1';
      const edge = document.createElement('div');
      edge.className = 'diag-edge-probe';
      edge.setAttribute('aria-hidden', 'true');
      document.body.insertBefore(edge, wrap);
      probe = edge;
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          if (edge === probe) edge.style.top = '4px';
        })
      );
    };
    const control = (text, action) => {
      const button = document.createElement('button');
      button.textContent = text;
      button.addEventListener('click', action);
      return button;
    };
    const normal = control(english ? 'System' : 'Система', () => choose(false));
    const trial = control(english ? 'Trial' : 'Проба', () => choose(true));
    const close = control('×', () => {
      choose(false);
      controls.remove();
      opener?.focus();
    });
    close.setAttribute('aria-label', english ? 'End comparison' : 'Завершить сравнение');
    const setPressed = on => {
      normal.setAttribute('aria-pressed', String(!on));
      trial.setAttribute('aria-pressed', String(on));
    };
    controls.append(normal, trial, close);
    document.body.append(controls);
    setPressed(false);
    const card = document.querySelector('.hero');
    if (card instanceof HTMLElement) scrollTo(0, scrollY + card.getBoundingClientRect().top + card.offsetHeight * 0.44);
    normal.focus({ preventScroll: true });
  }

  function render() {
    const english = document.documentElement.lang === 'en';
    const active = document.activeElement;
    const opener = active instanceof HTMLElement ? active : null;
    const wrap = document.querySelector('.wrap');
    if (!(wrap instanceof HTMLElement)) return;
    const comparison = document.getElementById('edge-comparison');
    const el = document.createElement('div');
    el.id = 'dbg';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-modal', 'true');
    el.setAttribute('aria-labelledby', 'dbg-title');
    const header = document.createElement('header');
    const title = document.createElement('h2');
    title.id = 'dbg-title';
    title.textContent = english ? 'Diagnostics' : 'Диагностика';
    title.tabIndex = -1;
    const close = document.createElement('button');
    close.textContent = '×';
    close.setAttribute('aria-label', english ? 'Close' : 'Закрыть');
    const dismiss = () => {
      wrap.inert = false;
      if (comparison) comparison.inert = false;
      document.documentElement.classList.remove('locked');
      el.remove();
      opener?.focus({ preventScroll: true });
    };
    close.addEventListener('click', dismiss);
    el.addEventListener('keydown', e => {
      if (window.YW_DIAGNOSTICS) window.YW_DIAGNOSTICS.handleDialogKeys(e, dismiss);
      else if (e.key === 'Escape') dismiss();
    });
    header.append(title, close);
    const pre = document.createElement('pre');
    pre.lang = 'ru';
    const bad = rows.filter(r => r[0] === BAD).length;
    const head =
      (bad ? '✗ ПРОБЛЕМ: ' + bad : '✓ всё в порядке') + '   ' + new Date().toLocaleTimeString('ru-RU') + '\n\n';
    pre.textContent =
      head +
      rows
        .map(
          ([v, k, val]) =>
            (v === OK ? '✓ ' : v === BAD ? '✗ ' : '  ') + (k + '                        ').slice(0, 24) + val
        )
        .join('\n');
    el.append(header);
    if (installed() && !comparison) {
      const compare = document.createElement('button');
      compare.className = 'diag-try';
      compare.textContent = english ? 'Compare the status area' : 'Сравнить верхний край';
      compare.addEventListener('click', () => {
        dismiss();
        compareScrollEdge(english, opener);
      });
      el.append(compare);
    }
    el.append(pre);
    wrap.inert = true;
    if (comparison) comparison.inert = true;
    document.documentElement.classList.add('locked');
    document.body.append(el);
    title.focus({ preventScroll: true });
  }

  /** Frame pacing with **no style reads at all** -- the control.
   *
   *  `watch` resolves a computed style once per frame, which forces a recalc
   *  and makes every animation it measures look worse than it is. This runs
   *  the same number of frames and touches nothing, so the difference between
   *  the two numbers is the instrument's own cost. Without it, a report saying
   *  "26 of 28 frames over 20ms" cannot be read: it might be the app, and it
   *  might be the tape measure.
   */
  function idlePacing(ms) {
    return new Promise(done => {
      const gaps = [];
      let last = performance.now();
      const t0 = last;
      const tick = () => {
        const now = performance.now();
        gaps.push(now - last);
        last = now;
        if (now - t0 < ms) requestAnimationFrame(tick);
        else done(gaps);
      };
      requestAnimationFrame(tick);
    });
  }

  async function run() {
    if (document.querySelector('#screen.open')) return;
    const wait = ms => new Promise(r => setTimeout(r, ms));
    environment();

    const idle = await idlePacing(400);
    if (document.querySelector('#screen.open')) return;
    const idleSlow = idle.filter(g => g > 20).length;
    say(
      INFO,
      'холостой ход',
      idle.length + ' кадров, >20ms: ' + idleSlow + ', макс ' + Math.round(Math.max.apply(null, idle)) + 'ms'
    );

    // A real day, opened the way a finger opens it, so nothing here is a
    // special path that behaves better than the one that ships.
    const row = document.querySelector('.day[data-day]');
    if (!(row instanceof HTMLButtonElement)) {
      say(BAD, 'запуск', 'нет строки дня');
      render();
      return;
    }

    const innerBefore = window.innerHeight;
    const opening = watch(900);
    row.click();
    if (history.state?.yw !== 'day' || history.state.arg !== row.dataset.day) return;
    // Back or dismissal by the user cancels the measurement. A second Back
    // would leave the app, or close a different sheet opened in the meantime.
    let interrupted = false;
    const listen = new AbortController();
    window.addEventListener(
      'popstate',
      () => {
        interrupted = true;
      },
      { once: true, signal: listen.signal }
    );
    const openSeries = await opening;
    if (interrupted) return;

    /* The line this whole investigation turns on.
     *
     * A scroll lock that pins the document -- `body { position: fixed }`, the
     * textbook one -- collapses a standalone iOS web app to the **small**
     * viewport. `innerHeight` drops by the status-bar inset and stays there
     * while the sheet is open, which is where an unpaintable 59pt band along
     * the bottom of the phone came from, and six deploys went looking for it
     * in the stylesheet. Nothing on a desktop can show this: no desktop
     * browser has a small viewport to collapse to.
     *
     * So it is measured *while the sheet is up*, which is the only moment the
     * lock is applied. `lvh` is the display; `innerHeight` must equal it. */
    say(
      window.innerHeight === innerBefore ? OK : BAD,
      'inner при открытом',
      window.innerHeight + (window.innerHeight === innerBefore ? '' : '  ← было ' + innerBefore + ', документ запинен')
    );
    say(window.innerHeight === lenOf('100lvh') ? OK : BAD, 'inner = lvh', window.innerHeight + ' / ' + lenOf('100lvh'));

    const h = $('screen').offsetHeight;
    const midCss = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sheet-mid')) || 38;
    pacing('открытие', openSeries, h, (h * midCss) / 100);

    geometry([box('#screen') ? box('#screen').top : 0]);
    chrome();
    skyBand();

    await wait(300);
    listen.abort();
    if (interrupted || history.state?.yw !== 'day' || history.state.arg !== row.dataset.day) return;
    const closing = watch(900);
    $('close').click();
    pacing('закрытие', await closing, (h * midCss) / 100, h);

    await wait(200);
    if (!document.querySelector('#screen.open')) render();
  }

  run().finally(() => $('dbg-js')?.remove());
})();
