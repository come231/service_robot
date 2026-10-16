/*!
 * ai-cs-bot —— 机器人形态智能客服组件
 * 单文件、零构建、零框架依赖：`<script src="ai-cs-bot.js"></script>` 即可用。
 *
 * 设计约束（见《需求分析与技术选型 v3》§4）：
 *  1. 与后端解耦：本组件**不 import 框架任何代码**，只认一套 SSE 事件协议
 *     （token / tool_call / handoff / refusal / done / error）。
 *  2. 分两层：对话层必须，3D 层按需 —— 不传 model-src 就不加载任何 3D 资源。
 *  3. 3D 加载失败不得影响对话（降级为纯文字客服）。
 *  4. **模型没有命名动画时也必须看得出状态**（当前模型就是这种情况，见 _playNamedOrFallback）。
 *
 * 提供两个自定义元素：
 *  <ai-cs-robot>  只负责 3D 形象，可被外部单独使用/驱动
 *  <ai-cs-bot>    对话面板 + 内嵌 <ai-cs-robot>
 */

/**
 * SSE 帧分隔符。
 * ⚠ sse-starlette 输出的是 CRLF（`\r\n\r\n`）；只找 `\n\n` 会一个帧都切不出来 ——
 * 这个坑真实踩过：后端一切正常，前端拿到 200 + text/event-stream 却解析出 0 个事件。
 */
const FRAME_SEP = /\r\n\r\n|\n\n/;

/** 把单个 SSE 帧文本解析成 {event, data}；无 data 行则返回 null。 */
function parseFrame(raw) {
  let event = 'message';
  const dataLines = [];
  for (const line of raw.split(/\r?\n/)) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return null;
  const joined = dataLines.join('\n');
  try {
    return { event, data: JSON.parse(joined) };
  } catch (_) {
    return { event, data: { text: joined } };
  }
}

/** 纯函数：把一段完整的 SSE 文本切成事件数组。CRLF / LF 都可。 */
function parseSSE(text) {
  return text.split(FRAME_SEP).map(parseFrame).filter(Boolean);
}

/**
 * model-viewer 默认走**本地 vendor 副本**（frontend/vendor/），内网与离线环境都能用；
 * 本地副本缺失时自动回退 CDN。
 * 用 import.meta.url 解析，保证与宿主页面放在哪一层无关。
 *
 * 许可证说明：npm 元数据标 Apache-2.0，但 dist 文件头的 SPDX 是 BSD-3-Clause。
 * 两者都是宽松许可，不影响使用，但引用时以文件头为准更稳妥。
 */
const LOCAL_MODEL_VIEWER_URL = new URL(
  '../vendor/model-viewer-4.4.0.min.js', import.meta.url).href;
const CDN_MODEL_VIEWER_URL =
  'https://cdn.jsdelivr.net/npm/@google/model-viewer@4.4.0/dist/model-viewer.min.js';

let modelViewerLoader = null;

/**
 * 按需加载 model-viewer。逐个候选 URL 尝试，全失败则 resolve(false)（不抛错）。
 * @param {string=} overrideUrl 宿主显式指定的地址；给了就只用它
 */
function loadModelViewer(overrideUrl) {
  if (modelViewerLoader) return modelViewerLoader;
  const candidates = overrideUrl
    ? [overrideUrl]
    : [LOCAL_MODEL_VIEWER_URL, CDN_MODEL_VIEWER_URL];

  modelViewerLoader = new Promise((resolve) => {
    if (window.customElements && customElements.get('model-viewer')) return resolve(true);
    let i = 0;
    const tryNext = () => {
      if (i >= candidates.length) {
        console.warn('[ai-cs-bot] model-viewer 全部加载失败，3D 层降级为纯文字客服：', candidates);
        return resolve(false);
      }
      const url = candidates[i++];
      const s = document.createElement('script');
      s.type = 'module';
      s.src = url;
      s.onload = () => resolve(true);
      s.onerror = () => {
        console.warn('[ai-cs-bot] model-viewer 加载失败，尝试下一个：', url);
        s.remove();
        tryNext();
      };
      document.head.appendChild(s);
    };
    tryNext();
  });
  return modelViewerLoader;
}

const ROBOT_STYLE = `
  :host { display: block; }
  :host([hidden]) { display: none; }
  .stage { position: relative; width: 100%; height: 100%; min-height: 120px;
           display: flex; align-items: center; justify-content: center; }
  model-viewer { width: 100%; height: 100%; background: transparent; --poster-color: transparent;
                 transform-origin: 50% 88%; }
  .placeholder { font: 13px/1.6 system-ui, sans-serif; color: #98a2b3; text-align: center;
                 padding: 12px; }
  .fallback { width: 72px; height: 72px; border-radius: 50%;
              background: radial-gradient(circle at 35% 30%, #7db9ff, #2b6fd6);
              box-shadow: 0 6px 20px rgba(43,111,214,.35); }
  .fallback.talk { animation: pulse .9s ease-in-out infinite; }
  @keyframes pulse { 0%,100% { transform: scale(1); } 50% { transform: scale(1.08); } }

  /* 加载进度：模型可能很大（当前 83MB），不能留一块空白让人以为坏了 */
  .loading { position: absolute; inset: 0; display: flex; flex-direction: column;
             align-items: center; justify-content: center; gap: 10px;
             font: 12px/1.5 system-ui, sans-serif; color: #98a2b3;
             pointer-events: none; }
  .loading .bar { width: 60%; max-width: 220px; height: 4px; border-radius: 2px;
                  background: rgba(127,127,127,.25); overflow: hidden; }
  .loading .bar > i { display: block; height: 100%; width: 0;
                      background: #2b6fd6; transition: width .2s ease-out; }
  .loading[hidden] { display: none; }

  /* 命名动画缺失时的可见反馈 —— 模型是静态的，也得分得出「在说话 / 在思考 / 出错了」。
     有真动画时不会叠加这些（见 _playNamedOrFallback）。 */
  @keyframes bob   { 0%,100% { transform: translateY(0) scale(1); }
                     50%     { transform: translateY(-3%) scale(1.012); } }
  @keyframes think { 0%,100% { filter: saturate(.65) brightness(.96); transform: scale(1); }
                     50%     { filter: saturate(1.05) brightness(1.04); transform: scale(.988); } }
  @keyframes shake { 0%,100% { transform: translateX(0); }
                     20%     { transform: translateX(-2.5%); }
                     40%     { transform: translateX(2.5%); }
                     60%     { transform: translateX(-1.5%); }
                     80%     { transform: translateX(1%); } }
  :host([data-cue="talk"]) model-viewer     { animation: bob 1.1s ease-in-out infinite; }
  :host([data-cue="thinking"]) model-viewer { animation: think 1.6s ease-in-out infinite; }
  :host([data-cue="sorry"]) model-viewer    { animation: shake .7s ease-in-out 2; }
  :host([data-cue="sorry"]) .fallback       { animation: shake .7s ease-in-out 2; }
  @media (prefers-reduced-motion: reduce) {
    :host([data-cue]) model-viewer, :host([data-cue]) .fallback,
    .fallback.talk { animation: none; }
  }
`;

/**
 * <ai-cs-robot src="robot.glb" idle="Idle" talk="Talk"
 *               think="Thinking" sorry="Apologize" state="idle">
 *
 * state 取值：idle | talk | thinking | sorry —— 由外部（或 ai-cs-bot）驱动。
 * 每个状态对应一个**命名动画**；模型里没有该名字时自动改用 CSS 反馈，
 * 并在控制台说明缺哪个名字（每个名字只提示一次），不静默什么都不做。
 */
class AiCsRobot extends HTMLElement {
  static get observedAttributes() {
    return ['src', 'idle', 'talk', 'think', 'sorry', 'state', 'model-viewer-url',
            'load-timeout'];
  }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = `<style>${ROBOT_STYLE}</style>
      <div class="stage" part="stage"></div>`;
    this._stage = this.shadowRoot.querySelector('.stage');
    this._building = false;
    this._applied = null;          // 已应用的状态：只在**变化**时动它
    this._warnedMissing = new Set();
    this._lastProgress = 0;
    this._progressSeenAt = 0;
    this._renderStartedAt = 0;
    this._loadedAt = null;
    this._ready = false;
  }

  connectedCallback() { this._render(); }
  disconnectedCallback() { /* 不销毁单例 loader */ }

  attributeChangedCallback(name) {
    if (!this.isConnected) return;
    if (name === 'state') { this._applyState(); return; }
    this._applied = null;
    this._render();
  }

  /** 供外部驱动：robot.setState('talk') */
  setState(state) { this.setAttribute('state', state); }

  get state() { return this.getAttribute('state') || 'idle'; }
  get animations() {
    const mv = this.shadowRoot.querySelector('model-viewer');
    return (mv && mv.availableAnimations) || [];
  }
  get loaded() {
    const mv = this.shadowRoot.querySelector('model-viewer');
    return !!(mv && mv.loaded);
  }
  /** 加载耗时（毫秒）；未加载完返回 null —— 用来看「模型多大代价」。 */
  get loadMs() { return this._loadedAt; }

  /**
   * 3D 层是否已定型（模型可交互 / 已降级为占位 / 本来就没给模型）。
   *
   * ⚠ 它与 `model-viewer.loaded` 不是同一个时刻：`loaded` 变 true 时，
   * 本组件还没把 `data-animations` 标好、进度层也还没收掉。
   * 宿主与测试要等「表现已稳定」，就等 `ready`（或 `robot-ready` 事件）。
   */
  get ready() { return this._ready === true; }

  _markReady(detail) {
    if (this._ready) return;
    this._ready = true;
    this.dispatchEvent(new CustomEvent('robot-ready', { detail, bubbles: true, composed: true }));
  }

  /** 各状态对应的命名动画名（宿主可用属性覆盖）。 */
  _animNameFor(state) {
    const names = {
      idle: this.getAttribute('idle') || 'Idle',
      talk: this.getAttribute('talk') || 'Talk',
      thinking: this.getAttribute('think') || 'Thinking',
      sorry: this.getAttribute('sorry') || 'Apologize',
    };
    return names[state] || null;
  }

  /**
   * 应用当前 state。
   * ⚠ 只在状态**变化**时执行：每收到一个 token 都重设 animation-name
   *   会让 model-viewer 反复重头播同一段动画（表现为「说话动画一直卡在第一帧」）。
   */
  _applyState() {
    const state = this.state;
    if (state === this._applied) return;
    this._applied = state;
    this._playNamedOrFallback(this._animNameFor(state), state);
  }

  /** 命名动画优先；没有就退回 CSS 反馈，保证状态总是可见的。 */
  _playNamedOrFallback(name, state) {
    const mv = this.shadowRoot.querySelector('model-viewer');
    const box = this.shadowRoot.querySelector('.fallback');
    const avail = (mv && mv.availableAnimations) || [];
    const has = !!name && avail.includes(name);

    if (mv && has) {
      mv.setAttribute('animation-name', name);
      try { mv.play(); } catch (_) { /* 交互动画需用户手势，忽略 */ }
      this._setCue(null);
    } else {
      // 没有真动画 → 用 CSS 把状态表达出来；并如实说明缺哪个命名动画。
      // idle 不打 cue（静止就是没有额外动作，避免「数据属性看着像在动」）
      this._setCue(state === 'idle' ? null : state);
      if (mv && mv.loaded && !this._warnedMissing.has(name)) {
        this._warnedMissing.add(name);
        console.warn(
          `[ai-cs-bot] 模型里没有命名动画 ${JSON.stringify(name)}（现有：` +
          `${avail.length ? avail.join(', ') : '无'}），状态「${state}」改用 CSS 反馈。` +
          '模型导出时带上该命名动画，本组件会自动切换，无需改代码。');
        this.setAttribute('data-missing-animation', String(name));
      }
    }
    if (box) box.classList.toggle('talk', state === 'talk');
  }

  _setCue(state) {
    if (state) this.setAttribute('data-cue', state);
    else this.removeAttribute('data-cue');
  }

  _reportAnimations(mv) {
    const avail = (mv && mv.availableAnimations) || [];
    this.setAttribute('data-animations', avail.join(','));
    if (!avail.length) {
      console.warn('[ai-cs-bot] 模型不含任何命名动画：待机/说话/思考/出错将用 CSS 反馈。' +
                   '按《v3》§4.5，模型需要至少 Idle 与 Talk 两段命名动画。');
    }
  }

  async _render() {
    const src = this.getAttribute('src');

    if (!src) {
      // 没给模型：画一个占位，不影响任何东西
      this._stage.innerHTML = `<div class="placeholder">未提供 3D 模型<br>
        <span style="opacity:.7">设置 model-src 即可启用机器人形象</span></div>`;
      this._applyState();
      this._markReady({ loaded: false, animations: [], mode: 'no-src' });
      return;
    }

    if (!this.shadowRoot.querySelector('model-viewer')) {
      if (this._building) return;          // 避免并发重复建
      this._building = true;
      let ok = false;
      try {
        ok = await loadModelViewer(this.getAttribute('model-viewer-url'));
      } catch (err) {
        // 3D 层的任何异常都必须在这里被吃掉：绝不允许静默失败，也绝不允许影响对话
        console.warn('[ai-cs-bot] 3D 层初始化异常，降级为纯文字客服：', err);
        ok = false;
      } finally {
        this._building = false;
      }
      if (!this.isConnected) return;
      this._stage.innerHTML = '';
      if (!ok) {
        // 关键降级：3D 挂了也不让对话挂
        const f = document.createElement('div');
        f.className = 'fallback';
        this._stage.appendChild(f);
        this._applyState();
        this._markReady({ loaded: false, animations: [], mode: 'no-model-viewer' });
        return;
      }

      const mv = document.createElement('model-viewer');
      mv.setAttribute('src', src);
      mv.setAttribute('camera-controls', '');
      mv.setAttribute('interaction-prompt', 'none');
      mv.setAttribute('exposure', '1');
      mv.setAttribute('disable-zoom', '');
      mv.setAttribute('loading', 'eager');       // 形象在首屏，别懒加载

      const loading = document.createElement('div');
      loading.className = 'loading';
      loading.innerHTML = '<div class="bar"><i></i></div><div class="pct">加载模型 0%</div>';
      const bar = loading.querySelector('i');
      const pct = loading.querySelector('.pct');

      const degradeToFallback = (why) => {
        // 3D 挂了也不能留一块空白，更不能影响对话
        console.warn('[ai-cs-bot] 3D 模型不可用，退回占位：', why);
        this._stage.innerHTML = '';
        const f = document.createElement('div');
        f.className = 'fallback';
        this._stage.appendChild(f);
        this._applied = null;
        this._applyState();
        this._markReady({ loaded: false, animations: [], mode: 'model-failed', why: String(why) });
      };

      mv.addEventListener('error', () => degradeToFallback(mv.getAttribute('src')));

      mv.addEventListener('progress', (e) => {
        const p = Math.round(((e.detail && e.detail.totalProgress) || 0) * 100);
        this._lastProgress = p;
        this._progressSeenAt = Date.now();
        bar.style.width = `${p}%`;
        pct.textContent = `加载模型 ${p}%`;
      });

      mv.addEventListener('load', () => {
        this._loadedAt = Date.now() - this._renderStartedAt;
        loading.hidden = true;
        this._reportAnimations(mv);
        this._applied = null;                    // load 之前收到的状态现在才真正生效
        this._applyState();
        this._markReady({ loaded: true, animations: (mv.availableAnimations || []).slice(),
                          loadMs: this._loadedAt, mode: 'model' });
      });

      // model-viewer 对 404 不总触发 error 事件，再兜一层超时检查。
      // ⚠ 大模型可能要几十秒：只在「一点进展都没有」时才判失败，
      //   否则会把「还在下」误判成「坏了」（83MB 的模型必然撞上这个过程）。
      const budget = Number(this.getAttribute('load-timeout') || 30000);
      const watch = setInterval(() => {
        if (!this._stage.contains(mv) || mv.loaded) { clearInterval(watch); return; }
        const stalledFor = Date.now() - (this._progressSeenAt || this._renderStartedAt);
        if (stalledFor >= budget) {
          clearInterval(watch);
          degradeToFallback(
            `${budget}ms 内没有任何加载进展（已下到 ${this._lastProgress}%）：${src}`);
        }
      }, 1000);

      this._renderStartedAt = Date.now();
      await customElements.whenDefined('model-viewer');
      this._stage.appendChild(mv);
      this._stage.appendChild(loading);
    }
    this._applyState();
  }
}

const BOT_STYLE = `
  :host { display: block; font-family: system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
          --accent: #2b6fd6; --bg: #ffffff; --fg: #1f2937; --muted: #6b7280; --line: #e5e7eb; }
  :host([theme="dark"]) { --bg: #14161a; --fg: #e8eaed; --muted: #9aa4b2; --line: #2a2f36; }
  .panel { background: var(--bg); color: var(--fg); border: 1px solid var(--line);
           border-radius: 14px; overflow: hidden; display: flex; flex-direction: column;
           height: 560px; max-height: 80vh; box-shadow: 0 10px 30px rgba(0,0,0,.12); }
  header { display: flex; align-items: center; gap: 10px; padding: 10px 14px;
           border-bottom: 1px solid var(--line); }
  header .title { font-weight: 600; font-size: 14px; flex: 1; }
  header .dot { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; }
  .body { flex: 1; display: flex; min-height: 0; }
  .avatar { width: 38%; min-width: 130px; border-right: 1px solid var(--line);
            background: linear-gradient(180deg, rgba(43,111,214,.06), transparent); }
  ai-cs-robot { width: 100%; height: 100%; }
  .chat { flex: 1; display: flex; flex-direction: column; min-width: 0; }
  .msgs { flex: 1; overflow-y: auto; overflow-x: hidden; padding: 12px;
          display: flex; flex-direction: column; gap: 10px; }
  .msg { max-width: 86%; padding: 8px 12px; border-radius: 12px; font-size: 14px;
         line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
  .msg.user { align-self: flex-end; background: var(--accent); color: #fff;
              border-bottom-right-radius: 4px; }
  .msg.bot { align-self: flex-start; background: rgba(127,127,127,.12);
             border-bottom-left-radius: 4px; }
  .msg.refusal { align-self: flex-start; background: rgba(245,158,11,.14);
                 border: 1px dashed rgba(245,158,11,.6); color: #92400e; }
  :host([theme="dark"]) .msg.refusal { color: #fbbf24; }
  .msg.handoff { align-self: center; background: rgba(34,197,94,.14);
                 border: 1px solid rgba(34,197,94,.5); font-size: 13px; text-align: center;
                 width: 100%; max-width: 100%; }
  .msg.error { align-self: flex-start; background: rgba(239,68,68,.14);
               border: 1px solid rgba(239,68,68,.5); color: #991b1b; }
  :host([theme="dark"]) .msg.error { color: #fca5a5; }
  .meta { font-size: 11px; color: var(--muted); margin-top: 6px; }
  .meta details summary { cursor: pointer; }
  .cursor::after { content: "▍"; opacity: .5; animation: blink 1s steps(2) infinite; }
  @keyframes blink { 50% { opacity: 0; } }
  form { display: flex; gap: 8px; padding: 10px; border-top: 1px solid var(--line); }
  input { flex: 1; padding: 9px 12px; border: 1px solid var(--line); border-radius: 10px;
          background: transparent; color: inherit; font-size: 14px; outline: none; }
  input:focus { border-color: var(--accent); }
  button { padding: 9px 16px; border: 0; border-radius: 10px; background: var(--accent);
           color: #fff; font-size: 14px; cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
`;

/**
 * <ai-cs-bot endpoint="/api/chat" model-src="../dist/robot.glb"
 *            idle-animation="Idle" talk-animation="Talk"
 *            think-animation="Thinking" sorry-animation="Apologize" title="智能客服">
 */
class AiCsBot extends HTMLElement {
  static get observedAttributes() {
    return ['endpoint', 'model-src', 'idle-animation', 'talk-animation',
            'think-animation', 'sorry-animation', 'title', 'theme',
            'placeholder', 'welcome', 'talk-hold-ms'];
  }

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._threadId = null;
    this._busy = false;
    this.shadowRoot.innerHTML = `<style>${BOT_STYLE}</style>
      <div class="panel">
        <header><span class="dot"></span><span class="title"></span></header>
        <div class="body">
          <div class="avatar"><ai-cs-robot></ai-cs-robot></div>
          <div class="chat">
            <div class="msgs" role="log" aria-live="polite"></div>
            <form><input type="text" autocomplete="off"><button type="submit">发送</button></form>
          </div>
        </div>
      </div>`;
    this._msgs = this.shadowRoot.querySelector('.msgs');
    this._input = this.shadowRoot.querySelector('input');
    this._form = this.shadowRoot.querySelector('form');
    this._title = this.shadowRoot.querySelector('.title');
    this._robot = this.shadowRoot.querySelector('ai-cs-robot');
  }

  connectedCallback() {
    this._sync();
    this._form.addEventListener('submit', (e) => {
      e.preventDefault();
      this.send(this._input.value);
    });
    const w = this.getAttribute('welcome');
    if (w) this._bubble('bot', w);
  }

  attributeChangedCallback() { if (this.isConnected) this._sync(); }

  _sync() {
    this._title.textContent = this.getAttribute('title') || '智能客服';
    this._input.placeholder = this.getAttribute('placeholder') || '请输入您的问题…';
    const src = this.getAttribute('model-src');
    if (src) {
      this._robot.setAttribute('src', src);
      // 四个状态各自的命名动画名；模型里缺哪个就自动退回 CSS 反馈
      this._robot.setAttribute('idle', this.getAttribute('idle-animation') || 'Idle');
      this._robot.setAttribute('talk', this.getAttribute('talk-animation') || 'Talk');
      this._robot.setAttribute('think', this.getAttribute('think-animation') || 'Thinking');
      this._robot.setAttribute('sorry', this.getAttribute('sorry-animation') || 'Apologize');
      const u = this.getAttribute('model-viewer-url');
      if (u) this._robot.setAttribute('model-viewer-url', u);
      const t = this.getAttribute('load-timeout');
      if (t) this._robot.setAttribute('load-timeout', t);
      this.shadowRoot.querySelector('.avatar').style.display = '';
    } else {
      this.shadowRoot.querySelector('.avatar').style.display = 'none';
    }
  }

  _bubble(kind, text) {
    const el = document.createElement('div');
    el.className = `msg ${kind}`;
    el.textContent = text;
    this._msgs.appendChild(el);
    this._msgs.scrollTop = this._msgs.scrollHeight;
    return el;
  }

  /** 发送一轮对话。返回事件数组（便于测试/调试）。 */
  async send(text) {
    text = (text || '').trim();
    if (!text || this._busy) return [];
    this._busy = true;
    this._form.querySelector('button').disabled = true;
    this._input.value = '';
    this._bubble('user', text);

    const endpoint = this.getAttribute('endpoint');
    if (!endpoint) {
      this._bubble('error', '组件未配置 endpoint');
      this._busy = false;
      this._form.querySelector('button').disabled = false;
      return [];
    }

    const botEl = this._bubble('bot', '');
    const cursor = () => botEl.classList.add('cursor');
    cursor();
    const seen = [];
    let handedOff = false;
    let failed = false;

    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, thread_id: this._threadId }),
      });
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);

      const reader = res.body.getReader();
      const dec = new TextDecoder('utf-8');
      let buf = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let m;
        while ((m = buf.match(FRAME_SEP))) {          // 同时认 CRLF 与 LF，且能处理跨 chunk 的帧头
          const raw = buf.slice(0, m.index);
          buf = buf.slice(m.index + m[0].length);
          const ev = parseFrame(raw);
          if (!ev) continue;
          seen.push(ev);
          this._apply(ev, botEl);
          if (ev.event === 'handoff') handedOff = true;
        }
      }
      botEl.classList.remove('cursor');
      if (!botEl.textContent) botEl.remove();
    } catch (err) {
      failed = true;
      botEl.classList.remove('cursor');
      if (!botEl.textContent) botEl.remove();
      this._bubble('error', `连接失败：${err.message}`);
      // 连不上也是「出错」，得看得见 —— 之前这条路径直接掉进 finally 被 idle 抹掉了
      this._robot.setState('sorry');
    } finally {
      this._busy = false;
      this._form.querySelector('button').disabled = false;
      if (!failed) this._settleToIdle();
    }
    return seen;
  }

  /**
   * 回到 idle，但**先让「说话」停留一小会儿**。
   *
   * 为什么需要：占位/小模型下整轮回答可能 5ms 就流完了，`finally` 立刻切 idle
   * 会把「说话」状态压成看不见（真接了带 Talk 动画的模型更糟：动画刚起就被切掉）。
   * 这里按「最后一个 token 之后至少停留 talk-hold-ms」收尾，新 token 会取消这个定时。
   */
  _settleToIdle() {
    const hold = Number(this.getAttribute('talk-hold-ms') || 700);
    const since = this._lastTokenAt ? Date.now() - this._lastTokenAt : hold;
    clearTimeout(this._idleTimer);
    this._idleTimer = setTimeout(() => this._robot.setState('idle'), Math.max(0, hold - since));
  }

  _apply(ev, botEl) {
    const d = ev.data || {};
    if (d.thread_id) this._threadId = d.thread_id;   // 任意一帧都能拿到，无需 ack 帧
    switch (ev.event) {
      case 'token':
        botEl.textContent += d.text || '';
        this._lastTokenAt = Date.now();
        clearTimeout(this._idleTimer);            // 还在吐字：取消待切 idle 的定时器
        this._robot.setState('talk');
        break;
      case 'tool_call':
        botEl.textContent += `\n（正在调用 ${d.name || '工具'}…）`;
        this._robot.setState('thinking');
        break;
      case 'refusal': {
        botEl.classList.remove('cursor');
        botEl.className = 'msg refusal';
        botEl.textContent = `暂时无法回答：${d.detail || d.reason || '资料不足'}`;
        this._robot.setState('sorry');
        break;
      }
      case 'handoff': {
        botEl.classList.remove('cursor');
        if (!botEl.textContent) botEl.remove();
        this._bubble('handoff', `已为您转接人工客服（${d.reason || '转人工'}）`);
        this._robot.setState('idle');
        break;
      }
      case 'error':
        botEl.classList.remove('cursor');
        if (!botEl.textContent) botEl.remove();
        this._bubble('error', `服务异常：${d.message || '未知错误'}`);
        this._robot.setState('sorry');
        break;
      case 'done':
        botEl.classList.remove('cursor');
        if (Array.isArray(d.citations) && d.citations.length) {
          const meta = document.createElement('div');
          meta.className = 'meta';
          const items = d.citations
            .map((c) => `<li>${c.source || ''} · ${c.doc_id || ''}（score ${Number(c.score).toFixed(3)}）</li>`)
            .join('');
          meta.innerHTML = `<details><summary>依据 ${d.citations.length} 条</summary><ul>${items}</ul></details>`;
          botEl.appendChild(meta);
        }
        break;
      default:
        break;
    }
    this._msgs.scrollTop = this._msgs.scrollHeight;
  }
}

// 暴露给测试：SSE 解析是纯函数，可以独立断言（见 demo/test-parser.html）
AiCsBot.parseSSE = parseSSE;
AiCsBot.parseFrame = parseFrame;
AiCsBot.FRAME_SEP = FRAME_SEP;

customElements.define('ai-cs-robot', AiCsRobot);
customElements.define('ai-cs-bot', AiCsBot);

export { AiCsBot, AiCsRobot };
