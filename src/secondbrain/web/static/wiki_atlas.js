// 知识地图的即时筛选与主题矩阵的理由显示；纯客户端，不发请求。
(() => {
  const normalize = text => (text || "").normalize("NFKC").toLocaleLowerCase();

  const input = document.getElementById("atlas-filter");
  if (input) {
    const blocks = Array.from(document.querySelectorAll("[data-atlas-block]")).map(block => ({
      block,
      items: Array.from(block.querySelectorAll("[data-atlas-item]")).map(item => ({
        item, text: normalize(item.dataset.filterText || item.textContent),
      })),
      fold: block.querySelector("[data-atlas-fold]"),
    }));
    blocks.forEach(entry => { if (entry.fold) entry.foldOpen = entry.fold.open; });
    const status = document.getElementById("atlas-count");
    const empty = document.getElementById("atlas-filter-empty");
    const topicCount = blocks.filter(entry => entry.block.id !== "topic-unassigned").length;
    input.addEventListener("input", () => {
      const query = normalize(input.value.trim());
      let shownItems = 0;
      let shownBlocks = 0;
      blocks.forEach(entry => {
        let count = 0;
        entry.items.forEach(({item, text}) => {
          item.hidden = Boolean(query) && !text.includes(query);
          if (!item.hidden) count++;
        });
        entry.block.hidden = Boolean(query) && count === 0;
        if (!entry.block.hidden) shownBlocks++;
        shownItems += count;
        if (entry.fold) entry.fold.open = query ? count > 0 : entry.foldOpen;
      });
      empty.hidden = !query || shownBlocks > 0;
      status.textContent = query ? `匹配 ${shownItems} 个条目` : `${topicCount} 个主题`;
    });
  }

  document.querySelectorAll("[data-topic-matrix]").forEach(table => {
    const output = table.closest("section").querySelector("[data-matrix-reason]");
    table.addEventListener("click", event => {
      const button = event.target.closest(".matrix-cell");
      if (!button) return;
      table.querySelectorAll('.matrix-cell[aria-pressed="true"]').forEach(other => {
        other.setAttribute("aria-pressed", "false");
      });
      button.setAttribute("aria-pressed", "true");
      output.textContent = button.dataset.reason;
    });
  });
})();
