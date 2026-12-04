(() => {
  const form = document.getElementById("shipment-filters");
  const results = document.getElementById("shipment-results");
  const feedback = document.getElementById("filter-feedback");
  if (!form || !results || !feedback) return;
  let controller;

  async function refresh(url, pushHistory) {
    if (controller) controller.abort();
    const request = new AbortController();
    controller = request;
    results.setAttribute("aria-busy", "true");
    feedback.textContent = "Actualizando…";
    const endpoint = new URL(url);
    endpoint.searchParams.set("fragment", "1");
    try {
      const response = await fetch(endpoint, { signal: request.signal });
      if (!response.ok || response.redirected) throw new Error("No se pudieron cargar los envíos. Revisa tu sesión e inténtalo otra vez.");
      const html = await response.text();
      if (request.signal.aborted) return;
      results.innerHTML = html;
      if (pushHistory) history.pushState(null, "", url);
      feedback.textContent = "Selección actualizada.";
    } catch (error) {
      if (error.name !== "AbortError") {
        feedback.textContent = error.message || "Error de conexión. No se actualizaron los resultados.";
      }
    } finally {
      if (controller === request) results.setAttribute("aria-busy", "false");
    }
  }

  form.addEventListener("change", (event) => {
    if (event.target.name === "period") form.elements.month.value = "";
    const url = new URL(window.location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    refresh(url, true);
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const url = new URL(window.location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    refresh(url, true);
  });
  window.addEventListener("popstate", () => {
    const url = new URL(window.location.href);
    for (const [name, fallback] of [["period", "30d"], ["status", ""], ["origin", ""], ["month", ""]]) {
      form.elements[name].value = url.searchParams.get(name) || fallback;
    }
    refresh(url, false);
  });
})();
