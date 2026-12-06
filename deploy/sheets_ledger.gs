// Google Apps Script for the CausalTwin audit ledger (use when service-account keys are blocked).
// Sheet: Extensions -> Apps Script -> paste this -> Deploy -> New deployment -> Web app
// (Execute as: Me, Who has access: Anyone) -> copy the /exec URL into SHEETS_WEBHOOK_URL in .env.
function doPost(e) {
  var row = JSON.parse(e.postData.contents).row;
  SpreadsheetApp.getActiveSpreadsheet().getSheets()[0].appendRow(row);
  return ContentService.createTextOutput("ok");
}
