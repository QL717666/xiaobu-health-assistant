/* 「小步」形象：纯 SVG 手绘，带情绪状态机。
 *
 * 设计来源（原创，未使用任何官方美术资源）：
 *   参考《鸣潮》阿布的整体气质——白色绒毛、长耳、异色瞳、呆毛、圆身、
 *   悬浮在主人身边、性格贪吃又黏人。造型、配色、比例全部重新绘制，
 *   只保留"圆形小精灵"这一类常见设计语言。
 *
 * 状态：idle / thinking / happy / alert / sleepy
 */
(function () {
  const SVG = `
<svg class="comp-svg mood-idle" viewBox="0 0 120 120" aria-hidden="true">
  <defs>
    <linearGradient id="furG" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#ffffff"/>
      <stop offset="1" stop-color="#e8eef2"/>
    </linearGradient>
  </defs>

  <ellipse class="shadow" cx="60" cy="108" rx="23" ry="4.2"/>

  <g class="comp-body">
    <!-- 长耳（先画，压在身体后面） -->
    <g transform="rotate(-10 40 60)">
      <ellipse class="ear" cx="40" cy="47" rx="8.4" ry="19.5"/>
      <ellipse class="ear-in" cx="40" cy="50" rx="3.8" ry="12"/>
    </g>
    <g transform="rotate(10 80 60)">
      <ellipse class="ear" cx="80" cy="47" rx="8.4" ry="19.5"/>
      <ellipse class="ear-in" cx="80" cy="50" rx="3.8" ry="12"/>
    </g>

    <!-- 脚（在身体下方露出一点） -->
    <ellipse class="foot" cx="48.5" cy="100" rx="7" ry="4"/>
    <ellipse class="foot" cx="71.5" cy="100" rx="7" ry="4"/>

    <!-- 身体 -->
    <ellipse class="body" cx="60" cy="74" rx="29" ry="27"/>

    <!-- 呆毛：画在身体之后，根部才连得上 -->
    <path class="ahoge" d="M61 54 C61 47 55.5 45.5 56.5 39.5 C57.5 34.5 61 33.5 62 28"/>
    <circle class="ahoge-tip" cx="62" cy="27.5" r="2"/>

    <!-- 眼睛：异色瞳，左青右琥珀 -->
    <g class="eye-unit eye-unit-l">
      <ellipse class="eye eye-l" cx="48.5" cy="72.5" rx="6" ry="7"/>
      <circle class="glint" cx="50.4" cy="69.6" r="2"/>
    </g>
    <g class="eye-unit eye-unit-r">
      <ellipse class="eye eye-r" cx="71.5" cy="72.5" rx="6" ry="7"/>
      <circle class="glint" cx="73.4" cy="69.6" r="2"/>
    </g>

    <!-- 开心时的月牙眼 -->
    <path class="happy-eye happy-eye-l" d="M42.5 74 q6 -7.5 12 0"/>
    <path class="happy-eye happy-eye-r" d="M65.5 74 q6 -7.5 12 0"/>

    <ellipse class="blush" cx="39.5" cy="81.5" rx="5.2" ry="3.1"/>
    <ellipse class="blush" cx="80.5" cy="81.5" rx="5.2" ry="3.1"/>

    <path class="mouth" d="M56.8 84 q3.2 3.4 6.6 0"/>
  </g>

  <!-- 预警角标 -->
  <g class="alert-badge">
    <circle cx="99" cy="21" r="9.5"/>
    <text class="alert-mark" x="99" y="26" text-anchor="middle">!</text>
  </g>
</svg>`;

  const PET_LINES = [
    "摸头要加饭的哦。",
    "别熬夜，我盯得到你的作息。",
    "今天喝水了吗？",
    "记得吃饭，别只喝奶茶。",
    "你昨天说的事，我还记着呢。",
    "有我在，降温也冻不到你。",
  ];

  const MOOD_TIPS = {
    thinking: "让我查一下…",
    happy: "搞定！",
    sleepy: "这么晚了…早点睡吧",
    alert: "注意天气变化！",
  };

  function pick(arr) {
    return arr[Math.floor(Math.random() * arr.length)];
  }

  /**
   * @param {HTMLElement} host   容器（内部会插入 svg）
   * @param {HTMLElement} bubble 气泡元素
   */
  function createCompanion(host, bubble) {
    if (!host) return null;
    host.insertAdjacentHTML("afterbegin", SVG);
    const svg = host.querySelector(".comp-svg");
    let timer = null;
    let current = "idle";

    function set(mood) {
      if (!svg) return;
      current = mood;
      svg.setAttribute("class", `comp-svg mood-${mood}`);
    }

    function say(text, ms = 5000) {
      if (!bubble) return;
      bubble.textContent = text;
      bubble.classList.add("show");
      clearTimeout(timer);
      if (ms) timer = setTimeout(() => bubble.classList.remove("show"), ms);
    }

    function idleLater(ms) {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (current !== "alert") set("idle");
      }, ms);
    }

    // 摸头互动
    host.addEventListener("click", () => {
      set("happy");
      say(pick(PET_LINES), 3200);
      idleLater(1600);
    });

    // 深夜自动犯困
    const h = new Date().getHours();
    if (h >= 23 || h < 7) {
      set("sleepy");
      say(MOOD_TIPS.sleepy, 4000);
    }

    return { set, say, idleLater, get mood() { return current; } };
  }

  window.createCompanion = createCompanion;
})();
