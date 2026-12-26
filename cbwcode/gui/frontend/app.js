/* mewcode desktop — 前端逻辑
 *
 * 通过本地 WebSocket 与 DesktopBridge 通信：用户输入、agent 事件流、
 * 权限应答、会话切换都在这里渲染。协议见 cbwcode/remote.py。
 */
(() => {
  "use strict";

  // ------------------------------------------------------------------
  // DOM 与状态
  // ------------------------------------------------------------------

  const $ = (id) => document.getElementById(id);

  const els = {
    threadList: $("thread-list"),
    newThread: $("new-thread"),
    sidebarTitle: $("sidebar-title"),
    sidebarHide: $("sidebar-hide"),
    projectOverlay: $("project-overlay"),
    projectSearch: $("project-search"),
    projectList: $("project-list"),
    projectAdd: $("project-add"),
    dirOverlay: $("dir-overlay"),
    dirCurrent: $("dir-current"),
    dirList: $("dir-list"),
    dirUp: $("dir-up"),
    dirCancel: $("dir-cancel"),
    dirChoose: $("dir-choose"),
    modeWrap: $("mode-wrap"),
    modeChip: $("mode-chip"),
    modeMenu: $("mode-menu"),
    modeOptions: $("mode-options"),
    modeHelp: $("mode-help"),
    ctxPill: $("ctx-pill"),
    energyFill: $("energy-fill"),
    transcript: $("transcript"),
    empty: $("empty"),
    suggestions: $("suggestions"),
    messages: $("messages"),
    input: $("input"),
    send: $("send"),
    cwdChip: $("cwd-chip"),
    commandMenu: $("command-menu"),
    permOverlay: $("perm-overlay"),
    permTool: $("perm-tool"),
    permDesc: $("perm-desc"),
    permAllow: $("perm-allow"),
    permAlways: $("perm-always"),
    permDeny: $("perm-deny"),
    askOverlay: $("ask-overlay"),
    askBody: $("ask-body"),
    askCancel: $("ask-cancel"),
    askSubmit: $("ask-submit"),
    planOverlay: $("plan-overlay"),
    planPath: $("plan-path"),
    planBody: $("plan-body"),
    planFeedback: $("plan-feedback"),
    planCancel: $("plan-cancel"),
    planFeedbackSubmit: $("plan-feedback-submit"),
    planManual: $("plan-manual"),
    planAuto: $("plan-auto"),
    teamMsgOverlay: $("team-msg-overlay"),
    teamMsgTarget: $("team-msg-target"),
    teamMsgInput: $("team-msg-input"),
    teamMsgCancel: $("team-msg-cancel"),
    teamMsgSend: $("team-msg-send"),
    teamPlanOverlay: $("team-plan-overlay"),
    teamPlanTarget: $("team-plan-target"),
    teamPlanBody: $("team-plan-body"),
    teamPlanFeedback: $("team-plan-feedback"),
    teamPlanReject: $("team-plan-reject"),
    teamPlanApprove: $("team-plan-approve"),
    toast: $("toast"),
    envEntry: $("env-entry"),
    envEntryCounts: $("env-entry-counts"),
    envView: $("env-view"),
    envBack: $("env-back"),
    envRefresh: $("env-refresh"),
    skillsCount: $("skills-count"),
    skillList: $("skill-list"),
    mcpCount: $("mcp-count"),
    mcpList: $("mcp-list"),
    changedList: $("changed-list"),
    changesCount: $("changes-count"),
    treeRefresh: $("tree-refresh"),
    fileTree: $("file-tree"),
    fileView: $("file-view"),
    fileViewPath: $("file-view-path"),
    fileViewMeta: $("file-view-meta"),
    fileViewBody: $("file-view-body"),
    fileBack: $("file-back"),
    fileCopy: $("file-copy"),
    browserForm: $("browser-form"),
    browserUrl: $("browser-url"),
    browserExternal: $("browser-external"),
    browserHint: $("browser-hint"),
    browserFrame: $("browser-frame"),
    browserExpand: $("browser-expand"),
    inspector: $("inspector"),
    insAdd: $("ins-add"),
    insTablist: $("ins-tablist"),
    paneStart: $("pane-start"),
    startList: $("start-list"),
    panelToggle: $("panel-toggle"),
    sidebarToggle: $("sidebar-toggle"),
    settingsWrap: $("settings-wrap"),
    settingsEntry: $("settings-entry"),
    settingsMenu: $("settings-menu"),
    themeButtons: document.querySelectorAll(".settings-theme-btn"),
    resizerLeft: $("resizer-left"),
    resizerRight: $("resizer-right"),
    sessModel: $("sess-model"),
    sessProvider: $("sess-provider"),
    sessId: $("sess-id"),
    ctxFill: $("ctx-fill"),
    ctxUsed: $("ctx-used"),
    ctxTotal: $("ctx-total"),
    activity: $("activity"),
    activityEmpty: $("activity-empty"),
    tasksSection: $("tasks-section"),
    taskList: $("task-list"),
    teamsSection: $("teams-section"),
    teamList: $("team-list"),
  };

  const state = {
    ws: null,
    connected: false,
    streaming: false,
    info: null,
    sessions: [],
    projects: [],
    commands: [],
    title: "新对话",
    current: null,
    thinking: null,
    run: null,
    tools: new Map(),
    usage: { input: 0, output: 0 },
    stick: true,
    pendingPerm: null,
    pendingAsk: null,
    pendingPlan: null,
    pendingTeamPlan: null,
    teamPlanQueue: [],
    pendingTeamMessage: null,
    teamSignature: "",
    cmdMatches: [],
    cmdIndex: 0,
    retry: 0,
    typingEl: null,
    toastTimer: 0,
    activity: new Map(),
    changedFiles: new Map(),
    treeCache: new Map(),
    tab: null,
    tabs: [],
    currentFile: null,
    fileContent: "",
    browserUrl: "",
    dirPath: "",
    dirParent: "",
    theme: "dark",
    threadsAnimated: false,
    enteringTab: null,
    mode: "default",
    modeList: ["default", "acceptEdits", "plan", "bypassPermissions"],
  };

  const MODE_META = {
    default: {
      label: "按需询问",
      desc: "重要操作由你确认",
      icon: "hand",
      tone: "default",
    },
    acceptEdits: {
      label: "自动接受编辑",
      desc: "自动允许文件编辑，命令仍需确认",
      icon: "edit",
      tone: "green",
    },
    plan: {
      label: "仅计划",
      desc: "只读分析，先给出计划再开始修改",
      icon: "plan",
      tone: "amber",
    },
    bypassPermissions: {
      label: "完全访问",
      desc: "不经审批，直接在本机运行",
      icon: "shield",
      tone: "orange",
    },
  };
  const TASK_STATUS_LABELS = {
    running: "运行中",
    completed: "已完成",
    failed: "失败",
    error: "出错",
    cancelled: "已取消",
    stopped: "已停止",
  };
  const SUMMARY_KEYS = [
    "command", "file_path", "path", "pattern", "query", "url",
    "description", "prompt", "task", "name", "content",
  ];

  // ------------------------------------------------------------------
  // 基础工具
  // ------------------------------------------------------------------

  const escapeHtml = (value) =>
    String(value == null ? "" : value).replace(
      /[&<>"']/g,
      (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]),
    );

  const icon = (name, cls = "icon") =>
    `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;

  function el(tag, className, html) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (html != null) node.innerHTML = html;
    return node;
  }

  function toast(text) {
    els.toast.textContent = text;
    els.toast.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { els.toast.hidden = true; }, 1600);
  }

  function formatElapsed(seconds) {
    const value = Number(seconds) || 0;
    if (value <= 0) return "";
    return value < 1 ? `${Math.round(value * 1000)}ms` : `${value.toFixed(1)}s`;
  }

  // ------------------------------------------------------------------
  // Markdown 渲染（离线实现，够用即可）
  // ------------------------------------------------------------------

  function inline(text) {
    let out = escapeHtml(text);
    out = out.replace(/`([^`\n]+)`/g, (_, code) => `<code>${code}</code>`);
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/~~([^~]+)~~/g, "<del>$1</del>");
    out = out.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    out = out.replace(
      /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
      '<a href="$2" target="_blank" rel="noreferrer">$1</a>',
    );
    return out;
  }

  function codeBlockHtml(lang, code) {
    const label = escapeHtml((lang || "text").trim() || "text");
    return (
      '<div class="code"><div class="code-head">' +
      `<span>${label}</span>` +
      '<button class="copy" type="button" data-copy>复制</button>' +
      "</div>" +
      `<pre><code>${escapeHtml(code.replace(/\n$/, ""))}</code></pre></div>`
    );
  }

  function renderTextBlocks(chunk) {
    const lines = chunk.split("\n");
    let html = "";
    let list = null;
    let para = [];

    const flushPara = () => {
      if (!para.length) return;
      html += `<p>${para.map(inline).join("<br>")}</p>`;
      para = [];
    };
    const closeList = () => {
      if (!list) return;
      html += `</${list}>`;
      list = null;
    };

    for (const raw of lines) {
      const line = raw.replace(/\s+$/, "");
      if (!line.trim()) { flushPara(); closeList(); continue; }

      const heading = /^(#{1,4})\s+(.*)$/.exec(line);
      if (heading) {
        flushPara(); closeList();
        const level = heading[1].length;
        html += `<h${level}>${inline(heading[2])}</h${level}>`;
        continue;
      }

      const bullet = /^\s*[-*+]\s+(.*)$/.exec(line);
      if (bullet) {
        flushPara();
        if (list !== "ul") { closeList(); html += "<ul>"; list = "ul"; }
        html += `<li>${inline(bullet[1])}</li>`;
        continue;
      }

      const ordered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
      if (ordered) {
        flushPara();
        if (list !== "ol") { closeList(); html += "<ol>"; list = "ol"; }
        html += `<li>${inline(ordered[1])}</li>`;
        continue;
      }

      if (/^\s*>\s?/.test(line)) {
        flushPara(); closeList();
        html += `<blockquote>${inline(line.replace(/^\s*>\s?/, ""))}</blockquote>`;
        continue;
      }

      if (/^\s*([-*_])\s*(\1\s*){2,}$/.test(line)) {
        flushPara(); closeList();
        html += "<hr>";
        continue;
      }

      if (/^\s*\|.*\|\s*$/.test(line)) {
        flushPara(); closeList();
        html += `<p class="table-line">${inline(line)}</p>`;
        continue;
      }

      closeList();
      para.push(line);
    }

    flushPara();
    closeList();
    return html;
  }

  function renderMarkdown(source) {
    const text = String(source || "").replace(/\r\n/g, "\n");
    const fence = /```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g;
    let html = "";
    let cursor = 0;
    let match;

    while ((match = fence.exec(text)) !== null) {
      html += renderTextBlocks(text.slice(cursor, match.index));
      html += codeBlockHtml(match[1], match[2]);
      cursor = match.index + match[0].length;
    }
    html += renderTextBlocks(text.slice(cursor));
    return html;
  }

  function renderToolOutput(output) {
    const raw = String(output == null ? "" : output).replace(/\r\n/g, "\n");
    if (!raw.trim()) return '<pre class="raw">(no output)</pre>';
    if (!/(^|\n)@@ /.test(raw)) return `<pre class="raw">${escapeHtml(raw)}</pre>`;

    const lines = raw.split("\n").map((line) => {
      if (line.startsWith("+++") || line.startsWith("---")) return `<span>${escapeHtml(line)}</span>`;
      if (line.startsWith("@@")) return `<span class="d-hunk">${escapeHtml(line)}</span>`;
      if (line.startsWith("+")) return `<span class="d-add">${escapeHtml(line)}</span>`;
      if (line.startsWith("-")) return `<span class="d-del">${escapeHtml(line)}</span>`;
      return `<span>${escapeHtml(line)}</span>`;
    });
    return `<pre class="diff">${lines.join("")}</pre>`;
  }

  function toolSummary(args) {
    if (!args || typeof args !== "object") return "";
    for (const key of SUMMARY_KEYS) {
      const value = args[key];
      if (typeof value === "string" && value.trim()) {
        return value.trim().replace(/\s+/g, " ").slice(0, 140);
      }
    }
    const first = Object.values(args).find((v) => typeof v === "string" && v.trim());
    return first ? String(first).replace(/\s+/g, " ").slice(0, 140) : "";
  }

  function toolPresentation(name) {
    const n = String(name || "").toLowerCase();
    if (/(bash|shell|exec|run)/.test(n)) return { icon: "terminal" };
    if (/(edit|write|patch|replace)/.test(n)) return { icon: "edit" };
    if (/(grep|glob|search|find)/.test(n)) return { icon: "search" };
    if (/(fetch|http|url|web)/.test(n)) return { icon: "globe" };
    if (/(task|agent|team|message)/.test(n)) return { icon: "spark" };
    if (/(read|file|list)/.test(n)) return { icon: "file" };
    return { icon: "bolt" };
  }

  // ------------------------------------------------------------------
  // 滚动
  // ------------------------------------------------------------------

  els.transcript.addEventListener("scroll", () => {
    const box = els.transcript;
    state.stick = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  });

  let scrollQueued = false;
  function scrollDown(force = false) {
    if (!force && !state.stick) return;
    if (scrollQueued) return;
    scrollQueued = true;
    requestAnimationFrame(() => {
      scrollQueued = false;
      els.transcript.scrollTop = els.transcript.scrollHeight;
    });
  }

  // ------------------------------------------------------------------
  // 状态栏
  // ------------------------------------------------------------------

  function setStatus() {
    // 顶部不再展示就绪状态，运行状态通过输入框按钮与消息流反馈
  }

  function setConn() {
    // 连接状态不再单独展示，断线状态由顶部状态栏与发送按钮反馈
  }

  function applyTheme(theme) {
    const mode = theme === "light" ? "light" : "dark";
    const light = mode === "light";
    state.theme = mode;
    document.documentElement.classList.toggle("theme-light", light);
    document.documentElement.classList.toggle("theme-dark", !light);
    document.documentElement.style.colorScheme = mode;
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = mode;
    els.themeButtons.forEach((button) => {
      const active = button.dataset.theme === mode;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function updateCtx() {
    const contextWindow = state.info && state.info.contextWindow;
    const used = state.usage.input || 0;
    let percent = 0;
    if (contextWindow && used) {
      percent = Math.min(100, Math.round((used / contextWindow) * 100));
      els.ctxPill.title =
        `${used.toLocaleString()} / ${contextWindow.toLocaleString()} tokens` +
        ` · out ${state.usage.output.toLocaleString()}`;
    } else {
      els.ctxPill.title = "上下文用量";
    }
    els.ctxPill.textContent = `上下文 ${percent}%`;
    if (els.energyFill) {
      els.energyFill.style.width = `${percent}%`;
      els.energyFill.classList.toggle("mid", percent >= 60 && percent < 70);
      els.energyFill.classList.toggle("high", percent >= 70);
    }
    els.ctxPill.classList.toggle("mid", percent >= 60 && percent < 70);
    els.ctxPill.classList.toggle("high", percent >= 70);
    updateCtxBar(used, contextWindow);
  }

  function fmtTokens(value) {
    const n = Number(value) || 0;
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
    return String(n);
  }

  function updateCtxBar(used, contextWindow) {
    if (!els.ctxFill) return;
    const total = Number(contextWindow) || 0;
    const pct = total ? Math.min(100, ((Number(used) || 0) / total) * 100) : 0;
    els.ctxFill.style.width = `${pct.toFixed(1)}%`;
    els.ctxFill.classList.toggle("hot", pct >= 60 && pct < 70);
    els.ctxFill.classList.toggle("critical", pct >= 70);
    els.ctxUsed.textContent = `${fmtTokens(used)} token`;
    els.ctxTotal.textContent = total ? `共 ${fmtTokens(total)}` : "—";
  }

  function modeMeta(mode) {
    return MODE_META[mode] || { label: mode, desc: "", icon: "bolt", tone: "default" };
  }

  function renderModeChip() {
    const meta = modeMeta(state.mode);
    els.modeChip.dataset.tone = meta.tone;
    els.modeChip.title = `审批模式：${meta.label}`;
    els.modeChip.innerHTML =
      `${icon(meta.icon, "icon mode-chip-icon")}<span>${escapeHtml(meta.label)}</span>` +
      `${icon("chevron", "icon chev")}`;
  }

  function renderModeOptions() {
    els.modeOptions.innerHTML = "";
    for (const mode of state.modeList) {
      const meta = modeMeta(mode);
      const active = mode === state.mode;
      const option = el("button", `mode-option${active ? " active" : ""}`);
      option.type = "button";
      option.dataset.mode = mode;
      option.dataset.tone = meta.tone;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(active));
      option.innerHTML =
        `<span class="mode-option-icon">${icon(meta.icon)}</span>` +
        `<span class="mode-option-text">` +
        `<span class="mode-option-title">${escapeHtml(meta.label)}</span>` +
        `<span class="mode-option-desc">${escapeHtml(meta.desc)}</span>` +
        `</span>` +
        `<span class="mode-option-check">${active ? icon("check") : ""}</span>`;
      option.addEventListener("click", () => chooseMode(mode));
      els.modeOptions.appendChild(option);
    }
  }

  function setModeMenu(open) {
    els.modeMenu.hidden = !open;
    els.modeChip.setAttribute("aria-expanded", String(open));
  }

  function setMode(mode) {
    const value = MODE_META[mode] ? mode : "default";
    state.mode = value;
    renderModeChip();
    renderModeOptions();
  }

  function chooseMode(mode) {
    setModeMenu(false);
    if (mode === state.mode) return;
    setMode(mode);
    send("set_permission_mode", { mode });
  }

  // ------------------------------------------------------------------
  // 会话 / 线程
  // ------------------------------------------------------------------

  function applySessionInfo(info) {
    const prevCwd = state.info && state.info.cwd;
    state.info = info;
    if (prevCwd && info.cwd && prevCwd !== info.cwd) {
      state.treeCache.clear();
      state.changedFiles.clear();
      renderChangedList();
      closeFileView();
      if (state.tab === "files") loadFileTree(true);
    }
    els.cwdChip.innerHTML =
      `${icon("folder")}<span>${escapeHtml(info.workspace || "选择项目")}</span>` +
      '<svg class="icon chev"><use href="#i-chevron"></use></svg>';
    els.cwdChip.title = info.cwd ? `${info.cwd}（点击切换项目）` : "选择项目目录";

    els.sessModel.textContent = info.model || "—";
    els.sessModel.title = `${info.provider || ""} · ${info.model || ""}`;
    els.sessProvider.textContent = info.provider || "—";
    const shortId = (info.sessionId || "").replace(/^session_/, "");
    els.sessId.textContent = shortId || "—";
    els.sessId.title = `点击复制会话 ID：${info.sessionId || ""}`;

    if (Array.isArray(info.permissionModes) && info.permissionModes.length) {
      state.modeList = info.permissionModes;
    }
    setMode(info.permissionMode || "default");

    state.title = info.title || "新对话";
    updateCtx();
    renderThreads();
  }

  function renderThreads() {
    els.threadList.innerHTML = "";
    const currentId = state.info && state.info.sessionId;
    const items = state.sessions.slice();
    if (currentId && !items.some((item) => item.id === currentId)) {
      items.unshift({
        id: currentId,
        title: state.title,
        lastActive: new Date().toISOString(),
        cwd: (state.info && state.info.cwd) || "",
        workspace: (state.info && state.info.workspace) || "工作区",
      });
    }
    if (!items.length) {
      els.threadList.appendChild(el("div", "thread-empty", "还没有对话"));
      return;
    }
    const groups = new Map();
    for (const item of items) {
      const key = item.cwd || "";
      if (!groups.has(key)) {
        groups.set(key, {
          label: item.workspace || "工作区",
          cwd: key,
          items: [],
          latest: 0,
        });
      }
      const group = groups.get(key);
      group.items.push(item);
      const ts = new Date(item.lastActive || 0).getTime() || 0;
      if (ts > group.latest) group.latest = ts;
    }
    const ordered = Array.from(groups.values()).sort((a, b) => b.latest - a.latest);
    if (!state.threadsAnimated) {
      state.threadsAnimated = true;
      els.threadList.classList.add("stagger-in");
      setTimeout(() => els.threadList.classList.remove("stagger-in"), 900);
    }
    for (const group of ordered) {
      const groupEl = el("div", "thread-group");
      const label = el("div", "thread-group-label");
      label.innerHTML =
        `${icon("folder")}` +
        `<span class="thread-group-name">${escapeHtml(group.label)}</span>` +
        (group.items.length ? `<span class="thread-group-count">${group.items.length}</span>` : "");
      if (group.cwd) label.title = group.cwd;
      groupEl.appendChild(label);
      els.threadList.appendChild(groupEl);
      group.items.sort(
        (a, b) => (new Date(b.lastActive || 0).getTime() || 0) - (new Date(a.lastActive || 0).getTime() || 0)
      );
      for (const item of group.items) {
        const row = el("div", "thread-row");
        row.dataset.sessionId = item.id;
        const button = el("button", "thread");
        button.type = "button";
        button.title = item.cwd ? `${item.title || "未命名对话"} · ${item.cwd}` : item.title || "未命名对话";
        if (item.id === currentId) button.classList.add("active");
        button.innerHTML = `<span class="thread-title-text">${escapeHtml(item.title || "未命名对话")}</span>`;
        button.addEventListener("click", () => {
          if (item.id === currentId) return;
          if (state.streaming) { toast("请先停止当前任务"); return; }
          send("resume_session", { sessionId: item.id });
        });
        row.appendChild(button);

        const actions = el("div", "thread-actions");
        const renameBtn = el("button", "thread-act");
        renameBtn.type = "button";
        renameBtn.title = "重命名";
        renameBtn.setAttribute("aria-label", "重命名会话");
        renameBtn.innerHTML = icon("edit");
        renameBtn.addEventListener("click", (event) => {
          event.stopPropagation();
          startRenameThread(item, row);
        });
        const delBtn = el("button", "thread-act");
        delBtn.type = "button";
        delBtn.title = "删除";
        delBtn.setAttribute("aria-label", "删除会话");
        delBtn.innerHTML = icon("trash");
        delBtn.addEventListener("click", (event) => {
          event.stopPropagation();
          if (!delBtn.classList.contains("confirm")) {
            delBtn.classList.add("confirm");
            delBtn.title = "再次点击确认删除";
            delBtn.innerHTML = icon("check");
            clearTimeout(delBtn._timer);
            delBtn._timer = setTimeout(() => {
              delBtn.classList.remove("confirm");
              delBtn.title = "删除";
              delBtn.innerHTML = icon("trash");
            }, 2600);
            return;
          }
          clearTimeout(delBtn._timer);
          if (item.id === currentId && state.streaming) {
            toast("请先停止当前任务");
            return;
          }
          send("delete_session", { sessionId: item.id });
        });
        actions.append(renameBtn, delBtn);
        row.appendChild(actions);
        groupEl.appendChild(row);
      }
    }
  }

  function startRenameThread(item, row) {
    if (row.classList.contains("editing")) return;
    row.classList.add("editing");
    row.innerHTML = "";
    const input = el("input", "thread-rename");
    input.type = "text";
    input.maxLength = 50;
    input.value = item.title === "未命名对话" ? "" : item.title || "";
    input.placeholder = "输入会话名称";
    input.setAttribute("aria-label", "会话名称");
    row.appendChild(input);
    input.focus();
    input.select();
    let finished = false;
    const finish = (save) => {
      if (finished) return;
      finished = true;
      const title = input.value.trim();
      if (save && title && title !== item.title) {
        send("rename_session", { sessionId: item.id, title });
      }
      renderThreads();
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        finish(true);
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        finish(false);
      }
    });
    input.addEventListener("blur", () => finish(true));
    input.addEventListener("click", (event) => event.stopPropagation());
  }

  function resetTranscript() {
    stopLiveRun();
    els.messages.innerHTML = "";
    els.empty.hidden = false;
    state.current = null;
    state.thinking = null;
    state.run = null;
    state.tools.clear();
    state.usage = { input: 0, output: 0 };
    state.changedFiles.clear();
    renderChangedList();
    closeFileView();
    removeTyping();
    state.title = "新对话";
    updateCtx();
  }

  // ------------------------------------------------------------------
  // 左侧：Skills 与 MCP；右侧：Inspector
  // ------------------------------------------------------------------

  function renderEnvironment(data) {
    const skills = Array.isArray(data.skills) ? data.skills : [];
    els.skillsCount.textContent = String(skills.length);
    if (els.envEntryCounts) {
      const servers = Array.isArray(data.mcpServers) ? data.mcpServers : [];
      els.envEntryCounts.textContent = `${skills.length} · ${servers.length}`;
      els.envEntryCounts.title = `${skills.length} 个技能 · ${servers.length} 个 MCP 服务器`;
    }
    els.skillList.innerHTML = skills.length
      ? skills
          .map((skill) => {
            const active = Boolean(skill.active);
            const source = skill.source ? `<span class="env-tag">${escapeHtml(skill.source)}</span>` : "";
            return (
              `<div class="env-item${active ? " active" : ""}" title="${escapeHtml(skill.description || "")}">` +
              '<div class="env-item-top">' +
              `<span class="env-item-name">${escapeHtml(skill.name)}</span>` +
              (active ? '<span class="env-tag">已激活</span>' : source) +
              "</div>" +
              (skill.description ? `<div class="env-item-desc">${escapeHtml(skill.description)}</div>` : "") +
              "</div>"
            );
          })
          .join("")
      : '<div class="env-empty">未加载技能</div>';

    const servers = Array.isArray(data.mcpServers) ? data.mcpServers : [];
    els.mcpCount.textContent = String(servers.length);
    els.mcpList.innerHTML = servers.length
      ? servers
          .map((server) => {
            const online = Boolean(server.connected);
            const names = Array.isArray(server.toolNames) ? server.toolNames : [];
            const tools = names.length
              ? `<div class="mcp-tools">${names.slice(0, 8).map((n) => `<span class="mcp-tool">${escapeHtml(n)}</span>`).join("")}${names.length > 8 ? `<span class="mcp-tool">+${names.length - 8}</span>` : ""}</div>`
              : "";
            return (
              '<div class="env-item">' +
              '<div class="env-item-top">' +
              `<span class="env-dot ${online ? "on" : "off"}" title="${online ? "已连接" : "未连接"}"></span>` +
              `<span class="env-item-name">${escapeHtml(server.name)}</span>` +
              `<span class="env-tag">${Number(server.tools) || 0} 个工具</span>` +
              "</div>" +
              tools +
              "</div>"
            );
          })
          .join("")
      : '<div class="env-empty">未配置 MCP 服务器</div>';
  }

  // ------------------------------------------------------------------
  // 右侧 Files 面板：会话变更文件 + 工作区文件树 + 文件预览
  // ------------------------------------------------------------------

  const FILE_TOOLS = /^(EditFile|WriteFile)$/i;

  function fileChangeInfo(toolName, args, output) {
    if (!FILE_TOOLS.test(String(toolName || ""))) return null;
    const argsObj = args && typeof args === "object" ? args : {};
    const path = argsObj.file_path || argsObj.path || "";
    if (!path) return null;
    const text = String(output || "");
    const match = /(\d+)\s+addition/.exec(text);
    const removed = /(\d+)\s+removal/.exec(text);
    return {
      path: String(path),
      additions: match ? Number(match[1]) : null,
      removals: removed ? Number(removed[1]) : null,
    };
  }

  function extractDiff(output) {
    const text = String(output || "");
    const idx = text.search(/(^|\n)(@@ |--- |\+\+\+ )/);
    return idx === -1 ? "" : text.slice(idx).trim();
  }

  function recordChangedFile(info) {
    if (!info) return;
    const prev = state.changedFiles.get(info.path) || { path: info.path, additions: 0, removals: 0, diff: "" };
    if (info.additions != null) prev.additions = info.additions;
    if (info.removals != null) prev.removals = info.removals;
    if (info.diff) prev.diff = info.diff;
    state.changedFiles.set(info.path, prev);
    renderChangedList();
  }

  function shortPath(path) {
    const cwd = (state.info && state.info.cwd) || "";
    if (cwd && path.startsWith(cwd + "/")) return path.slice(cwd.length + 1);
    return path;
  }

  function renderChangedList() {
    const items = Array.from(state.changedFiles.values());
    if (els.changesCount) els.changesCount.textContent = String(items.length);
    if (!items.length) {
      els.changedList.innerHTML =
        '<div class="file-empty">本次对话还没有改动文件。<br>mewcode 编辑或新建的文件会显示在这里。</div>';
      return;
    }
    els.changedList.innerHTML = "";
    for (const item of items) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "changed-row";
      row.title = item.path;
      const stat =
        item.additions || item.removals
          ? `<span class="changed-stat"><span class="add">+${item.additions || 0}</span><span class="del">-${item.removals || 0}</span></span>`
          : "";
      row.innerHTML = `${icon("file")}<span class="changed-path">${escapeHtml(shortPath(item.path))}</span>${stat}`;
      row.addEventListener("click", () => openChange(item));
      els.changedList.appendChild(row);
    }
  }

  function openChange(item) {
    if (!item) return;
    if (item.diff) {
      openDiff(item);
    } else {
      openFile(item.path);
    }
  }

  function openDiff(item) {
    const rel = shortPath(item.path);
    setTab("changes");
    closeFileView();
    els.fileView.hidden = false;
    els.fileViewPath.textContent = rel;
    els.fileViewPath.title = item.path;
    els.fileViewMeta.textContent = `diff · +${item.additions || 0} -${item.removals || 0}`;
    els.fileViewBody.classList.add("diff");
    els.fileViewBody.innerHTML = renderToolOutput(item.diff);
    state.currentFile = item.path;
    state.fileContent = item.diff;
  }

  async function fetchTree(rel) {
    const key = rel || "";
    if (state.treeCache.has(key)) return state.treeCache.get(key);
    const res = await fetch(`/api/tree?path=${encodeURIComponent(key)}`);
    if (!res.ok) throw new Error(`tree ${res.status}`);
    const data = await res.json();
    state.treeCache.set(key, data.entries || []);
    return data.entries || [];
  }

  function treeRow(entry, depth) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "tree-row";
    row.style.paddingLeft = `${8 + depth * 10}px`;
    if (entry.type === "dir") {
      row.innerHTML = `${icon("chevron", "icon tree-caret")}<span class="tree-name">${escapeHtml(entry.name)}</span>`;
      row.setAttribute("aria-expanded", "false");
      row.addEventListener("click", async () => {
        const wrap = row.nextElementSibling;
        if (wrap && wrap.classList.contains("tree-children")) {
          const open = wrap.hidden;
          wrap.hidden = !open;
          row.setAttribute("aria-expanded", open ? "true" : "false");
          return;
        }
        const children = document.createElement("div");
        children.className = "tree-children";
        row.after(children);
        row.setAttribute("aria-expanded", "true");
        await fillTree(entry.path, children, depth + 1);
      });
    } else {
      row.innerHTML = `${icon("file")}<span class="tree-name">${escapeHtml(entry.name)}</span>`;
      row.title = entry.path;
      row.addEventListener("click", () => openFile(entry.path));
    }
    return row;
  }

  async function fillTree(rel, container, depth = 0) {
    container.innerHTML = '<div class="file-empty">Loading…</div>';
    try {
      const entries = await fetchTree(rel);
      container.innerHTML = "";
      if (!entries.length) {
        container.innerHTML = '<div class="file-empty">空目录</div>';
        return;
      }
      for (const entry of entries) container.appendChild(treeRow(entry, depth));
    } catch (err) {
      container.innerHTML = '<div class="file-empty">无法读取目录</div>';
    }
  }

  async function loadFileTree(force = false) {
    if (force) state.treeCache.clear();
    await fillTree("", els.fileTree, 0);
  }

  function closeFileView() {
    els.fileView.hidden = true;
    state.currentFile = null;
  }

  async function openFile(path) {
    if (!path) return;
    const rel = shortPath(path);
    closeFileView();
    els.fileView.hidden = false;
    els.fileViewPath.textContent = rel;
    els.fileViewPath.title = path;
    els.fileViewMeta.textContent = "";
    els.fileViewBody.classList.remove("diff");
    els.fileViewBody.textContent = "加载中…";
    try {
      const res = await fetch(`/api/file?path=${encodeURIComponent(rel)}`);
      const data = await res.json();
      if (!res.ok) {
        els.fileViewBody.textContent = data.error || "无法读取文件";
        return;
      }
      state.currentFile = rel;
      if (data.binary) {
        els.fileViewMeta.textContent = `二进制 · ${formatBytes(data.size)}`;
        els.fileViewBody.textContent = "（二进制文件，无法预览）";
        state.fileContent = "";
        return;
      }
      const lines = String(data.content || "").split("\n").length;
      els.fileViewMeta.textContent =
        `${data.language || "text"} · ${lines} lines · ${formatBytes(data.size)}` +
        (data.truncated ? " · truncated" : "");
      els.fileViewBody.textContent = data.content || "";
      state.fileContent = data.content || "";
    } catch (err) {
      els.fileViewBody.textContent = "无法读取文件";
    }
  }

  function formatBytes(value) {
    const n = Number(value) || 0;
    if (n >= 1_048_576) return `${(n / 1_048_576).toFixed(1)} MB`;
    if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${n} B`;
  }

  // ------------------------------------------------------------------
  // 右侧标签页（浏览器式切换与关闭）与内嵌浏览器
  // ------------------------------------------------------------------

  const TAB_META = {
    changes: { label: "变更", desc: "查看待提交、已提交和 AI 变更", icon: "edit" },
    files: { label: "文件", desc: "浏览和预览任务文件", icon: "folder" },
    browser: { label: "浏览器", desc: "浏览及调试网页", icon: "globe" },
    context: { label: "上下文", desc: "查看会话、上下文用量与活动", icon: "layers" },
  };

  function renderTabs() {
    els.insTablist.innerHTML = "";
    const entering = state.enteringTab;
    state.enteringTab = null;
    for (const name of state.tabs) {
      const meta = TAB_META[name] || { label: name, icon: "file" };
      const active = name === state.tab;
      const item = el("div", `ins-tab-item${active ? " active" : ""}${name === entering ? " entering" : ""}`);
      item.dataset.tab = name;
      item.setAttribute("role", "tab");
      item.setAttribute("aria-selected", String(active));
      item.tabIndex = 0;
      item.title = meta.label;
      item.innerHTML =
        `${icon(meta.icon, "icon ins-tab-icon")}` +
        `<span class="ins-tab-label">${escapeHtml(meta.label)}</span>` +
        `<button class="ins-tab-close" type="button" title="关闭" aria-label="关闭${escapeHtml(meta.label)}">` +
        `${icon("x", "icon")}</button>`;
      item.addEventListener("click", () => setTab(name));
      item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          setTab(name);
        }
      });
      item.querySelector(".ins-tab-close").addEventListener("click", (event) => {
        event.stopPropagation();
        closeTab(name);
      });
      els.insTablist.appendChild(item);
    }
  }

  function renderStartList() {
    els.startList.innerHTML = "";
    for (const [name, meta] of Object.entries(TAB_META)) {
      const row = el("button", "start-row");
      row.type = "button";
      row.dataset.tab = name;
      row.innerHTML =
        `${icon(meta.icon, "icon start-row-icon")}` +
        `<span class="start-row-name">${escapeHtml(meta.label)}</span>` +
        `<span class="start-row-desc">${escapeHtml(meta.desc)}</span>`;
      row.addEventListener("click", () => setTab(name));
      els.startList.appendChild(row);
    }
  }

  function applyTabState() {
    for (const key of Object.keys(TAB_META)) {
      const pane = $(`pane-${key}`);
      if (pane) pane.hidden = key !== state.tab;
    }
    els.paneStart.hidden = state.tab !== null;
    els.insAdd.classList.toggle("active", state.tab === null);
    closeFileView();
    closeEnvironment();
    if (state.tab === "files" && !state.treeCache.has("")) loadFileTree();
    if (state.tab !== "browser") setBrowserExpanded(false);
    renderTabs();
  }

  function setTab(name) {
    if (!TAB_META[name]) return;
    const isNew = !state.tabs.includes(name);
    if (isNew) state.tabs.push(name);
    state.enteringTab = isNew ? name : null;
    state.tab = name;
    applyTabState();
  }

  function closeTab(name) {
    const index = state.tabs.indexOf(name);
    if (index === -1) return;
    state.tabs.splice(index, 1);
    if (state.tab === name) {
      state.tab = state.tabs[index] || state.tabs[index - 1] || null;
    }
    applyTabState();
  }

  function showStartPage() {
    state.tab = null;
    applyTabState();
  }

  function setBrowserExpanded(on) {
    if (!els.inspector || !els.browserExpand) return;
    els.inspector.classList.toggle("expanded", on);
    els.browserExpand.classList.toggle("active", on);
    els.browserExpand.title = on ? "退出全宽" : "全宽预览";
    const use = els.browserExpand.querySelector("use");
    if (use) use.setAttribute("href", on ? "#i-collapse" : "#i-expand");
  }

  function openBrowser(rawUrl) {
    const url = String(rawUrl || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      toast("请输入以 http:// 或 https:// 开头的地址");
      return;
    }
    state.browserUrl = url;
    els.browserUrl.value = url;
    els.browserHint.hidden = true;
    els.browserFrame.hidden = false;
    const isLocal = /^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?(?:[/?#]|$)/i.test(url);
    if (isLocal) {
      els.browserFrame.src = `/api/preview?url=${encodeURIComponent(url)}`;
      return;
    }
    try {
      const parsed = new URL(url);
      const isIp = /^\d{1,3}(\.\d{1,3}){3}$/.test(parsed.hostname) || parsed.hostname.includes(":");
      // 外部网站走本地反向代理：注入跳转脚本，命令面板内点击链接不跳出应用
      els.browserFrame.src = isIp
        ? url
        : `http://${parsed.hostname}.localhost:${location.port}${parsed.pathname}${parsed.search}${parsed.hash}`;
    } catch {
      els.browserFrame.src = url;
    }
  }

  // ------------------------------------------------------------------
  // Skills & MCP 面板（侧栏底部入口）
  // ------------------------------------------------------------------

  function openEnvironment() {
    closeFileView();
    els.envView.hidden = false;
  }

  function closeEnvironment() {
    els.envView.hidden = true;
  }

  function renderStatus(data) {
    const tokens = data.tokens || {};
    if (tokens.input != null || tokens.output != null) {
      state.usage = {
        input: Number(tokens.input) || state.usage.input,
        output: Number(tokens.output) || state.usage.output,
      };
    }
    updateCtxBar(tokens.input || 0, tokens.contextWindow);

    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    els.tasksSection.hidden = tasks.length === 0;
    els.taskList.innerHTML = tasks
      .map(
        (task) =>
          '<div class="task-row">' +
          icon("spark") +
          `<span class="task-name" title="${escapeHtml(task.name || task.id)}">${escapeHtml(task.name || task.id)}</span>` +
          `<span class="task-time">${formatElapsed(task.elapsed)}</span>` +
          `<span class="task-status" data-status="${escapeHtml(task.status || "")}">${escapeHtml(TASK_STATUS_LABELS[task.status] || task.status || "")}</span>` +
          "</div>",
      )
      .join("");

    const teams = Array.isArray(data.teams) ? data.teams : [];
    renderTeams(teams);
  }

  const TEAM_STATUS_LABELS = {
    running: "运行中",
    idle: "空闲",
    "awaiting plan approval": "等待计划审批",
    stopped: "已停止",
    failed: "失败",
    completed: "已完成",
  };

  function teamStatusLabel(status) {
    return TEAM_STATUS_LABELS[status] || status || "未知";
  }

  function teamSnapshotSignature(teams) {
    return JSON.stringify(
      teams.map((team) => ({
        name: team.name,
        members: (Array.isArray(team.members) ? team.members : []).map((m) => [
          m.name,
          m.agentId,
          m.status,
          m.isActive,
          m.isolation,
          m.toolUseCount,
          m.tokens,
          m.activity,
          m.lastMessage,
        ]),
      })),
    );
  }

  function renderTeams(teams) {
    if (!els.teamsSection || !els.teamList) return;
    els.teamsSection.hidden = teams.length === 0;
    const signature = teamSnapshotSignature(teams);
    if (signature === state.teamSignature) return;
    state.teamSignature = signature;
    els.teamList.innerHTML = "";

    for (const team of teams) {
      const members = Array.isArray(team.members) ? team.members : [];
      const card = el("div", "team-card");
      const head = el("div", "team-card-head");
      head.innerHTML =
        icon("users") +
        `<span class="team-name">${escapeHtml(team.name || "")}</span>` +
        `<span class="team-count">${members.length} 个成员</span>`;
      if (team.description) head.title = team.description;
      card.appendChild(head);

      if (!members.length) {
        const empty = el("div", "team-member-meta", "暂无队友");
        card.appendChild(empty);
      }

      for (const m of members) {
        const row = el("div", "team-member");
        const top = el("div", "team-member-top");
        const nameEl = el("span", "team-member-name", `@${escapeHtml(m.name || "teammate")}`);
        const isolation = m.isolation || (m.worktreePath ? "worktree" : "shared");
        const isolationLabel = isolation === "shared" ? "共享工作区" : "独立 worktree";
        nameEl.title =
          `${m.agentType || ""} · ${m.model || ""} · ` +
          `${m.worktreePath || isolationLabel}`;
        top.appendChild(nameEl);

        const status = String(m.status || (m.isActive ? "running" : "idle"));
        const statusEl = el("span", "team-status");
        statusEl.dataset.status = status;
        statusEl.textContent = teamStatusLabel(status);
        top.appendChild(statusEl);
        row.appendChild(top);

        const meta = el("div", "team-member-meta");
        meta.textContent =
          `${m.agentType || "teammate"} · ${m.backendType || "in-process"} · ` +
          `${isolationLabel} · ` +
          `${Number(m.toolUseCount) || 0} 次工具调用 · ${fmtTokens(m.tokens)} tokens`;
        row.appendChild(meta);

        if (m.activity) {
          const activity = el("div", "team-member-activity");
          activity.textContent = String(m.activity);
          if (m.lastMessage) activity.title = String(m.lastMessage).slice(0, 1000);
          row.appendChild(activity);
        }

        const actions = el("div", "team-member-actions");
        const terminal = ["stopped", "completed", "failed"].includes(status);

        const msgBtn = el("button", "team-act", "发消息");
        msgBtn.type = "button";
        msgBtn.disabled = terminal;
        msgBtn.addEventListener("click", () => openTeamMessage(team.name || "", m.name || ""));
        actions.appendChild(msgBtn);

        const stopBtn = el("button", "team-act", "停止");
        stopBtn.type = "button";
        stopBtn.disabled = terminal;
        let armed = false;
        let timer = 0;
        stopBtn.addEventListener("click", () => {
          if (!armed) {
            armed = true;
            stopBtn.classList.add("danger");
            stopBtn.textContent = "确认停止";
            timer = setTimeout(() => {
              armed = false;
              stopBtn.classList.remove("danger");
              stopBtn.textContent = "停止";
            }, 2500);
            return;
          }
          clearTimeout(timer);
          armed = false;
          stopBtn.disabled = true;
          stopBtn.textContent = "停止中…";
          send("team_stop_member", {
            teamName: team.name || "",
            memberName: m.name || "",
          });
        });
        actions.appendChild(stopBtn);

        row.appendChild(actions);
        card.appendChild(row);
      }
      els.teamList.appendChild(card);
    }
  }

  function openTeamMessage(teamName, memberName) {
    state.pendingTeamMessage = { teamName, memberName };
    els.teamMsgTarget.textContent = `发送给 @${memberName}（团队 ${teamName}）`;
    els.teamMsgInput.value = "";
    els.teamMsgOverlay.hidden = false;
    els.teamMsgInput.focus();
  }

  function closeTeamMessageModal() {
    state.pendingTeamMessage = null;
    els.teamMsgOverlay.hidden = true;
  }

  function sendTeamMessage() {
    if (!state.pendingTeamMessage) return;
    const content = String(els.teamMsgInput.value || "").trim();
    if (!content) {
      toast("请输入消息内容");
      els.teamMsgInput.focus();
      return;
    }
    const { teamName, memberName } = state.pendingTeamMessage;
    send("team_send_message", { teamName, memberName, content });
    closeTeamMessageModal();
    toast("消息已发送给队友");
  }

  function showTeamPlanApproval(data) {
    if (state.pendingTeamPlan) {
      // 多个队友同时提交计划时排队，逐个由人审批。
      state.teamPlanQueue.push(data);
      return;
    }
    state.pendingTeamPlan = {
      id: data.id,
      teamName: data.teamName || "",
      memberName: data.memberName || "",
    };
    els.teamPlanTarget.textContent =
      `@${data.memberName || "teammate"} · 团队 ${data.teamName || ""}`;
    els.teamPlanBody.textContent = data.plan || "（计划内容为空）";
    els.teamPlanFeedback.value = "";
    els.teamPlanOverlay.hidden = false;
    setStatus("permission", "等待队友计划审批");
    els.teamPlanApprove.focus();
  }

  function showNextTeamPlan() {
    const next = state.teamPlanQueue.shift();
    if (next) {
      state.pendingTeamPlan = null;
      showTeamPlanApproval(next);
    }
  }

  function closeTeamPlanModal() {
    state.pendingTeamPlan = null;
    els.teamPlanOverlay.hidden = true;
  }

  function respondTeamPlan(approve) {
    if (!state.pendingTeamPlan) return;
    const feedback = approve ? "" : String(els.teamPlanFeedback.value || "").trim();
    const id = state.pendingTeamPlan.id;
    closeTeamPlanModal();
    send("team_plan_approval_response", { id, approve, feedback });
    setStatus(state.streaming ? "working" : "ready", state.streaming ? "运行中" : "就绪");
    showNextTeamPlan();
  }

  function restorePendingTeamApproval(payload) {
    if (!payload || payload.type !== "team_plan_approval_request") return;
    showTeamPlanApproval(payload.data || {});
  }

  function restorePendingTeamApprovals(payloads) {
    if (!Array.isArray(payloads)) return;
    for (const payload of payloads) restorePendingTeamApproval(payload);
  }

  function addActivity(toolId, toolName, args) {
    if (!els.activity) return;
    if (els.activityEmpty && els.activityEmpty.parentNode) els.activityEmpty.remove();

    const presentation = toolPresentation(toolName);
    const row = document.createElement("button");
    row.type = "button";
    row.className = "act";
    row.dataset.state = "running";
    row.innerHTML =
      icon(presentation.icon) +
      `<span class="act-name">${escapeHtml(toolName || "工具")}</span>` +
      `<span class="act-sum">${escapeHtml(toolSummary(args))}</span>` +
      '<span class="act-time"></span>';

    if (toolId) {
      row.dataset.actId = toolId;
      const prev = state.activity.get(toolId);
      if (prev && prev.parentNode) prev.remove();
      state.activity.set(toolId, row);
    }
    els.activity.prepend(row);
    trimActivity();
  }

  function finishActivity(toolId, isError, elapsed) {
    const row = toolId ? state.activity.get(toolId) : null;
    if (!row) return;
    row.dataset.state = isError ? "error" : "ok";
    row.querySelector(".act-time").textContent = formatElapsed(elapsed);
    const pulse = row.querySelector(".icon");
    if (pulse) pulse.classList.remove("spin");
  }

  function trimActivity() {
    const rows = els.activity.querySelectorAll(".act");
    for (let i = 40; i < rows.length; i++) rows[i].remove();
  }

  function scrollToToolCard(toolId) {
    const card = els.messages.querySelector(`[data-tool-id="${CSS.escape(toolId)}"]`);
    if (!card) return;
    const run = card.closest(".run");
    if (run) {
      const trace = run.querySelector(".run-trace");
      const head = run.querySelector(".run-head");
      if (trace) trace.hidden = false;
      if (head) head.setAttribute("aria-expanded", "true");
      run.dataset.open = "true";
    }
    const detail = card.nextElementSibling;
    if (detail && detail.classList.contains("run-step-detail")) {
      detail.hidden = false;
      card.dataset.open = "true";
    }
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.add("flash");
    setTimeout(() => card.classList.remove("flash"), 1200);
  }

  // ------------------------------------------------------------------
  // 消息渲染：执行过程折叠 + 最终回答
  // ------------------------------------------------------------------

  const RUN_TOOL_LABELS = {
    bash: "运行命令",
    shell: "运行命令",
    execute: "运行命令",
    readfile: "读取文件",
    read: "读取文件",
    editfile: "编辑文件",
    writefile: "写入文件",
    patch: "编辑文件",
    glob: "搜索文件",
    grep: "搜索内容",
    websearch: "搜索网页",
    webfetch: "读取网页",
    agent: "调用子 Agent",
    teamcreate: "创建团队",
    teamdelete: "删除团队",
    sendmessage: "发送消息",
    toolsearch: "查找工具",
    loadskill: "加载技能",
    taskstop: "停止队友",
  };

  function runToolLabel(name) {
    const key = String(name || "").toLowerCase().replace(/[_\-\s]/g, "");
    return RUN_TOOL_LABELS[key] || "调用工具";
  }

  function oneLine(value, max = 160) {
    const text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
    if (!text) return "";
    return text.length > max ? `${text.slice(0, Math.max(1, max - 1))}…` : text;
  }

  function rollingLine(value, max = 180) {
    const text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
    if (!text) return "";
    return text.length > max ? `…${text.slice(-(max - 1))}` : text;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    if (total < 60) return `${total} 秒`;
    const mins = Math.floor(total / 60);
    const secs = total % 60;
    return secs ? `${mins} 分 ${secs} 秒` : `${mins} 分钟`;
  }

  function hideEmpty() {
    els.empty.hidden = true;
  }

  function stopLiveRun() {
    if (state.run && state.run.timer) {
      clearInterval(state.run.timer);
      state.run.timer = null;
    }
    state.run = null;
  }

  function addUserMessage(text) {
    hideEmpty();
    const node = el("div", "msg-user");
    node.innerHTML = '<div class="body"></div>';
    node.querySelector(".body").textContent = text;
    els.messages.appendChild(node);
    scrollDown(true);
  }

  function ensureAssistant() {
    hideEmpty();
    if (state.current) return state.current;
    const wrap = el("div", "assistant");
    const body = el("div", "md");
    wrap.appendChild(body);
    els.messages.appendChild(wrap);
    state.current = { wrap, body, buf: "" };
    return state.current;
  }

  let renderQueued = false;
  function scheduleMarkdownRender() {
    if (renderQueued) return;
    renderQueued = true;
    requestAnimationFrame(() => {
      renderQueued = false;
      renderAssistantPreview();
      scrollDown();
    });
  }

  function renderAssistantPreview() {
    const current = state.current;
    if (!current) return;
    current.body.innerHTML = renderMarkdown(current.buf);
  }

  function appendAssistant(text) {
    const current = ensureAssistant();
    current.buf += text;
    if (state.run && !state.run.completed) {
      state.run.liveThinking = null;
      setRunLive(state.run, "正在生成回复", rollingLine(text, 150));
    }
    scheduleMarkdownRender();
  }

  function addStaticAssistant(text) {
    hideEmpty();
    const wrap = el("div", "assistant");
    const body = el("div", "md");
    body.innerHTML = renderMarkdown(text);
    wrap.appendChild(body);
    els.messages.appendChild(wrap);
  }

  function finalizeAssistant() {
    const current = state.current;
    if (!current) return;
    if (current.buf.trim()) current.body.innerHTML = renderMarkdown(current.buf);
    else current.wrap.remove();
    state.current = null;
  }

  // 执行过程面板：运行中只显示一行滚动状态，默认折叠；完成后可展开查看
  // 每步一行的思考/命令摘要。最终回答单独展示，绝不混入思考内容。

  function createRunBlock() {
    hideEmpty();
    const root = el("div", "run");
    root.dataset.state = "running";
    root.dataset.open = "false";

    const head = el("button", "run-head");
    head.type = "button";
    head.setAttribute("aria-expanded", "false");
    head.innerHTML =
      '<span class="run-head-icon">' + icon("spark", "icon") + "</span>" +
      '<span class="run-head-main">' +
        '<span class="run-head-line">' +
          '<span class="run-status">正在分析任务</span>' +
          '<span class="run-sep" hidden>·</span>' +
          '<span class="run-rolling" hidden></span>' +
        "</span>" +
        '<span class="run-sub">' +
          '<span class="run-pulse"></span>' +
          '<span class="run-elapsed">深度探索中，用时 0 秒 ...</span>' +
        "</span>" +
      "</span>" +
      '<span class="run-count"></span>' +
      icon("chevron", "icon run-chev");

    const trace = el("div", "run-trace");
    trace.hidden = true;

    head.addEventListener("click", () => {
      const open = trace.hidden;
      trace.hidden = !open;
      head.setAttribute("aria-expanded", open ? "true" : "false");
      root.dataset.open = open ? "true" : "false";
    });

    root.append(head, trace);
    els.messages.appendChild(root);

    return {
      root,
      head,
      trace,
      iconEl: head.querySelector(".run-head-icon"),
      statusEl: head.querySelector(".run-status"),
      sepEl: head.querySelector(".run-sep"),
      rollingEl: head.querySelector(".run-rolling"),
      subEl: head.querySelector(".run-sub"),
      elapsedEl: head.querySelector(".run-elapsed"),
      countEl: head.querySelector(".run-count"),
      steps: 0,
      startedAt: performance.now(),
      timer: null,
      liveThinking: null,
      lastToolStatus: "",
      completed: false,
      live: true,
    };
  }

  function ensureLiveRun() {
    if (!state.run || state.run.completed) {
      state.run = createRunBlock();
    }
    startRunTimer(state.run);
    return state.run;
  }

  function startRunTimer(run) {
    if (!run || !run.live || run.completed || run.timer) return;
    const tick = () => {
      if (run.completed) return;
      const sec = (performance.now() - run.startedAt) / 1000;
      run.elapsedEl.textContent = `深度探索中，用时 ${formatDuration(sec)} ...`;
    };
    tick();
    run.timer = setInterval(tick, 1000);
  }

  function setRunLive(run, statusText, snippet) {
    if (!run || run.completed || !run.live) return;
    if (statusText) run.statusEl.textContent = statusText;
    const text = oneLine(snippet || "", 180);
    run.sepEl.hidden = !text;
    run.rollingEl.hidden = !text;
    run.rollingEl.textContent = text;
  }

  function completeRun(run, elapsedSeconds, stateName = "done") {
    if (!run || run.completed) return;
    run.completed = true;
    run.live = false;
    if (run.timer) {
      clearInterval(run.timer);
      run.timer = null;
    }
    run.root.dataset.state = stateName;
    const iconName = stateName === "error" ? "x" : stateName === "stopped" ? "stop" : "check";
    run.iconEl.innerHTML = icon(iconName, "icon");
    if (stateName === "done") {
      const sec = elapsedSeconds != null && !Number.isNaN(Number(elapsedSeconds))
        ? Number(elapsedSeconds)
        : (performance.now() - run.startedAt) / 1000;
      run.statusEl.textContent = `已完成，用时 ${formatDuration(sec)}`;
    } else {
      run.statusEl.textContent = stateName === "error" ? "执行出错" : "已停止";
    }
    run.sepEl.hidden = true;
    run.rollingEl.hidden = true;
    run.subEl.hidden = true;
    run.countEl.textContent = run.steps ? `${run.steps} 步` : "";
  }

  function finalizeStaticRun(run, label = "已完成") {
    run.completed = true;
    run.live = false;
    run.root.dataset.state = "done";
    run.iconEl.innerHTML = icon("check", "icon");
    run.statusEl.textContent = label;
    run.sepEl.hidden = true;
    run.rollingEl.hidden = true;
    run.subEl.hidden = true;
    run.countEl.textContent = run.steps ? `${run.steps} 步` : "";
  }

  function addRunStep(run, kind, label, summary, opts = {}) {
    const clickable = kind === "tool";
    const row = document.createElement(clickable ? "button" : "div");
    row.className = `run-step run-step-${kind}`;
    row.dataset.kind = kind;
    if (clickable) row.type = "button";
    if (opts.state) row.dataset.state = opts.state;

    const iconName = opts.icon || (kind === "thinking" ? "spark" : kind === "note" ? "file" : "bolt");
    row.innerHTML =
      '<span class="run-step-icon">' + icon(iconName, "icon") + "</span>" +
      '<span class="run-step-label">' + escapeHtml(label || "") + "</span>" +
      '<span class="run-step-sep">·</span>' +
      '<span class="run-step-text">' + escapeHtml(summary || "") + "</span>" +
      '<span class="run-step-time"></span>';

    run.trace.appendChild(row);
    run.steps += 1;
    if (!run.completed) run.countEl.textContent = `${run.steps} 步`;

    const entry = {
      row,
      textEl: row.querySelector(".run-step-text"),
      timeEl: row.querySelector(".run-step-time"),
      iconEl: row.querySelector(".run-step-icon"),
      detailEl: null,
      args: opts.args || {},
      run,
      kind,
    };
    if (opts.toolId) row.dataset.toolId = opts.toolId;

    if (opts.expandable) {
      const detail = el("div", "run-step-detail");
      detail.hidden = true;
      run.trace.appendChild(detail);
      entry.detailEl = detail;
      row.addEventListener("click", (event) => {
        event.stopPropagation();
        const open = detail.hidden;
        detail.hidden = !open;
        row.dataset.open = open ? "true" : "false";
      });
    }

    if (!run.trace.hidden) {
      run.trace.scrollTop = run.trace.scrollHeight;
    }
    if (!opts.silent) scrollDown();
    return entry;
  }

  function demoteCurrentAnswer() {
    const current = state.current;
    const text = current && current.buf.trim() ? current.buf.trim() : "";
    if (current) {
      current.wrap.remove();
      state.current = null;
    }
    if (!text) return;
    const run = ensureLiveRun();
    addRunStep(run, "note", "说明", oneLine(text, 180), { icon: "file" });
    setRunLive(run, "正在执行", oneLine(text, 150));
    scrollDown();
  }

  function createRunToolStep(run, toolId, toolName, args, live = false) {
    hideEmpty();
    const summary = toolSummary(args) || toolName || "工具";
    const entry = addRunStep(run, "tool", runToolLabel(toolName), summary, {
      icon: toolPresentation(toolName).icon,
      toolId,
      args,
      expandable: true,
      state: live ? "running" : "ok",
      silent: !live,
    });
    entry.toolName = toolName || "";
    entry.setOpen = (open) => {
      if (!entry.detailEl) return;
      entry.detailEl.hidden = !open;
      entry.row.dataset.open = open ? "true" : "false";
    };
    if (live) {
      entry.iconEl.innerHTML = icon(toolPresentation(toolName).icon, "icon spin");
      run.lastToolStatus = "";
      setRunLive(run, `执行${runToolLabel(toolName)}`, summary);
    } else {
      entry.iconEl.innerHTML = icon("check", "icon");
    }
    if (toolId) state.tools.set(toolId, entry);
    return entry;
  }

  function createToolCard(toolId, toolName, args) {
    demoteCurrentAnswer();
    const run = ensureLiveRun();
    run.liveThinking = null;
    return createRunToolStep(run, toolId, toolName, args, true);
  }

  function finishTool(toolId, toolName, output, isError, elapsed) {
    let entry = toolId ? state.tools.get(toolId) : null;
    if (!entry) {
      if (!state.run) return;
      entry = createRunToolStep(state.run, toolId, toolName, {}, false);
    }
    entry.iconEl.innerHTML = icon(isError ? "x" : "check", "icon");
    entry.row.dataset.state = isError ? "error" : "ok";
    entry.timeEl.textContent = formatElapsed(elapsed);
    if (entry.detailEl) entry.detailEl.innerHTML = renderToolOutput(output);

    const change = fileChangeInfo(toolName, entry.args, output);
    if (change && !isError) {
      change.diff = extractDiff(output);
      recordChangedFile(change);
    }

    if (entry.run && entry.run.live && !entry.run.completed) {
      entry.run.liveThinking = null;
      const outLine = oneLine(output, 150);
      const label = runToolLabel(toolName);
      entry.run.lastToolStatus = label === "运行命令" ? "执行了命令" : `已${label}`;
      setRunLive(
        entry.run,
        `${entry.run.lastToolStatus}，正在思考下一步`,
        outLine || oneLine(toolSummary(entry.args), 150),
      );
    }
    scrollDown();
  }

  function addThinking(text) {
    if (state.run && state.run.completed) state.run = null;
    const run = ensureLiveRun();
    if (!run.liveThinking) {
      run.liveThinking = addRunStep(run, "thinking", "思考", "正在思考…", {
        icon: "spark",
        silent: true,
      });
      run.liveThinking.buf = "";
    }
    run.liveThinking.buf += text;
    const snippet = rollingLine(run.liveThinking.buf, 180);
    run.liveThinking.textEl.textContent = snippet || "正在思考…";
    const prefix = run.lastToolStatus
      ? `${run.lastToolStatus}，正在思考下一步`
      : "正在思考下一步";
    setRunLive(run, prefix, snippet || "正在思考…");
    scrollDown();
  }

  function addNotice(kind, text) {
    hideEmpty();
    const iconName = kind === "error" ? "x" : kind === "retry" ? "bolt" : "check";
    const node = el("div", "notice");
    node.dataset.kind = kind;
    node.innerHTML = `${icon(iconName, "icon notice-icon")}<span>${escapeHtml(text)}</span>`;
    els.messages.appendChild(node);
    scrollDown();
  }

  function showTyping() {
    if (state.typingEl) return;
    const node = el("div", "typing", "<i></i><i></i><i></i>");
    els.messages.appendChild(node);
    state.typingEl = node;
    scrollDown();
  }

  function removeTyping() {
    if (!state.typingEl) return;
    state.typingEl.remove();
    state.typingEl = null;
  }

  // ------------------------------------------------------------------
  // 输入区
  // ------------------------------------------------------------------

  function autoGrow() {
    els.input.style.height = "auto";
    els.input.style.height = `${Math.min(220, els.input.scrollHeight)}px`;
  }

  function updateSendState() {
    const hasText = els.input.value.trim().length > 0;
    if (state.streaming) {
      els.send.dataset.mode = "stop";
      els.send.innerHTML = icon("stop");
      els.send.title = "停止（Esc）";
      els.send.disabled = false;
    } else {
      els.send.dataset.mode = "send";
      els.send.innerHTML = icon("arrow-up");
      els.send.title = "发送（Enter）";
      els.send.disabled = !hasText || !state.connected;
    }
  }

  function setStreaming(value) {
    state.streaming = value;
    updateSendState();
  }

  function submit() {
    const text = els.input.value.trim();
    if (!text || !state.connected || state.streaming) return;
    els.input.value = "";
    autoGrow();
    hideCommandMenu();
    finalizeAssistant();
    stopLiveRun();
    addUserMessage(text);
    send("user_message", { content: text });
    setStreaming(true);
    showTyping();
    setStatus("working", "运行中");
  }

  function cancelRun() {
    if (!state.streaming) return;
    send("cancel", {});
    setStatus("working", "正在停止…");
    els.send.disabled = true;
  }

  // ------------------------------------------------------------------
  // 斜杠命令菜单
  // ------------------------------------------------------------------

  function menuOpen() {
    return !els.commandMenu.hidden;
  }

  function hideCommandMenu() {
    els.commandMenu.hidden = true;
    state.cmdMatches = [];
    state.cmdIndex = 0;
  }

  function renderCommandMenu() {
    els.commandMenu.innerHTML = "";
    state.cmdMatches.forEach((cmd, index) => {
      const row = el("div", "cmd");
      row.dataset.active = index === state.cmdIndex ? "true" : "false";
      row.innerHTML =
        `<span class="cmd-name">/${escapeHtml(cmd.name)}</span>` +
        `<span class="cmd-desc">${escapeHtml(cmd.description || "")}</span>`;
      row.addEventListener("mousedown", (event) => {
        event.preventDefault();
        state.cmdIndex = index;
        applyCommand();
      });
      els.commandMenu.appendChild(row);
    });
  }

  function updateCommandMenu() {
    const value = els.input.value;
    if (!value.startsWith("/") || value.includes("\n") || value.includes(" ")) {
      hideCommandMenu();
      return;
    }
    const query = value.slice(1).toLowerCase();
    const matches = state.commands
      .filter((cmd) => cmd.name.toLowerCase().includes(query))
      .slice(0, 8);
    if (!matches.length) { hideCommandMenu(); return; }
    state.cmdMatches = matches;
    state.cmdIndex = 0;
    els.commandMenu.hidden = false;
    renderCommandMenu();
  }

  function moveCommand(delta) {
    if (!state.cmdMatches.length) return;
    state.cmdIndex = (state.cmdIndex + delta + state.cmdMatches.length) % state.cmdMatches.length;
    renderCommandMenu();
  }

  function applyCommand() {
    const cmd = state.cmdMatches[state.cmdIndex];
    if (!cmd) return;
    els.input.value = `/${cmd.name} `;
    hideCommandMenu();
    els.input.focus();
    autoGrow();
    updateSendState();
  }

  // ------------------------------------------------------------------
  // 权限弹窗
  // ------------------------------------------------------------------

  function showPermission(data) {
    state.pendingPerm = data.id;
    els.permTool.textContent = data.toolName || "工具";
    els.permDesc.textContent = data.description || "";
    els.permOverlay.hidden = false;
    setStatus("permission", "等待授权");
    els.permAllow.focus();
  }

  function respondPermission(response) {
    if (!state.pendingPerm) return;
    send("permission_response", { id: state.pendingPerm, response });
    state.pendingPerm = null;
    els.permOverlay.hidden = true;
    setStatus(state.streaming ? "working" : "ready", state.streaming ? "运行中" : "就绪");
    els.input.focus();
  }

  // ------------------------------------------------------------------
  // AskUser / Plan 审批
  // ------------------------------------------------------------------

  function showAskUser(data) {
    const questions = Array.isArray(data.questions) ? data.questions : [];
    state.pendingAsk = { id: data.id, questions };
    renderAskQuestions(questions);
    els.askOverlay.hidden = false;
    setStatus("permission", "等待回答");
    const first = els.askBody.querySelector("input, textarea");
    if (first) first.focus();
  }

  function renderAskQuestions(questions) {
    els.askBody.innerHTML = "";
    if (!questions.length) {
      const empty = document.createElement("div");
      empty.className = "file-empty";
      empty.textContent = "没有需要回答的问题";
      els.askBody.appendChild(empty);
      return;
    }
    const askId = state.pendingAsk ? state.pendingAsk.id : "x";
    questions.forEach((q, qi) => {
      const card = document.createElement("div");
      card.className = "ask-question";
      const name = String(q.name || `q${qi}`);
      const qtype = String(q.type || "radio").toLowerCase();
      const multi = Boolean(q.multiSelect) || qtype === "checkbox";
      card.dataset.askName = name;
      card.dataset.askType = qtype;
      card.dataset.askMulti = multi ? "1" : "0";
      const groupName = `ask_${askId}_${qi}`;

      const title = document.createElement("div");
      title.className = "ask-q-title";
      const header = q.header && q.header !== name ? `${q.header} · ` : "";
      title.textContent = `${header}${q.question || q.header || `问题 ${qi + 1}`}`;
      card.appendChild(title);

      if (qtype === "text") {
        const ta = document.createElement("textarea");
        ta.className = "ask-text";
        ta.rows = 2;
        ta.placeholder = "输入你的回答…";
        card.appendChild(ta);
      } else {
        const options = Array.isArray(q.options) ? q.options : [];
        const inputType = multi ? "checkbox" : "radio";
        options.forEach((opt) => {
          const label = document.createElement("label");
          label.className = "ask-option";
          const input = document.createElement("input");
          input.type = inputType;
          input.name = groupName;
          input.value = typeof opt === "string" ? opt : String((opt && opt.label) || "");
          label.appendChild(input);
          const textWrap = document.createElement("span");
          const labelText = document.createElement("span");
          labelText.textContent = input.value;
          textWrap.appendChild(labelText);
          const descText = opt && typeof opt === "object" ? String(opt.description || "") : "";
          if (descText) {
            const desc = document.createElement("span");
            desc.className = "ask-option-desc";
            desc.textContent = descText;
            textWrap.appendChild(desc);
          }
          label.appendChild(textWrap);
          card.appendChild(label);
        });

        const otherLabel = document.createElement("label");
        otherLabel.className = "ask-option";
        const otherRadio = document.createElement("input");
        otherRadio.type = inputType;
        otherRadio.name = groupName;
        otherRadio.value = "__other__";
        otherLabel.appendChild(otherRadio);
        const otherWrap = document.createElement("span");
        otherWrap.style.flex = "1";
        const otherCaption = document.createElement("span");
        otherCaption.textContent = "Other";
        otherWrap.appendChild(otherCaption);
        const otherInput = document.createElement("input");
        otherInput.type = "text";
        otherInput.className = "ask-other-input";
        otherInput.placeholder = "输入自定义回答…";
        otherWrap.appendChild(otherInput);
        otherLabel.appendChild(otherWrap);
        card.appendChild(otherLabel);
      }
      els.askBody.appendChild(card);
    });
  }

  function collectAskAnswers() {
    const questions = (state.pendingAsk && state.pendingAsk.questions) || [];
    const answers = {};
    for (let qi = 0; qi < questions.length; qi++) {
      const q = questions[qi] || {};
      const name = String(q.name || `q${qi}`);
      const card = els.askBody.children[qi];
      if (!card) return null;
      const qtype = card.dataset.askType || "radio";
      const multi = card.dataset.askMulti === "1";
      if (qtype === "text") {
        const ta = card.querySelector(".ask-text");
        const value = ta ? ta.value.trim() : "";
        if (!value) return null;
        answers[name] = value;
        continue;
      }
      const checked = Array.from(
        card.querySelectorAll('input[type="radio"]:checked, input[type="checkbox"]:checked'),
      ).map((input) => input.value);
      const otherField = card.querySelector(".ask-other-input");
      const otherText = otherField ? otherField.value.trim() : "";
      const otherChecked = checked.includes("__other__");
      const values = checked.filter((value) => value !== "__other__");
      if (otherText && (otherChecked || multi || values.length === 0)) {
        values.push(otherText);
      }
      if (!values.length) return null;
      answers[name] = multi ? values.join(", ") : values[0];
    }
    return answers;
  }

  function submitAskUser() {
    if (!state.pendingAsk) return;
    const answers = collectAskAnswers();
    if (!answers) {
      toast("请回答所有问题，或点击取消。");
      return;
    }
    const id = state.pendingAsk.id;
    state.pendingAsk = null;
    els.askOverlay.hidden = true;
    send("ask_user_response", { id, answers, cancelled: false });
    setStatus(state.streaming ? "working" : "ready", state.streaming ? "运行中" : "就绪");
  }

  function cancelAskUser() {
    if (!state.pendingAsk) return;
    const id = state.pendingAsk.id;
    state.pendingAsk = null;
    els.askOverlay.hidden = true;
    send("ask_user_response", { id, answers: {}, cancelled: true });
    setStatus(state.streaming ? "working" : "ready", state.streaming ? "运行中" : "就绪");
  }

  function closeAskFromServer(data) {
    if (state.pendingAsk && data && data.id === state.pendingAsk.id) {
      state.pendingAsk = null;
      els.askOverlay.hidden = true;
    }
  }

  function showPlanApproval(data) {
    state.pendingPlan = { id: data.id, planPath: data.planPath || "", plan: data.plan || "" };
    els.planPath.textContent = data.planPath ? `计划文件：${data.planPath}` : "计划文件";
    els.planBody.textContent = data.plan || "（计划内容为空）";
    els.planFeedback.value = "";
    els.planOverlay.hidden = false;
    setStatus("permission", "等待计划审批");
    if (els.planAuto) els.planAuto.focus();
  }

  function respondPlanApproval(choice) {
    if (!state.pendingPlan) return;
    let feedback = "";
    if (choice === "feedback") {
      feedback = String(els.planFeedback.value || "").trim();
      if (!feedback) {
        toast("请先输入计划修改意见。");
        els.planFeedback.focus();
        return;
      }
    }
    const id = state.pendingPlan.id;
    state.pendingPlan = null;
    els.planOverlay.hidden = true;
    send("plan_approval_response", { id, choice, feedback });
    setStatus(state.streaming ? "working" : "ready", state.streaming ? "运行中" : "就绪");
  }

  function clearInteractionModals() {
    state.pendingPerm = null;
    state.pendingAsk = null;
    state.pendingPlan = null;
    els.permOverlay.hidden = true;
    els.askOverlay.hidden = true;
    els.planOverlay.hidden = true;
  }

  function restorePendingInteraction(interaction) {
    if (!interaction || !interaction.type) return;
    const data = interaction.data || {};
    if (interaction.type === "permission_request") showPermission(data);
    else if (interaction.type === "ask_user_request") showAskUser(data);
    else if (interaction.type === "plan_approval_request") showPlanApproval(data);
  }

  // ------------------------------------------------------------------
  // WebSocket
  // ------------------------------------------------------------------

  function send(type, data) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return false;
    state.ws.send(JSON.stringify({ type, data: data || {} }));
    return true;
  }

  function handle(message) {
    const data = message.data || {};
    switch (message.type) {
      case "connected":
        state.connected = true;
        setConn("online", "已连接");
        updateSendState();
        send("request_sync", {});
        break;

      case "session_info":
        applySessionInfo(data);
        break;

      case "sessions":
        state.sessions = Array.isArray(data) ? data : [];
        renderThreads();
        break;

      case "projects":
        state.projects = Array.isArray(data) ? data : [];
        if (!els.projectOverlay.hidden) renderProjects(els.projectSearch.value);
        break;

      case "commands":
        state.commands = Array.isArray(data) ? data : [];
        break;

      case "environment":
        renderEnvironment(data);
        break;

      case "status":
        renderStatus(data);
        break;

      case "stream_text":
        removeTyping();
        appendAssistant(data.text || "");
        break;

      case "thinking_text":
        removeTyping();
        addThinking(data.text || "");
        break;

      case "stream_end":
        removeTyping();
        renderAssistantPreview();
        break;

      case "tool_use":
        removeTyping();
        createToolCard(data.toolId, data.toolName, data.args);
        addActivity(data.toolId, data.toolName, data.args);
        break;

      case "tool_result":
        removeTyping();
        finishTool(data.toolId, data.toolName, data.output, data.isError, data.elapsed);
        finishActivity(data.toolId, data.isError, data.elapsed);
        break;

      case "permission_request":
        showPermission(data);
        break;

      case "ask_user_request":
        showAskUser(data);
        break;

      case "ask_user_closed":
        closeAskFromServer(data);
        break;

      case "plan_approval_request":
        showPlanApproval(data);
        break;

      case "team_plan_approval_request":
        showTeamPlanApproval(data);
        break;

      case "team_plan_approval_closed":
        if (state.pendingTeamPlan && state.pendingTeamPlan.id === data.id) {
          closeTeamPlanModal();
          showNextTeamPlan();
        } else {
          state.teamPlanQueue = state.teamPlanQueue.filter((item) => item.id !== data.id);
        }
        break;

      case "usage":
        state.usage = {
          input: Number(data.inputTokens) || 0,
          output: Number(data.outputTokens) || 0,
        };
        updateCtx();
        break;

      case "loop_complete":
        if (state.run) completeRun(state.run, data.elapsed, "done");
        endStream();
        break;

      case "cancelled":
        if (state.run) completeRun(state.run, null, "stopped");
        addNotice("system", "已停止。");
        endStream();
        break;

      case "clear":
        resetTranscript();
        state.activity.clear();
        if (els.activity) {
          els.activity.querySelectorAll(".act").forEach((row) => row.remove());
          if (els.activityEmpty) els.activity.appendChild(els.activityEmpty);
        }
        break;

      case "permission_mode":
        setMode(data.mode);
        break;

      case "session_history":
        renderHistory(data);
        restorePendingInteraction(data.pendingInteraction);
        if (Array.isArray(data.pendingTeamApprovals)) {
          restorePendingTeamApprovals(data.pendingTeamApprovals);
        } else {
          restorePendingTeamApproval(data.pendingTeamApproval);
        }
        break;

      case "error":
        if (state.run) completeRun(state.run, null, "error");
        addNotice("error", data.message || "出现了错误。");
        endStream();
        setStatus("error", "出错");
        break;

      case "compact":
        addNotice("system", data.message || "对话已压缩。");
        break;

      case "retry":
        addNotice(
          "retry",
          `遇到${data.reason || "错误"}，${Math.max(1, Math.round((Number(data.waitMs) || 0) / 1000))} 秒后重试…`,
        );
        break;

      case "system":
        addNotice("system", data.message || "");
        break;

      case "command_done":
        if (!state.streaming) setStatus("ready", "就绪");
        break;

      default:
        break;
    }
  }

  function endStream() {
    if (state.run && !state.run.completed) {
      completeRun(state.run, null, "done");
    }
    stopLiveRun();
    setStreaming(false);
    state.thinking = null;
    removeTyping();
    finalizeAssistant();
    clearInteractionModals();
    if (state.info) {
      state.title = state.info.title || state.title;
    }
    setStatus("ready", "就绪");
  }

  function renderHistoryTurn(entries) {
    if (!entries || !entries.length) return;

    let lastTool = -1;
    let lastAssistant = -1;
    for (let i = 0; i < entries.length; i += 1) {
      if (entries[i].role === "tool") lastTool = i;
      if (entries[i].role === "assistant" && String(entries[i].text || "").trim()) {
        lastAssistant = i;
      }
    }

    let finalText = "";
    let traceEntries = [];
    if (lastAssistant > lastTool) {
      const finalParts = [];
      for (let i = 0; i < entries.length; i += 1) {
        const entry = entries[i];
        if (
          i > lastTool &&
          entry.role === "assistant" &&
          String(entry.text || "").trim()
        ) {
          finalParts.push(String(entry.text).trim());
        } else {
          traceEntries.push(entry);
        }
      }
      finalText = finalParts.join("\n\n");
    } else {
      traceEntries = entries.slice();
    }

    traceEntries = traceEntries.filter((entry) => {
      if (entry.role === "tool") return true;
      return (
        (entry.role === "thinking" || entry.role === "assistant") &&
        String(entry.text || "").trim().length > 0
      );
    });

    if (traceEntries.length) {
      const run = createRunBlock();
      run.live = false;
      for (const entry of traceEntries) {
        if (entry.role === "thinking") {
          addRunStep(run, "thinking", "思考", oneLine(entry.text, 180), {
            icon: "spark",
            silent: true,
          });
        } else if (entry.role === "assistant") {
          addRunStep(run, "note", "说明", oneLine(entry.text, 180), {
            icon: "file",
            silent: true,
          });
        } else if (entry.role === "tool") {
          createRunToolStep(run, entry.toolId, entry.toolName, entry.args, false);
          finishTool(entry.toolId, entry.toolName, entry.output, entry.isError, 0);
          addActivity(entry.toolId, entry.toolName, entry.args);
          finishActivity(entry.toolId, entry.isError, 0);
        }
      }
      finalizeStaticRun(run, "已完成");
    }

    if (finalText) addStaticAssistant(finalText);
  }

  function renderHistory(data) {
    resetTranscript();
    hideEmpty();
    const entries = Array.isArray(data.entries) ? data.entries : [];
    if (!entries.length) els.empty.hidden = false;

    let group = [];
    const flush = () => {
      if (group.length) {
        renderHistoryTurn(group);
        group = [];
      }
    };
    for (const entry of entries) {
      if (entry.role === "user") {
        flush();
        addUserMessage(entry.text || "");
      } else {
        group.push(entry);
      }
    }
    flush();

    if (data.title) {
      state.title = data.title;
    }
    if (data.streaming) {
      setStreaming(true);
      setStatus("working", "运行中");
      showTyping();
    } else {
      setStreaming(false);
      setStatus("ready", "就绪");
    }
    scrollDown(true);
  }

  function connect() {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${location.host}/ws`);
    state.ws = socket;
    setConn("connecting", "连接中…");

    socket.addEventListener("open", () => {
      state.retry = 0;
      state.connected = true;
      setConn("online", "已连接");
      updateSendState();
    });

    socket.addEventListener("message", (event) => {
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      handle(message);
    });

    socket.addEventListener("close", () => {
      state.connected = false;
      state.streaming = false;
      setConn("offline", "连接已断开");
      setStatus("offline", "离线");
      updateSendState();
      const delay = Math.min(6000, 400 + state.retry++ * 700);
      setTimeout(connect, delay);
    });

    socket.addEventListener("error", () => socket.close());
  }

  // ------------------------------------------------------------------
  // 事件绑定
  // ------------------------------------------------------------------

  els.input.addEventListener("input", () => {
    autoGrow();
    updateSendState();
    updateCommandMenu();
  });

  els.input.addEventListener("keydown", (event) => {
    if (menuOpen()) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        moveCommand(event.key === "ArrowDown" ? 1 : -1);
        return;
      }
      if (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey)) {
        event.preventDefault();
        applyCommand();
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        hideCommandMenu();
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      submit();
    }
  });

  els.send.addEventListener("click", () => {
    if (state.streaming) cancelRun();
    else submit();
  });

  els.newThread.addEventListener("click", () => {
    if (state.streaming) { toast("请先停止当前任务"); return; }
    resetTranscript();
    send("new_session", {});
  });

  if (els.sidebarTitle) {
    els.sidebarTitle.addEventListener("click", () => {
      if (!els.projectOverlay.hidden) closeProjectPicker();
      else openProjectPicker();
    });
  }
  if (els.sidebarHide) els.sidebarHide.addEventListener("click", () => els.sidebarToggle.click());

  function chooseWorkspace(path) {
    if (!path) return;
    if (state.streaming) { toast("请先停止当前任务"); return; }
    if (!send("new_session", { cwd: path })) {
      toast("连接已断开");
      return;
    }
    closeProjectPicker();
    closeDirPicker();
  }

  function closeDirPicker() {
    els.dirOverlay.hidden = true;
  }

  function closeProjectPicker() {
    els.projectOverlay.hidden = true;
  }

  function renderProjects(filter) {
    const keyword = String(filter || "").trim().toLowerCase();
    const projects = state.projects.filter((project) => {
      if (!keyword) return true;
      return (
        String(project.name || "").toLowerCase().includes(keyword) ||
        String(project.path || "").toLowerCase().includes(keyword)
      );
    });
    els.projectList.innerHTML = "";
    if (!projects.length) {
      els.projectList.innerHTML = '<div class="file-empty">没有匹配的项目</div>';
      return;
    }
    for (const project of projects) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "project-row";
      row.title = project.path;
      row.innerHTML =
        `${icon("folder")}` +
        '<span class="project-row-main">' +
        `<span class="project-row-name">${escapeHtml(project.name || project.path)}</span>` +
        `<span class="project-row-path">${escapeHtml(project.path || "")}</span>` +
        "</span>" +
        (project.current ? '<span class="project-row-tag">当前</span>' : "");
      row.addEventListener("click", () => chooseWorkspace(project.path));
      els.projectList.appendChild(row);
    }
  }

  function openProjectPicker() {
    if (state.streaming) { toast("请先停止当前任务"); return; }
    closeDirPicker();
    els.projectOverlay.hidden = false;
    els.projectSearch.value = "";
    renderProjects("");
    els.projectSearch.focus();
  }

  function renderDirList(entries) {
    els.dirList.innerHTML = "";
    if (!entries.length) {
      els.dirList.innerHTML = '<div class="file-empty">没有子目录</div>';
      return;
    }
    for (const entry of entries) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "dir-row";
      row.title = entry.path;
      row.innerHTML = `${icon("folder")}<span>${escapeHtml(entry.name)}</span>`;
      row.addEventListener("click", () => loadDir(entry.path));
      els.dirList.appendChild(row);
    }
  }

  async function loadDir(path) {
    els.dirList.innerHTML = '<div class="file-empty">Loading…</div>';
    try {
      const res = await fetch(`/api/browse?path=${encodeURIComponent(path || "")}`);
      const data = await res.json();
      if (!res.ok) {
        els.dirList.innerHTML = `<div class="file-empty">${escapeHtml(data.error || "无法读取目录")}</div>`;
        return;
      }
      state.dirPath = data.path || "";
      state.dirParent = data.parent || "";
      els.dirCurrent.textContent = state.dirPath;
      els.dirCurrent.title = state.dirPath;
      els.dirUp.disabled = !state.dirParent;
      renderDirList(Array.isArray(data.entries) ? data.entries : []);
    } catch (err) {
      els.dirList.innerHTML = '<div class="file-empty">无法读取目录</div>';
    }
  }

  async function openDirPicker() {
    if (state.streaming) { toast("请先停止当前任务"); return; }
    const api = window.pywebview && window.pywebview.api;
    if (api && typeof api.pick_directory === "function") {
      try {
        const picked = await api.pick_directory((state.info && state.info.cwd) || "");
        if (picked) chooseWorkspace(picked);
      } catch (err) {
        toast("无法打开目录选择框");
      }
      return;
    }
    els.dirOverlay.hidden = false;
    await loadDir((state.info && state.info.cwd) || "");
  }

  if (els.cwdChip) els.cwdChip.addEventListener("click", openProjectPicker);
  els.projectSearch.addEventListener("input", () => renderProjects(els.projectSearch.value));
  els.projectAdd.addEventListener("click", () => {
    closeProjectPicker();
    openDirPicker();
  });
  document.addEventListener("click", (event) => {
    if (els.projectOverlay.hidden) return;
    if (els.projectOverlay.contains(event.target)) return;
    if (els.cwdChip && els.cwdChip.contains(event.target)) return;
    if (els.sidebarTitle && els.sidebarTitle.contains(event.target)) return;
    closeProjectPicker();
  });
  els.dirUp.addEventListener("click", () => { if (state.dirParent) loadDir(state.dirParent); });
  els.dirCancel.addEventListener("click", closeDirPicker);
  els.dirChoose.addEventListener("click", () => chooseWorkspace(state.dirPath));
  els.dirOverlay.addEventListener("click", (event) => {
    if (event.target === els.dirOverlay) closeDirPicker();
  });

  els.modeChip.addEventListener("click", (event) => {
    event.stopPropagation();
    setModeMenu(els.modeMenu.hidden);
  });
  els.modeMenu.addEventListener("click", (event) => event.stopPropagation());
  els.modeHelp.addEventListener("click", () => {
    toast("审批模式决定哪些操作需要你确认，切换后立即生效。");
  });
  document.addEventListener("click", (event) => {
    if (els.modeMenu.hidden) return;
    if (!els.modeWrap.contains(event.target)) setModeMenu(false);
  });

  els.permAllow.addEventListener("click", () => respondPermission("allow"));
  els.permAlways.addEventListener("click", () => respondPermission("allowAlways"));
  els.permDeny.addEventListener("click", () => respondPermission("deny"));

  els.askCancel.addEventListener("click", cancelAskUser);
  els.askSubmit.addEventListener("click", submitAskUser);
  els.planCancel.addEventListener("click", () => respondPlanApproval("cancel"));
  els.planFeedbackSubmit.addEventListener("click", () => respondPlanApproval("feedback"));
  els.planManual.addEventListener("click", () => respondPlanApproval("manual"));
  els.planAuto.addEventListener("click", () => respondPlanApproval("yolo"));

  els.teamMsgCancel.addEventListener("click", closeTeamMessageModal);
  els.teamMsgSend.addEventListener("click", sendTeamMessage);
  els.teamPlanReject.addEventListener("click", () => respondTeamPlan(false));
  els.teamPlanApprove.addEventListener("click", () => respondTeamPlan(true));

  const appEl = document.querySelector(".app");

  els.panelToggle.addEventListener("click", () => {
    const hidden = appEl.classList.toggle("panel-hidden");
    els.panelToggle.classList.toggle("active", !hidden);
    try { localStorage.setItem("mewcode-panel", hidden ? "hidden" : "shown"); } catch {}
  });

  els.sidebarToggle.addEventListener("click", () => {
    const hidden = appEl.classList.toggle("sidebar-hidden");
    els.sidebarToggle.classList.toggle("active", !hidden);
    try { localStorage.setItem("mewcode-sidebar", hidden ? "hidden" : "shown"); } catch {}
  });

  function setSettingsMenu(open) {
    els.settingsMenu.hidden = !open;
    els.settingsEntry.setAttribute("aria-expanded", String(open));
    els.settingsEntry.classList.toggle("open", open);
  }

  els.settingsEntry.addEventListener("click", (event) => {
    event.stopPropagation();
    setSettingsMenu(els.settingsMenu.hidden);
  });

  els.settingsMenu.addEventListener("click", (event) => event.stopPropagation());

  function switchTheme(next, origin) {
    const commit = () => {
      applyTheme(next);
      try { localStorage.setItem("mewcode-theme", next); } catch {}
      setSettingsMenu(false);
    };
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!document.startViewTransition || reduceMotion || !origin) {
      commit();
      return;
    }
    const transition = document.startViewTransition(commit);
    transition.ready.then(() => {
      const x = origin.x;
      const y = origin.y;
      const radius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y),
      );
      document.documentElement.animate(
        {
          clipPath: [
            `circle(0px at ${x}px ${y}px)`,
            `circle(${radius}px at ${x}px ${y}px)`,
          ],
        },
        {
          duration: 560,
          easing: "cubic-bezier(.4, 0, .2, 1)",
          pseudoElement: "::view-transition-new(root)",
        },
      );
    }).catch(() => {});
  }

  els.themeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const next = button.dataset.theme === "light" ? "light" : "dark";
      if (next === state.theme) {
        setSettingsMenu(false);
        return;
      }
      const rect = button.getBoundingClientRect();
      switchTheme(next, {
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
      });
    });
  });

  document.addEventListener("click", (event) => {
    if (els.settingsMenu.hidden) return;
    if (!els.settingsWrap.contains(event.target)) setSettingsMenu(false);
  });

  function initResizer(handle, side) {
    if (!handle) return;
    handle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const prop = side === "left" ? "--sidebar-width" : "--inspector-width";
      const target = appEl.querySelector(side === "left" ? ".sidebar" : ".inspector");
      const startWidth =
        parseFloat(getComputedStyle(appEl).getPropertyValue(prop)) ||
        (target ? target.getBoundingClientRect().width : 0);
      const startX = event.clientX;
      const onMove = (moveEvent) => {
        const delta = moveEvent.clientX - startX;
        let width = side === "left" ? startWidth + delta : startWidth - delta;
        const min = side === "left" ? 180 : 220;
        const max =
          side === "left"
            ? Math.min(480, window.innerWidth * 0.5)
            : Math.max(min, Math.min(window.innerWidth * 0.8, window.innerWidth - 360));
        width = Math.max(min, Math.min(max, width));
        appEl.style.setProperty(prop, `${Math.round(width)}px`);
      };
      const stop = () => {
        handle.classList.remove("dragging");
        document.body.classList.remove("resizing");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", stop);
        window.removeEventListener("pointercancel", stop);
        try {
          localStorage.setItem(
            side === "left" ? "mewcode-sidebar-width-v2" : "mewcode-panel-width-v2",
            appEl.style.getPropertyValue(prop)
          );
        } catch {}
      };
      handle.classList.add("dragging");
      document.body.classList.add("resizing");
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", stop);
      window.addEventListener("pointercancel", stop);
    });
  }

  initResizer(els.resizerLeft, "left");
  initResizer(els.resizerRight, "right");

  els.activity.addEventListener("click", (event) => {
    const row = event.target.closest(".act[data-act-id]");
    if (row) scrollToToolCard(row.dataset.actId);
  });

  // 右侧标签页：+ 打开开始页
  els.insAdd.addEventListener("click", showStartPage);

  // Skills & MCP 面板（侧栏底部入口）
  els.envEntry.addEventListener("click", () => {
    setSettingsMenu(false);
    openEnvironment();
  });
  els.envBack.addEventListener("click", closeEnvironment);

  els.envRefresh.addEventListener("click", () => {
    send("refresh_environment", {});
    toast("正在重新扫描…");
  });

  els.treeRefresh.addEventListener("click", () => loadFileTree(true));

  // 文件面板：返回 / 复制
  els.fileBack.addEventListener("click", closeFileView);
  els.fileCopy.addEventListener("click", async () => {
    if (!state.fileContent) return;
    try {
      await navigator.clipboard.writeText(state.fileContent);
      toast("已复制文件内容");
    } catch {
      toast("复制失败");
    }
  });

  // 内嵌浏览器
  els.browserForm.addEventListener("submit", (event) => {
    event.preventDefault();
    openBrowser(els.browserUrl.value);
  });
  els.browserExternal.addEventListener("click", () => {
    const url = (els.browserUrl.value || state.browserUrl || "").trim();
    if (!/^https?:\/\//i.test(url)) { toast("请先输入地址"); return; }
    window.open(url, "_blank", "noreferrer");
  });
  els.browserExpand.addEventListener("click", () => {
    setBrowserExpanded(!els.inspector.classList.contains("expanded"));
  });

  els.sessId.addEventListener("click", async () => {
    const id = state.info && state.info.sessionId;
    if (!id) return;
    try {
      await navigator.clipboard.writeText(id);
      toast("已复制会话 ID");
    } catch {
      toast("复制失败");
    }
  });

  els.permOverlay.addEventListener("click", (event) => {
    if (event.target === els.permOverlay) respondPermission("deny");
  });

  els.suggestions.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-prompt]");
    if (!button) return;
    els.input.value = button.dataset.prompt;
    autoGrow();
    updateSendState();
    submit();
  });

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    const code = button.closest(".code")?.querySelector("code");
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code.innerText);
      toast("已复制");
    } catch {
      toast("复制失败");
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (!els.settingsMenu.hidden) { event.preventDefault(); setSettingsMenu(false); return; }
      if (!els.modeMenu.hidden) { event.preventDefault(); setModeMenu(false); return; }
      if (!els.teamMsgOverlay.hidden) { event.preventDefault(); closeTeamMessageModal(); return; }
      if (!els.teamPlanOverlay.hidden) { event.preventDefault(); return; }
      if (!els.planOverlay.hidden) { event.preventDefault(); respondPlanApproval("cancel"); return; }
      if (!els.askOverlay.hidden) { event.preventDefault(); cancelAskUser(); return; }
      if (!els.permOverlay.hidden) { event.preventDefault(); respondPermission("deny"); return; }
      if (!els.projectOverlay.hidden) { event.preventDefault(); closeProjectPicker(); return; }
      if (!els.dirOverlay.hidden) { event.preventDefault(); closeDirPicker(); return; }
      if (menuOpen()) { hideCommandMenu(); return; }
      if (state.streaming) { event.preventDefault(); cancelRun(); return; }
      if (els.inspector.classList.contains("expanded")) {
        event.preventDefault();
        setBrowserExpanded(false);
      }
      return;
    }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n") {
      event.preventDefault();
      els.newThread.click();
    }
    if ((event.metaKey || event.ctrlKey) && event.key === ",") {
      event.preventDefault();
      setSettingsMenu(els.settingsMenu.hidden);
    }
  });

  // ------------------------------------------------------------------
  // 启动
  // ------------------------------------------------------------------

  autoGrow();
  updateSendState();
  renderThreads();
  renderChangedList();
  renderModeChip();
  renderModeOptions();
  renderStartList();
  applyTabState();
  setTimeout(() => appEl.classList.remove("booting"), 1000);
  els.browserUrl.value = "http://localhost:3000";
  applyTheme("dark");
  try {
    applyTheme(localStorage.getItem("mewcode-theme") || "dark");
    const savedSidebar = localStorage.getItem("mewcode-sidebar");
    if (savedSidebar === "hidden") {
      appEl.classList.add("sidebar-hidden");
    } else {
      els.sidebarToggle.classList.add("active");
    }
    const savedPanel = localStorage.getItem("mewcode-panel");
    if (savedPanel === "hidden") {
      appEl.classList.add("panel-hidden");
    } else {
      els.panelToggle.classList.add("active");
    }
    const savedSidebarWidth = localStorage.getItem("mewcode-sidebar-width-v2");
    if (savedSidebarWidth) appEl.style.setProperty("--sidebar-width", savedSidebarWidth);
    const savedPanelWidth = localStorage.getItem("mewcode-panel-width-v2");
    if (savedPanelWidth) appEl.style.setProperty("--inspector-width", savedPanelWidth);
  } catch {
    els.sidebarToggle.classList.add("active");
    els.panelToggle.classList.add("active");
  }
  connect();
  els.input.focus();
})();
