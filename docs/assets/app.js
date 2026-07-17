"use strict";

(() => {
  try {
    const control = document.getElementById("agent-copy-controls");
    const button = document.getElementById("copy-agent-prompt");
    const status = document.getElementById("agent-copy-status");
    const target = document.getElementById("agent-install-prompt");
    const clipboard = navigator.clipboard;
    if (!control || !button || !status || !target || !clipboard || typeof clipboard.writeText !== "function") return;

    button.addEventListener("click", async () => {
      try {
        const prompt = target.textContent.trim();
        if (!prompt) throw new Error("empty prompt");
        await clipboard.writeText(prompt);
        status.textContent = "Prompt copied";
      } catch {
        status.textContent = "Copy failed. Select the prompt above.";
      }
    });
    control.hidden = false;
  } catch {
    // Keep the optional control hidden; the prompt remains readable and selectable.
  }
})();
