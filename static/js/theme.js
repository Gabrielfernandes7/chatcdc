/* Aplica o tema salvo antes da primeira pintura (arquivo externo por causa da CSP). */
(function () {
  "use strict";
  var STORAGE_KEY = "chatcdc_theme";

  function apply(dark) {
    document.documentElement.setAttribute("data-theme", dark ? "chatcdc-dark" : "chatcdc");
  }

  var saved = localStorage.getItem(STORAGE_KEY);
  apply(saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches);

  window.ChatCDCTheme = {
    toggle: function () {
      var dark = document.documentElement.getAttribute("data-theme") !== "chatcdc-dark";
      apply(dark);
      localStorage.setItem(STORAGE_KEY, dark ? "dark" : "light");
    }
  };
})();
