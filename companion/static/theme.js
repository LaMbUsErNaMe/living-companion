// Apply before painting; storage may be unavailable in private browser settings.
try {
  document.documentElement.dataset.theme = localStorage.getItem("mira_theme") === "light" ? "light" : "dark";
} catch { document.documentElement.dataset.theme = "dark"; }
