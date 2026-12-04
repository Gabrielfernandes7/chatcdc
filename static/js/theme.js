/* Aplica o tema salvo antes da primeira pintura (arquivo externo por causa da CSP). */
(function () {
  "use strict";
  var saved = localStorage.getItem("chatcdc_theme");
  var dark = saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.setAttribute("data-theme", dark ? "chatcdc-dark" : "chatcdc");
})();
