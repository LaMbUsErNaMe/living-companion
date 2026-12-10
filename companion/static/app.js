"use strict";
const $ = (selector) => document.querySelector(selector);
const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const percent = (n) => Math.round(n * 100);
const formatTime = (iso) => new Date(iso).toLocaleTimeString("ru", {hour:"2-digit", minute:"2-digit"});
const formatDate = (iso) => iso ? new Date(iso).toLocaleDateString("ru", {day:"numeric",month:"short"}) : "Дата не указана";
const feedbackLabels = {like:"Подходит",shorter:"Короче",more:"Подробнее",less_questions:"Меньше вопросов"};
const parameterLabels = {detail:"Подробность",initiative:"Инициатива",warmth:"Теплота",valence:"Настроение",energy:"Энергия"};
const portrait = (id) => ({mira:"/static/mira.png",lev:"/static/lev.png",elina:"/static/elina.png"}[id] || "/static/mira.png");
const modelDisplayName = (name) => String(name || "").replace(/SILLY[- ]?/gi, "").replace(/Gemma-4-E2B/gi, "Gemma 4 E2B");
let state = null, model = null, csrf = "", currentChat = null, chat = null, tab = "life", selectedNews = null, pending = null;
let renderSignature = "", pollBusy = false, toastTimer, outbox = null, modelPollAt = 0;
let detailsOpen = innerWidth > 1050, activeFriend = null, scrollFrame = 0;

// Edge overlays belong to the viewport, so glass stays still as content moves.
function updateScrollEdges() {
  if(scrollFrame) return;
  scrollFrame = requestAnimationFrame(() => {
    document.querySelectorAll('[data-glass-scroll]').forEach(scroller => {
      scroller.parentElement.classList.toggle("can-scroll-up",scroller.scrollTop > 2);
      scroller.parentElement.classList.toggle("can-scroll-down",scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop > 2);
    });
    scrollFrame = 0;
  });
}
const scrollObserver = new ResizeObserver(updateScrollEdges);
document.addEventListener("toggle",updateScrollEdges,true);
document.querySelectorAll('[data-glass-scroll]').forEach(scroller => {
  scroller.addEventListener("scroll",updateScrollEdges,{passive:true});
  scrollObserver.observe(scroller);
});

function syncTheme() {
  const light = document.documentElement.dataset.theme === "light";
  const label = light ? "Включить тёмную тему" : "Включить светлую тему";
  $("#theme-toggle").setAttribute("aria-label",label);
  $("#theme-toggle").title = label;
  document.querySelector('meta[name="theme-color"]').content = light ? "#f1f1f3" : "#0c0c0e";
}
$("#theme-toggle").addEventListener("click",() => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("mira_theme",theme); } catch { /* The theme still works for this page. */ }
  syncTheme();
});
syncTheme();

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers:{"Content-Type":"application/json", "X-CSRF-Token":csrf, ...options.headers}});
  const body = await response.json();
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "Проверьте сообщение и повторите действие.";
    throw new Error(detail);
  }
  return body;
}
function toast(text) {
  $("#toast").textContent = text; $("#toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("#toast").hidden = true, 4300);
}
function showError(error) { $("#connection-error").textContent = error.message || String(error); $("#connection-error").hidden = false; }
function clearError() { $("#connection-error").hidden = true; }
function linkHTML(item) {
  try { const url = new URL(item.url); if(url.protocol !== "https:" || !["yle.fi","www.yle.fi","www.hel.fi","hel.fi"].includes(url.hostname)) return ""; }
  catch { return ""; }
  return `<a href="${escapeHTML(item.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(item.title)}</a>`;
}
function syncState(data) {
  state = data; pending = data.pending;
  $("#city-time").textContent = data.city_time;
  $("#mood-label").textContent = data.mood.label;
  $("#mood-button").title = data.mood.description;
  $("#chat-list").innerHTML = data.chats.map(c => `<button class="chat-item ${c.id === currentChat ? "active" : ""}" data-chat="${c.id}" ${c.id === currentChat ? 'aria-current="page"' : ""}><span class="chat-symbol neon-ring" aria-hidden="true"></span><span class="chat-title">${escapeHTML(c.title)}</span>${pending?.chat === c.id ? '<span aria-label="Мира отвечает">·</span>' : ""}</button>`).join("");
  renderPanel(); updateBusy(); updateScrollEdges();
}
function updateModel(data) {
  model = data;
  $("#model-status").dataset.state = data.mode === "demo" ? "demo" : data.ready ? "ready" : data.loading ? "loading" : "offline";
  $("#model-summary").textContent = data.mode === "demo" ? "Демо · без модели" : data.ready ? "Gemma 4 E2B · локально" : data.loading ? "Модель загружается…" : "Модель не загружена";
  if(tab === "settings") renderPanel();
}
function updateBusy() {
  $("#send-button").disabled = !currentChat || !!pending || !$("#message-input").value.trim();
  $("#send-button").classList.toggle("is-loading",!!pending);
  $("#send-button").setAttribute("aria-busy",pending ? "true" : "false");
  if (pending) {
    const elapsed = Math.max(0, Math.floor((Date.now() - new Date(pending.meta.retry_at || pending.created)) / 1000));
    const label = pending.meta.phase === "generating" ? "Мира подбирает слова" : "Ожидаем свободную модель";
    $("#reply-status").textContent = `${label} · ${elapsed} с${pending.chat !== currentChat ? " · в другом разговоре" : ""}`;
    const counter = $("#elapsed"); if(counter) counter.textContent = `${elapsed} с`;
  } else {
    $("#reply-status").textContent = state?.mode === "demo" ? "Деморежим: ответы по сценариям. Для свободного чата подключите модель." : "Мира — вымышленный персонаж. Новости — из реальных источников.";
  }
}
function renderMessages(force = false) {
  if(!chat) return;
  const signature = JSON.stringify(chat.messages) + (pending?.id || "");
  if(!force && signature === renderSignature) return;
  renderSignature = signature;
  const scroller = $("#messages-scroll");
  const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120;
  $("#intro").hidden = chat.messages.length > 3;
  $("#suggestions").hidden = chat.messages.length > 1 || !!pending;
  $("#messages").innerHTML = chat.messages.map(m => {
    const assistant = m.role === "assistant";
    const actions = assistant && m.meta.provider !== "greeting" ? `<div class="message-actions">${Object.entries(feedbackLabels).map(([action,label]) => `<button class="feedback ${m.feedback === action ? "selected" : ""}" data-feedback="${action}" data-message="${m.id}" ${m.feedback || pending ? "disabled" : ""} aria-pressed="${m.feedback === action}" title="${m.feedback === action ? "Выбрано: " + label : label}">${label}</button>`).join("")}<button class="trace-button" data-trace="${m.id}">Что повлияло</button></div>` : "";
    const sources = (m.meta.sources || []).map(item => `<div class="source-citation">${linkHTML(item)}<small>${escapeHTML(item.source)} · ${item.sample ? "образец, не новость" : formatDate(item.published)}</small></div>`).join("");
    const error = m.status === "error" ? `<div class="message-error">${escapeHTML(m.meta.error)}<br><button class="retry-button" data-retry="${m.id}" ${pending ? "disabled" : ""}>Повторить ответ</button></div>` : "";
    return `<article class="message ${assistant ? "assistant" : "user"}" data-message-id="${m.id}"><div class="message-label">${assistant ? '<img src="/static/mira.png" alt="" width="24" height="24">' : ""}<strong>${assistant ? "Мира" : "Вы"}</strong><time datetime="${m.created}">${formatTime(m.created)}</time>${m.meta.provider === "demo" ? '<span>· демо</span>' : ""}</div><div class="message-body">${escapeHTML(m.content)}</div>${sources}${error}${actions}</article>`;
  }).join("") + (pending?.chat === currentChat ? '<div class="typing"><span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>Мира подбирает слова <span id="elapsed"></span></div>' : "");
  if(atBottom || force) scroller.scrollTop = scroller.scrollHeight;
  updateScrollEdges();
  updateBusy();
}
function meter(label, value, min = 0, max = 1) {
  return `<div class="status-meter"><div class="meter-label"><span>${label}</span><span>${percent(value)}%</span></div><meter min="${min}" max="${max}" value="${value}" aria-label="${label}">${percent(value)}%</meter></div>`;
}
function renderLife() {
  const stories = state.events.filter(e => e.kind === "story");
  const moodEvent = state.events.find(e => e.kind === "mood");
  return `<div class="portrait-block"><img src="/static/mira.png" alt="AI-иллюстрация Миры, вымышленной собеседницы" width="132" height="132"><h2>Мира</h2><p>27 лет · Хельсинки</p></div>
    <div class="friends-row" aria-label="Друзья Миры">${state.persona.friends.map(f => `<button class="friend friend-card" data-friend="${escapeHTML(f.id)}" aria-label="Подробнее: ${escapeHTML(f.name)}" aria-haspopup="dialog"><img class="friend-avatar" src="${portrait(f.id)}" alt="" width="40" height="40"><span><strong>${escapeHTML(f.name)}</strong><span class="friend-caption">${f.id === "lev" ? "Звукорежиссёр" : "Керамист"}</span></span><svg class="friend-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>`).join("")}</div>
    <div class="mini-heading"><h3>${escapeHTML(state.mood.label)}</h3><span>СЕЙЧАС</span></div><p class="mood-description">${escapeHTML(state.mood.description)}</p>${meter("Энергия",state.mood.energy)}
    ${moodEvent ? `<p class="event-reason">Что повлияло: ${escapeHTML(moodEvent.title)}.<br>Тон: ${moodEvent.payload.before.valence.toFixed(2)} → ${moodEvent.payload.after.valence.toFixed(2)}</p>` : ""}
    <div class="mini-heading"><h3>Маленькая жизнь</h3><span>ДЕНЬ ${state.state.day + 1}</span></div><p class="small-note">Вымышленные события. История продолжается, даже когда начинается новый разговор.</p>
    ${stories.slice(0,3).map(e => `<article class="story-card"><span class="date">ДЕНЬ ${e.payload.day + 1}${e.payload.demo_step ? " · ПРОМОТКА ВРЕМЕНИ" : ""}</span><h3>${escapeHTML(e.title)}</h3><p>${escapeHTML(e.payload.text)}</p><button class="discuss" data-prompt="Расскажи о событии «${escapeHTML(e.title)}»">Поговорить об этом</button></article>`).join("")}
    ${stories.length > 3 ? `<details><summary>Предыдущие события (${stories.length - 3})</summary>${stories.slice(3).map(e => `<article class="story-card"><h3>${escapeHTML(e.title)}</h3><p>${escapeHTML(e.payload.text)}</p></article>`).join("")}</details>` : ""}
    <button class="outline-button wide" data-action="advance" ${pending ? "disabled" : ""}>Прожить следующий день</button><p class="small-note">Для проверки развития истории. Обычно день меняется по времени Хельсинки. После 7 глав история завершена.</p>
    <details><summary>Характер и привычки</summary><p class="bio-copy">${escapeHTML(state.persona.bio)}</p>${state.persona.habits.map(t => `<p class="bio-copy">${escapeHTML(t)}</p>`).join("")}<div class="tag-list">${state.persona.traits.map(t => `<span class="tag">${escapeHTML(t)}</span>`).join("")}</div></details>`;
}
function renderMemory() {
  return `<h2 class="panel-title">То, что остаётся</h2><p class="panel-intro">Мира помнит факты между разговорами. Здесь видно, что именно она сохранила и откуда это узнала.</p>
    ${state.memories.length ? state.memories.map(m => `<article class="memory-card"><span class="memory-key">${escapeHTML(m.key.split(":")[0])}</span><p>${escapeHTML(m.value)}</p><blockquote>«${escapeHTML(m.quote)}»<br>Ваше сообщение №${m.source_id}</blockquote><button data-forget="${m.id}" ${pending ? "disabled" : ""}>Забыть этот факт</button></article>`).join("") : '<div class="empty-state">Пока чистый лист.<br>Попробуйте: «Меня зовут Саша», «Я живу в Казани» или «Запомни: я учусь играть на гитаре».</div>'}
    <p class="small-note">Явно сказанные имя, город и интерес обновляют прежнее значение. Заметки с «запомни» сохраняются отдельно. Кнопка «Забыть» удаляет долгосрочную память; исходное сообщение остаётся в переписке.</p>
    <div class="mini-heading"><h3>Как вы находите общий язык</h3></div><p class="mood-description">Стиль меняется от просьб и оценок ответов. Характер Миры остаётся прежним.</p>${Object.entries(state.state.style).map(([key,v]) => meter(parameterLabels[key],v)).join("")}<button class="outline-button wide" data-tab="settings">Настройки и журнал изменений</button>`;
}
function renderNews() {
  const data = state.news;
  const label = data.status === "live" ? "Из источника · " + formatTime(data.fetched_at) : data.status === "cached" ? "Сохранённая лента · " + formatDate(data.fetched_at) : "Образец · реальная лента ещё не загружена";
  return `<h2 class="panel-title">За окном</h2><p class="panel-intro">Новости Хельсинки и Финляндии. Реальные публикации, отдельно от вымышленной жизни Миры.</p><span class="news-status">${label}</span><button class="outline-button wide" data-action="refresh-news">Обновить новости</button>${data.error ? `<p class="small-note">${escapeHTML(data.error)}</p>` : ""}<p class="small-note">Лента на английском, разговор — на русском. Карточка содержит заголовок и краткий анонс, не полный текст.</p>${data.items.map(item => `<article class="news-card"><span class="news-source">${escapeHTML(item.source)}</span><h3>${escapeHTML(item.title)}</h3><div class="news-date">${item.sample ? "Демонстрационный пример" : formatDate(item.published)}</div><p>${escapeHTML(item.summary)}</p><div class="news-actions"><button data-news="${item.id}">Обсудить с Мирой</button><a href="${escapeHTML(item.url)}" target="_blank" rel="noopener noreferrer">Источник</a></div></article>`).join("")}`;
}
function renderSettings() {
  const events = state.events.filter(e => e.kind === "adaptation");
  return `<h2 class="panel-title">На одной волне</h2><p class="panel-intro">Оцените ответ в чате или скажите «покороче». Изменения небольшие и остаются в заданных пределах.</p>${Object.entries(state.state.style).map(([key,v]) => meter(parameterLabels[key],v)).join("")}
    <div class="mini-heading"><h3>Темы разговора</h3></div>${Object.entries(state.state.topics).map(([key,v]) => meter(key[0].toUpperCase()+key.slice(1),v)).join("")}<p class="small-note">Подробность: 20–80%, инициатива: 15–75%, теплота: 40–85%. Вес темы: 20–90%. Одна оценка на ответ.</p>
    <button class="outline-button wide" data-action="reset" ${pending ? "disabled" : ""}>Сбросить адаптацию</button><p class="small-note">Вернутся начальные параметры общения и интересы. Память, настроение и история сохранятся.</p>
    <div class="mini-heading"><h3>Модель</h3></div><div class="setting-row"><strong>${escapeHTML(modelDisplayName(model?.label) || "Проверяем подключение…")}</strong><p>${model?.mode === "demo" ? "Сценарные ответы для проверки без модели. Для свободного общения запустите приложение в режиме llama (README)." : model?.ready ? "Готова к разговору. Генерация происходит на этом компьютере." : model?.loading ? "Загружаем веса. Это может занять несколько минут." : "Перед разговором загрузите локальную модель."}</p>${model?.mode === "llama" ? `<button class="outline-button" data-action="${model.owned ? "stop-model" : "start-model"}" ${pending || (!model.owned && !model.configured) || (model.ready && !model.owned) ? "disabled" : ""}>${model.owned ? "Выгрузить модель" : "Загрузить модель"}</button>` : ""}</div>
    <div class="mini-heading"><h3>Что изменилось и почему</h3></div>${events.length ? events.slice(0,20).map(e => `<div class="log-item"><h4>${escapeHTML(e.title)}</h4><p>${e.payload.parameter ? `${escapeHTML(parameterLabels[e.payload.parameter] || e.payload.parameter)}: <code>${percent(e.payload.before)}% → ${percent(e.payload.after)}%</code>` : "Возвращены начальные значения"}${e.payload.source ? ` · сообщение №${e.payload.source}` : ""}</p></div>`).join("") : '<p class="small-note">Пока используются начальные настройки.</p>'}`;
}
function renderPanel() {
  if(!state) return;
  const container = $("#detail-content");
  const scroll = container.scrollTop;
  const content = ({life:renderLife,memory:renderMemory,news:renderNews,settings:renderSettings}[tab])();
  if(container.innerHTML !== content) { container.innerHTML = content; container.scrollTop = scroll; }
  document.querySelectorAll('[role="tab"]').forEach(button => button.setAttribute("aria-selected", button.dataset.tab === tab ? "true" : "false"));
  container.setAttribute("aria-labelledby",tab === "settings" ? "model-settings" : `tab-${tab}`);
  syncPanelVisibility(); updateScrollEdges();
}
function selectTab(name) { tab = name; renderPanel(); const panel = $("#detail-content"); panel.scrollTop = 0; panel.classList.remove("panel-enter"); requestAnimationFrame(() => panel.classList.add("panel-enter")); updateScrollEdges(); }
function syncPanelVisibility() {
  const narrow = innerWidth <= 1050;
  $("#sidebar").inert = innerWidth <= 650 && !$("#sidebar").classList.contains("open");
  $(".app-shell").classList.toggle("details-collapsed",!detailsOpen);
  $("#details-panel").classList.toggle("open",narrow && detailsOpen);
  $("#details-panel").inert = !detailsOpen;
  $("#details-panel").setAttribute("aria-hidden",String(!detailsOpen));
  $("#details-button").setAttribute("aria-expanded",String(detailsOpen));
  $("#details-button").setAttribute("aria-label",detailsOpen ? "Закрыть дневник и память" : "Открыть дневник и память");
  $("#mood-button").setAttribute("aria-expanded",String(detailsOpen));
  $("#drawer-overlay").hidden = !((narrow && detailsOpen) || $("#sidebar").classList.contains("open"));
  updateScrollEdges();
}
function openDrawer(which) {
  closeDrawers();
  if(which === "details-panel") detailsOpen = true;
  else { $("#sidebar").classList.add("open"); $("#menu-button").setAttribute("aria-expanded","true"); }
  syncPanelVisibility();
}
function closeDrawers() {
  $("#sidebar").classList.remove("open"); $("#menu-button").setAttribute("aria-expanded","false");
  if(innerWidth <= 1050) detailsOpen = false;
  syncPanelVisibility();
}
function closeDetails() {
  detailsOpen = false; syncPanelVisibility();
  $(innerWidth <= 1050 ? "#details-button" : "#mood-button").focus();
}
function showPanel(name) { selectTab(name); closeDrawers(); detailsOpen = true; syncPanelVisibility(); }
matchMedia("(max-width: 1050px)").addEventListener("change",event => {
  closeDrawers(); detailsOpen = !event.matches; syncPanelVisibility();
});
matchMedia("(max-width: 650px)").addEventListener("change",() => {
  $("#sidebar").classList.remove("open"); $("#menu-button").setAttribute("aria-expanded","false"); syncPanelVisibility();
});
syncPanelVisibility();
async function refreshState() { syncState(await api("/api/state")); }
async function loadChat(cid) {
  currentChat = cid; localStorage.setItem("mira_active_chat",cid); renderSignature = "";
  const result = await api(`/api/chats/${cid}`);
  if(currentChat !== cid) return;
  chat = result; pending = result.pending; syncState({...state,pending}); renderMessages(true); clearError();
}
async function newChat() {
  const result = await api("/api/chats",{method:"POST"});
  await refreshState(); await loadChat(result.id); closeDrawers();
  $("#message-input").focus();
}
function setNews(item) {
  selectedNews = item;
  $("#selected-news").hidden = !item;
  $("#selected-news").innerHTML = item ? `<span>Обсуждаем: ${escapeHTML(item.title)}</span><button id="remove-news" aria-label="Убрать выбранную новость">×</button>` : "";
}
async function sendMessage() {
  const input = $("#message-input"); const content = input.value.trim();
  if(!content || pending || !currentChat) return;
  if(!outbox || outbox.content !== content || outbox.chat !== currentChat || outbox.news_id !== (selectedNews?.id || null)) outbox = {content,chat:currentChat,news_id:selectedNews?.id || null,request_id:crypto.randomUUID()};
  const request = {...outbox};
  $("#send-button").disabled = true; clearError();
  try {
    await api(`/api/chats/${request.chat}/messages`,{method:"POST",body:JSON.stringify({content:request.content,request_id:request.request_id,news_id:request.news_id})});
    if(currentChat === request.chat && input.value.trim() === content) { input.value = ""; resizeInput(); setNews(null); }
    outbox = null; await refreshState(); await loadChat(currentChat);
  } catch(error) { showError(error); updateBusy(); }
}
function resizeInput() { const input = $("#message-input"); input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight,160) + "px"; $("#char-count").textContent = `${input.value.length} / 2000`; updateBusy(); }
function showTrace(mid) {
  const message = chat.messages.find(m => m.id === mid); const trace = message?.meta.trace;
  if(!trace) return;
  $("#trace-content").innerHTML = `<p><strong>Ответ подготовлен:</strong> ${escapeHTML(modelDisplayName(message.meta.model))}</p><p><strong>Настроение:</strong> ${escapeHTML(trace.mood.label)}. Тон ${trace.mood.valence.toFixed(2)}, энергия ${percent(trace.mood.energy)}%.</p><p><strong>Стиль:</strong> подробность ${percent(trace.style.detail)}%, инициатива ${percent(trace.style.initiative)}%, теплота ${percent(trace.style.warmth)}%.</p><p><strong>Поиск:</strong> ${escapeHTML(trace.method)}.</p><p>Переданы факты № ${trace.retrieved_memory_ids.join(", ") || "нет"}. Модель отметила использованными № ${trace.memory_ids.join(", ") || "нет"}.</p><p><strong>Связи персонажей:</strong></p><ul>${trace.graph_facts.map(f => `<li>${escapeHTML(f)}</li>`).join("")}</ul><p>Главы истории: ${escapeHTML(trace.story_ids.join(", "))}.</p><p class="small-note">Это данные, переданные модели, и проверенные ссылки. Журнал не доказывает правильность каждой фразы ответа.</p>`;
  $("#trace-dialog").showModal();
}

function showFriend(id) {
  const friend = state?.persona.friends.find(f => f.id === id);
  if(!friend) return;
  activeFriend = id;
  const stories = state.events.filter(e => e.kind === "story" && e.payload.people?.includes(id));
  $("#friend-name").textContent = friend.name;
  $("#friend-content").innerHTML = `<div class="friend-profile-hero"><img src="${portrait(id)}" alt="AI-иллюстрация: ${escapeHTML(friend.name)}" width="148" height="148"><p>${escapeHTML(friend.role)}</p></div><p class="friend-bio">${escapeHTML(friend.detail)}</p><h3 class="friend-stories-title">В общих историях</h3>${stories.length ? stories.map(e => `<article class="story-card"><span class="date">ДЕНЬ ${e.payload.day + 1}</span><h3>${escapeHTML(e.title)}</h3><p>${escapeHTML(e.payload.text)}</p></article>`).join("") : '<p class="small-note">Совместных событий пока нет.</p>'}<p class="small-note">Персонаж и личные истории вымышлены.</p><button class="outline-button wide" data-prompt="${escapeHTML(`Расскажи ${id === "lev" ? "о Льве" : "об Элине"} и вашей дружбе`)}">Поговорить с Мирой об этом</button>`;
  $("#friend-dialog").showModal(); $("#friend-content").scrollTop = 0; updateScrollEdges();
}

document.addEventListener("click",async event => {
  const button = event.target.closest("button"); if(!button || button.disabled) return;
  try {
    if(button.dataset.chat) { closeDrawers(); await loadChat(button.dataset.chat); }
    if(button.dataset.tab) selectTab(button.dataset.tab);
    if(button.dataset.prompt) { if($("#friend-dialog").open) $("#friend-dialog").close(); $("#message-input").value = button.dataset.prompt; resizeInput(); closeDrawers(); $("#message-input").focus(); }
    if(button.dataset.friend) showFriend(button.dataset.friend);
    if(button.dataset.trace) showTrace(Number(button.dataset.trace));
    if(button.dataset.news) { const item = state.news.items.find(n => n.id === button.dataset.news); setNews(item); $("#message-input").value = "Давай обсудим эту новость. Что ты об этом думаешь?"; resizeInput(); closeDrawers(); $("#message-input").focus(); }
    if(button.dataset.feedback) { button.disabled = true; await api(`/api/messages/${button.dataset.message}/feedback`,{method:"POST",body:JSON.stringify({action:button.dataset.feedback})}); await refreshState(); await loadChat(currentChat); toast("Учла. Изменение видно в настройках общения."); }
    if(button.dataset.retry) { await api(`/api/messages/${button.dataset.retry}/retry`,{method:"POST"}); await refreshState(); await loadChat(currentChat); }
    if(button.dataset.forget) { await api(`/api/memories/${button.dataset.forget}`,{method:"DELETE"}); await refreshState(); toast("Факт удалён из долгосрочной памяти."); }
    if(button.dataset.action === "advance") { syncState(await api("/api/life/advance",{method:"POST"})); toast("Ещё один день в истории Миры."); }
    if(button.dataset.action === "reset") { syncState(await api("/api/adaptation/reset",{method:"POST"})); toast("Начальные параметры общения восстановлены."); }
    if(button.dataset.action === "refresh-news") { button.disabled = true; button.textContent = "Обновляем…"; state.news = await api("/api/news/refresh",{method:"POST"}); renderPanel(); toast(state.news.status === "live" ? "Новости обновлены из источника." : "Источник недоступен. Сохранённые карточки на месте."); }
    if(button.dataset.action === "start-model" || button.dataset.action === "stop-model") { button.disabled = true; updateModel(await api(`/api/model/${button.dataset.action === "start-model" ? "start" : "stop"}`,{method:"POST"})); }
    if(button.id === "remove-news") setNews(null);
  } catch(error) { showError(error); toast(error.message); renderPanel(); }
});
$("#new-chat").addEventListener("click",() => newChat().catch(showError));
$("#composer").addEventListener("submit",event => { event.preventDefault(); sendMessage(); });
$("#message-input").addEventListener("input",resizeInput);
$("#message-input").addEventListener("keydown",event => { if(event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); sendMessage(); } });
$("#model-settings").addEventListener("click",() => showPanel("settings"));
$("#mood-button").addEventListener("click",() => detailsOpen && tab === "life" ? closeDetails() : showPanel("life"));
$("#menu-button").addEventListener("click",() => openDrawer("sidebar"));
$("#details-button").addEventListener("click",() => detailsOpen ? closeDetails() : openDrawer("details-panel"));
$("#close-details").addEventListener("click",closeDetails);
$("#drawer-overlay").addEventListener("click",closeDrawers);
$("#close-trace").addEventListener("click",() => $("#trace-dialog").close());
$("#close-friend").addEventListener("click",() => $("#friend-dialog").close());
$("#friend-dialog").addEventListener("click",event => {
  if(event.target !== event.currentTarget) return;
  const box = event.currentTarget.getBoundingClientRect();
  if(event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) event.currentTarget.close();
});
$("#friend-dialog").addEventListener("close",() => {
  if(detailsOpen && tab === "life" && document.activeElement !== $("#message-input")) document.querySelector(`[data-friend="${activeFriend}"]`)?.focus();
});
document.addEventListener("keydown",event => {
  if(event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  if($("#sidebar").classList.contains("open")) closeDrawers();
  else if(detailsOpen) closeDetails();
});
document.querySelector(".tab-list").addEventListener("keydown",event => {
  if(!["ArrowLeft","ArrowRight"].includes(event.key)) return;
  const tabs = [...document.querySelectorAll('[role="tab"]')]; const index = tabs.indexOf(document.activeElement);
  const target = tabs[(index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
  target.focus(); selectTab(target.dataset.tab); event.preventDefault();
});
async function boot() {
  const data = await api("/api/bootstrap"); csrf = data.csrf; updateModel(data.model); syncState(data);
  const saved = localStorage.getItem("mira_active_chat");
  const cid = data.chats.find(c => c.id === saved)?.id || data.chats[0]?.id;
  if(cid) await loadChat(cid); else await newChat();
  if(!data.news.fetched_at) { state.news = await api("/api/news/refresh",{method:"POST"}); renderPanel(); }
}
setInterval(() => {
  updateBusy();
  if(!state || pollBusy) return;
  if(!pending && !model?.loading && Date.now() - modelPollAt < 15000) return;
  pollBusy = true;
  (async () => {
    if(pending && currentChat) {
      const cid = currentChat; const result = await api(`/api/chats/${cid}`);
      if(cid === currentChat) { chat = result; pending = result.pending; renderMessages(); }
      await refreshState();
    }
    if(Date.now() - modelPollAt > 5000) { modelPollAt = Date.now(); updateModel(await api("/api/model")); if(!pending) await refreshState(); }
  })().catch(showError).finally(() => pollBusy = false);
},1500);
boot().catch(error => { showError(error); $("#model-summary").textContent = "Нет соединения с сервером"; });
