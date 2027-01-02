/* Progressive-enhancement formatting & image-upload toolbar for the written newsletter editor. */
(() => {
  const toolbar = document.querySelector("[data-kn-toolbar]");
  const textarea = document.getElementById("kn-body");
  if (!toolbar || !textarea) return;

  const insertAround = (before, after, placeholder) => {
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? textarea.value.length;
    const selected = textarea.value.slice(start, end) || placeholder;
    const next = textarea.value.slice(0, start) + before + selected + after + textarea.value.slice(end);
    textarea.value = next;
    textarea.focus();
    const cursor = start + before.length + selected.length + after.length;
    textarea.setSelectionRange(cursor, cursor);
  };

  toolbar.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-kn-fmt]");
    if (!btn) return;
    const kind = btn.getAttribute("data-kn-fmt");
    if (kind === "bold") insertAround("**", "**", "bold text");
    else if (kind === "italic") insertAround("*", "*", "italic text");
    else if (kind === "heading") insertAround("\n## ", "\n", "Section heading");
    else if (kind === "link") insertAround("[", "](https://example.com)", "link text");
    else if (kind === "quote") insertAround("\n> ", "\n", "Quoted text");
    else if (kind === "list") insertAround("\n- ", "\n", "List item");
    else if (kind === "name") insertAround('{{ name | default("there") }}', "", "");
    else if (kind === "image") {
      const picker = toolbar.querySelector("[data-kn-image-input]");
      if (picker) picker.click();
    }
  });

  const picker = toolbar.querySelector("[data-kn-image-input]");
  const uploadUrl = toolbar.getAttribute("data-kn-upload-url");
  if (picker && uploadUrl) {
    picker.addEventListener("change", async () => {
      const file = picker.files && picker.files[0];
      if (!file) return;
      const form = textarea.closest("form");
      const tokenInput = form ? form.querySelector('input[name="_token"]') : null;
      const fd = new FormData();
      fd.append("image", file);
      if (tokenInput) fd.append("_token", tokenInput.value);
      try {
        const res = await fetch(uploadUrl, { method: "POST", body: fd });
        const data = await res.json();
        if (res.ok && data.url) {
          insertAround(`\n![${data.alt || "Image"}](${data.url})\n`, "", "");
        } else if (data.error) {
          alert(data.error);
        }
      } catch {
        alert("Could not upload image.");
      } finally {
        picker.value = "";
      }
    });
  }
})();
