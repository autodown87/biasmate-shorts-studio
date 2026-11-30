const state = {
  lang: "ko",
  mode: "local",
  preset: "standard",
  presets: [],
  jobs: [],
  selectedJobId: null,
  pollTimer: null,
  refreshingAnalytics: false,
};

const $ = (id) => document.getElementById(id);

const DEFAULTS_BY_LANG = {
  ko: {
    topic: "요즘 K-POP 덕질할 때 다들 바이어스메이트 쓰는 이유",
    placeholder: "예: 이번 주 K-POP 1위 직캠 모음 / 에스파 컴백 무대 반응",
    hook_top: "아직도 몰랐어?!",
    hook_sub: "K-POP 팬들 요즘 다 여기서 본대",
    cta_sub: "최애 소식 · 레전드 직캠 한곳에",
    card_badge: "K-POP HOT ISSUE",
    card_headline: "최애 직캠·소식 한곳에 모아보기",
    card_points: [
      "1. 최애별 레전드 직캠 실시간 모음",
      "2. 컴백 일정·팬덤 반응 한눈에 정리",
      "3. BIASMATE.COM에서 무료로 바로 이용",
    ],
    dialogue_lines: [
      { speaker: "fan_female", expression: "surprised", text: "야, 아직도 최애 직캠 하나하나 따로 찾아봐?" },
      { speaker: "fan_male", expression: "smile", text: "어? 그럼 요즘 다 어디서 보는데?" },
      { speaker: "fan_female", expression: "smile", text: "바이어스메이트라는 곳이 있더라! 최애 소식이랑 레전드 무대가 다 모여 있어." },
      { speaker: "fan_male", expression: "surprised", text: "헐 대박! 여러분의 최애는 누구인가요? 댓글로 알려줘!" },
    ],
  },
  en: {
    topic: "Why global K-POP fans use BIASMATE for fancams and bias news",
    placeholder: "e.g. This week's #1 K-POP fancam highlights / aespa comeback reaction",
    hook_top: "WAIT, YOU DIDN'T KNOW?!",
    hook_sub: "Where K-POP fans find every fancam",
    cta_sub: "Bias news & iconic fancams in one place",
    card_badge: "K-POP HOT ISSUE",
    card_headline: "Every Bias Fancam & Update in One Place",
    card_points: [
      "1. Iconic bias fancams curated in real time",
      "2. Comeback schedules & global fan buzz organized",
      "3. Free to explore anytime on BIASMATE.COM",
    ],
    dialogue_lines: [
      { speaker: "fan_female", expression: "surprised", text: "Wait, you're still searching every bias fancam one by one?" },
      { speaker: "fan_male", expression: "smile", text: "Huh? Where does everyone watch them now?" },
      { speaker: "fan_female", expression: "smile", text: "There's a site called BIASMATE! Bias updates and iconic stages are all in one place." },
      { speaker: "fan_male", expression: "surprised", text: "No way! Who's your ultimate bias? Drop them in the comments!" },
    ],
  },
};

function defaultDialogueLines(lang = state.lang) {
  return (DEFAULTS_BY_LANG[lang] || DEFAULTS_BY_LANG.ko).dialogue_lines.map((x) => ({ ...x }));
}

function defaultOmniPrompt(topic, lang = state.lang) {
  const baseRule =
    "CRITICAL VISUAL RULE: Absolutely NO on-screen text, NO subtitles, NO logos, NO letters, " +
    "NO UI overlays, and NO watermarks anywhere in the video. Use the three uploaded images as " +
    "character identity references rather than literal starting frames, replacing the green background " +
    "with rich cinematic 3D environments in consistent semi-3D animation style.\n\n";

  if (lang === "en") {
    return (
      baseRule +
      `Topic: ${topic}\n` +
      "[0-4s] Cozy neon K-POP fan room: the female fan from the first reference image leans playfully toward " +
      "the male fan from the second reference image scrolling his phone, teasing him in natural American English: " +
      "'Wait, you're still hunting for fancams one by one?'\n" +
      "[4-10s] Dynamic cut to the female idol from the third reference image shining on stage under purple spotlights, " +
      "then back to the female fan smiling cheerfully with her lightstick: 'Check out BIASMATE! Everything about your bias is right there!'\n" +
      "[10-15s] Celebratory two-shot in the lower-middle frame (clean dark bokeh headroom above) as both cheer: " +
      "'Who is your bias? Tell us in the comments!'\n" +
      "Audio: Upbeat K-POP synth-pop groove and fast-paced, energetic Shorts tempo with crisp snappy English dialogue."
    );
  }

  return (
    baseRule +
    `Topic: ${topic}\n` +
    "[0-4s] Cozy neon K-POP fan room: the female fan from the first reference image leans playfully toward " +
    "the male fan from the second reference image scrolling his phone, teasing him in natural Korean: " +
    "'야, 아직도 최애 소식 따로 찾아봐?'\n" +
    "[4-10s] Dynamic cut to the female idol from the third reference image shining on stage under purple spotlights, " +
    "then back to the female fan smiling cheerfully with her lightstick: '바이어스메이트라는 곳이 있더라! 한곳에 다 모여 있어!'\n" +
    "[10-15s] Celebratory two-shot in the lower-middle frame (clean dark bokeh headroom above) as both cheer: " +
    "'너의 최애는 누구야? 댓글로 알려줘!'\n" +
    "Audio: Upbeat K-POP synth-pop groove and fast-paced, energetic Shorts tempo with crisp snappy Korean dialogue."
  );
}

function setLang(lang) {
  const prevLang = state.lang;
  state.lang = lang === "en" ? "en" : "ko";
  document.querySelectorAll(".lang-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.lang === state.lang);
  });

  const cur = DEFAULTS_BY_LANG[state.lang];
  const prev = DEFAULTS_BY_LANG[prevLang] || DEFAULTS_BY_LANG.ko;
  const topicInput = $("topic-input");
  topicInput.placeholder = cur.placeholder;
  if (!topicInput.value.trim() || topicInput.value.trim() === prev.topic) {
    topicInput.value = cur.topic;
  }

  $("topic-chips").innerHTML = "";
  $("hook-top").value = cur.hook_top;
  $("hook-sub").value = cur.hook_sub;
  $("cta-sub").value = cur.cta_sub;
  $("card-badge").value = cur.card_badge;
  $("card-headline").value = cur.card_headline;
  $("card-p1").value = cur.card_points[0];
  $("card-p2").value = cur.card_points[1];
  $("card-p3").value = cur.card_points[2];
  renderDialogueList(defaultDialogueLines(state.lang));
  $("omni-prompt").value = defaultOmniPrompt(topicInput.value.trim() || cur.topic, state.lang);
}

function renderDialogueList(lines) {
  const box = $("dialogue-list");
  box.innerHTML = "";
  const isEn = state.lang === "en";
  lines.forEach((ln) => {
    const row = document.createElement("div");
    row.className = "dlg-row";
    row.innerHTML = `
      <select class="dlg-speaker">
        <option value="fan_female" ${ln.speaker === "fan_female" ? "selected" : ""}>${isEn ? "SEOYEON (F)" : "서연 (팬 여)"}</option>
        <option value="fan_male" ${ln.speaker === "fan_male" ? "selected" : ""}>${isEn ? "MINJUN (M)" : "민준 (팬 남)"}</option>
      </select>
      <select class="dlg-expr">
        <option value="smile" ${ln.expression === "smile" ? "selected" : ""}>${isEn ? "Smile" : "웃음"}</option>
        <option value="surprised" ${ln.expression === "surprised" ? "selected" : ""}>${isEn ? "Surprised" : "놀람"}</option>
      </select>
      <input class="dlg-text" type="text" value="${escapeHtml(ln.text || "")}" />
      <button class="btn btn-xs" type="button" title="삭제">✕</button>
    `;
    row.querySelector("button").onclick = () => {
      row.remove();
    };
    box.appendChild(row);
  });
}

function collectDialogueLines() {
  const rows = [...document.querySelectorAll("#dialogue-list .dlg-row")];
  return rows
    .map((r) => ({
      speaker: r.querySelector(".dlg-speaker").value,
      expression: r.querySelector(".dlg-expr").value,
      text: r.querySelector(".dlg-text").value.trim(),
    }))
    .filter((x) => x.text.length > 0);
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function fetchStatus() {
  const res = await fetch("/api/status");
  const data = await res.json();

  const pills = [
    { label: "Gemini API", ok: data.gemini_configured },
    { label: "Make 3채널", ok: data.make_webhook_configured },
    { label: "Meta 인사이트", ok: data.meta_insights_configured },
    { label: "Buffer 3채널", ok: data.buffer_configured },
    { label: "RTX 3090 립싱크", ok: data.sadtalker_ready },
    { label: "Omni 모션 루프", ok: data.motion_clips_ready },
    { label: "ComfyUI Wan2.2", ok: data.comfyui_ready },
  ];
  $("status-pills").innerHTML = pills
    .map((p) => `<span class="pill ${p.ok ? "ok" : "warn"}">${p.ok ? "●" : "○"} ${p.label}</span>`)
    .join("");

  const fSel = $("fancam-select");
  if (data.fancams && data.fancams.length) {
    fSel.innerHTML = data.fancams
      .map((f) => `<option value="${escapeHtml(f.name)}">${escapeHtml(f.name)} (${f.size_mb} MB)</option>`)
      .join("");
  } else {
    fSel.innerHTML = `<option value="">업로드된 직캠 없음 (오른쪽 버튼으로 업로드)</option>`;
  }

  const cChar = $("comfy-character");
  if (cChar && data.characters && data.characters.length) {
    const prev = cChar.value;
    cChar.innerHTML = data.characters
      .map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`)
      .join("");
    if (data.characters.includes(prev)) {
      cChar.value = prev;
    } else if (data.characters.includes("idol_female_smile.png")) {
      cChar.value = "idol_female_smile.png";
    }
  }

  const cDrv = $("comfy-driving");
  if (cDrv && data.motion_refs && data.motion_refs.length) {
    const prev = cDrv.value;
    cDrv.innerHTML = data.motion_refs
      .map((m) => `<option value="${escapeHtml(m.value)}">${escapeHtml(m.label)}</option>`)
      .join("");
    if (data.motion_refs.some((m) => m.value === prev)) {
      cDrv.value = prev;
    } else if (data.motion_refs.some((m) => m.value === "characters/motions/fan_female_talk.mp4")) {
      cDrv.value = "characters/motions/fan_female_talk.mp4";
    }
  }

  state.presets = data.presets || [];
  renderPresetCards();
}

function renderPresetCards() {
  const grid = $("preset-cards");
  grid.innerHTML = state.presets
    .map(
      (p) => `
      <button class="preset-card ${state.preset === p.id ? "active" : ""}" data-preset="${p.id}" type="button">
        <div class="ptitle">${escapeHtml(p.label)}</div>
        <div class="pprice">약 ${p.krw.toLocaleString()}원 <small>($${p.usd.toFixed(2)})</small></div>
        <div class="pnote">${escapeHtml(p.note)}</div>
      </button>
    `
    )
    .join("");

  grid.querySelectorAll(".preset-card").forEach((btn) => {
    btn.onclick = () => {
      state.preset = btn.dataset.preset;
      renderPresetCards();
    };
  });
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });
  $("local-options").classList.toggle("hidden", mode !== "local");
  if ($("comfy-options")) {
    $("comfy-options").classList.toggle("hidden", mode !== "comfy_animate");
  }
  $("omni-options").classList.toggle("hidden", mode !== "gemini_omni");
  $("local-editor-fields").classList.toggle("hidden", mode === "gemini_omni");
  if ($("news-card-fields")) {
    $("news-card-fields").classList.toggle("hidden", mode !== "local");
  }
  $("omni-editor-fields").classList.toggle("hidden", mode !== "gemini_omni");
}

async function suggestTopics() {
  const btn = $("btn-suggest");
  btn.disabled = true;
  btn.textContent = "🔍 최신 K-POP 이슈 검색 중...";
  try {
    const res = await fetch("/api/topics/suggest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ count: 5, lang: state.lang }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "추천 실패");
    const box = $("topic-chips");
    box.innerHTML = "";
    data.topics.forEach((t) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip";
      chip.innerHTML = `<small>${escapeHtml(t.category)} · ${escapeHtml(t.hook)}</small>${escapeHtml(t.topic)}`;
      chip.onclick = () => {
        $("topic-input").value = t.topic;
        $("hook-top").value = t.hook;
      };
      box.appendChild(chip);
    });
  } catch (err) {
    alert("이슈 추천 오류: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "🔥 오늘의 K-POP 이슈 추천";
  }
}

async function generatePlan() {
  const topic = $("topic-input").value.trim();
  if (!topic) return alert("주제를 먼저 입력해 주세요.");
  const btn = $("btn-plan");
  btn.disabled = true;
  btn.textContent = "✨ AI 대본 작성 중...";
  try {
    const res = await fetch("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        topic,
        mode: state.mode,
        preset: state.preset,
        lang: state.lang,
        speech_rate: $("speech-rate").value,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "대본 생성 실패");
    const p = data.plan;

    $("hook-top").value = p.hook_top || "";
    $("hook-sub").value = p.hook_sub || "";
    $("cta-sub").value = p.cta_sub || "";
    $("card-badge").value = p.news_card?.badge || "K-POP HOT ISSUE";
    $("card-headline").value = p.news_card?.headline || topic;
    const pts = p.news_card?.points || [];
    $("card-p1").value = pts[0] || "";
    $("card-p2").value = pts[1] || "";
    $("card-p3").value = pts[2] || "";
    renderDialogueList(p.dialogue_lines || defaultDialogueLines(state.lang));
    $("omni-prompt").value = p.omni_prompt || defaultOmniPrompt(topic, state.lang);

    $("meta-title").value = p.title || "";
    $("meta-yt").value = p.youtube_description || "";
    $("meta-ig").value = p.instagram_caption || "";
    $("meta-fb").value = p.facebook_description || "";
    $("meta-threads").value = p.threads_caption || "";
    $("meta-tiktok").value = p.tiktok_caption || "";
    $("meta-x").value = p.x_text || "";
    $("meta-pin").value = p.pinned_comment || "";
  } catch (err) {
    alert("AI 기획 오류: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ AI 대본 · 캡션 자동 생성";
  }
}

async function startRender() {
  const topic = $("topic-input").value.trim();
  if (!topic) return alert("주제를 입력해 주세요.");

  const fallbackSuffix = state.lang === "en" ? "#KPOP #Shorts" : "#쇼츠 #kpop";
  const payload = {
    topic,
    lang: state.lang,
    speech_rate: $("speech-rate").value,
    mode: state.mode,
    preset: state.preset,
    top_source: $("top-source").value,
    fancam: $("fancam-select").value,
    lipsync: $("lipsync-engine").value,
    hook_top: $("hook-top").value.trim(),
    hook_sub: $("hook-sub").value.trim(),
    cta_sub: $("cta-sub").value.trim(),
    news_card: {
      badge: $("card-badge").value.trim(),
      headline: $("card-headline").value.trim(),
      points: [$("card-p1").value.trim(), $("card-p2").value.trim(), $("card-p3").value.trim()].filter(Boolean),
    },
    dialogue_lines: collectDialogueLines(),
    comfy_character: $("comfy-character") ? $("comfy-character").value : "idol_female_smile.png",
    comfy_driving: $("comfy-driving") ? $("comfy-driving").value : "characters/motions/fan_female_talk.mp4",
    comfy_length: $("comfy-length") ? parseInt($("comfy-length").value, 10) : 77,
    comfy_prompt: $("comfy-prompt") ? $("comfy-prompt").value.trim() : "",
    omni_prompt: $("omni-prompt").value.trim() || defaultOmniPrompt(topic, state.lang),
    title: $("meta-title").value.trim() || `${topic} ${fallbackSuffix}`,
    youtube_description: $("meta-yt").value.trim(),
    instagram_caption: $("meta-ig").value.trim(),
    facebook_description: $("meta-fb").value.trim(),
    threads_caption: $("meta-threads").value.trim(),
    tiktok_caption: $("meta-tiktok").value.trim(),
    x_text: $("meta-x").value.trim(),
    pinned_comment: $("meta-pin").value.trim(),
  };

  if (state.mode === "gemini_omni") {
    const p = state.presets.find((x) => x.id === state.preset);
    const ok = confirm(
      `Gemini Omni AI (${p?.label || state.preset}, 예상 비용 약 ${p?.krw?.toLocaleString() || "1,450"}원, ${state.lang === "en" ? "English" : "한국어"})로 영상을 생성할까요?`
    );
    if (!ok) return;
  }

  $("btn-render").disabled = true;
  $("render-progress-box").classList.remove("hidden");

  try {
    const res = await fetch("/api/jobs/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "제작 시작 실패");
    pollJob(data.job.id);
  } catch (err) {
    alert("제작 오류: " + err.message);
    $("btn-render").disabled = false;
  }
}

function pollJob(jobId) {
  if (state.pollTimer) clearInterval(state.pollTimer);
  const stageMap = {
    queued: "대기열 진입...",
    rendering_local: "로컬 TTS + 캐릭터 영상 합성 중...",
    generating_comfy: "ComfyUI Wan2.2 로컬 AI 모션 생성 중 (RTX 3090 · 1~3분+ 소요)...",
    generating_video: "Gemini Omni AI 영상 생성 중 (1~2분 소요)...",
    transcribing: "생성 음성 분석 및 자막 타임스탬프 추출 중...",
    overlaying: "고대비 자막 · 로고 합성 중...",
    completed: "제작 완료!",
    error: "오류 발생",
  };
  const tick = async () => {
    const res = await fetch(`/api/jobs/${jobId}`);
    if (!res.ok) return;
    const { job } = await res.json();
    $("render-stage-label").textContent = stageMap[job.stage] || job.stage;
    $("render-pct").textContent = `${job.progress || 0}%`;
    $("render-bar").style.width = `${job.progress || 0}%`;
    $("render-logs").textContent = (job.logs || []).join("\n");
    $("render-logs").scrollTop = $("render-logs").scrollHeight;

    if (job.status === "done" || job.status === "failed") {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      $("btn-render").disabled = false;
      await loadJobs();
      if (job.status === "done") {
        selectJob(job.id);
      } else {
        alert("영상 제작 실패: " + (job.error || "로그를 확인해 주세요."));
      }
    }
  };
  tick();
  state.pollTimer = setInterval(tick, 2000);
}

async function loadJobs() {
  const res = await fetch("/api/jobs");
  const data = await res.json();
  state.jobs = data.jobs || [];
  renderLibrary();
  if (!state.selectedJobId && state.jobs.length) {
    const firstDone = state.jobs.find((j) => j.status === "done");
    if (firstDone) selectJob(firstDone.id);
  }
}

const CHANNEL_META = [
  { key: "youtube", label: "YouTube" },
  { key: "tiktok", label: "TikTok" },
  { key: "threads", label: "Threads" },
  { key: "twitter", label: "X" },
  { key: "instagram", label: "Instagram" },
  { key: "facebook", label: "Facebook" },
];

function renderDailyHistory(historyList) {
  const barsBox = $("daily-bars");
  const tbody = $("daily-history-body");
  if (!barsBox || !tbody) return;

  if (!historyList || !historyList.length) {
    barsBox.innerHTML = `<div class="stat-updated">아직 기록된 날짜별 데이터가 없습니다.</div>`;
    tbody.innerHTML = "";
    return;
  }

  const maxDelta = Math.max(1, ...historyList.map((h) => Number(h.delta_views || 0)));
  barsBox.innerHTML = historyList
    .slice(0, 7)
    .map((h) => {
      const dv = Number(h.delta_views || 0);
      const pct = Math.max(2, Math.round((dv / maxDelta) * 100));
      return `
        <div class="daily-bar-row">
          <span class="daily-bar-date">${escapeHtml(h.date)}</span>
          <div class="daily-bar-track"><div class="daily-bar-fill" style="width:${pct}%"></div></div>
          <span class="daily-bar-val">+${dv.toLocaleString()}</span>
        </div>
      `;
    })
    .join("");

  tbody.innerHTML = historyList
    .map((h) => {
      const dch = h.delta_by_channel || {};
      const dt = escapeHtml(h.date);
      const tm = escapeHtml((h.last_recorded_at || "").slice(11, 16) || "23:59");
      return `
        <tr>
          <td>${dt} <small style="color:var(--muted)">(00:00~23:59)</small></td>
          <td class="h-delta">+${Number(h.delta_views || 0).toLocaleString()}</td>
          <td class="h-total">${Number(h.end_total_views || 0).toLocaleString()}</td>
          <td>+${Number(h.delta_likes || 0).toLocaleString()}</td>
          <td>+${Number(dch.youtube || 0).toLocaleString()}</td>
          <td>+${Number(dch.tiktok || 0).toLocaleString()}</td>
          <td>+${Number(dch.threads || 0).toLocaleString()}</td>
          <td>+${Number(dch.twitter || 0).toLocaleString()}</td>
          <td>+${Number(dch.instagram || 0).toLocaleString()}</td>
          <td>+${Number(dch.facebook || 0).toLocaleString()}</td>
          <td style="color:var(--muted)">${tm}</td>
        </tr>
      `;
    })
    .join("");
}

function renderAnalyticsBar(summary) {
  if (!summary) return;
  $("stat-total-views").textContent = (summary.total_views || 0).toLocaleString();
  if ($("stat-today-views")) {
    $("stat-today-views").textContent = `+${(summary.today_views || 0).toLocaleString()}`;
  }
  $("stat-total-likes").textContent = (summary.total_likes || 0).toLocaleString();
  $("stat-published-cnt").textContent = `${summary.published_count || 0}편`;
  $("stat-updated-at").textContent = summary.last_refreshed
    ? `최근 갱신: ${summary.last_refreshed}`
    : "조회수 동기화 전";

  const byCh = summary.by_channel || {};
  $("stat-channel-pills").innerHTML = CHANNEL_META.map((c) => {
    const info = byCh[c.key] || { views: 0, posts: 0 };
    return `<span class="ch-pill">${c.label} <b>${(info.views || 0).toLocaleString()}</b></span>`;
  }).join("");

  renderDailyHistory(summary.history || []);
}

function renderJobAnalytics(job) {
  const an = job.analytics || {};
  const chStats = an.channels || job.channels || {};
  const totalV = an.total_views || 0;
  $("job-total-views").textContent = totalV ? `총 ${totalV.toLocaleString()}회` : "";

  $("channel-stats-grid").innerHTML = CHANNEL_META.map((c) => {
    const d = chStats[c.key] || {};
    const hasLink = Boolean(d.url || d.id || d.post_id);
    const vTxt = typeof d.views === "number" ? d.views.toLocaleString() : "-";
    const lTxt = typeof d.likes === "number" ? `❤ ${d.likes.toLocaleString()}` : "";
    const unit = d.metric_label || "조회";
    const statusBadge = d.status ? escapeHtml(d.status) : hasLink ? "연결됨" : "미발행";
    const linkHtml = d.url
      ? `<a class="ch-link" href="${escapeHtml(d.url)}" target="_blank" rel="noopener">열기 ↗</a>`
      : `<span class="ch-stat-sub">${statusBadge}</span>`;
    return `
      <div class="ch-stat-card ${hasLink ? "live" : ""}">
        <div class="ch-stat-head"><span>${c.label}</span><span>${statusBadge}</span></div>
        <div class="ch-stat-num">${vTxt} <small style="font-size:11px;font-weight:600;color:var(--muted)">${vTxt !== "-" ? unit : ""}</small></div>
        <div class="row-between"><span class="ch-stat-sub">${lTxt || (d.channel_name ? `@${escapeHtml(d.channel_name)}` : "")}</span>${linkHtml}</div>
      </div>
    `;
  }).join("");

  $("ch-yt-url").value = (chStats.youtube || {}).url || (chStats.youtube || {}).id || "";
  $("ch-tt-views").value = typeof (chStats.tiktok || {}).views === "number" ? chStats.tiktok.views : "";
  $("ch-ig-url").value = (chStats.instagram || {}).url || "";
  $("ch-ig-views").value = typeof (chStats.instagram || {}).views === "number" ? chStats.instagram.views : "";
  $("ch-fb-url").value = (chStats.facebook || {}).url || "";
  $("ch-fb-views").value = typeof (chStats.facebook || {}).views === "number" ? chStats.facebook.views : "";
}

async function loadAnalyticsSummary() {
  try {
    const res = await fetch("/api/analytics/summary");
    if (!res.ok) return null;
    const summary = await res.json();
    renderAnalyticsBar(summary);
    return summary;
  } catch {
    return null;
  }
}

async function refreshAnalytics(jobId = null, opts = {}) {
  const silent = Boolean(opts.silent);
  if (state.refreshingAnalytics) return;
  state.refreshingAnalytics = true;
  const btn = jobId ? $("btn-refresh-job-stats") : $("btn-refresh-analytics");
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ 조회 중...";
  try {
    const res = await fetch("/api/analytics/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId, force: !silent }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "조회수 갱신 실패");
    state.jobs = data.jobs || state.jobs;
    renderAnalyticsBar(data.summary);
    renderLibrary();
    if (state.selectedJobId) {
      const cur = state.jobs.find((j) => j.id === state.selectedJobId);
      if (cur) renderJobAnalytics(cur);
    }
  } catch (err) {
    if (!silent) {
      alert("조회수 갱신 오류: " + err.message);
    }
  } finally {
    state.refreshingAnalytics = false;
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function saveJobChannels() {
  if (!state.selectedJobId) return alert("영상을 먼저 선택해 주세요.");
  const btn = $("btn-save-channels");
  btn.disabled = true;
  btn.textContent = "⏳ 저장 및 조회 중...";
  try {
    const ttv = $("ch-tt-views").value.trim();
    const igv = $("ch-ig-views").value.trim();
    const fbv = $("ch-fb-views").value.trim();
    const res = await fetch(`/api/jobs/${state.selectedJobId}/channels`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        youtube_url: $("ch-yt-url").value.trim(),
        tiktok_views: ttv === "" ? null : parseInt(ttv, 10),
        instagram_url: $("ch-ig-url").value.trim(),
        instagram_views: igv === "" ? null : parseInt(igv, 10),
        facebook_url: $("ch-fb-url").value.trim(),
        facebook_views: fbv === "" ? null : parseInt(fbv, 10),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "저장 실패");
    renderAnalyticsBar(data.summary);
    await loadJobs();
    selectJob(state.selectedJobId);
  } catch (err) {
    alert("채널 링크 저장 오류: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "💾 링크/수치 저장 & 조회";
  }
}

function renderLibrary() {
  const grid = $("library-grid");
  grid.innerHTML = state.jobs
    .map((j) => {
      const modeLabel =
        j.mode === "gemini_omni"
          ? "Gemini Omni"
          : j.mode === "comfy_animate"
            ? "ComfyUI Wan2.2"
            : "로컬 무료";
      const langBadge = j.lang === "en" ? "🇺🇸 EN" : "🇰🇷 KO";
      const costLabel = j.estimated_krw ? `약 ${j.estimated_krw.toLocaleString()}원` : "0원";
      const viewsNum = j.analytics?.total_views;
      const viewsBadge = typeof viewsNum === "number" && (j.published_at || j.channels)
        ? `<span class="b-views">👁 ${viewsNum.toLocaleString()}</span>`
        : "";
      const pubBadge = j.published_at ? `<span class="b-pub">발행됨</span>` : "";
      const activeCls = j.id === state.selectedJobId ? "active" : "";
      return `
        <div class="lib-card ${activeCls}" data-id="${j.id}">
          <div class="lib-badges">
            <span class="b-mode">${modeLabel}</span>
            <span class="b-lang">${langBadge}</span>
            <span class="b-cost">${costLabel}</span>
            ${viewsBadge}
            ${pubBadge}
          </div>
          <div class="lib-title">${escapeHtml(j.meta?.title || j.topic)}</div>
          <div class="lib-date">${escapeHtml(j.created_at)} · ${escapeHtml(j.status)}</div>
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll(".lib-card").forEach((card) => {
    card.onclick = () => selectJob(card.dataset.id);
  });
}

function selectJob(jobId) {
  const job = state.jobs.find((j) => j.id === jobId);
  if (!job) return;
  state.selectedJobId = jobId;
  renderLibrary();

  const jobLang = job.lang === "en" ? "en" : "ko";
  const langTag = jobLang === "en" ? "EN" : "KO";
  const costTxt = job.estimated_krw ? `예상 ${job.estimated_krw.toLocaleString()}원` : "무료 (0원)";
  const pubTxt = job.published_at ? ` · ✅ 발행 완료 (${job.published_at})` : "";
  $("selected-header").textContent = `[${langTag}] ${job.topic} · ${costTxt}${pubTxt}`;

  if (job.output_url) {
    $("preview-video").src = job.output_url;
  }

  const m = job.meta || {};
  $("meta-title").value = m.title || "";
  $("meta-yt").value = m.youtube_description || "";
  $("meta-ig").value = m.instagram_caption || "";
  $("meta-fb").value = m.facebook_description || "";
  $("meta-threads").value = m.threads_caption || m.instagram_caption || "";
  $("meta-tiktok").value = m.tiktok_caption || m.instagram_caption || "";
  $("meta-x").value = m.x_text || (m.title ? `${m.title}\nhttps://biasmate.com #KPOP #BIASMATE`.slice(0, 270) : "");
  $("meta-pin").value = m.pinned_comment || "";

  $("publish-result").textContent = job.published_at ? `마지막 발행: ${job.published_at}` : "";
  $("publish-result").className = "publish-result " + (job.published_at ? "ok" : "");
  renderJobAnalytics(job);

  // Enable free re-overlay panel if Omni raw video exists
  const rePanel = $("reoverlay-panel");
  const d = DEFAULTS_BY_LANG[jobLang];
  if (job.raw_file && job.transcript_segments && job.transcript_segments.length) {
    rePanel.classList.remove("hidden");
    $("re-hook-top").value = job.hook_top || d.hook_top;
    $("re-hook-sub").value = job.hook_sub || d.hook_sub;
    $("re-cta-sub").value = job.cta_sub || d.cta_sub;
    const segBox = $("re-segments");
    segBox.innerHTML = job.transcript_segments
      .map(
        (s) => `
        <div class="re-seg-row">
          <select class="rs-sp">
            <option value="female" ${s.speaker === "female" ? "selected" : ""}>${jobLang === "en" ? "SEOYEON" : "서연"}</option>
            <option value="male" ${s.speaker === "male" ? "selected" : ""}>${jobLang === "en" ? "MINJUN" : "민준"}</option>
          </select>
          <input class="rs-s" type="number" step="0.1" value="${s.start_sec}" />
          <input class="rs-e" type="number" step="0.1" value="${s.end_sec}" />
          <input class="rs-t" type="text" value="${escapeHtml(s.text)}" />
        </div>
      `
      )
      .join("");
  } else {
    rePanel.classList.add("hidden");
  }
}

async function reoverlaySelected() {
  if (!state.selectedJobId) return;
  const selectedJob = state.jobs.find((j) => j.id === state.selectedJobId);
  const jobLang = selectedJob?.lang === "en" ? "en" : "ko";
  const btn = $("btn-reoverlay");
  btn.disabled = true;
  btn.textContent = "🎨 재합성 중...";
  try {
    const segs = [...document.querySelectorAll("#re-segments .re-seg-row")].map((r) => ({
      speaker: r.querySelector(".rs-sp").value,
      start_sec: parseFloat(r.querySelector(".rs-s").value) || 0,
      end_sec: parseFloat(r.querySelector(".rs-e").value) || 1,
      text: r.querySelector(".rs-t").value.trim(),
    }));
    const res = await fetch(`/api/jobs/${state.selectedJobId}/reoverlay`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lang: jobLang,
        hook_top: $("re-hook-top").value.trim(),
        hook_sub: $("re-hook-sub").value.trim(),
        cta_sub: $("re-cta-sub").value.trim(),
        transcript_segments: segs,
        meta: {
          title: $("meta-title").value.trim(),
          youtube_description: $("meta-yt").value.trim(),
          instagram_caption: $("meta-ig").value.trim(),
          facebook_description: $("meta-fb").value.trim(),
          threads_caption: $("meta-threads").value.trim(),
          tiktok_caption: $("meta-tiktok").value.trim(),
          x_text: $("meta-x").value.trim(),
          pinned_comment: $("meta-pin").value.trim(),
        },
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "재합성 실패");
    await loadJobs();
    selectJob(data.job.id);
  } catch (err) {
    alert("재합성 오류: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ 수정 내용으로 0원 재합성";
  }
}

async function publishSelected() {
  if (!state.selectedJobId) return alert("발행할 영상을 먼저 선택해 주세요.");
  const title = $("meta-title").value.trim();
  const ok = confirm(
    `Make.com을 통해 6채널(YouTube · Instagram · Facebook · Threads · TikTok · X)에 동시 업로드할까요?\n\n제목: ${title}`
  );
  if (!ok) return;

  const btn = $("btn-publish");
  const out = $("publish-result");
  btn.disabled = true;
  btn.textContent = "🚀 6개 채널로 업로드 전송 중...";
  out.textContent = "파일 스테이징 및 Make 웹훅 호출 중...";
  out.className = "publish-result";
  try {
    const res = await fetch(`/api/jobs/${state.selectedJobId}/publish`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        meta: {
          title,
          youtube_description: $("meta-yt").value.trim(),
          instagram_caption: $("meta-ig").value.trim(),
          facebook_description: $("meta-fb").value.trim(),
          threads_caption: $("meta-threads").value.trim(),
          tiktok_caption: $("meta-tiktok").value.trim(),
          x_text: $("meta-x").value.trim(),
          pinned_comment: $("meta-pin").value.trim(),
        },
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "발행 실패");
    out.textContent = `✅ 6채널 발행 트리거 성공! (${data.published_at})`;
    out.className = "publish-result ok";
    await loadJobs();
  } catch (err) {
    out.textContent = `❌ 발행 오류: ${err.message}`;
    out.className = "publish-result err";
  } finally {
    btn.disabled = false;
    btn.textContent = "🚀 6채널 동시 발행 (YT · IG · FB · Threads · TikTok · X)";
  }
}

async function uploadFancam(file) {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/fancams/upload", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) return alert("업로드 실패: " + (data.detail || ""));
  await fetchStatus();
  $("fancam-select").value = data.name;
}

window.addEventListener("DOMContentLoaded", async () => {
  renderDialogueList(defaultDialogueLines("ko"));
  $("omni-prompt").value = defaultOmniPrompt($("topic-input").value, "ko");

  document.querySelectorAll(".lang-tab").forEach((b) => {
    b.onclick = () => setLang(b.dataset.lang);
  });
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.onclick = () => setMode(b.dataset.mode);
  });
  $("top-source").onchange = () => {
    $("fancam-box").classList.toggle("hidden", $("top-source").value !== "fancam");
  };
  $("fancam-upload").onchange = (e) => {
    if (e.target.files[0]) uploadFancam(e.target.files[0]);
  };
  $("btn-add-line").onclick = () => {
    const lines = collectDialogueLines();
    lines.push({ speaker: "fan_female", expression: "smile", text: "" });
    renderDialogueList(lines);
  };
  $("btn-suggest").onclick = suggestTopics;
  $("btn-plan").onclick = generatePlan;
  $("btn-render").onclick = startRender;
  $("btn-reoverlay").onclick = reoverlaySelected;
  $("btn-publish").onclick = publishSelected;
  $("btn-refresh-jobs").onclick = loadJobs;
  $("btn-refresh-analytics").onclick = () => refreshAnalytics(null);
  $("btn-refresh-job-stats").onclick = () => state.selectedJobId && refreshAnalytics(state.selectedJobId);
  $("btn-save-channels").onclick = saveJobChannels;

  await fetchStatus();
  await loadJobs();
  await loadAnalyticsSummary();
  refreshAnalytics(null, { silent: true });
  setInterval(() => {
    if (document.visibilityState === "visible") {
      refreshAnalytics(null, { silent: true });
    }
  }, 300000);
});
