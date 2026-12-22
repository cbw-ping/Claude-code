/* CBWCode 设计板 · 交互与装配 */

(function () {
  const M = window.DesignMock;
  const DEMO = { bp: 'L', state: 'idle', tab: 'changes', typed: '', chips: false };

  function scaledMount(el, o) {
    el.dataset.mock = JSON.stringify(o);
    M.mountMock(el);
  }

  function mountAll() {
    document.querySelectorAll('[data-mock]').forEach((el) => M.mountMock(el));
    mountDemo();
  }

  function mountDemo() {
    const stage = document.getElementById('demoStage');
    const el = document.getElementById('demoMock');
    if (!stage || !el) return;
    const W = { L: 1440, M: 1360, S: 1180, XS: 860 }[DEMO.bp];
    scaledMount(el, { ...DEMO });
    const scale = Math.min(1, stage.clientWidth / W);
    el.style.transform = `scale(${scale})`;
    stage.style.height = Math.round(900 * scale) + 'px';
    const t = document.getElementById('winTitle');
    if (t) t.textContent = `cbwcode — ${W} × 900`;
  }

  /* 顶部演示控制条 */
  function applyQuery() {
    const q = new URLSearchParams(location.search);
    if (q.get('bp')) DEMO.bp = q.get('bp').toUpperCase();
    if (q.get('state')) DEMO.state = q.get('state');
    if (q.get('tab')) DEMO.tab = q.get('tab');
    if (q.get('typed') === '1') DEMO.typed = '把 40 行改成虚拟滚动后，切换会话还会闪吗？';
  }

  function syncControls() {
    document.querySelectorAll('[data-bp-btn]').forEach((b) => b.classList.toggle('on', b.dataset.bpBtn === DEMO.bp));
    const sel = document.getElementById('stateSel');
    if (sel) sel.value = DEMO.state;
    document.querySelectorAll('[data-tab-btn]').forEach((b) => b.classList.toggle('on', b.dataset.tabBtn === DEMO.tab));
  }

  function bindDemo() {
    document.querySelectorAll('[data-bp-btn]').forEach((b) => {
      b.addEventListener('click', () => {
        DEMO.bp = b.dataset.bpBtn;
        document.querySelectorAll('[data-bp-btn]').forEach((x) => x.classList.toggle('on', x === b));
        mountDemo();
        updateDemoHints();
      });
    });
    document.querySelectorAll('[data-tab-btn]').forEach((b) => {
      b.addEventListener('click', () => {
        DEMO.tab = b.dataset.tabBtn;
        document.querySelectorAll('[data-tab-btn]').forEach((x) => x.classList.toggle('on', x === b));
        mountDemo();
      });
    });
    const sel = document.getElementById('stateSel');
    if (sel) sel.addEventListener('change', () => { DEMO.state = sel.value; applyStateDefaults(DEMO.state); mountDemo(); updateDemoHints(); });
    const inspBtn = document.getElementById('inspToggle');
    if (inspBtn) inspBtn.addEventListener('click', () => {
      DEMO.inspector = DEMO.inspector === 'rail' ? 'open' : 'rail';
      inspBtn.textContent = DEMO.inspector === 'rail' ? '⌘B 展开 Inspector' : '⌘B 收起 Inspector';
      mountDemo();
    });
    const typed = document.getElementById('typedToggle');
    if (typed) typed.addEventListener('click', () => {
      DEMO.typed = DEMO.typed ? '' : '把 40 行改成虚拟滚动后，切换会话还会闪吗？';
      typed.classList.toggle('on', !!DEMO.typed);
      mountDemo();
    });
    document.querySelectorAll('[data-theme-btn]').forEach((b) => {
      b.addEventListener('click', () => {
        document.documentElement.dataset.theme = b.dataset.themeBtn;
        document.querySelectorAll('[data-theme-btn]').forEach((x) => x.classList.toggle('on', x === b));
      });
    });
  }

  // 某些状态预设 Tab 与徽标，避免用户困惑
  function applyStateDefaults(state) {
    if (state === 'permission') DEMO.tab = 'tasks';
    if (state === 'compacting' || state === 'compacted') DEMO.tab = 'context';
    document.querySelectorAll('[data-tab-btn]').forEach((x) => x.classList.toggle('on', x.dataset.tabBtn === DEMO.tab));
  }

  function updateDemoHints() {
    const hint = document.getElementById('demoHint');
    if (!hint) return;
    const map = {
      L: 'Rail 58 · 对话 820（左移 95 避让）· Inspector 340 浮条',
      M: 'Rail 58 · 对话居中 820 · Inspector 收成 44 图标轨，点击展开覆盖抽屉',
      S: 'Rail 56 · 对话 min(820, 宽−48) · Inspector 抽屉 400（带遮罩）',
      XS: '底部 Tab 56 · 对话全宽 · 状态条并入 20 高 · Inspector 变底部 Sheet',
    };
    hint.textContent = map[DEMO.bp];
  }

  /* 侧栏高亮 */
  function bindSpy() {
    const links = [...document.querySelectorAll('.nav a[href^="#"]')];
    const sections = links
      .map((a) => document.querySelector(a.getAttribute('href')))
      .filter(Boolean);
    if (!sections.length) return;
    const update = () => {
      const y = window.scrollY + 160;
      let cur = sections[0];
      sections.forEach((sec) => { if (sec.offsetTop <= y) cur = sec; });
      links.forEach((a) => a.classList.toggle('on', a.getAttribute('href') === '#' + cur.id));
    };
    let ticking = false;
    window.addEventListener('scroll', () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => { update(); ticking = false; });
    }, { passive: true });
    update();
  }

  /* 主题初始化：跟随系统 */
  function initTheme() {
    const forced = new URLSearchParams(location.search).get('theme');
    const prefersLight = forced ? forced === 'light' : window.matchMedia('(prefers-color-scheme: light)').matches;
    document.documentElement.dataset.theme = prefersLight ? 'light' : 'dark';
    const active = prefersLight ? 'light' : 'dark';
    document.querySelectorAll('[data-theme-btn]').forEach((x) => x.classList.toggle('on', x.dataset.themeBtn === active));
  }

  let t;
  window.addEventListener('resize', () => {
    clearTimeout(t);
    t = setTimeout(mountDemo, 150);
  });

  document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    applyQuery();
    bindDemo();
    syncControls();
    bindSpy();
    updateDemoHints();
    mountAll();
    // 字体加载完成后重算缩放
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(mountAll);
  });
})();
