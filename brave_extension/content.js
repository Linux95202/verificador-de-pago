/**
 * Extrae filas de las tablas de Movimientos en Prexpe (soles y dólares).
 */
function parsePrexpeTables() {
  const rows = Array.from(document.querySelectorAll("table tbody tr"));
  const items = [];
  const seen = new Set();

  for (const tr of rows) {
    const cells = Array.from(tr.querySelectorAll("td")).map((td) =>
      (td.innerText || "").trim().replace(/\s+/g, " ")
    );
    if (cells.length < 2) continue;
    const fullText = cells.join(" | ");
    if (seen.has(fullText)) continue;
    seen.add(fullText);

    // Buscar fecha YYYY-MM-DD o DD/MM/YYYY
    let txDate = new Date().toISOString().slice(0, 10);
    let rawDate = "";
    const isoMatch = fullText.match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
    const dmyMatch = fullText.match(/\b(\d{2})\/(\d{2})\/(\d{2,4})\b/);
    if (isoMatch) {
      txDate = isoMatch[0];
      rawDate = cells[0] || isoMatch[0];
    } else if (dmyMatch) {
      const y = dmyMatch[3].length === 2 ? "20" + dmyMatch[3] : dmyMatch[3];
      txDate = `${y}-${dmyMatch[2]}-${dmyMatch[1]}`;
      rawDate = cells[0] || dmyMatch[0];
    }

    // Buscar importe (última celda o regex)
    const amtText = cells[cells.length - 1] || fullText;
    const amtMatch = amtText.match(
      /([+-])?\s*(S\/|PEN|USD|US\$|\$)?\s*(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+(?:\.\d{2}))/i
    );
    if (!amtMatch) continue;

    const sign = amtMatch[1] || "";
    const currRaw = (amtMatch[2] || "").toUpperCase();
    const amount = parseFloat(amtMatch[3].replace(/,/g, ""));
    if (!amount || amount <= 0) continue;

    let currency = currRaw === "USD" || currRaw === "US$" || currRaw === "$" ? "USD" : "PEN";
    const sectionHeading = tr.closest("div, section")?.innerText?.toLowerCase() || "";
    if (!currRaw && sectionHeading.includes("dólar")) currency = "USD";

    const direction =
      sign === "-" || /enviaste|pago a|retiro|compra|débito|debito/i.test(fullText)
        ? "OUT"
        : "IN";

    const description = cells.length >= 3 ? cells[1] : fullText.slice(0, 160);
    items.push({
      tx_date: txDate,
      tx_datetime_raw: rawDate,
      description: description.slice(0, 180),
      amount,
      currency,
      direction,
      raw_text: fullText.slice(0, 400),
      source: "brave_extension"
    });
  }
  return items;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "EXTRACT_PREXPE") {
    try {
      const items = parsePrexpeTables();
      sendResponse({ ok: true, items, url: location.href });
    } catch (err) {
      sendResponse({ ok: false, error: String(err), items: [] });
    }
  }
  return true;
});
