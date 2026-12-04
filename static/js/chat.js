/* Controlador do chat: estado da sessão, lista de conversas, chamadas à API e eventos. */
(function () {
  "use strict";

  var SESSION_KEY = "chatcdc_session_id";
  var COLLAPSED_KEY = "chatcdc_sidebar_collapsed";
  var desktop = window.matchMedia("(min-width: 768px)");
  var MIN_LENGTH = 3;
  var MAX_LENGTH = 1000;
  var C = window.ChatCDCComponents;

  var els = {
    messages: document.getElementById("messages"),
    empty: document.getElementById("empty"),
    status: document.getElementById("status"),
    form: document.getElementById("chat-form"),
    input: document.getElementById("question"),
    send: document.getElementById("send"),
    counter: document.getElementById("counter"),
    newChat: document.getElementById("new-chat"),
    main: document.getElementById("main"),
    health: document.getElementById("health"),
    backdrop: document.getElementById("backdrop"),
    search: document.getElementById("session-search"),
    shell: document.querySelector(".app-shell"),
    toggleSidebar: document.getElementById("toggle-sidebar"),
    toggleTheme: document.getElementById("toggle-theme"),
    stop: document.getElementById("stop"),
    closeSidebar: document.getElementById("close-sidebar"),
    renameDialog: document.getElementById("rename-dialog"),
    renameForm: document.getElementById("rename-form"),
    renameInput: document.getElementById("rename-input"),
    deleteDialog: document.getElementById("delete-dialog"),
    deleteName: document.getElementById("delete-name"),
    deleteConfirm: document.getElementById("delete-confirm"),
    sidebar: document.getElementById("sidebar"),
    sessionList: document.getElementById("session-list"),
    sessionsEmpty: document.getElementById("sessions-empty")
  };

  var state = {
    sessionId: localStorage.getItem(SESSION_KEY),
    busy: false,
    lastQuestion: "",
    abort: null, // AbortController da resposta em andamento
    sessions: [],
    targetId: null, // conversa sendo renomeada ou excluída
    historyRequest: 0 // descarta respostas de histórico que chegam fora de ordem
  };

  function scrollToEnd() {
    els.messages.scrollTop = els.messages.scrollHeight;
  }

  function appendMessage(node) {
    els.empty.classList.add("hidden");
    els.messages.appendChild(node);
    scrollToEnd();
  }

  // Estados: "loading" mostra spinner; "error" mostra alerta com opção de tentar de novo.
  function setStatus(kind, text, retry) {
    els.status.replaceChildren();
    if (kind === "loading") {
      var spinner = document.createElement("span");
      spinner.className = "loading loading-spinner loading-sm mr-2 align-middle";
      els.status.appendChild(spinner);
      els.status.appendChild(document.createTextNode(text));
      return;
    }
    if (kind === "error") {
      var alert = C.notice("error", text);
      if (retry) {
        var button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn-xs ml-2";
        button.textContent = "Tentar novamente";
        button.addEventListener("click", function () { submit(state.lastQuestion, { retry: true }); });
        alert.appendChild(button);
      }
      els.status.appendChild(alert);
    }
  }

  function setBusy(busy) {
    state.busy = busy;
    els.input.disabled = busy;
    els.send.classList.toggle("hidden", busy);
    els.stop.classList.toggle("hidden", !busy);
  }

  function updateCounter() {
    els.counter.textContent = els.input.value.length + "/" + MAX_LENGTH;
    els.input.style.height = "auto";
    if (els.input.scrollHeight) els.input.style.height = els.input.scrollHeight + "px";
  }

  async function readError(response) {
    try {
      var body = await response.json();
      return typeof body.detail === "string" ? body.detail : "Erro inesperado.";
    } catch (error) {
      return "Erro inesperado (HTTP " + response.status + ").";
    }
  }

  function saveSession(sessionId) {
    state.sessionId = sessionId;
    localStorage.setItem(SESSION_KEY, sessionId);
  }

  function clearMessages() {
    Array.prototype.slice.call(els.messages.children).forEach(function (child) {
      if (child !== els.empty) child.remove();
    });
    els.empty.classList.remove("hidden");
  }

  function renderSessions() {
    var term = els.search.value.trim().toLocaleLowerCase("pt-BR");
    var visible = state.sessions.filter(function (summary) {
      return summary.title.toLocaleLowerCase("pt-BR").indexOf(term) !== -1;
    });
    els.sessionList.replaceChildren.apply(els.sessionList, C.sessionGroups(visible, state.sessionId));
    els.sessionsEmpty.textContent = term ? "Nenhuma conversa encontrada." : "Nenhuma conversa ainda.";
    els.sessionsEmpty.classList.toggle("hidden", visible.length > 0);
  }

  async function loadSessions() {
    var response = await fetch("/sessions");
    if (!response.ok) throw new Error(await readError(response));
    state.sessions = (await response.json()).sessions;
    renderSessions();
  }

  function refreshSessions() {
    loadSessions().catch(function () { /* a lista é auxiliar: falha não bloqueia o chat */ });
  }

  function forgetSession() {
    localStorage.removeItem(SESSION_KEY);
    state.sessionId = null;
  }

  async function loadHistory() {
    var request = ++state.historyRequest;
    if (!state.sessionId) return;
    var response = await fetch("/history/" + encodeURIComponent(state.sessionId));
    if (request !== state.historyRequest) return;
    if (response.status === 404) {
      forgetSession();
      return;
    }
    if (!response.ok) throw new Error(await readError(response));
    var data = await response.json();
    if (request !== state.historyRequest) return;
    var question = "";
    data.messages.forEach(function (message) {
      if (message.role === "user") {
        question = message.content;
        appendMessage(C.userMessage(message.content));
      } else {
        appendMessage(C.assistantMessage(message, regenerate(question)));
      }
    });
  }

  // Abre uma conversa existente pela lista lateral.
  async function openSession(sessionId) {
    if (state.busy) return;
    setSidebar(false);
    if (sessionId === state.sessionId) return;
    saveSession(sessionId);
    clearMessages();
    setStatus("");
    renderSessions();
    try {
      await loadHistory();
    } catch (error) {
      setStatus("error", "Não foi possível abrir a conversa: " + error.message);
    }
  }

  async function renameSession(title) {
    var response = await fetch("/sessions/" + encodeURIComponent(state.targetId), {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: title })
    });
    if (!response.ok) throw new Error(await readError(response));
    await loadSessions();
  }

  async function deleteSession() {
    var id = state.targetId;
    var response = await fetch("/sessions/" + encodeURIComponent(id), { method: "DELETE" });
    // 404: já foi excluída em outra aba; o resultado desejado é o mesmo.
    if (!response.ok && response.status !== 404) throw new Error(await readError(response));
    if (id === state.sessionId) {
      forgetSession();
      state.historyRequest++;
      clearMessages();
      setStatus("");
    }
    await loadSessions();
  }

  // Celular: gaveta sobre o chat. Desktop: coluna que pode ser recolhida (preferência salva).
  function setSidebar(open) {
    var drawer = open && !desktop.matches;
    els.sidebar.classList.toggle("hidden", !drawer);
    els.sidebar.classList.toggle("flex", drawer);
    els.backdrop.classList.toggle("hidden", !drawer);
    els.main.inert = drawer;
    if (drawer) els.closeSidebar.focus();
    syncSidebarButton();
  }

  function syncSidebarButton() {
    var open = desktop.matches
      ? els.shell.getAttribute("data-collapsed") !== "true"
      : !els.sidebar.classList.contains("hidden");
    els.toggleSidebar.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function setCollapsed(collapsed) {
    els.shell.setAttribute("data-collapsed", collapsed ? "true" : "false");
    localStorage.setItem(COLLAPSED_KEY, collapsed ? "1" : "0");
    syncSidebarButton();
  }

  function toggleSidebar() {
    if (desktop.matches) setCollapsed(els.shell.getAttribute("data-collapsed") !== "true");
    else setSidebar(els.sidebar.classList.contains("hidden"));
  }

  function drawerOpen() {
    return !desktop.matches && !els.sidebar.classList.contains("hidden");
  }

  async function checkHealth() {
    var response = await fetch("/health");
    var health = await response.json();
    var problem = !health.ollama_reachable
      ? "O Ollama não está respondendo. Inicie-o para fazer perguntas."
      : health.indexed_articles === 0
        ? "O CDC ainda não foi indexado. Execute a ingestão (veja o README)."
        : "";
    els.health.textContent = problem;
    els.health.classList.toggle("hidden", !problem);
  }

  function scrollToNode(node) {
    els.messages.scrollTop += node.getBoundingClientRect().top - els.messages.getBoundingClientRect().top;
  }

  // Lê os eventos NDJSON de /chat/stream; devolve o evento final.
  async function ask(question, useCache, signal, pending) {
    var response = await fetch("/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, question: question, use_cache: useCache }),
      signal: signal
    });
    if (!response.ok) throw new Error(await readError(response));
    var reader = response.body.getReader();
    var decoder = new TextDecoder();
    var buffer = "";
    for (;;) {
      var chunk = await reader.read();
      buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done });
      var lines = buffer.split("\n");
      buffer = lines.pop();
      for (var i = 0; i < lines.length; i++) {
        var event = JSON.parse(lines[i]);
        if (event.type === "status") pending.setStatus(event.text);
        else if (event.type === "token") pending.append(event.text);
        else if (event.type === "error") throw new Error(event.detail);
        else if (event.type === "done") return event;
      }
      if (chunk.done) throw new Error("A conexão foi encerrada antes do fim da resposta.");
    }
  }

  function regenerate(question) {
    return function () { submit(question, { useCache: false }); };
  }

  // options.retry reenvia sem duplicar a pergunta na tela; options.useCache=false ignora o cache.
  async function submit(question, options) {
    options = options || {};
    if (state.busy) return;
    state.lastQuestion = question;
    if (!options.retry) {
      appendMessage(C.userMessage(question));
      els.input.value = "";
      updateCounter();
    }
    var pending = C.pendingMessage();
    appendMessage(pending.node);
    state.abort = new AbortController();
    setBusy(true);
    setStatus("");
    try {
      var data = await ask(question, options.useCache !== false, state.abort.signal, pending);
      saveSession(data.session_id);
      var node = C.assistantMessage({ content: data.answer, details: data.details }, regenerate(question));
      pending.node.replaceWith(node);
      scrollToNode(node);
      refreshSessions();
    } catch (error) {
      pending.node.remove();
      if (error.name === "AbortError") {
        setStatus("error", "Geração interrompida. Nada foi salvo.", true);
      } else {
        setStatus("error", error.message || "Não foi possível obter a resposta.", true);
      }
    } finally {
      state.abort = null;
      setBusy(false);
      els.input.focus();
    }
  }

  function newConversation() {
    if (state.busy) return;
    forgetSession();
    state.historyRequest++;
    clearMessages();
    setStatus("");
    renderSessions();
    setSidebar(false);
    els.input.focus();
  }

  els.form.addEventListener("submit", function (event) {
    event.preventDefault();
    var question = els.input.value.trim();
    if (question.length < MIN_LENGTH) {
      setStatus("error", "Digite uma pergunta com pelo menos " + MIN_LENGTH + " caracteres.");
      return;
    }
    submit(question);
  });

  els.input.addEventListener("input", updateCounter);
  els.input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!state.busy) els.form.requestSubmit();
    }
  });

  // Sugestões preenchem o campo; o envio exige ação explícita do usuário.
  els.messages.addEventListener("click", function (event) {
    var suggestion = event.target.closest("[data-question]");
    if (!suggestion) return;
    els.input.value = suggestion.getAttribute("data-question");
    updateCounter();
    els.input.focus();
  });

  els.sessionList.addEventListener("click", function (event) {
    var row = event.target.closest("[data-row-id]");
    if (!row) return;
    var action = event.target.closest("[data-action]");
    if (!action) {
      openSession(row.getAttribute("data-row-id"));
      return;
    }
    if (state.busy) return; // não altera conversas enquanto há uma resposta em andamento
    state.targetId = row.getAttribute("data-row-id");
    if (action.getAttribute("data-action") === "rename") {
      els.renameInput.value = row.getAttribute("data-title");
      els.renameDialog.showModal();
      els.renameInput.select();
    } else {
      els.deleteName.textContent = row.getAttribute("data-title");
      els.deleteDialog.showModal();
    }
  });

  els.renameForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var title = els.renameInput.value.trim();
    if (!title) return;
    els.renameDialog.close();
    renameSession(title).catch(function (error) {
      setStatus("error", "Não foi possível renomear: " + error.message);
    });
  });

  els.deleteConfirm.addEventListener("click", function () {
    els.deleteDialog.close();
    deleteSession().catch(function (error) {
      setStatus("error", "Não foi possível excluir: " + error.message);
    });
  });

  document.querySelectorAll("[data-close-dialog]").forEach(function (button) {
    button.addEventListener("click", function () {
      document.getElementById(button.getAttribute("data-close-dialog")).close();
    });
  });

  els.search.addEventListener("input", renderSessions);
  els.newChat.addEventListener("click", newConversation);
  els.toggleSidebar.addEventListener("click", toggleSidebar);
  els.closeSidebar.addEventListener("click", function () { setSidebar(false); els.toggleSidebar.focus(); });
  els.backdrop.addEventListener("click", function () { setSidebar(false); });
  els.stop.addEventListener("click", function () { if (state.abort) state.abort.abort(); });
  els.toggleTheme.addEventListener("click", function () {
    var dark = document.documentElement.getAttribute("data-theme") !== "chatcdc-dark";
    document.documentElement.setAttribute("data-theme", dark ? "chatcdc-dark" : "chatcdc");
    localStorage.setItem("chatcdc_theme", dark ? "dark" : "light");
  });
  document.addEventListener("keydown", function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "b") {
      event.preventDefault();
      toggleSidebar();
    } else if (event.key === "Escape") {
      if (drawerOpen()) {
        setSidebar(false);
        els.toggleSidebar.focus();
      } else if (state.abort && !document.querySelector("dialog[open]")) {
        state.abort.abort();
      }
    }
  });
  desktop.addEventListener("change", function () { setSidebar(false); });

  setCollapsed(localStorage.getItem(COLLAPSED_KEY) === "1");
  updateCounter();
  checkHealth().catch(function () { /* o erro aparece ao enviar uma pergunta */ });
  loadHistory()
    .catch(function (error) {
      setStatus("error", "Não foi possível carregar o histórico: " + error.message);
    })
    .then(loadSessions)
    .catch(function () { /* lista indisponível: o chat continua funcionando */ });
})();
