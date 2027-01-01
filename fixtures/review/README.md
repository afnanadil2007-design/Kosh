# Synthetic source-review cases

These canonical CSVs use a public instrument identifier with fictional quantities. They contain no account records and are not a validated broker layout.

In a separate empty local book, import `missing-price.csv` with account alias `account-1`, review and accept the partial coverage, then choose **Understand my investments** and confirm the profile. The overview must show unknown price/cash and withhold percentages.

Next import `conflicting-holding.csv` with the same alias and source label. Its stable record ID contradicts the accepted quantity. Review shows one conflict; acceptance is refused and the original ten units remain unchanged. A refresh closes the temporary review; reread the file to reopen it.

`unsupported-statement.txt` exercises a schema error. Kosh does not parse arbitrary broker statements or PDFs. INDmoney remains Connection unavailable; no login is simulated.
