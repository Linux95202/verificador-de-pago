const ALARM_NAME = "prexpe_auto_sync";

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create(ALARM_NAME, { periodInMinutes: 1 });
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_NAME) {
    syncPrexpeTab().catch(() => {});
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "SYNC_NOW") {
    syncPrexpeTab()
      .then((res) => sendResponse(res))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }
});

async function hmacSha256Hex(secret, message) {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(message));
  return Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

async function syncPrexpeTab() {
  const cfg = await chrome.storage.local.get(["panelUrl", "apiKey", "apiSecret"]);
  const panelUrl = (cfg.panelUrl || "").replace(/\/+$/, "");
  const apiKey = (cfg.apiKey || "").trim();
  const apiSecret = (cfg.apiSecret || "").trim();

  if (!panelUrl || !apiKey || !apiSecret) {
    return { ok: false, error: "Configura URL del panel, API Key y API Secret." };
  }

  const tabs = await chrome.tabs.query({ url: "https://app.prexpe.com.pe/*" });
  if (!tabs || tabs.length === 0) {
    return { ok: false, error: "Abre la pestaña de Prexpe (con sesión iniciada) en Brave." };
  }

  let extracted = null;
  for (const tab of tabs) {
    try {
      const resp = await chrome.tabs.sendMessage(tab.id, { type: "EXTRACT_PREXPE" });
      if (resp && resp.ok && resp.items && resp.items.length > 0) {
        extracted = resp;
        break;
      }
      if (resp && resp.ok && !extracted) extracted = resp;
    } catch (_e) {}
  }

  if (!extracted || !extracted.ok) {
    return { ok: false, error: "Recarga (F5) tu pestaña de Prexpe e intenta de nuevo." };
  }

  const path = "/api/integrations/push-transactions";
  const bodyText = JSON.stringify({ items: extracted.items });
  const timestamp = String(Date.now());
  const signature = await hmacSha256Hex(apiSecret, `${timestamp}POST${path}${bodyText}`);

  const res = await fetch(`${panelUrl}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-API-KEY": apiKey,
      "X-TIMESTAMP": timestamp,
      "X-SIGNATURE": signature
    },
    body: bodyText
  });

  const data = await res.json();
  if (!res.ok) {
    return { ok: false, error: data.detail || `Error HTTP ${res.status}` };
  }

  const statusObj = {
    ok: true,
    found: extracted.items.length,
    inserted: data.inserted || 0,
    existing: data.existing || 0,
    at: new Date().toLocaleTimeString()
  };
  await chrome.storage.local.set({ lastSync: statusObj });
  return statusObj;
}
