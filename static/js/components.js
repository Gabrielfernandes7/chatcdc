/* Componentes de apresentação do ChatCDC (JavaScript vanilla, sem framework).
   Todo texto vindo da API é inserido com textContent: nunca como HTML. */
(function (global) {
  "use strict";

  function el(tag, className, children) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    });
    return node;
  }

  var SVG_NS = "http://www.w3.org/2000/svg";

  // Ícone do sprite próprio em /static/icons.svg.
  function icon(name) {
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS(SVG_NS, "use");
    use.setAttribute("href", "/static/icons.svg#" + name);
    svg.appendChild(use);
    return svg;
  }

  function iconButton(name, label, className) {
    var button = el("button", "btn btn-ghost btn-xs btn-square " + (className || ""), [icon(name)]);
    button.type = "button";
    button.title = label;
    button.setAttribute("aria-label", label);
    return button;
  }

  // Status do dispositivo: rótulo e cor de badge. "vigente" é o único status sem ressalva.
  var STATUS = {
    vigente: { label: "Vigente", badge: "badge-success" },
    vigente_com_marcacoes: { label: "Verificar marcações", badge: "badge-warning" },
    vetado: { label: "Vetado", badge: "badge-error" },
    revogado: { label: "Revogado", badge: "badge-error" }
  };

  function statusInfo(status) {
    return STATUS[status] || { label: "Status desconhecido", badge: "badge-warning" };
  }

  function notice(kind, text) {
    return el("div", "alert alert-" + kind + " py-2 text-sm", [icon("alert"), el("span", null, [text])]);
  }

  // Artigo recolhível: o resumo mostra número e status; o texto literal abre sob demanda.
  function legalReference(ref) {
    var info = statusInfo(ref.status);
    var summary = el("summary", "flex cursor-pointer flex-wrap items-center gap-2 p-3", [
      el("span", "chevron", [icon("chevron")]),
      el("span", "font-semibold", [ref.article_id]),
      el("span", "badge badge-sm " + info.badge, [info.label])
    ]);
    var link = el("a", "link link-primary mt-2 inline-flex items-center gap-1 text-xs", ["Abrir fonte oficial", icon("external")]);
    link.href = ref.source_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    var body = el("div", "px-3 pb-3", [
      el("div", "text-xs opacity-70", [ref.location]),
      el("div", "mt-2 text-xs font-medium uppercase tracking-wide opacity-60", ["Texto literal da norma"]),
      el("blockquote", "legal-literal mt-2", [ref.text]),
      ref.status_notes ? notice("warning", ref.status_notes) : null,
      link
    ]);
    return el("details", "reference card card-border bg-base-100 text-sm", [summary, body]);
  }

  function copyButton(text) {
    var button = el("button", "btn btn-ghost btn-xs gap-1", [icon("copy"), el("span", null, ["Copiar"])]);
    button.type = "button";
    button.addEventListener("click", function () {
      var done = function (label, name) {
        button.replaceChildren(icon(name), el("span", null, [label]));
      };
      Promise.resolve()
        .then(function () { return navigator.clipboard.writeText(text); })
        .then(function () { done("Copiado", "check"); })
        .catch(function () { done("Não foi possível copiar", "alert"); });
    });
    return button;
  }

  function userMessage(text) {
    return el("div", "message message-user", [el("div", "user-bubble", [text])]);
  }

  function assistantShell(body, extra) {
    return el("div", "message message-assistant flex w-full flex-col", [
      el("div", "flex items-start gap-3", [
        el("span", "brand-mark mt-1", [icon("scale")]),
        el("div", "assistant-card", body)
      ])
    ].concat(extra || []));
  }

  function aiLabel(text) {
    return el("div", "mb-1 text-xs font-medium uppercase tracking-wide opacity-60", [text]);
  }

  // Resposta em construção: o texto chega aos poucos e é substituído pela versão final.
  function pendingMessage() {
    var content = el("div", null, [el("span", "loading loading-dots loading-sm")]);
    var status = el("div", "mt-1 text-xs opacity-60", ["Enviando…"]);
    var node = assistantShell([aiLabel("Interpretação gerada por IA"), content, status]);
    var text = "";
    return {
      node: node,
      setStatus: function (value) { status.textContent = value; },
      append: function (piece) {
        text += piece;
        content.replaceChildren(global.ChatCDCMarkdown.render(text));
      }
    };
  }

  // Texto gerado por IA separado dos dispositivos literais, que vêm em cartões próprios.
  function assistantMessage(message, onRegenerate) {
    var details = message.details || {};
    var actions = el("div", "mt-2 flex flex-wrap items-center gap-1", [copyButton(message.content)]);
    if (details.cached) {
      actions.appendChild(el("span", "badge badge-sm badge-ghost gap-1", [icon("clock"), "Resposta em cache"]));
      if (onRegenerate) {
        var again = el("button", "btn btn-ghost btn-xs gap-1", [icon("refresh"), "Gerar novamente"]);
        again.type = "button";
        again.addEventListener("click", onRegenerate);
        actions.appendChild(again);
      }
    }
    var extra = [];
    var notes = el("div", "mt-2 flex flex-col gap-2 md:pl-11");
    if (details.sufficient === false) {
      notes.appendChild(notice("info", "Contexto insuficiente: nenhum dispositivo das normas indexadas foi considerado relevante para esta pergunta."));
    }
    if (details.unverified_citations && details.unverified_citations.length) {
      notes.appendChild(notice("warning", "A resposta menciona artigos que não foram recuperados (" +
        details.unverified_citations.join(", ") + "). Confira no texto oficial."));
    }
    if (notes.childNodes.length) extra.push(notes);
    if (details.references && details.references.length) {
      var refs = el("section", "mt-3 flex flex-col gap-2 md:pl-11", [
        el("h3", "text-sm font-semibold", ["Dispositivos consultados"])
      ]);
      details.references.forEach(function (ref) { refs.appendChild(legalReference(ref)); });
      extra.push(refs);
    }
    return assistantShell(
      [aiLabel("Interpretação gerada por IA"), global.ChatCDCMarkdown.render(message.content), actions],
      extra
    );
  }

  // Item da lista de conversas, com ações de renomear e excluir.
  function sessionItem(summary, active) {
    var open = el("button", "min-w-0 flex-1 cursor-pointer truncate px-3 py-2 text-left text-sm", [summary.title]);
    open.type = "button";
    open.title = summary.title;
    open.setAttribute("data-session-id", summary.session_id);
    if (active) open.setAttribute("aria-current", "true");
    var rename = iconButton("edit", "Renomear conversa", "row-action");
    var remove = iconButton("trash", "Excluir conversa", "row-action text-error");
    rename.setAttribute("data-action", "rename");
    remove.setAttribute("data-action", "delete");
    var row = el("li", "session-row flex items-center rounded-lg pr-1 hover:bg-base-200" +
      (active ? " bg-base-200 font-medium" : ""), [open, rename, remove]);
    row.setAttribute("data-row-id", summary.session_id);
    row.setAttribute("data-title", summary.title);
    return row;
  }

  // Agrupa as conversas por período da última atividade.
  function sessionGroups(sessions, activeId) {
    var today = new Date();
    today.setHours(0, 0, 0, 0);
    var groups = [
      { label: "Hoje", since: today.getTime(), items: [] },
      { label: "Últimos 7 dias", since: today.getTime() - 6 * 86400000, items: [] },
      { label: "Anteriores", since: -Infinity, items: [] }
    ];
    sessions.forEach(function (summary) {
      var time = new Date(summary.updated_at).getTime() || 0;
      groups.filter(function (group) { return time >= group.since; })[0].items.push(summary);
    });
    return groups.filter(function (group) { return group.items.length; }).map(function (group) {
      return el("section", "mb-3", [
        el("h2", "px-3 pb-1 text-xs font-semibold uppercase tracking-wide opacity-50", [group.label]),
        el("ul", "flex flex-col gap-0.5", group.items.map(function (summary) {
          return sessionItem(summary, summary.session_id === activeId);
        }))
      ]);
    });
  }

  global.ChatCDCComponents = {
    sessionGroups: sessionGroups,
    pendingMessage: pendingMessage,
    userMessage: userMessage,
    assistantMessage: assistantMessage,
    legalReference: legalReference,
    notice: notice
  };
})(window);
