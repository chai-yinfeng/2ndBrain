(() => {
  function syncReadingForms() {
    for (const current of document.querySelectorAll("form")) {
      const selected = current.querySelector('[name="state"]:checked');
      const learning = current.querySelector("[data-intake-read]");
      if (!selected || !learning) continue;
      learning.hidden = selected.value !== "read";
      for (const field of learning.querySelectorAll("input, textarea")) {
        field.disabled = !!field.closest("[hidden]");
      }
    }
  }
  document.addEventListener("change", syncReadingForms);
  document.addEventListener("htmx:afterSwap", syncReadingForms);
  syncReadingForms();
})();
