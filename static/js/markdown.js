/* Subconjunto de Markdown usado pelo modelo (negrito, listas, parágrafos).
   Monta nós de DOM com textContent: o texto da IA nunca é interpretado como HTML. */
(function (global) {
  "use strict";

  function inline(parent, text) {
    text.split(/(\*\*[^*]+\*\*)/).forEach(function (part) {
      if (!part) return;
      if (part.length > 4 && part.slice(0, 2) === "**" && part.slice(-2) === "**") {
        var strong = document.createElement("strong");
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    });
  }

  function render(text) {
    var root = document.createElement("div");
    root.className = "markdown";
    var list = null;
    String(text).split("\n").forEach(function (line) {
      var item = line.match(/^\s*(?:[*-]|\d+\.)\s+(.*)$/);
      if (item) {
        if (!list) list = root.appendChild(document.createElement("ul"));
        inline(list.appendChild(document.createElement("li")), item[1]);
        return;
      }
      list = null;
      if (line.trim()) inline(root.appendChild(document.createElement("p")), line.trim());
    });
    return root;
  }

  global.ChatCDCMarkdown = { render: render };
})(window);
