/* Apply the saved UI theme before styles or React render. No account data is stored. */
(() => {
  let preference = "system";
  try {
    const saved = localStorage.getItem("kosh:theme");
    if (["light", "dark", "system"].includes(saved)) preference = saved;
  } catch {
    // The system theme remains usable when browser storage is unavailable.
  }
  document.documentElement.dataset.theme =
    preference === "system"
      ? matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light"
      : preference;
})();
