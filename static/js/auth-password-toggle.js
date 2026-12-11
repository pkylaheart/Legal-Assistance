(function () {
  "use strict";

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-password-toggle]");
    if (!button) return;

    var inputId = button.getAttribute("data-target");
    var input = inputId ? document.getElementById(inputId) : null;
    if (!input || !/^(password|text)$/.test(input.type)) return;

    var show = input.type === "password";
    input.type = show ? "text" : "password";
    button.setAttribute("aria-pressed", show ? "true" : "false");
    button.setAttribute("aria-label", show ? "Hide password" : "Show password");
    button.setAttribute("title", show ? "Hide password" : "Show password");

    var eye = button.querySelector("[data-eye-show]");
    var eyeOff = button.querySelector("[data-eye-hide]");
    if (eye) eye.toggleAttribute("hidden", show);
    if (eyeOff) eyeOff.toggleAttribute("hidden", !show);
  });
})();
