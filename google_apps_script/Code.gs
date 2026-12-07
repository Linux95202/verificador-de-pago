/**
 * Google Apps Script para guardar transacciones de Prexpe en Google Sheets
 * y realizar validaciones de pago vía Webhook HTTP (doPost / doGet).
 *
 * Pasos de instalación:
 * 1. Crea un Google Sheet nuevo y abre Extensiones -> Apps Script.
 * 2. Pega este código en Code.gs y cambia SECRET_TOKEN.
 * 3. Implementar -> Nueva implementación -> Aplicación web
 *    (Ejecutar como: Yo | Quién tiene acceso: Cualquier usuario).
 * 4. Copia la URL /exec generada y pégala en GOOGLE_APPS_SCRIPT_URL en tu .env.
 */

const SECRET_TOKEN = "cambia-este-token-secreto";
const SHEET_TX = "Transacciones";
const SHEET_VERIF = "Verificaciones";
const SHEET_ORDERS = "Pedidos";

function _getOrCreateSheet(name, headers) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
    sheet.appendRow(headers);
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function _jsonResponse(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function doGet(e) {
  return _jsonResponse({
    ok: true,
    service: "Prexpe Google Apps Script Verificador",
    message: "Usa POST con token para registrar transacciones o validar pagos."
  });
}

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (SECRET_TOKEN && body.token !== SECRET_TOKEN) {
      return _jsonResponse({ ok: false, error: "Token inválido." });
    }

    const action = body.action || "upsert_transactions";
    if (action === "upsert_transactions") {
      return _jsonResponse(upsertTransactions(body.items || []));
    }
    if (action === "verify") {
      return _jsonResponse(verifyPaymentInSheet(body));
    }
    if (action === "create_order") {
      return _jsonResponse(createOrderInSheet(body.order || body));
    }
    if (action === "order_status") {
      return _jsonResponse(updateOrderStatusInSheet(body));
    }
    return _jsonResponse({ ok: false, error: "Acción no reconocida: " + action });
  } catch (err) {
    return _jsonResponse({ ok: false, error: String(err) });
  }
}

function upsertTransactions(items) {
  const sheet = _getOrCreateSheet(SHEET_TX, [
    "tx_hash", "tx_date", "tx_datetime_raw", "description",
    "amount", "currency", "direction", "source", "first_seen_at", "verified_for_order"
  ]);

  const lastRow = sheet.getLastRow();
  const existingHashes = new Set();
  if (lastRow > 1) {
    const hashes = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
    hashes.forEach(r => { if (r[0]) existingHashes.add(String(r[0])); });
  }

  let inserted = 0;
  let existing = 0;
  const nowIso = new Date().toISOString();
  const rowsToAdd = [];

  items.forEach(item => {
    const hash = String(item.tx_hash || "");
    if (!hash) return;
    if (existingHashes.has(hash)) {
      existing++;
      return;
    }
    existingHashes.add(hash);
    inserted++;
    rowsToAdd.push([
      hash,
      String(item.tx_date || ""),
      String(item.tx_datetime_raw || ""),
      String(item.description || ""),
      Number(item.amount || 0),
      String(item.currency || "PEN").toUpperCase(),
      String(item.direction || "IN").toUpperCase(),
      String(item.source || "dom"),
      nowIso,
      ""
    ]);
  });

  if (rowsToAdd.length > 0) {
    sheet.getRange(sheet.getLastRow() + 1, 1, rowsToAdd.length, 10).setValues(rowsToAdd);
  }

  return { ok: true, inserted, existing };
}

function verifyPaymentInSheet(req) {
  const sheetTx = _getOrCreateSheet(SHEET_TX, [
    "tx_hash", "tx_date", "tx_datetime_raw", "description",
    "amount", "currency", "direction", "source", "first_seen_at", "verified_for_order"
  ]);
  const sheetVerif = _getOrCreateSheet(SHEET_VERIF, [
    "order_id", "expected_amount", "currency", "date_from", "date_to",
    "status", "matched_tx_hash", "verified_at"
  ]);

  const expectedAmount = Number(req.expected_amount || 0);
  const currency = String(req.currency || "PEN").toUpperCase();
  const orderId = req.order_id ? String(req.order_id) : "";
  const dateFrom = req.date_from ? String(req.date_from) : "";
  const dateTo = req.date_to ? String(req.date_to) : "";
  const tolerance = req.tolerance !== undefined ? Number(req.tolerance) : 0.01;
  const refText = req.reference_text ? String(req.reference_text).toLowerCase() : "";

  const lastRow = sheetTx.getLastRow();
  let matched = null;

  if (lastRow > 1) {
    const values = sheetTx.getRange(2, 1, lastRow - 1, 10).getValues();
    for (let i = values.length - 1; i >= 0; i--) {
      const row = values[i];
      const txHash = String(row[0]);
      const txDate = String(row[1]).slice(0, 10);
      const desc = String(row[3]).toLowerCase();
      const amount = Number(row[4]);
      const rowCurr = String(row[5]).toUpperCase();
      const dir = String(row[6]).toUpperCase();
      const claimed = String(row[9] || "");

      if (dir !== "IN" || rowCurr !== currency) continue;
      if (claimed) continue;
      if (Math.abs(amount - expectedAmount) > tolerance) continue;
      if (dateFrom && txDate < dateFrom) continue;
      if (dateTo && txDate > dateTo) continue;
      if (refText && !desc.includes(refText)) continue;

      matched = { rowIndex: i + 2, tx_hash: txHash, tx_date: txDate, amount, currency, description: row[3] };
      break;
    }
  }

  const nowIso = new Date().toISOString();
  if (matched) {
    if (orderId) {
      sheetTx.getRange(matched.rowIndex, 10).setValue(orderId);
    }
    sheetVerif.appendRow([orderId, expectedAmount, currency, dateFrom, dateTo, "VERIFIED", matched.tx_hash, nowIso]);
    return { ok: true, verified: true, status: "VERIFIED", transaction: matched };
  }

  sheetVerif.appendRow([orderId, expectedAmount, currency, dateFrom, dateTo, "NOT_FOUND", "", nowIso]);
  return { ok: true, verified: false, status: "NOT_FOUND", transaction: null };
}

function createOrderInSheet(order) {
  const sheet = _getOrCreateSheet(SHEET_ORDERS, [
    "order_id", "amount", "currency", "customer_name", "callback_url",
    "status", "matched_tx_hash", "expires_at", "created_at", "updated_at"
  ]);
  sheet.appendRow([
    String(order.order_id || ""),
    Number(order.amount || 0),
    String(order.currency || "PEN").toUpperCase(),
    String(order.customer_name || ""),
    String(order.callback_url || ""),
    String(order.status || "PENDING"),
    String(order.matched_tx_hash || ""),
    String(order.expires_at || ""),
    String(order.created_at || new Date().toISOString()),
    String(order.updated_at || new Date().toISOString())
  ]);
  return { ok: true, order_id: order.order_id };
}

function updateOrderStatusInSheet(body) {
  const sheet = _getOrCreateSheet(SHEET_ORDERS, [
    "order_id", "amount", "currency", "customer_name", "callback_url",
    "status", "matched_tx_hash", "expires_at", "created_at", "updated_at"
  ]);
  const orderId = String(body.order_id || "");
  const lastRow = sheet.getLastRow();
  if (lastRow > 1) {
    const ids = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
    for (let i = 0; i < ids.length; i++) {
      if (String(ids[i][0]) === orderId) {
        const rowNum = i + 2;
        sheet.getRange(rowNum, 6).setValue(String(body.status || ""));
        if (body.matched_tx_hash) {
          sheet.getRange(rowNum, 7).setValue(String(body.matched_tx_hash));
        }
        sheet.getRange(rowNum, 10).setValue(String(body.updated_at || new Date().toISOString()));
        return { ok: true, updated: true, order_id: orderId };
      }
    }
  }
  return { ok: true, updated: false, order_id: orderId };
}
