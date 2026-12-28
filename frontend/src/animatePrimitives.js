/* ==========================================================================
   Animate UI Primitives (Vanilla JS Port of animate-ui.com/docs/primitives)
   - SlidingNumber (high-energy odometer digit reels with spring landing pop)
   - SplittingText (word/char spring reveal)
   - HighlightPill (shared layoutId gliding indicator)
   - Magnetic effect
   - RippleButton (coordinate-accurate expanding ripple)
   - ParticleBurst (micro-interaction spring sparks)
   Respects prefers-reduced-motion automatically.
   ========================================================================== */

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/* --------------------------------------------------------------------------
   1. SLIDING NUMBER (animate-ui.com/docs/primitives/texts/sliding-number)
   High-energy mechanical odometer drums with staggered spring deceleration
   and tactile landing bounce.
   -------------------------------------------------------------------------- */
export function playSlidingNumber(el, formattedStr, { staggerMs = 46, baseDelayMs = 40, extraSpins = 1 } = {}) {
  if (!el) return;
  const text = String(formattedStr);

  if (reducedMotion()) {
    el.textContent = text;
    return;
  }

  el.setAttribute('aria-label', text);
  el.innerHTML = '';
  el.classList.remove('au-num-landed');
  el.classList.add('au-sliding-num');

  const SLOT_H = 1.26;
  const chars = Array.from(text);
  const drums = [];
  let digitIndex = 0;
  let sepBuffer = '';

  const flushSep = () => {
    if (!sepBuffer) return;
    const sep = document.createElement('span');
    sep.className = 'au-digit-sep';
    sep.setAttribute('aria-hidden', 'true');
    sep.textContent = sepBuffer.replace(/ /g, '\u00A0');
    el.appendChild(sep);
    sepBuffer = '';
  };

  chars.forEach((ch) => {
    if (/[0-9]/.test(ch)) {
      flushSep();
      const target = Number(ch);
      const slot = document.createElement('span');
      slot.className = 'au-digit-slot';
      slot.setAttribute('aria-hidden', 'true');

      // Exact proportional width sizer matching the target digit at any viewport size
      const sizer = document.createElement('span');
      sizer.className = 'au-digit-sizer';
      sizer.textContent = ch;

      const track = document.createElement('span');
      track.className = 'au-digit-track';

      // Build a longer reel with trailing buffer cells so digits never clip into blank space
      const startDigit = (target + 3 + (digitIndex % 4)) % 10;
      const baseSteps = target >= startDigit ? target - startDigit : (10 - startDigit) + target;
      const spinBonus = extraSpins > 0 && digitIndex >= 1 ? 10 : 0;
      const endOffset = startDigit + baseSteps + spinBonus;
      const totalCells = endOffset + 3;

      let html = '';
      for (let i = 0; i < totalCells; i++) {
        html += `<span class="au-digit-cell">${i % 10}</span>`;
      }
      track.innerHTML = html;

      const startOffset = startDigit;
      const dur = 760 + Math.min(digitIndex, 6) * 80;
      track.style.transform = `translate3d(-50%, -${(startOffset * SLOT_H).toFixed(4)}em, 0)`;
      track.style.transitionDuration = `${dur}ms`;
      track.style.transitionDelay = `${baseDelayMs + digitIndex * staggerMs}ms`;

      slot.appendChild(sizer);
      slot.appendChild(track);
      el.appendChild(slot);
      drums.push({ track, endOffset, finishAt: baseDelayMs + digitIndex * staggerMs + dur });
      digitIndex++;
    } else {
      sepBuffer += ch;
    }
  });
  flushSep();

  requestAnimationFrame(() => {
    void el.offsetWidth;
    let maxFinish = 0;
    drums.forEach(({ track, endOffset, finishAt }) => {
      if (finishAt > maxFinish) maxFinish = finishAt;
      track.classList.add('is-rolling');
      track.style.transform = `translate3d(-50%, -${(endOffset * SLOT_H).toFixed(4)}em, 0)`;
    });
    if (maxFinish > 0) {
      clearTimeout(el._landT);
      el._landT = setTimeout(() => {
        el.classList.add('au-num-landed');
      }, Math.max(200, maxFinish - 120));
    }
  });
}

/* --------------------------------------------------------------------------
   2. SPLITTING TEXT (animate-ui.com/docs/primitives/texts/splitting)
   -------------------------------------------------------------------------- */
export function initSplittingText(root = document) {
  const nodes = root.querySelectorAll('[data-au-split]');
  nodes.forEach((el) => {
    if (el.dataset.auSplitDone === '1') return;
    el.dataset.auSplitDone = '1';

    const mode = el.dataset.auSplit || 'words';
    const baseDelay = Number(el.dataset.auDelay || 50);
    const step = Number(el.dataset.auStep || 55);
    const raw = el.textContent.trim();
    if (!raw) return;

    el.setAttribute('aria-label', raw);
    const parts = mode === 'chars' ? Array.from(raw) : raw.split(/\s+/);
    el.innerHTML = parts
      .map((part, i) => {
        const safe = part === ' ' ? '&nbsp;' : part;
        const space = mode === 'words' && i < parts.length - 1 ? '&nbsp;' : '';
        return `<span class="au-split-mask" aria-hidden="true"><span class="au-split-unit" style="--au-delay:${baseDelay + i * step}ms">${safe}</span></span>${space}`;
      })
      .join('');
  });
}

/* --------------------------------------------------------------------------
   3. GLIDING HIGHLIGHT INDICATOR (animate-ui.com/docs/primitives/effects/highlight)
   -------------------------------------------------------------------------- */
export function moveGlideIndicator(container, activeEl) {
  if (!container || !activeEl) return;
  let pill = container.querySelector(':scope > .au-glide-pill');
  if (!pill) {
    pill = document.createElement('span');
    pill.className = 'au-glide-pill';
    pill.setAttribute('aria-hidden', 'true');
    container.prepend(pill);
  }

  const cRect = container.getBoundingClientRect();
  const aRect = activeEl.getBoundingClientRect();
  if (!aRect.width || !aRect.height) return;

  const x = aRect.left - cRect.left;
  const y = aRect.top - cRect.top;
  pill.style.width = `${aRect.width.toFixed(1)}px`;
  pill.style.height = `${aRect.height.toFixed(1)}px`;
  pill.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
  pill.style.opacity = '1';
}

/* --------------------------------------------------------------------------
   4. RIPPLE BUTTON (animate-ui.com/docs/primitives/buttons/ripple)
   -------------------------------------------------------------------------- */
export function bindRippleEffect(selector = '[data-au-ripple]') {
  document.addEventListener('pointerdown', (e) => {
    if (reducedMotion()) return;
    const btn = e.target.closest?.(selector);
    if (!btn) return;

    const r = btn.getBoundingClientRect();
    const size = Math.max(r.width, r.height) * 2.1;
    const x = e.clientX - r.left - size / 2;
    const y = e.clientY - r.top - size / 2;

    const rip = document.createElement('span');
    rip.className = 'au-ripple-wave';
    rip.style.width = `${size}px`;
    rip.style.height = `${size}px`;
    rip.style.left = `${x}px`;
    rip.style.top = `${y}px`;
    btn.appendChild(rip);
    rip.addEventListener('animationend', () => rip.remove(), { once: true });
  });
}

/* --------------------------------------------------------------------------
   5. MAGNETIC EFFECT (animate-ui.com/docs/primitives/effects/magnetic)
   -------------------------------------------------------------------------- */
export function bindMagneticEffect(selector = '[data-au-magnetic]') {
  if (reducedMotion()) return;
  const els = document.querySelectorAll(selector);
  els.forEach((el) => {
    const strength = Number(el.dataset.auStrength || 0.24);
    el.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse') return;
      const r = el.getBoundingClientRect();
      const dx = (e.clientX - (r.left + r.width / 2)) * strength;
      const dy = (e.clientY - (r.top + r.height / 2)) * strength;
      el.style.setProperty('--mag-x', `${dx.toFixed(1)}px`);
      el.style.setProperty('--mag-y', `${dy.toFixed(1)}px`);
    });
    el.addEventListener('pointerleave', () => {
      el.style.setProperty('--mag-x', '0px');
      el.style.setProperty('--mag-y', '0px');
    });
  });
}

/* --------------------------------------------------------------------------
   6. MICRO PARTICLE BURST (animate-ui.com/docs/primitives/effects/particles)
   -------------------------------------------------------------------------- */
export function emitParticleBurst(targetEl, colors = ['#FFD700', '#FFFFFF', '#009fe3'], count = 14) {
  if (reducedMotion() || !targetEl) return;
  const r = targetEl.getBoundingClientRect();
  if (!r.width && !r.height) return;

  const cx = r.left + r.width / 2;
  const cy = r.top + r.height / 2;
  const host = document.createElement('div');
  host.className = 'au-burst-host';
  host.style.left = `${cx}px`;
  host.style.top = `${cy}px`;

  for (let i = 0; i < count; i++) {
    const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.35;
    const dist = 42 + Math.random() * 58;
    const tx = Math.cos(angle) * dist;
    const ty = Math.sin(angle) * dist;
    const size = 5 + Math.random() * 6;

    const p = document.createElement('span');
    p.className = 'au-burst-dot';
    p.style.width = `${size}px`;
    p.style.height = `${size}px`;
    p.style.background = colors[i % colors.length];
    p.style.setProperty('--bx', `${tx.toFixed(1)}px`);
    p.style.setProperty('--by', `${ty.toFixed(1)}px`);
    p.style.animationDelay = `${Math.round(Math.random() * 60)}ms`;
    host.appendChild(p);
  }

  document.body.appendChild(host);
  setTimeout(() => host.remove(), 820);
}

/* --------------------------------------------------------------------------
   7. SWAPPING TEXT (animate-ui.com/docs/primitives/animate-ui/swapping-text)
   Clean 2-beat letter-by-letter vertical swap (fast exit -> staggered enter)
   with exact rendered layer width measurement and zero horizontal clipping.
   -------------------------------------------------------------------------- */
const swappingRegistry = new WeakMap();

export function initSwappingText(root = document) {
  const nodes = root.querySelectorAll('[data-au-swap]');
  nodes.forEach((el) => {
    if (el.dataset.auSwapDone === '1') return;
    el.dataset.auSwapDone = '1';

    let words = [];
    try { words = JSON.parse(el.dataset.auSwap || '[]'); } catch { words = []; }
    if (!Array.isArray(words) || words.length < 2) return;

    const exitStagger = 16;
    const enterStagger = Number(el.dataset.auSwapStagger || 22);
    const intervalMs = Number(el.dataset.auSwapDuration || 2500);
    const direction = el.dataset.auSwapDir === 'down' ? 'down' : 'up';

    el.setAttribute('aria-label', words[0]);
    el.classList.add('au-swap-root');
    el.innerHTML = `<span class="au-swap-stage" aria-hidden="true"></span>`;

    const stageEl = el.querySelector('.au-swap-stage');
    let currentIdx = 0;
    let timer = null;
    let widthTimer = null;
    let exitCleanupTimer = null;
    let settleTimer = null;

    function buildCharsHtml(word, animClass = '', stepMs = 0, baseDelayMs = 0) {
      return Array.from(word)
        .map((ch, i) => {
          const safe = ch === ' ' ? '\u00A0' : ch;
          const style = animClass ? ` style="animation-delay:${baseDelayMs + i * stepMs}ms"` : '';
          return `<span class="au-swap-char${animClass ? ' ' + animClass : ''}"${style}>${safe}</span>`;
        })
        .join('');
    }

    function measureLayerWidth(layerEl) {
      if (!layerEl) return 0;
      return Math.ceil(layerEl.scrollWidth || layerEl.offsetWidth || 0);
    }

    function renderStatic(word) {
      clearTimeout(widthTimer);
      clearTimeout(exitCleanupTimer);
      clearTimeout(settleTimer);
      stageEl.style.width = 'auto';
      stageEl.innerHTML = `<span class="au-swap-layer is-current">${buildCharsHtml(word)}</span>`;
      requestAnimationFrame(() => {
        const w = measureLayerWidth(stageEl.querySelector('.is-current'));
        if (w > 0) stageEl.style.width = `${w}px`;
      });
    }

    function swapTo(nextIdx) {
      if (reducedMotion()) {
        renderStatic(words[0]);
        return;
      }
      clearTimeout(widthTimer);
      clearTimeout(exitCleanupTimer);
      clearTimeout(settleTimer);

      const prevWord = words[currentIdx];
      const nextWord = words[nextIdx];
      currentIdx = nextIdx;
      el.setAttribute('aria-label', nextWord);

      const outClass = direction === 'down' ? 'au-swap-out-down' : 'au-swap-out-up';
      const inClass = direction === 'down' ? 'au-swap-in-down' : 'au-swap-in-up';

      // Two-beat choreography: old word sweeps out quickly, new word waves in right behind it
      const enterBaseDelay = 135;
      stageEl.innerHTML =
        `<span class="au-swap-layer is-exiting">${buildCharsHtml(prevWord, outClass, exitStagger, 0)}</span>` +
        `<span class="au-swap-layer is-entering">${buildCharsHtml(nextWord, inClass, enterStagger, enterBaseDelay)}</span>`;

      const exitingEl = stageEl.querySelector('.is-exiting');
      const enteringEl = stageEl.querySelector('.is-entering');
      const nextW = measureLayerWidth(enteringEl);
      if (nextW > 0) {
        // Hold current width until exit starts clearing, then smoothly hug the new word
        widthTimer = setTimeout(() => {
          stageEl.style.width = `${nextW}px`;
        }, 90);
      }

      const exitDoneMs = prevWord.length * exitStagger + 290;
      exitCleanupTimer = setTimeout(() => {
        exitingEl?.remove();
      }, exitDoneMs);

      const enterDoneMs = enterBaseDelay + nextWord.length * enterStagger + 390;
      settleTimer = setTimeout(() => {
        stageEl.innerHTML = `<span class="au-swap-layer is-current">${buildCharsHtml(nextWord)}</span>`;
        const settledW = measureLayerWidth(stageEl.querySelector('.is-current'));
        if (settledW > 0) stageEl.style.width = `${settledW}px`;
      }, enterDoneMs);
    }

    renderStatic(words[0]);

    function refitCurrent() {
      const layer = stageEl.querySelector('.is-entering, .is-current');
      const w = measureLayerWidth(layer);
      if (w > 0) stageEl.style.width = `${w}px`;
    }

    if (document.fonts?.ready) {
      document.fonts.ready.then(refitCurrent);
    }
    window.addEventListener('resize', refitCurrent, { passive: true });

    const controller = {
      start() {
        if (reducedMotion()) return;
        this.stop();
        currentIdx = 0;
        renderStatic(words[0]);
        timer = setInterval(() => {
          if (document.hidden) return;
          swapTo((currentIdx + 1) % words.length);
        }, intervalMs);
      },
      stop() {
        clearTimeout(widthTimer);
        clearTimeout(exitCleanupTimer);
        clearTimeout(settleTimer);
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
      }
    };
    swappingRegistry.set(el, controller);
  });
}

export function syncSwappingTexts(activeSlideEl) {
  document.querySelectorAll('[data-au-swap]').forEach((el) => {
    const ctrl = swappingRegistry.get(el);
    if (!ctrl) return;
    if (activeSlideEl && activeSlideEl.contains(el)) ctrl.start();
    else ctrl.stop();
  });
}

/* --------------------------------------------------------------------------
   8. BUBBLE BACKGROUND (animate-ui.com/docs/backgrounds/bubble)
   5 animated color-blended radial gradient bubbles + 6th spring-physics
   interactive pointer follower (stiffness: 100, damping: 20).
   Pauses automatically when tab is hidden or reduced-motion is preferred.
   -------------------------------------------------------------------------- */
export function initBubbleBackground(containerEl, { interactive = true } = {}) {
  if (!containerEl) return;
  const pointerOrb = containerEl.querySelector('.au-bubble-interactive');
  if (!interactive || !pointerOrb || reducedMotion()) return;

  let targetX = 0;
  let targetY = 0;
  let currX = 0;
  let currY = 0;
  let velX = 0;
  let velY = 0;
  let rafId = null;

  // Spring constants matching Animate UI defaults (stiffness 100, damping 20)
  const stiffness = 100;
  const damping = 20;
  let lastTs = performance.now();

  function tick(now) {
    if (document.hidden) {
      rafId = null;
      return;
    }
    const dt = Math.min(0.032, (now - lastTs) / 1000);
    lastTs = now;

    const ax = (targetX - currX) * stiffness - velX * damping;
    const ay = (targetY - currY) * stiffness - velY * damping;
    velX += ax * dt;
    velY += ay * dt;
    currX += velX * dt;
    currY += velY * dt;

    pointerOrb.style.transform = `translate3d(${currX.toFixed(1)}px, ${currY.toFixed(1)}px, 0)`;

    if (Math.abs(targetX - currX) > 0.4 || Math.abs(targetY - currY) > 0.4 || Math.abs(velX) > 0.4 || Math.abs(velY) > 0.4) {
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = null;
    }
  }

  function wake() {
    if (!rafId && !document.hidden) {
      lastTs = performance.now();
      rafId = requestAnimationFrame(tick);
    }
  }

  function updateTarget(clientX, clientY) {
    const r = containerEl.getBoundingClientRect();
    targetX = clientX - (r.left + r.width / 2);
    targetY = clientY - (r.top + r.height / 2);
    wake();
  }

  window.addEventListener('pointermove', (e) => {
    updateTarget(e.clientX, e.clientY);
  }, { passive: true });

  document.addEventListener('visibilitychange', () => {
    containerEl.classList.toggle('is-paused', document.hidden);
    if (!document.hidden) wake();
  });
}
