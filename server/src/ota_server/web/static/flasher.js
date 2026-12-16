// No inline code on the flasher page (CSP). Checks Web Serial and the erase hint.
const missing = document.getElementById("serial-missing");
const flasher = document.getElementById("flasher");
if (!("serial" in navigator)) {
  if (missing) missing.hidden = false;
  if (flasher) flasher.hidden = true;
}
const erase = document.getElementById("erase-first");
const hint = document.getElementById("erase-hint");
const button = document.querySelector("esp-web-install-button");
if (erase && hint && button) {
  erase.addEventListener("change", () => {
    hint.hidden = !erase.checked;
    button.toggleAttribute("data-erase-first", erase.checked);
  });
}
