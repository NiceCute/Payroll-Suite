# PayrollSuite v2.0 — User Guide for Accounting

> **Vietnamese User Guide:** A formatted Vietnamese PDF guide (`HUONG_DAN_SU_DUNG.pdf`) is included in the project folder and the Release ZIP package for easy reading after extraction.

**PayrollSuite** is a Windows desktop application designed to help Accounting teams perform 3 core workflows safely and accurately:

1. **Payroll Disbursement & Salary Advances** (exporting ACB and Non-ACB bank transfer files strictly matching the original bank templates).
2. **Timekeeping & Overtime (`B_CC+OT`)** integrated with Vietnamese holiday management.
3. **Master Employee Directory Management, Reconciliation Reports, and Backup / Restore.**

---

## 1. System Requirements and Getting Started

### System Requirements
- **Windows 10 or Windows 11 (64-bit)**.
- **Microsoft Excel** (desktop version) installed so the application can export `.xls` / `.xlsx` files and verify formula reconciliation accurately.

### How to Launch the Application
1. Extract the package (if downloaded as a `.zip` file) and open the application folder.
2. Double-click **`PayrollSuite.exe`** to launch the application (no additional tools or installation required).
3. **Note when moving to another computer:** Copy the **entire application folder** (keeping both `PayrollSuite.exe` and the adjacent `_internal` folder together). All working data (settings, holiday calendar, master employee directory, backups, bank export files, and logs) will be automatically created and stored neatly inside the **`data/`** folder next to `PayrollSuite.exe`.

### Interface Customization and General Settings
- The top toolbar lets you quickly switch languages (**VI / EN**) and open **Settings** (gear icon).
- Inside **Settings**, accountants can configure: **Light** (eye-friendly) or **Dark** theme, font scale from **90% to 140%** (shortcuts `Ctrl +`, `Ctrl -`, `Ctrl 0`), row spacing, thousands separator format, zero display, **Convert VNI names to accented Vietnamese in preview**, freeze identifier columns, **Confirm before writing**, auto-open output folder after export, and **Backup retention days** (minimum 7 days).
- The left navigation bar has a **Collapse** button (`Ctrl + B`) to expand the data table viewing area.

---

## 2. Module-by-Module User Guide

### Tab 1 — Payroll Disbursement & Salary Advances

**Goal:** Read amounts from the Monthly Payroll or Salary Advance workbook, populate them into bank template files (ACB and Non-ACB) as **brand-new output files**, and generate an `.xlsx` reconciliation report.

**Steps:**
1. Choose **Monthly Payroll** mode (source file already has a Bank Account Number column) or **Salary Advance** mode (source file has no Bank Account Number column; the app automatically looks it up from the Master Employee Directory by Employee ID).
2. Click **Select Source File** and choose the Payroll or Salary Advance workbook. The app automatically selects the most suitable sheet (e.g. `HLCK05.26 (2)`), and you can switch to another sheet via the dropdown.
3. Select the **Payroll Period (Month / Year)** and toggle synchronization for **Title** and **Transaction Description** if needed.
4. Under **Target Bank Templates**, add one or more template files (ACB / Non-ACB). If a template's column layout has changed, click **Map Data Columns** to select the exact columns.
5. Click **Analyze**. Review the 4 summary cards at the top:
   - **Employees Written / Source**
   - **Expected Total Payout** (along with skipped / pending confirmation totals)
   - **Actual Total in Export File** (including any retained prior amounts if applicable)
   - **Unresolved Exceptions**
6. Review the list in the **Exceptions** panel on the right. You can click **Code Reference** to view plain-language explanations for all codes **X1 through X10**. Choose a resolution for each row (or use **Batch Action by Group** and confirm).
7. Once all exceptions are confirmed and there are no blocking errors, click **Export Files** → confirm in the dialog. The app generates the new bank files and `BaoCao_DoiChieu_...xlsx` inside `data/output/`.

### Tab 2 — Timekeeping (`B_CC+OT`) & Holiday Management

**Goal:** Automatically populate the Shift 1 (attendance days) and Shift 2/3/4 (overtime) grid on the `B_CC+OT` sheet so it matches the reconciliation payroll figures while preserving 100% of the workbook's structural formulas.

**Steps:**
1. Click **Select File...** to choose the payroll workbook containing the `B_CC+OT` sheet.
2. Select the **Timekeeping Period (Month / Year)**. When switching to a new month, the app automatically updates the period in `C2`/`C3` and the row 5 date formulas.
3. To adjust the annual holiday calendar, click **Holiday Management**:
   - View all fixed annual holidays (including November 24), yearly Tet/public holidays, and compensatory working days.
   - Add, Edit, Delete, toggle individual entries, toggle compensatory leave when a holiday falls on Sunday, or click **Restore Defaults**.
4. Click **Timekeeping Settings** to change the overtime distribution mode (Auto-distribute or Leave blank) and daily maximum hour limits for Shift 2, Shift 3, and Shift 4.
5. Click **Analyze** and inspect both sub-tabs:
   - **Payroll Reconciliation:** Compares original payroll figures against the populated results and displays the Difference column (rows with differences are highlighted for immediate review).
   - **Timekeeping (31-Day Grid):** Displays a full 2-row header (Date and Day of Week). **Sunday** columns are shaded light green matching the original Excel sheet, **Holidays** are shaded light blue, and **Compensatory Working Days** are shaded light purple.
   - Attendance symbol rules: The app preserves exact fractional attendance days (e.g. `0.63`), enters `X` for full paid days (including paid holidays), `N` for half days, and does not output `"L"`. You can double-click any cell on the 31-day grid to edit manually (Shift 2/3 automatically blocks entries on holidays and Sundays).
6. When switching to a new period, if employees on `B_CC+OT` are not present in the reconciliation payroll, a yellow banner will appear — you must explicitly choose **Keep Existing** or **Clear Attendance** before writing.
7. Click **Update Original File (Auto Backup)** and confirm. The app backs up the original file, updates only the attendance cell range, and verifies all formulas immediately after writing.

### Tab 3 — Master Employee Directory

**Goal:** Maintain a standardized shared employee directory for bank account matching (especially required for Salary Advance sheets that lack a Bank Account Number column).

- **Search & Filter:** Quickly search by Employee ID, Full Name (with or without accents), Bank Account Number, or Department; filter by **All / Active / Hidden**.
- **Add / Edit / Hide or Unhide:** Preserves leading zeros in Employee IDs and Bank Account Numbers, supports special employee codes such as `4/7/2012`, and automatically prevents duplicate Employee IDs and Bank Account Numbers.
- **Sync from Excel (Safe 2-Step Process):** Click **Sync from Excel** → select source file and sheet → click **Preview Changes** to inspect additions, updates, or duplicate-key warnings → updates are only applied when you click **Confirm Save**, with an automatic backup created beforehand.
- **Change History:** Tracks who added, edited, or hid/unhid an employee and when.

### Tab 4 — Reports & Backups

- **Recent Reconciliation Reports:** Displays the latest `.xlsx` reports. Select a row and click **Open in Excel** or **Open Folder**.
- **Timestamped Backups:** Centralized management of all backups for Master Employee Directory, Payroll Disbursement, and Timekeeping.
  - **Restore:** Select a backup → click **Restore** → choose the target file and confirm. The app always verifies backup integrity, blocks file extension mismatches, and creates an extra safety copy of the current file before restoring.
  - **Clean Up Old Backups:** Deletes only backups older than the configured retention period, while **strictly protecting all backups under 7 days old** and **always retaining at least the 1 most recent backup per original file**.
- **Open Logs Folder:** Quickly opens `data/logs/` when you need to inspect or send technical logs.

---

## 3. Mandatory Safety Rules to Remember

1. **Never decide on behalf of the accountant (especially Exception `X5`):**
   - When an employee exists in the bank template file but is **not in the current period's payroll or salary advance**, the app always warns and classifies it as **`X5`**, **never pre-selects an action**, and temporarily disables **Export Files**.
   - The accountant must explicitly choose 1 of 4 actions:
     - **Skip:** Do not overwrite this row in the export file.
     - **Keep Existing:** Keep the current value of this row in the export file.
     - **Set to 0:** Write `0` into the amount cell *(note: many banks reject transfer rows with a 0 amount)*.
     - **Clear Value:** Clear the amount cell for this row in the export file.
   - If you choose **Skip** or **Keep Existing** for a row that still has a prior amount in the bank template, a yellow warning is shown and that prior amount is clearly included in the **Actual Total in Export File** card to prevent accidental transfers.
2. **Strict protection of original bank templates during Payroll Disbursement:**
   - The app **never modifies original bank template files in place**. All output is copied into new files inside `data/output/`, followed by cell-by-cell verification and actual column-sum reconciliation. If even a single cell mismatch is detected, the app automatically deletes the newly generated file so you never upload a faulty file to the bank.
3. **Automatic Backup and Auto-Rollback for Timekeeping (`B_CC+OT`):**
   - Before writing to the payroll workbook, the app always saves a timestamped backup in `data/backup/` while preserving the original `.xls`/`.xlsx` format.
   - After writing, the app verifies all structural formulas, row 5 dates, payroll reconciliation totals, and ensures 0 new formula errors. If any error occurs, the app **automatically restores 100% of the original file from the backup**.

---

## 4. Common Troubleshooting

| Issue Encountered | Common Cause | Quick Fix |
|---|---|---|
| **File is open or locked** | The payroll workbook or bank template is currently open in another Microsoft Excel window. | Close the file in Microsoft Excel (save first if needed), then click **Analyze** or **Export / Update** again. |
| **File is Read-only** | The file has the Read-only attribute set or resides on a network folder without write permissions. | Right-click the file → **Properties** → uncheck **Read-only** → **OK**, or copy the file to a local drive. |
| **Formula cells have no cached values** | The `.xlsx` file was exported from another system without Excel recalculating and saving cached values. | Open the file in **Microsoft Excel** → press **`Ctrl + Alt + F9`** to force full recalculation → press **`Ctrl + S`** to save → close Excel and reload in PayrollSuite. |
| **Export button is disabled** | Unresolved exceptions remain (e.g., `X5`, `X3`, `X1`) or a blocking `X8` error was detected (duplicate Employee ID / duplicate Bank Account / corrupted scientific-notation account like `2.434E+11`). | Read the status message at the bottom and resolve all items in the **Exceptions** panel. For `X8`, fix the duplicate or corrupted account number in Excel and click **Analyze** again. |
| **Interrupted write transaction warning on startup** | A previous session lost power or closed unexpectedly while updating a timekeeping workbook. | Click **Reports & Backups** in the dialog to inspect the payroll workbook and use **Restore** from the latest backup if needed. |
| **Need detailed error info for technical support** | The app hides verbose technical traces from the UI and writes full diagnostics to log files. | Go to **Tab 4 — Reports & Backups** → click **Open Logs Folder** (`data/logs/`), and send the latest daily log file to support. |
