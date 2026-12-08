document.addEventListener("DOMContentLoaded", async () => {
  const cfg = await chrome.storage.local.get(["panelUrl", "apiKey", "apiSecret", "lastSync"]);
  document.getElementById("panelUrl").value = cfg.panelUrl || "https://verificador-de-pago.vercel.app";
  document.getElementById("apiKey").value = cfg.apiKey || "";
  document.getElementById("apiSecret").value = cfg.apiSecret || "";
  if (cfg.lastSync) {
    document.getElementById("status").textContent =
      `Última sync (${cfg.lastSync.at}): ${cfg.lastSync.found} leídos, ${cfg.lastSync.inserted} nuevos.`;
  }
});

document.getElementById("saveBtn").addEventListener("click", async () => {
  const btn = document.getElementById("saveBtn");
  const status = document.getElementById("status");
  btn.disabled = true;
  btn.textContent = "Sincronizando...";

  await chrome.storage.local.set({
    panelUrl: document.getElementById("panelUrl").value.trim(),
    apiKey: document.getElementById("apiKey").value.trim(),
    apiSecret: document.getElementById("apiSecret").value.trim()
  });

  chrome.runtime.sendMessage({ type: "SYNC_NOW" }, (res) => {
    btn.disabled = false;
    btn.textContent = "Guardar y Sincronizar Ahora";
    if (res && res.ok) {
      status.textContent = `OK (${res.at}): ${res.found} leídos, ${res.inserted} nuevos, ${res.existing} ya guardados.`;
    } else {
      status.textContent = (res && res.error) ? res.error : "Error al sincronizar.";
    }
  });
});
