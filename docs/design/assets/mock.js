/* CBWCode 设计板 · 界面模拟渲染器
   仅用于设计评审：尺寸、层级、状态与 01–05 文档一一对应，不是业务代码。 */

const ICONS = {
  chat: '<path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2z"/>',
  diff: '<path d="M8 3v18M16 3v18M3 8h18M3 16h18"/>',
  tasks: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/>',
  history: '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v4l3 2"/>',
  plug: '<path d="M9 3v6M15 3v6"/><path d="M6 9h12v3a6 6 0 0 1-12 0z"/><path d="M12 18v3"/>',
  wand: '<path d="M15 4V2M15 10V8M11 6H9M21 6h-2"/><path d="M4 20L18 6l2 2L6 22z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1l2-1.5-2-3.4-2.3 1a7 7 0 0 0-1.7-1L14.5 2h-4l-.4 2.6a7 7 0 0 0-1.7 1l-2.3-1-2 3.4L6 11a7 7 0 0 0 0 2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 1.7 1l.4 2.6h4l.4-2.6a7 7 0 0 0 1.7-1l2.3 1 2-3.4-2-1.5c.05-.33.1-.66.1-1z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.7v.5"/><path d="M12 17h.01"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
  send: '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="1.5"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
  alert: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 4.2 2.6 18a1.5 1.5 0 0 0 1.3 2.2h16.2a1.5 1.5 0 0 0 1.3-2.2L13.7 4.2a1.5 1.5 0 0 0-2.6 0z"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 4v5h-5"/>',
  branch: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="8" r="2.5"/><path d="M6 8.5v7"/><path d="M8.5 6h4a3 3 0 0 1 3 3v.5"/>',
  down: '<path d="M12 5v14"/><path d="M5 12l7 7 7-7"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  file: '<path d="M14 3v5h5"/><path d="M6 3h8l5 5v13H6z"/>',
  spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>',
  user: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c1.5-3.5 4-5 7-5s5.5 1.5 7 5"/>',
  back: '<path d="M15 18l-6-6 6-6"/>',
};

function ic(name, size = 16, extra = '') {
  return `<svg class="ic" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"
    style="flex:none" ${extra}>${ICONS[name] || ''}</svg>`;
}

const kbd = (k) => `<span class="kbd">${k}</span>`;

/* ---------------- 片段 ---------------- */

function rail(o) {
  const active = o.rail || 'chat';
  const item = (key, icon, badge, warn) => `
    <div class="rail-item ${active === key ? 'active' : ''}">
      ${ic(icon, 20)}${badge ? `<span class="rail-badge ${warn ? 'warn' : ''}">${badge}</span>` : ''}
    </div>`;
  return `<aside class="rail">
    <div class="rail-brand">C</div>
    <div class="rail-group">
      ${item('chat', 'chat', '2')}
      ${item('diff', 'diff', '6')}
      ${item('tasks', 'tasks', o.state === 'permission' ? '!' : '7', o.state === 'permission')}
      ${item('history', 'history')}
      ${item('mcp', 'plug')}
      ${item('skills', 'wand')}
    </div>
    <div class="rail-gap"></div>
    <div class="rail-group">
      ${o.state === 'permission' ? `<div class="rail-item rail-lock" title="等待确认">${ic('shield', 20)}</div>` : ''}
      <div class="rail-item">${ic('settings', 20)}</div>
      <div class="rail-item">${ic('help', 20)}</div>
      <div class="rail-avatar">CB</div>
    </div>
  </aside>`;
}

function header(o) {
  const offline = o.state === 'offline';
  if (o.bp === 'XS') {
    return `<header class="hdr hdr-xs">
      <span class="icon-btn">${ic('back', 17)}</span>
      <div class="title">会话列表虚拟滚动改造</div>
      <div class="hdr-actions"><span class="icon-btn">${ic('search', 15)}</span><span class="icon-btn">${ic('settings', 15)}</span></div>
    </header>`;
  }
  const recon = o.state === 'reconnecting';
  const live = o.state === 'streaming';
  return `<header class="hdr">
    <div class="crumb">
      <span class="path">~/repo/cbwcode</span>
      <span class="dot">·</span>
      <span class="pill tiny">${ic('branch', 11)} main</span>
    </div>
    <div class="title">${live ? '<span class="live-dot"></span>' : ''}会话列表虚拟滚动改造</div>
    <div class="hdr-actions">
      ${offline ? '<span class="pill danger">离线</span>' : ''}
      ${recon ? '<span class="pill warn">重连中</span>' : ''}
      <span class="pill">claude-sonnet-4</span>
      <span class="icon-btn">${ic('search', 15)}</span>
      <span class="icon-btn mask">${ic('panel', 15)}</span>
    </div>
  </header>`;
}

function codeBlock(lang, lines) {
  return `<div class="code">
    <div class="code-head"><span class="lang">${lang}</span><span>复制</span></div>
    <pre>${lines}</pre>
  </div>`;
}

function toolCard() {
  return `<div class="tool">
    <div class="tool-head">
      <span class="tick">${ic('check', 14)}</span>
      <span class="tname">Read</span>
      <span class="arg">src/components/SessionList.tsx</span>
      <span class="dur">0.4s</span>
    </div>
  </div>
  <div class="tool">
    <div class="tool-head">
      <span class="tick">${ic('check', 14)}</span>
      <span class="tname">Edit</span>
      <span class="arg">src/components/SessionList.tsx</span>
      <span class="dur">1.2s · +24 −9</span>
    </div>
    <div class="tool-body">
      <div class="diff-row"><span class="ln">38</span><span class="sign"> </span><span>import { useVirtualizer } from "@tanstack/react-virtual";</span></div>
      <div class="diff-row del"><span class="ln">39</span><span class="sign">−</span><span>  {sessions.map((s) =&gt; &lt;Row key={s.id} session={s} /&gt;)}</span></div>
      <div class="diff-row add"><span class="ln">39</span><span class="sign">+</span><span>  {rowVirtualizer.getVirtualItems().map((v) =&gt; (</span></div>
      <div class="diff-row add"><span class="ln">40</span><span class="sign">+</span><span>    &lt;Row key={v.key} session={sessions[v.index]} /&gt;</span></div>
      <div class="diff-row add"><span class="ln">41</span><span class="sign">+</span><span>  ))}</span></div>
    </div>
  </div>`;
}

function runTool() {
  return `<div class="tool">
    <div class="tool-head">
      <span class="spin"></span>
      <span class="tname">Bash</span>
      <span class="arg">pnpm test --filter SessionList</span>
      <span class="dur">12.4s</span>
    </div>
    <div class="tool-body">
      <div>› vitest run src/components/SessionList.test.tsx</div>
      <div>✓ renders 40 rows (18ms)</div>
      <div>✓ restores scroll position (4ms)</div>
    </div>
  </div>`;
}

function userMsg(text) {
  return `<div class="msg msg-user">${text}</div>`;
}

function aiMsg(o) {
  const streaming = o.state === 'streaming';
  const interrupted = o.state === 'interrupted';
  const cut = interrupted ? '滚动位置也保持在同一个会话上，不需要额外的 position 保存逻辑……' : '';
  return `<div class="msg msg-ai">
    <div class="thinking">
      <div class="t-head">${ic('spark', 12)} 思考 8s</div>
      <div class="t-body">先确认列表的渲染路径：SessionList 每次切换都会重建 40 行 DOM，滚动位置因此丢失。</div>
    </div>
    <p style="margin-top:10px">定位到两个原因：列表每次全量重建，以及切换时 <span class="inline-code">scrollTop</span> 被重置为 0。</p>
    ${toolCard()}
    <p style="margin-top:12px">改成虚拟滚动后只渲染可视区 12 行，同时在会话切换前记录锚点行：</p>
    ${codeBlock('tsx', `<span class="c">// 切换前记住锚点，恢复后滚回同一位置</span>
<span class="k">const</span> anchor = rowVirtualizer.getVirtualItems()[<span class="n">0</span>]?.index ?? <span class="n">0</span>;
<span class="k">onBeforeSwitch</span>(() =&gt; cache.set(id, anchor));`)}
    <p>行为变化：</p>
    <ul>
      <li>40 行 → 12 行，首屏渲染 <b>48ms → 9ms</b></li>
      <li>切换会话不再闪白，锚点恢复误差 ≤ 1 行</li>
      <li>搜索过滤时自动滚回顶部</li>
    </ul>
    ${streaming ? runTool() : ''}
    <p>${cut}${streaming ? '<span class="caret"></span>' : ''}</p>
    ${interrupted ? `<div class="interrupt">
        <span class="label"><span class="sq"></span>已停止 · 12.4s · 输出 1.2k tokens</span>
        <span class="acts"><span>继续生成</span><span>重新生成</span></span>
      </div>` : ''}
  </div>`;
}

function inlineError() {
  return `<div class="err">
    <div class="err-head">${ic('alert', 15)} 连接中断，本轮未完成 <span class="err-code">STREAM_RESET · req_8f21c</span></div>
    <div class="err-body">已保留 1.2k tokens 输出。连接恢复后可重试本轮，已产生的工具调用不会重复执行。</div>
    <div class="err-acts">
      <span class="btn secondary sm">重试本轮</span>
      <span class="btn ghost sm">复制诊断</span>
    </div>
  </div>`;
}

function emptyState() {
  return `<div class="empty-state">
    <div class="empty-mark">${ic('spark', 44)}</div>
    <div class="empty-title">今天想改点什么？</div>
    <div class="empty-sub">~/repo/cbwcode · main · 已连接 claude-sonnet-4</div>
    <div class="suggest">
      <div class="suggest-card">
        <div class="sc-title">${ic('file', 14)} 读懂这个仓库</div>
        <div class="sc-desc">生成架构与模块地图</div>
      </div>
      <div class="suggest-card">
        <div class="sc-title">${ic('wand', 14)} 实现一个功能</div>
        <div class="sc-desc">从需求到改动清单</div>
      </div>
      <div class="suggest-card">
        <div class="sc-title">${ic('alert', 14)} 定位一个问题</div>
        <div class="sc-desc">复现、定位、给修复</div>
      </div>
    </div>
    <div class="empty-keys"><span>${kbd('⌘K')} 命令面板</span><span>${kbd('@')} 引用文件</span><span>${kbd('⇧Tab')} 切权限</span></div>
  </div>`;
}

function boundary() {
  return `<div class="boundary">上下文已压缩 · 释放 42k tokens · 摘要 3 条</div>
  <div class="tool" style="margin-bottom:20px">
    <div class="tool-head">
      <span style="color:var(--c-text-3)">${ic('history', 14)}</span>
      <span class="tname">已折叠 24 条消息</span>
      <span class="arg">摘要保留结论与文件改动</span>
      <span class="dur">展开</span>
    </div>
  </div>`;
}

function permissionCard(o) {
  const high = o.permLevel === 'high';
  return `<div class="perm ${high ? 'high' : ''}">
    <div class="perm-head">
      ${ic('shield', 15)} 需要你的确认
      <span class="pill ${high ? 'danger' : 'warn'}">${high ? '高风险' : '中风险'}</span>
      <span class="perm-wait">已等待 00:12</span>
    </div>
    <div class="perm-body">
      <div class="perm-tool">Bash</div>
      <div class="perm-cmd">rm -rf node_modules .next</div>
      <div class="perm-why">命中规则：删除类命令 · 影响路径 ~/repo/cbwcode（工作区内）</div>
      <div class="perm-queue">还有 2 个请求在排队</div>
    </div>
    <div class="perm-foot">
      <span class="btn primary">允许一次 ${kbd('⏎')}</span>
      <span class="btn secondary">本会话始终允许 ${kbd('⇧⏎')}</span>
      <span class="btn ghost" style="margin-left:auto">拒绝 ${kbd('Esc')}</span>
    </div>
  </div>`;
}

function composer(o) {
  const st = o.state;
  const mode = st === 'permission' ? 'warn' : 'default';
  const streaming = st === 'streaming';
  const disabled = ['permission', 'offline', 'reconnecting', 'compacting'].includes(st);
  const prompts = {
    empty: '描述你要做的事…  @ 引用文件  / 命令',
    permission: '先处理上方的确认请求',
    offline: '离线，草稿已本地保存',
    reconnecting: '连接恢复后可继续发送',
    compacting: '压缩中，稍后即可继续',
    streaming: '生成中也可以继续输入，Enter 排队',
  };
  const text = prompts[st] || '描述你要做的事…  @ 引用文件  / 命令';
  const placeholder = !o.typed;
  return `<div class="composer">
    ${st === 'permission' ? permissionCard(o) : ''}
    <div class="composer-box ${placeholder ? '' : 'focus'} ${disabled ? (st === 'permission' ? 'disabled' : 'offline') : ''}">
      ${o.chips ? `<div class="chips">
        <span class="chip">${ic('file', 12)} SessionList.tsx <span class="x">×</span></span>
        <span class="chip">${ic('file', 12)} useVirtualizer.ts <span class="x">×</span></span>
      </div>` : ''}
      <div class="prompt ${placeholder ? 'placeholder' : ''}">${o.typed || text}${placeholder ? '<span class="caret"></span>' : ''}</div>
      <div class="composer-actions">
        <span class="mode-pill ${mode === 'warn' ? 'warn' : ''}">${st === 'permission' ? '等待确认' : 'default'} ${kbd('⇧Tab')}</span>
        <span class="grow"></span>
        <span class="ctx-mini"><span class="bar"><i style="width:82%"></i></span>82%</span>
        <span class="pill hide-xs">claude-sonnet-4</span>
        ${streaming
          ? `<span class="send stop">${ic('stop', 16)}</span>`
          : `<span class="send ${disabled ? 'muted' : ''}">${ic('send', 16)}</span>`}
      </div>
    </div>
  </div>`;
}

function statusStrip(o) {
  const st = o.state;
  const conn = {
    idle: ['', '已连接 · 128ms', ''],
    empty: ['', '已连接 · 96ms', ''],
    streaming: ['', '已连接 · 128ms', ''],
    permission: ['warn', '等待确认 · 锁', ''],
    reconnecting: ['warn', '重连中 3/5 · 4s', ''],
    offline: ['bad', '离线 · 上次同步 2 分钟前', ''],
    error: ['bad', '请求失败', ''],
    compacting: ['', '已连接 · 正在压缩', ''],
    interrupted: ['', '已连接 · 128ms', ''],
    compacted: ['', '已连接 · 128ms', ''],
  }[st] || ['', '已连接 · 128ms', ''];
  const ctx = st === 'compacting' ? 46 : st === 'compacted' ? 42 : 82;
  const ctxCls = ctx >= 75 ? 'bad' : ctx >= 60 ? 'warn' : '';
  return `<div class="status">
    <span class="conn"><span class="d ${conn[0]}"></span>${conn[1]}</span>
    <span class="sep"></span>
    <span class="gauge ${ctxCls}"><span class="bar"><i style="width:${ctx}%"></i></span>${ctx}%</span>
    <span class="sep"></span>
    <span class="mode-chip hide-xs ${st === 'permission' ? 'warn' : ''}">${st === 'permission' ? 'acceptEdits · 等待确认' : 'default'}</span>
    <span class="spacer"></span>
    <span class="hide-xs">2 个长任务</span>
    <span class="sep hide-xs"></span>
    <span class="hide-xs">${kbd('⌘K')} 命令</span>
  </div>`;
}

function banners(o) {
  const st = o.state;
  if (st === 'reconnecting') {
    return `<div class="banner">${ic('refresh', 15)}
      <span>网络连接已中断，正在恢复… <b class="num">3/5 · 4s 后重试</b></span>
      <span class="ba"><span>立即重试</span></span></div>`;
  }
  if (st === 'offline') {
    return `<div class="banner danger">${ic('alert', 15)}
      <span>已离线。你的输入和草稿已保存在本地。</span>
      <span class="ba"><span>重试</span><span>复制诊断</span></span></div>`;
  }
  if (st === 'compacting') {
    return `<div class="banner">${ic('history', 15)}
      <span>正在压缩上下文… 生成摘要中，通常需要 10–20 秒</span>
      <span class="ba"><span>取消</span></span></div>`;
  }
  if (st === 'compacted') {
    return `<div class="banner info">${ic('check', 15)}
      <span>上下文已压缩，释放 42k tokens · 摘要 3 条</span>
      <span class="ba"><span>查看摘要</span></span></div>`;
  }
  if (o.compactWarn) {
    return `<div class="banner">${ic('alert', 15)}
      <span>上下文已用 <b class="num">82%</b>，继续下去将触发自动压缩</span>
      <span class="ba"><span>立即压缩</span><span>不再提示</span></span></div>`;
  }
  return '';
}

/* ---------------- Inspector ---------------- */

function changeTab() {
  return `<div class="sum">
      <span class="add-c num">+128</span><span class="del-c num">−37</span>
      <span>6 文件</span>
      <span class="tri"><i style="width:52%;background:var(--c-ok)"></i><i style="width:31%;background:var(--c-warn)"></i><i style="width:17%;background:var(--c-danger)"></i></span>
    </div>
    <div class="frow"><span class="st m">M</span><span class="p">src/components/SessionList.tsx</span><span class="pm num">+24 −9</span></div>
    <div class="frow"><span class="st a">A</span><span class="p">src/hooks/useVirtualizer.ts</span><span class="pm num">+61 −0</span></div>
    <div class="frow"><span class="st m">M</span><span class="p">src/hooks/useAnchoredScroll.ts</span><span class="pm num">+18 −12</span></div>
    <div class="frow"><span class="st d">D</span><span class="p">src/legacy/ListLegacy.tsx</span><span class="pm num">+0 −16</span></div>
    <div class="frow"><span class="st m">M</span><span class="p">tests/SessionList.test.tsx</span><span class="pm num">+21 −0</span></div>
    <div class="frow"><span class="st m">M</span><span class="p">package.json</span><span class="pm num">+4 −0</span></div>`;
}

function taskTab() {
  const rows = [
    ['done', '梳理会话列表渲染路径', ''],
    ['done', '接入 useVirtualizer', ''],
    ['run', '保存并恢复滚动锚点', ''],
    ['blocked', '补充 e2e 回归用例', '#12'],
    ['todo', '更新 CHANGELOG', ''],
  ];
  return `<div class="tprog">
      <span class="num">3/7</span>
      <span class="bar"><i style="width:28%;background:var(--c-ok)"></i><i style="width:28%;background:var(--c-accent)"></i><i style="width:18%;background:var(--c-warn)"></i></span>
      <span>进行中</span>
    </div>
    ${rows.map(([st, t, dep]) => `<div class="trow ${st === 'done' ? 'done' : st === 'blocked' ? 'blocked' : ''}">
      ${st === 'done' ? `<span class="tick">${ic('check', 13)}</span>`
        : st === 'run' ? '<span class="dot-half"></span>'
        : st === 'blocked' ? `<span style="color:var(--c-warn)">${ic('alert', 13)}</span>`
        : `<span style="color:var(--c-text-4)">${ic('plus', 13)}</span>`}
      <span class="t">${t}</span>
      ${dep ? `<span class="pill tiny warn">被 ${dep} 阻塞</span>` : ''}
      <span style="color:var(--c-text-4)">${ic('user', 12)}</span>
    </div>`).join('')}`;
}

function contextTab() {
  const pct = 82;
  const r = 32, c = 2 * Math.PI * r;
  return `<div class="ctx-top">
      <div class="ring">
        <svg width="76" height="76" viewBox="0 0 76 76">
          <circle cx="38" cy="38" r="${r}" fill="none" stroke="var(--c-surface-3)" stroke-width="6"/>
          <circle cx="38" cy="38" r="${r}" fill="none" stroke="var(--c-danger)" stroke-width="6"
            stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - pct / 100)}"/>
        </svg>
        <span class="val" style="color:var(--c-danger)">${pct}%</span>
      </div>
      <div class="ctx-info">
        <b class="num">164k / 200k tokens</b><br>
        72% 为对话与工具输出<br>
        自动压缩将于 90% 触发
      </div>
    </div>
    <div class="stack">
      <i style="width:34%;background:var(--c-text-4)"></i>
      <i style="width:12%;background:var(--c-info)"></i>
      <i style="width:44%;background:var(--c-accent)"></i>
      <i style="width:10%;background:var(--c-think)"></i>
    </div>
    <div class="legend">
      <span><i class="sw" style="background:var(--c-text-4)"></i>系统提示 · 68k</span>
      <span><i class="sw" style="background:var(--c-info)"></i>工具定义 · 24k</span>
      <span><i class="sw" style="background:var(--c-accent)"></i>对话与工具输出 · 60k</span>
      <span><i class="sw" style="background:var(--c-think)"></i>记忆与附件 · 12k</span>
    </div>
    <div style="display:flex;gap:8px;margin-top:14px">
      <span class="btn secondary sm">立即压缩</span>
      <span class="btn ghost sm">查看摘要</span>
    </div>`;
}

const EMPTY_INSP = {
  changes: `<div class="insp-empty">
      <div class="ico">${ic('branch', 26)}</div>
      <div class="h">工作区干净</div>
      <div class="d">Agent 修改文件后，<br>差异会显示在这里</div>
      <div class="b"><span class="btn secondary sm">刷新</span></div>
      <div class="d" style="margin-top:8px">上次检查 12 秒前</div>
    </div>`,
  tasks: `<div class="insp-empty">
      <div class="ico">${ic('tasks', 26)}</div>
      <div class="h">还没有任务</div>
      <div class="d">把目标交给 Agent 拆解后，<br>待办会出现在这里</div>
      <div class="b" style="display:flex;flex-direction:column;gap:6px">
        <span class="btn secondary sm">让 Agent 拆解当前目标</span>
        <span class="btn ghost sm">手动添加</span>
      </div>
    </div>`,
  context: `<div class="insp-empty">
      <div class="ico">${ic('history', 26)}</div>
      <div class="h">0% · 0 / 200k</div>
      <div class="d">对话开始后显示<br>上下文构成与压缩记录</div>
    </div>`,
  changesNoSession: `<div class="insp-empty">
      <div class="ico">${ic('branch', 26)}</div>
      <div class="h">尚未选择会话</div>
      <div class="d">打开一个会话后<br>查看其代码变更</div>
    </div>`,
};

function inspectorBody(o, tab) {
  if (o.emptyTab) return EMPTY_INSP[o.emptyTab === 'nosession' ? 'changesNoSession' : o.emptyTab];
  return { changes: changeTab, tasks: taskTab, context: contextTab }[tab]();
}

function inspector(o) {
  const bp = o.bp || 'L';
  const tab = o.tab || 'changes';
  const open = (o.inspector || 'open') === 'open';
  if (bp === 'XS') return '';
  if (bp === 'S') return '';
  if (bp === 'M' || !open) {
    const railItems = [['changes', 'diff', '6'], ['tasks', 'tasks', '7'], ['context', 'history', '']];
    return `<aside class="insp-rail">
      <div class="ri" style="color:var(--c-text-3);margin-bottom:4px">${ic('panel', 16)}</div>
      ${railItems.map(([k, i, n]) => `<div class="ri ${k === tab ? 'on' : ''}">${ic(i, 17)}${n ? `<span class="n ${k === 'tasks' && o.state === 'permission' ? 'warn' : ''}">${n}</span>` : ''}</div>`).join('')}
    </aside>`;
  }
  const tabs = [['changes', '变更', '6'], ['tasks', '任务', '7'], ['context', '上下文', '']];
  return `<aside class="inspector">
    <div class="insp-hd">${ic('panel', 15)} 工作区
      <span class="close">${ic('refresh', 14)}${ic('x', 14)}</span>
    </div>
    <div class="insp-tabs">
      ${tabs.map(([k, label, n]) => `<div class="insp-tab ${k === tab ? 'on' : ''}">${label}${n ? `<span class="cnt">${n}</span>` : ''}</div>`).join('')}
    </div>
    <div class="insp-body">${inspectorBody(o, tab)}</div>
    <div class="insp-foot">${ic('branch', 12)} <span>feat/virtual-list</span>
      <span style="margin-left:auto"><span class="btn xs badge">提交…</span></span>
    </div>
  </aside>`;
}

function bottomTabs(o) {
  if ((o.bp || 'L') !== 'XS') return '';
  const items = [['chat', '会话', 'chat', ''], ['diff', '变更', 'diff', '6'], ['tasks', '任务', 'tasks', '4'], ['settings', '设置', 'settings', '']];
  return `<nav class="bottom-tabs">
    ${items.map(([k, label, i, n]) => `<div class="bt-item ${k === (o.rail || 'chat') ? 'on' : ''}">${ic(i, 20)}<span>${label}</span>${n ? `<span class="n">${n}</span>` : ''}</div>`).join('')}
  </nav>`;
}

/* ---------------- 组装 ---------------- */

function threadContent(o) {
  if (o.state === 'empty') return emptyState();
  const parts = [];
  parts.push(userMsg('帮我把会话列表的加载改成虚拟滚动，顺便看看为什么切换会话会闪一下。'));
  if (o.state === 'error') {
    parts.push(`<div class="msg msg-ai"><p>先看一下列表组件……</p>${inlineError()}</div>`);
    return parts.join('');
  }
  if (o.state === 'compacted' || o.showBoundary) parts.push(boundary());
  parts.push(aiMsg(o));
  return parts.join('');
}

function appHTML(o) {
  const bp = o.bp || 'L';
  const W = { L: 1440, M: 1360, S: 1180, XS: 860 }[bp];
  const H = 900;
  const inspectorMode = bp === 'M' ? 'rail' : (o.inspector || 'open');
  return `<div class="app" data-bp="${bp}" data-inspector="${bp === 'L' ? (inspectorMode === 'rail' ? 'rail' : 'open') : 'closed'}" style="width:${W}px;height:${H}px">
    ${rail(o)}
    <div class="main">
      <div class="col-wrap">
        <div class="col">
          ${header(o)}
          <div class="thread">${threadContent(o)}</div>
          ${composer(o)}
        </div>
      </div>
      ${statusStrip(o)}
      <div class="banners"><div class="banner-stack">${banners(o)}</div></div>
      ${o.toast ? `<div class="toast">${ic('check', 14)} ${o.toast}</div>` : ''}
      ${bp === 'XS' && o.bottomTabs !== false ? bottomTabs(o) : ''}
    </div>
    ${inspector({ ...o, bp })}
    ${o.drawer && bp !== 'XS' ? `<div class="scrim"></div>
      <aside class="drawer" style="width:${bp === 'S' ? 400 : 340}px">
        <div class="insp-hd">${ic('panel', 15)} 工作区 <span class="close">${ic('x', 14)}</span></div>
        <div class="insp-tabs">
          ${[['changes', '变更', '6'], ['tasks', '任务', '7'], ['context', '上下文', '']].map(([k, label, n]) => `<div class="insp-tab ${k === (o.tab || 'changes') ? 'on' : ''}">${label}${n ? `<span class="cnt">${n}</span>` : ''}</div>`).join('')}
        </div>
        <div class="insp-body">${inspectorBody(o, o.tab || 'changes')}</div>
      </aside>` : ''}
    ${bp === 'XS' && o.sheet ? `<div class="scrim"></div><div class="sheet"><div class="sheet-handle"></div>
        <div class="insp-tabs">
          ${[['changes', '变更', '6'], ['tasks', '任务', '7'], ['context', '上下文', '']].map(([k, label, n]) => `<div class="insp-tab ${k === (o.tab || 'changes') ? 'on' : ''}">${label}${n ? `<span class="cnt">${n}</span>` : ''}</div>`).join('')}
        </div>
        <div class="insp-body">${inspectorBody(o, o.tab || 'changes')}</div>
      </div>` : ''}
  </div>`;
}

function mountMock(el) {
  let o = {};
  try { o = JSON.parse(el.dataset.mock || '{}'); } catch (e) { o = {}; }
  const holder = el.parentElement;
  const avail = holder.clientWidth || 1200;

  if (o.only === 'inspector') {
    el.dataset.only = 'inspector';
    el.innerHTML = `<div class="app" data-bp="L" data-inspector="open" style="width:340px;height:430px">${inspector({ ...o, bp: 'L', inspector: 'open' })}</div>`;
    const s1 = Math.min(1, avail / 340);
    el.style.width = '340px';
    el.style.height = '430px';
    el.style.transform = `scale(${s1})`;
    holder.style.height = Math.round(430 * s1) + 'px';
    return;
  }

  el.innerHTML = appHTML(o);
  const bp = o.bp || 'L';
  const W = { L: 1440, M: 1360, S: 1180, XS: 860 }[bp];
  const H = 900;
  el.style.width = W + 'px';
  el.style.height = H + 'px';

  const crop = o.crop;
  const scale = crop ? avail / crop.w : (o.scale ? Number(o.scale) : Math.min(1, avail / W));
  el.style.transformOrigin = crop ? 'top left' : 'top left';
  el.style.transform = crop
    ? `translate(${-crop.x * scale}px, ${-crop.y * scale}px) scale(${scale})`
    : `scale(${scale})`;
  holder.style.height = Math.round((crop ? crop.h : H) * scale) + 'px';
  if (!crop) el.style.left = Math.max(0, Math.round((avail - W * scale) / 2)) + 'px';
  const app = el.querySelector('.app');
  if (app) app.dataset.state = o.state || 'idle';
}

window.DesignMock = { appHTML, mountMock, ICONS, ic };
