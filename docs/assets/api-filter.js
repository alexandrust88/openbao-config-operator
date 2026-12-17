// Material replaces the article during instant navigation.
document$.subscribe(() => {
  for (const block of document.querySelectorAll(".api-directory, .api-fields")) {
    if (block.querySelector(".api-filter")) continue;
    const directory = block.classList.contains("api-directory");
    const rows = [...block.querySelectorAll(directory ? "li" : "tbody tr")];
    const groups = block.querySelectorAll("section");
    const label = directory ? "kind" : "field";
    const names = rows.map(row => row.querySelector("a").textContent.toLowerCase());
    const controls = document.createElement("div");
    controls.className = "api-filter";
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = directory ? "Find a kind" : "Find a field by path";
    search.setAttribute("aria-label", directory ? "Find a kind" : "Find a " + names[0] + " field");
    const count = document.createElement("output");
    function filter() {
      const term = search.value.trim().toLowerCase();
      let visible = 0;
      rows.forEach((row, i) => {
        row.hidden = !names[i].includes(term);
        if (!row.hidden) visible++;
      });
      for (const group of groups) group.hidden = !group.querySelector("li:not([hidden])");
      count.textContent = visible + " of " + rows.length + " " + label + "s";
    }
    search.addEventListener("input", filter);
    controls.append(search, count);
    block.prepend(controls);
    filter();
  }
});

// A field permalink must still work when its row is filtered out.
window.addEventListener("hashchange", () => {
  const target = document.getElementById(location.hash.slice(1));
  const block = target?.closest(".api-directory, .api-fields");
  if (!block || !target.closest("[hidden]")) return;
  const search = block.querySelector("input");
  search.value = "";
  search.dispatchEvent(new Event("input"));
  target.scrollIntoView();
});
