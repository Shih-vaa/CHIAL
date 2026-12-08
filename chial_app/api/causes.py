"""Plain-language meaning of every cause the reconciliation can name, in the words a client reads in the Why column.

The causes themselves are found by the SQL (fn_reconcile, fn_ageing_explain) and by the importer (recon_explanation); this is only
the glossary shown next to them on the Reconciliation page and in the verification pack."""
from __future__ import annotations

CAUSES = {
    # total outstanding
    "MANUAL_ADJUSTMENT": "An amount is typed inside the ledger's outstanding formula (for example =E185-F185-4714191). The app follows the line; Excel's roll-forward total leaves it out.",
    "OUTSIDE_EXCEL_SUM_RANGE": "These lines have a balance, but Excel's SUM or SUBTOTAL for the total covers fewer rows than the ledger has, so Excel's total leaves them out.",
    "ROLLFORWARD_CELLS_EMPTY": "The ledger's roll-forward block is empty, so Excel's total ignores the current-year bills altogether.",
    "LEDGER_NOT_IMPORTED": "Excel's report row reads a hidden ledger or a conditional cell, so no bill lines were imported for it. The app has nothing to compare with.",
    "TDS_DUE_CELL_DIFFERS": "The ledger's 'TDS certificates due as on 31 March' cell holds a different amount from the prior-year TDS the app finds in the lines.",
    "CONST_IN_REALISATION": "A few paise are typed into each line's Realisation formula (for example =I+J+0.31). The line shows them; Excel's roll-forward uses the Net Payment and TDS column totals, which leave them out.",
    # TDS outstanding
    "EXCEL_TDS_CELL_IS_THE_TOTAL_OUTSTANDING_CELL": "In Excel's report, the TDS column and the total-outstanding column read the same ledger cell, so Excel shows the party's total outstanding as its TDS figure.",
    "TDS_CELL_EMPTY_IN_LEDGER": "The ledger cell that Excel's report reads for TDS outstanding was never filled, so Excel shows 0 although the lines carry TDS not in 26AS.",
    "OUTSIDE_EXCEL_TDS_RANGE": "The ledger's TDS-not-received total sums fewer rows than the block has (for example SUM(L352:L354) over rows 352 to 357), so Excel's figure leaves out the later lines.",
    # ageing
    "AGEING_OUTSIDE_EXCEL_RANGE": "Excel's ageing formulas cover a fixed range of rows that stops before the ledger's later bills (the range was never extended), so those bills are in no Excel bucket.",
    "AGEING_READS_OTHER_LEDGER": "Excel's ageing formulas for this row read a different ledger sheet from the one its totals read.",
    "AGEING_LEDGER_NOT_IMPORTED": "Excel's ageing formulas read a sheet that is hidden and was not imported, so the app has no lines to compare with.",
    "HARD_CODED_AMOUNT_IN_AGEING_FORMULA": "A typed amount is added at the end of Excel's ageing formula (for example =SUMIF(...)+947982).",
    "AGEING_BUCKET_DIFFERS": "The same bill sits in another bucket. Excel ages a bill by its Days column, which is 0 when no payment date is typed, so old unpaid bills fall under '6 Months'; the app ages them by days past the due date.",
    "AGEING_CREDIT_IN_EXCEL_BUCKET": "Excel counts a credit note or unapplied payment inside a bucket. The app shows credits in their own column instead of guessing which bucket they reduce.",
    "AGEING_AMOUNT_DIFFERS": "The same bill is in the same bucket but the amount differs between the app and Excel's line.",
    "SUPERSEDED_LISTING": "An unpaid listing of a bill that also appears fully paid elsewhere in the ledger. The app excludes it; Excel's formula counts it.",
    # interest
    "EXCEL_INTEREST_BLANK_OR_ZERO": "Excel's interest cell is blank or 0 for bills on which interest is due.",
    "DAYS_OR_RATE_DIFFER": "Excel uses different days or a different rate on some lines. This is the client's interest rule to confirm.",
    "EXCEL_TOTAL_BUILT_DIFFERENTLY": "Excel's interest total adds different ledger columns in different ledgers (with or without GST, prior years only or both).",
}


def glossary(codes=None) -> dict:
    return {c: t for c, t in CAUSES.items() if codes is None or c in codes}
